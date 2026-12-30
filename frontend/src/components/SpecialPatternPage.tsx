import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowRight,
  ArrowUpRight,
  BarChart3,
  Clock,
  Compass,
  Flame,
  History,
  Leaf,
  Lock,
  Radio,
  RefreshCw,
  Rocket,
  Search,
  Settings2,
  Shield,
  Sparkles,
  Trash2,
  TrendingUp,
  X,
  Zap,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  QueueItem,
  SpecialBacktestResponse,
  SpecialDashboardState,
  SpecialPatternConfig,
  SpecialPatternItem,
  SpecialVolumeBar,
  SspTrackItem,
  StockChartBundle,
} from '../types/market';
import { boardBadgeMeta, fmtPct, fmtSealWan, pctColorClass } from '../utils/format';
import { KlineChartCanvas } from './KlineChartCanvas';
import { NormalPatternPanel } from './NormalPatternPanel';
import { DragonWatchPanel } from './DragonWatchPanel';
import { AuctionMonitorPanel } from './AuctionMonitorPanel';

interface SpecialPatternPageProps {
  tradeDate: string;
  onOpenStock: (tsCode: string, queue: QueueItem[], title: string) => void;
  onOpenConcept?: (conceptName: string) => void;
  onSendToRadar?: (title: string, codes: string[]) => void;
  onGroupsChanged?: () => void;
}

function fmtCountdown(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const hh = String(Math.floor(s / 3600)).padStart(2, '0');
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
  const ss = String(s % 60).padStart(2, '0');
  return `${hh}:${mm}:${ss}`;
}

const VolumeSparkline: React.FC<{ bars?: SpecialVolumeBar[] }> = ({ bars }) => {
  if (!bars || bars.length === 0) return <span className="text-slate-600 text-[10px]">--</span>;
  return (
    <div
      className="inline-flex items-end gap-[3px] h-7 px-1.5 py-0.5 rounded bg-terminal-bg/90 border border-terminal-border/70"
      title={bars
        .map(
          (b) =>
            `${b.date.slice(5)}: ${Math.round(b.ratio * 100)}%${b.is_peak ? '(爆量峰)' : ''}${
              b.is_bounce ? '(微放量)' : ''
            }${b.is_today ? '(今)' : ''}`,
        )
        .join(' → ')}
    >
      {bars.map((b, i) => {
        const hPct = Math.max(16, Math.min(100, Math.round(b.ratio * 100)));
        const cls = b.is_peak
          ? 'bg-amber-400'
          : b.is_today
          ? 'bg-cyan-400 ring-1 ring-cyan-200/70'
          : b.is_bounce
          ? 'bg-rose-400/80'
          : 'bg-slate-400/70';
        return (
          <span
            key={`${b.date}-${i}`}
            className={`w-[5px] rounded-t-[2px] transition-all ${cls}`}
            style={{ height: `${hPct}%` }}
          />
        );
      })}
    </div>
  );
};

export const SpecialPatternPage: React.FC<SpecialPatternPageProps> = ({
  tradeDate,
  onOpenStock,
  onOpenConcept,
  onSendToRadar,
  onGroupsChanged,
}) => {
  const [suite, setSuite] = useState<'special' | 'normal' | 'dragon' | 'auction'>('special');
  const [dragonCounts, setDragonCounts] = useState<{ total: number; deep: number }>({ total: 0, deep: 0 });
  const [auctionCounts, setAuctionCounts] = useState<{ ignite: number; nuclear: number }>({ ignite: 0, nuclear: 0 });
  const [normalCounts, setNormalCounts] = useState<{
    normalSa: number;
    normalAll: number;
    ssn: number;
    ssnSurge: number;
  }>({ normalSa: 0, normalAll: 0, ssn: 0, ssnSurge: 0 });
  const [state, setState] = useState<SpecialDashboardState | null>(null);
  const [loading, setLoading] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [activeSubTab, setActiveSubTab] = useState<'special' | 'ssp' | 'audit' | 'backtest'>('special');
  const [countdown, setCountdown] = useState<number>(0);

  // Filters
  const [specialFilter, setSpecialFilter] = useState<'all' | 'S' | 'strong_seal' | 'hold' | 'lower' | 'strict'>('all');
  const [sourceFilter, setSourceFilter] = useState<'all' | 'zt' | 'surge' | 'broken'>('all');
  const [hideRef20cm, setHideRef20cm] = useState(false);
  const [selectedIndustry, setSelectedIndustry] = useState<string>('');
  const [hideHighWave, setHideHighWave] = useState(false);
  const [onlyBurst, setOnlyBurst] = useState(false);
  const [onlyMa5Hover, setOnlyMa5Hover] = useState(false);
  const [sortBy, setSortBy] = useState<'default' | 'mainline' | 'shrink' | 'pct' | 'mv'>('default');
  const [sspFilter, setSspFilter] = useState<'all' | 'ignite' | 'surge' | 'breakout' | 'expiring'>('all');
  const [searchKw, setSearchKw] = useState('');
  const [showDetached, setShowDetached] = useState(true);

  // Right live K-line preview pane (27-inch split experience!)
  const [previewCode, setPreviewCode] = useState<string>('');
  const [previewBundle, setPreviewBundle] = useState<StockChartBundle | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  // Config drawer
  const [showConfig, setShowConfig] = useState(false);
  const [draftCfg, setDraftCfg] = useState<SpecialPatternConfig | null>(null);
  const [savingCfg, setSavingCfg] = useState(false);
  const [toastMsg, setToastMsg] = useState('');

  // Backtest tab
  const [btDays, setBtDays] = useState<number>(20);
  const [btData, setBtData] = useState<SpecialBacktestResponse | null>(null);
  const [btLoading, setBtLoading] = useState(false);

  const flash = (msg: string) => {
    setToastMsg(msg);
    setTimeout(() => setToastMsg(''), 4000);
  };

  const loadState = useCallback(
    async (forceScan = false) => {
      if (forceScan) setScanning(true);
      else setLoading(true);
      try {
        const res = await api.getSpecialState(tradeDate || undefined, forceScan);
        setState(res);
        setDraftCfg(res.config);
        setCountdown(res.window.seconds_to_open || 0);
        // If morning locked and SSP has stocks, keep Special tab readable or let user switch easily
        if (!previewCode) {
          const first =
            (res.window.effective_open || res.is_historical_view
              ? res.special_items[0]?.ts_code
              : res.ssp_items[0]?.ts_code) ||
            res.special_items[0]?.ts_code ||
            res.ssp_items[0]?.ts_code ||
            '';
          if (first) setPreviewCode(first);
        }
        if (forceScan) onGroupsChanged?.();
      } catch (err: any) {
        flash(`加载失败: ${err?.message || String(err)}`);
      } finally {
        setLoading(false);
        setScanning(false);
      }
    },
    [tradeDate],
  );

  useEffect(() => {
    loadState(false);
  }, [loadState]);

  // Fetch lightweight Normal & SSN counts for Suite Switcher badge
  useEffect(() => {
    let alive = true;
    api
      .getNormalWindow()
      .then((res) => {
        if (!alive) return;
        setNormalCounts((prev) => ({
          ...prev,
          normalSa: res.normal_sa_count ?? prev.normalSa,
          normalAll: res.normal_count ?? prev.normalAll,
          ssn: res.ssn_count ?? prev.ssn,
        }));
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [tradeDate]);

  const handleNormalCountsUpdate = useCallback(
    (counts: { normalSa: number; normalAll: number; ssn: number; ssnSurge: number }) => {
      setNormalCounts(counts);
    },
    [],
  );

  // 1-second local countdown timer while morning_locked; auto-refreshes at 14:00:00!
  useEffect(() => {
    if (!state || state.window.phase !== 'morning_locked') return;
    const t = setInterval(() => {
      setCountdown((prev) => {
        if (prev <= 1) {
          loadState(true);
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(t);
  }, [state?.window.phase, loadState]);

  // Auto-refresh every 30s during LIVE 14:00-15:00 window OR morning SSP tracking during live session
  useEffect(() => {
    if (suite !== 'special' || !state || state.is_historical_view) return;
    const needPoll =
      (state.window.is_live_scan && activeSubTab === 'special') ||
      (state.window.is_live_session && activeSubTab === 'ssp');
    if (!needPoll) return;
    const t = setInterval(() => {
      loadState(state.window.is_live_scan && activeSubTab === 'special');
    }, 30000);
    return () => clearInterval(t);
  }, [suite, state?.window.is_live_scan, state?.window.is_live_session, state?.is_historical_view, activeSubTab, loadState]);

  // Load right-side K-line preview bundle when previewCode changes
  useEffect(() => {
    if (!previewCode) {
      setPreviewBundle(null);
      return;
    }
    let alive = true;
    setPreviewLoading(true);
    api
      .getKline(previewCode, 'qfq', state?.is_historical_view ? state.view_date : null, 90, 'daily')
      .then((res) => {
        if (alive) setPreviewBundle(res);
      })
      .catch(() => {})
      .finally(() => {
        if (alive) setPreviewLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [previewCode, state?.is_historical_view, state?.view_date]);

  // Load backtest on tab open
  const runBacktest = useCallback(
    async (d = btDays) => {
      setBtLoading(true);
      try {
        const res = await api.getSpecialBacktest(tradeDate || undefined, d);
        setBtData(res);
      } catch (err: any) {
        flash(`回测失败: ${err?.message || String(err)}`);
      } finally {
        setBtLoading(false);
      }
    },
    [tradeDate, btDays],
  );

  useEffect(() => {
    if (activeSubTab === 'backtest' && !btData && !btLoading) {
      runBacktest(btDays);
    }
  }, [activeSubTab, btData, btLoading, btDays, runBacktest]);

  const filteredSpecial = useMemo(() => {
    let list = [...(state?.special_items || [])];
    if (specialFilter === 'S') list = list.filter((x) => x.pattern_grade === 'S');
    else if (specialFilter === 'strong_seal')
      list = list.filter(
        (x) =>
          x.zt_quality_tag === '巨单强封' ||
          x.zt_quality_tag === '强封锁筹' ||
          (x.zt_max_seal_amount ?? 0) >= 10000,
      );
    else if (specialFilter === 'hold') list = list.filter((x) => x.hold_zt_open);
    else if (specialFilter === 'lower') list = list.filter((x) => x.doji_shape === '长下影探底星');
    else if (specialFilter === 'strict') list = list.filter((x) => (x.bounce_days ?? 0) === 0);
    if (sourceFilter !== 'all') list = list.filter((x) => (x.trigger_type || 'zt') === sourceFilter);
    if (hideRef20cm) list = list.filter((x) => !x.ref_only && x.board_type === 'main');
    if (selectedIndustry) list = list.filter((x) => x.industry === selectedIndustry);
    if (hideHighWave) list = list.filter((x) => !x.high_risk_pos && (x.wave_num ?? 1) < 3 && (x.runup_60d ?? 0) < 100);
    if (onlyBurst) list = list.filter((x) => Boolean(x.burst_tag));
    if (onlyMa5Hover) list = list.filter((x) => Boolean(x.is_ma5_hover));

    const kw = searchKw.trim().toLowerCase();
    if (kw) {
      list = list.filter(
        (x) =>
          x.name.toLowerCase().includes(kw) ||
          x.ts_code.toLowerCase().includes(kw) ||
          (x.industry || '').toLowerCase().includes(kw) ||
          (x.reason || '').toLowerCase().includes(kw),
      );
    }
    if (sortBy === 'mainline') {
      list.sort(
        (a, b) =>
          Number(Boolean(b.theme_resonance)) - Number(Boolean(a.theme_resonance)) ||
          Number(Boolean(b.above_ma5 ?? (b.ma5 != null && b.close >= b.ma5))) -
            Number(Boolean(a.above_ma5 ?? (a.ma5 != null && a.close >= a.ma5))) ||
          (a.shrink_pct ?? 999) - (b.shrink_pct ?? 999),
      );
    } else if (sortBy === 'shrink') {
      list.sort((a, b) => (a.shrink_pct ?? 999) - (b.shrink_pct ?? 999) || (a.body_pct ?? 99) - (b.body_pct ?? 99));
    } else if (sortBy === 'pct') {
      list.sort((a, b) => (b.pct_chg ?? -99) - (a.pct_chg ?? -99));
    } else if (sortBy === 'mv') {
      list.sort((a, b) => (a.circ_mv ?? 999999) - (b.circ_mv ?? 999999));
    }
    return list;
  }, [state?.special_items, specialFilter, sourceFilter, hideRef20cm, selectedIndustry, hideHighWave, onlyBurst, onlyMa5Hover, searchKw, sortBy]);

  const filteredSsp = useMemo(() => {
    let list = [...(state?.ssp_items || [])];
    if (sspFilter === 'ignite') list = list.filter((x) => x.auction_level === 'ignite');
    else if (sspFilter === 'surge') list = list.filter((x) => x.is_live_surge);
    else if (sspFilter === 'breakout') list = list.filter((x) => x.status === 'breakout');
    else if (sspFilter === 'expiring') list = list.filter((x) => x.days_remaining <= 3);

    const kw = searchKw.trim().toLowerCase();
    if (kw) {
      list = list.filter(
        (x) =>
          x.name.toLowerCase().includes(kw) ||
          x.ts_code.toLowerCase().includes(kw) ||
          (x.industry || '').toLowerCase().includes(kw) ||
          (x.reason || '').toLowerCase().includes(kw),
      );
    }
    return list;
  }, [state?.ssp_items, sspFilter, searchKw]);

  // Keyboard ↑/↓ rapid preview flipping inside Special / SSP list!
  useEffect(() => {
    if (suite !== 'special') return;
    const activeList = activeSubTab === 'special' ? filteredSpecial : activeSubTab === 'ssp' ? filteredSsp : [];
    if (activeList.length === 0) return;
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      const idx = activeList.findIndex((x) => x.ts_code === previewCode);
      if ((e.key === 'ArrowDown' || e.key === 'j') && idx < activeList.length - 1) {
        e.preventDefault();
        setPreviewCode(activeList[idx + 1].ts_code);
      } else if ((e.key === 'ArrowUp' || e.key === 'k') && idx > 0) {
        e.preventDefault();
        setPreviewCode(activeList[idx - 1].ts_code);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [suite, activeSubTab, filteredSpecial, filteredSsp, previewCode]);

  const specialQueue: QueueItem[] = useMemo(
    () =>
      filteredSpecial.map((x) => ({
        ts_code: x.ts_code,
        name: x.name,
        badge: `${x.pattern_grade}·星${x.body_pct.toFixed(1)}%`,
        pct_chg: x.pct_chg,
        subtext: `缩${x.shrink_pct}% · ${x.pos_tag || ''}`,
      })),
    [filteredSpecial],
  );

  const sspQueue: QueueItem[] = useMemo(
    () =>
      filteredSsp.map((x) => ({
        ts_code: x.ts_code,
        name: x.name,
        badge: x.status === 'breakout' ? '已爆发' : `剩${x.days_remaining}天`,
        pct_chg: x.current_pct_chg,
        subtext: `${x.latest_special_date.slice(5)}入星`,
      })),
    [filteredSsp],
  );

  const handleSaveConfig = async () => {
    if (!draftCfg) return;
    setSavingCfg(true);
    try {
      const res = await api.saveSpecialConfig(draftCfg);
      setState(res.state);
      setDraftCfg(res.config);
      setShowConfig(false);
      flash('形态参数已保存并实时重算完成');
      onGroupsChanged?.();
    } catch (err: any) {
      flash(`保存失败: ${err?.message || String(err)}`);
    } finally {
      setSavingCfg(false);
    }
  };

  const handleAction = async (action: 'move_to_ssp' | 'mute_special' | 'remove_ssp', tsCode: string, name: string) => {
    await api.specialItemAction(action, tsCode);
    flash(
      action === 'move_to_ssp'
        ? `已将 ${name} 提前移入 SSP 追踪池`
        : action === 'mute_special'
        ? `已从今日 Special 屏蔽 ${name}`
        : `已从 SSP 移除 ${name}`,
    );
    await loadState(false);
    onGroupsChanged?.();
  };

  const handleCleanSsp = async () => {
    const res = await api.triggerSspClean();
    flash(
      `SSP 巡检完成：检查 ${res.checked} 只 · 超期剔除 ${res.expired} · 破位剔除 ${res.breakdown} · 新涨停爆发 ${res.breakout}`,
    );
    await loadState(false);
    onGroupsChanged?.();
  };

  const win = state?.window;
  const isSpecialLocked = Boolean(
    state && !state.is_historical_view && !state.window.effective_open,
  );

  const activePreviewSpecial: SpecialPatternItem | undefined = useMemo(
    () =>
      state?.special_items.find((x) => x.ts_code === previewCode) ||
      state?.detached_items.find((x) => x.ts_code === previewCode),
    [state, previewCode],
  );
  const activePreviewSsp: SspTrackItem | undefined = useMemo(
    () => state?.ssp_items.find((x) => x.ts_code === previewCode),
    [state, previewCode],
  );

  return (
    <div className="max-w-[2460px] mx-auto space-y-3">
      {/* Top Pattern Suite Switcher: Special & SSP vs Normal & SSN */}
      <div className="rounded-xl bg-terminal-surface/95 border border-terminal-border px-3 py-2 flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex items-center gap-2 flex-wrap">
          <button
            onClick={() => setSuite('special')}
            className={`px-3.5 py-2 rounded-lg text-xs font-semibold inline-flex items-center gap-2 transition border ${
              suite === 'special'
                ? 'bg-amber-500/20 text-amber-100 border-amber-500/55 shadow-sm shadow-amber-500/10'
                : 'bg-terminal-bg/80 text-slate-400 border-terminal-border hover:text-slate-200 hover:border-slate-600'
            }`}
          >
            <Zap className={`w-4 h-4 ${suite === 'special' ? 'text-amber-400' : 'text-slate-500'}`} />
            <span>Special &amp; SSP</span>
            <span className="text-[10px] font-normal text-slate-400 hidden sm:inline">
              缩量十字星 · 14:00开放
            </span>
            <span className="inline-flex items-center gap-1 font-mono text-[10px] px-1.5 py-0.5 rounded bg-terminal-bg/90 border border-terminal-border/80">
              <span className="text-amber-300">{state?.summary.special_count ?? 0}</span>
              <span className="text-slate-600">/</span>
              <span className="text-cyan-300">SSP {state?.summary.ssp_count ?? 0}</span>
            </span>
          </button>

          <button
            onClick={() => setSuite('normal')}
            className={`px-3.5 py-2 rounded-lg text-xs font-semibold inline-flex items-center gap-2 transition border ${
              suite === 'normal'
                ? 'bg-emerald-500/20 text-emerald-100 border-emerald-500/55 shadow-sm shadow-emerald-500/10'
                : 'bg-terminal-bg/80 text-slate-400 border-terminal-border hover:text-slate-200 hover:border-slate-600'
            }`}
          >
            <Leaf className={`w-4 h-4 ${suite === 'normal' ? 'text-emerald-400' : 'text-slate-500'}`} />
            <span>Normal &amp; SSN</span>
            <span className="text-[10px] font-normal text-slate-400 hidden sm:inline">
              普通缩量回调 · 全天开放
            </span>
            <span className="inline-flex items-center gap-1 font-mono text-[10px] px-1.5 py-0.5 rounded bg-terminal-bg/90 border border-terminal-border/80">
              <span className="text-emerald-300">S+A {normalCounts.normalSa}</span>
              <span className="text-slate-600">/</span>
              <span className="text-blue-300 inline-flex items-center gap-0.5">
                <Compass className="w-2.5 h-2.5" />
                SSN {normalCounts.ssn}
              </span>
              {normalCounts.ssnSurge > 0 && (
                <span className="ml-0.5 px-1 rounded bg-red-500/25 text-red-300 font-bold">
                  🔥{normalCounts.ssnSurge}
                </span>
              )}
            </span>
          </button>

          <button
            onClick={() => setSuite('dragon')}
            className={`px-3.5 py-2 rounded-lg text-xs font-semibold inline-flex items-center gap-2 transition border ${
              suite === 'dragon'
                ? 'bg-fuchsia-500/20 text-fuchsia-100 border-fuchsia-500/55 shadow-sm shadow-fuchsia-500/10'
                : 'bg-terminal-bg/80 text-slate-400 border-terminal-border hover:text-slate-200 hover:border-slate-600'
            }`}
          >
            <Flame className={`w-4 h-4 ${suite === 'dragon' ? 'text-fuchsia-400' : 'text-slate-500'}`} />
            <span>🐉 高标观察</span>
            <span className="text-[10px] font-normal text-slate-400 hidden sm:inline">
              近15日3-5板 · 仅雷达
            </span>
            {dragonCounts.total > 0 && (
              <span className="inline-flex items-center gap-1 font-mono text-[10px] px-1.5 py-0.5 rounded bg-terminal-bg/90 border border-terminal-border/80">
                <span className="text-fuchsia-300">{dragonCounts.total}</span>
              </span>
            )}
          </button>

          <button
            onClick={() => setSuite('auction')}
            className={`px-3.5 py-2 rounded-lg text-xs font-semibold inline-flex items-center gap-2 transition border ${
              suite === 'auction'
                ? 'bg-cyan-500/20 text-cyan-100 border-cyan-500/55 shadow-sm shadow-cyan-500/10'
                : 'bg-terminal-bg/80 text-slate-400 border-terminal-border hover:text-slate-200 hover:border-slate-600'
            }`}
          >
            <Zap className={`w-4 h-4 ${suite === 'auction' ? 'text-cyan-400' : 'text-slate-500'}`} />
            <span>⚡ 09:25 竞价监控</span>
            <span className="text-[10px] font-normal text-slate-400 hidden sm:inline">
              D+1分层 · 持仓/点火
            </span>
            {(auctionCounts.ignite > 0 || auctionCounts.nuclear > 0) && (
              <span className="inline-flex items-center gap-1 font-mono text-[10px] px-1.5 py-0.5 rounded bg-terminal-bg/90 border border-terminal-border/80">
                <span className="text-amber-300">✨{auctionCounts.ignite}</span>
                {auctionCounts.nuclear > 0 && <span className="text-red-400">💣{auctionCounts.nuclear}</span>}
              </span>
            )}
          </button>
        </div>

        <div className="hidden lg:flex items-center gap-2 text-[11px] text-slate-500">
          <span className="px-2 py-0.5 rounded bg-terminal-bg border border-terminal-border/70">
            互斥分层：实体 &lt;1.0% → <b className="text-amber-300">Special / SSP</b> · 实体 ≥1.0% 低位缩量回调 →{' '}
            <b className="text-emerald-300">Normal / SSN</b>
          </span>
        </div>
      </div>

      {suite === 'normal' ? (
        <NormalPatternPanel
          tradeDate={tradeDate}
          onOpenStock={onOpenStock}
          onOpenConcept={onOpenConcept}
          onSendToRadar={onSendToRadar}
          onGroupsChanged={onGroupsChanged}
          onCountsUpdate={handleNormalCountsUpdate}
        />
      ) : suite === 'dragon' ? (
        <DragonWatchPanel
          tradeDate={tradeDate}
          onOpenStock={onOpenStock}
          onOpenConcept={onOpenConcept}
          onSendToRadar={onSendToRadar}
          onCountUpdate={(total, deep) => setDragonCounts({ total, deep })}
        />
      ) : suite === 'auction' ? (
        <AuctionMonitorPanel
          tradeDate={tradeDate}
          onOpenStock={onOpenStock}
          onOpenConcept={onOpenConcept}
          onSendToRadar={onSendToRadar}
          onCountUpdate={(ignite, nuclear) => setAuctionCounts({ ignite, nuclear })}
        />
      ) : (
        <>
      {/* Top Status & Discipline Banner */}
      <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2.5 flex-wrap">
            <h1 className="text-base font-bold text-slate-100 flex items-center gap-2">
              <Sparkles className="w-5 h-5 text-amber-400" />
              形态猎手 · Special &amp; SSP · V3.4
            </h1>
            {state?.market_regime && state.market_regime.light !== 'neutral' && (
              <span
                title={state.market_regime.tip}
                className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold border ${
                  state.market_regime.light === 'green'
                    ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/50'
                    : state.market_regime.light === 'blue'
                      ? 'bg-sky-500/20 text-sky-200 border-sky-500/50'
                      : 'bg-red-500/20 text-red-200 border-red-500/50'
                }`}
              >
                <span
                  className={`w-2 h-2 rounded-full ${
                    state.market_regime.light === 'green'
                      ? 'bg-emerald-400'
                      : state.market_regime.light === 'blue'
                        ? 'bg-sky-400'
                        : 'bg-red-400 animate-pulse'
                  }`}
                />
                {state.market_regime.label} · {state.market_regime.tip}
              </span>
            )}

            {state?.is_historical_view ? (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-mono font-semibold bg-amber-500/20 text-amber-200 border border-amber-500/45">
                <History className="w-3.5 h-3.5" />
                历史复盘回放 · {state.view_date}
              </span>
            ) : win?.phase === 'live_open' ? (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-emerald-500/20 text-emerald-200 border border-emerald-500/50">
                <Radio className="w-3.5 h-3.5 text-emerald-400 animate-pulse" />
                Special 实时开放中（30s 自动刷新）· 进度 {Math.round((win.vol_progress_ratio || 1) * 100)}%
              </span>
            ) : win?.phase === 'morning_locked' ? (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-mono font-semibold bg-amber-500/15 text-amber-200 border border-amber-500/40">
                <Lock className="w-3.5 h-3.5 text-amber-400" />
                Special 闭门蓄力 · 距 {win.open_time} 开放 {fmtCountdown(countdown)}
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium bg-cyan-500/15 text-cyan-200 border border-cyan-500/40">
                <Clock className="w-3.5 h-3.5 text-cyan-400" />
                {win?.phase_label || '就绪'}（展示日 {state?.view_date || '--'}）
              </span>
            )}
          </div>
          <p className="text-xs text-slate-400">
            形态定义：近 <b className="text-slate-200">{state?.config.zt_lookback_days ?? 10}</b> 交易日内有涨停 +
            爆量日后缩量趋势（≤{Math.round((state?.config.max_shrink_ratio ?? 0.68) * 100)}%，允许 ≤{state?.config.max_bounce_days ?? 1} 日微波动）+
            当日缩量十字星（实体 &lt; <b className="text-amber-300">{state?.config.max_body_pct ?? 1.0}%</b>）·
            每日 <b className="text-cyan-300">{state?.config.close_rollover_time ?? '09:15'}</b> 闭门迁移至 SSP，
            <b className="text-emerald-300">{state?.config.open_time ?? '14:00'}</b> 自动开放
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {state && (
            <div className="hidden xl:flex items-center gap-2 text-xs font-mono bg-terminal-bg border border-terminal-border rounded-lg px-3 py-1.5">
              <span className="text-slate-400">
                Special <b className="text-amber-300">{state.summary.special_count}</b>
                {state.summary.special_s_grade > 0 && (
                  <span className="text-red-300 ml-1">(S级 {state.summary.special_s_grade})</span>
                )}
              </span>
              <span className="text-slate-600">|</span>
              <span className="text-slate-400">
                SSP <b className="text-cyan-300">{state.summary.ssp_count}</b>
                {state.summary.ssp_surge_count > 0 && (
                  <span className="text-red-400 ml-1">(今变盘 {state.summary.ssp_surge_count})</span>
                )}
              </span>
            </div>
          )}

          <button
            onClick={() => loadState(true)}
            disabled={scanning || loading}
            className="px-3 py-1.5 rounded-lg bg-emerald-500/18 hover:bg-emerald-500/28 text-emerald-200 border border-emerald-500/45 text-xs font-semibold inline-flex items-center gap-1.5 disabled:opacity-40 transition"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${scanning ? 'animate-spin' : ''}`} />
            {scanning ? '实时扫描中...' : '立即扫描刷新'}
          </button>

          <button
            onClick={() => setShowConfig((v) => !v)}
            className={`px-3 py-1.5 rounded-lg border text-xs font-medium inline-flex items-center gap-1.5 transition ${
              showConfig
                ? 'bg-amber-500/20 text-amber-200 border-amber-500/50'
                : 'bg-terminal-bg text-slate-200 border-terminal-border hover:border-slate-500'
            }`}
          >
            <Settings2 className="w-3.5 h-3.5" />
            规则参数
          </button>
        </div>
      </div>

      {toastMsg && (
        <div className="px-3.5 py-2 rounded-lg bg-emerald-500/15 border border-emerald-500/40 text-xs text-emerald-200 flex items-center justify-between">
          <span>{toastMsg}</span>
          <button onClick={() => setToastMsg('')} className="text-slate-400 hover:text-white">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Collapsible Visual Parameter Settings Drawer */}
      {showConfig && draftCfg && (
        <div className="rounded-xl bg-terminal-surface border border-amber-500/45 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-sm font-bold text-amber-200 flex items-center gap-1.5">
              <Settings2 className="w-4 h-4" />
              形态量化参数与 SSP 淘汰规则设置（保存后立即生效并重算）
            </span>
            <button onClick={() => setShowConfig(false)} className="text-slate-400 hover:text-white">
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-6 gap-3 text-xs">
            <label className="space-y-1">
              <span className="text-slate-400">涨停回溯交易日</span>
              <input
                type="number"
                min={3}
                max={30}
                value={draftCfg.zt_lookback_days}
                onChange={(e) => setDraftCfg({ ...draftCfg, zt_lookback_days: Number(e.target.value) })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">十字星实体上限 (%)</span>
              <input
                type="number"
                step="0.1"
                min={0.1}
                max={3.0}
                value={draftCfg.max_body_pct}
                onChange={(e) => setDraftCfg({ ...draftCfg, max_body_pct: Number(e.target.value) })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">最低有效振幅 (%)</span>
              <input
                type="number"
                step="0.1"
                min={0.2}
                max={5.0}
                value={draftCfg.min_amp_pct}
                onChange={(e) => setDraftCfg({ ...draftCfg, min_amp_pct: Number(e.target.value) })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">缩量比例上限 (相对爆量日)</span>
              <input
                type="number"
                step="0.02"
                min={0.2}
                max={0.95}
                value={draftCfg.max_shrink_ratio}
                onChange={(e) => setDraftCfg({ ...draftCfg, max_shrink_ratio: Number(e.target.value) })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">允许微放量天数</span>
              <input
                type="number"
                min={0}
                max={3}
                value={draftCfg.max_bounce_days}
                onChange={(e) => setDraftCfg({ ...draftCfg, max_bounce_days: Number(e.target.value) })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">SSP 超期淘汰 (交易日)</span>
              <input
                type="number"
                min={3}
                max={30}
                value={draftCfg.ssp_expire_zt_days}
                onChange={(e) => setDraftCfg({ ...draftCfg, ssp_expire_zt_days: Number(e.target.value) })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">最低流通市值 (亿 · V3.4)</span>
              <input
                type="number"
                step="5"
                min={0}
                max={500}
                value={draftCfg.min_circ_mv_yi ?? 30}
                onChange={(e) => setDraftCfg({ ...draftCfg, min_circ_mv_yi: Number(e.target.value) })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-terminal-border/70 text-xs">
            <div className="flex flex-wrap items-center gap-4">
              <label className="flex items-center gap-1.5 text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={draftCfg.use_projected_vol_intraday}
                  onChange={(e) => setDraftCfg({ ...draftCfg, use_projected_vol_intraday: e.target.checked })}
                />
                14:00盘中按 U 型进度折算全天预测成交量（防提前误判）
              </label>
              <label className="flex items-center gap-1.5 text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={draftCfg.ssp_remove_on_breakdown}
                  onChange={(e) => setDraftCfg({ ...draftCfg, ssp_remove_on_breakdown: e.target.checked })}
                />
                SSP 放量破位大阴（≤{draftCfg.ssp_breakdown_pct}% 跌破十字星低点）自动淘汰
              </label>
              <label className="flex items-center gap-1.5 text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={draftCfg.exclude_st}
                  onChange={(e) => setDraftCfg({ ...draftCfg, exclude_st: e.target.checked })}
                />
                排除 ST/*ST
              </label>
              <label className="flex items-center gap-1.5 text-emerald-300 cursor-pointer" title="永久排除科创板与北交所标的（创业板20cm仍保留作主线风向参考）">
                <input
                  type="checkbox"
                  checked={draftCfg.exclude_star_bse !== false}
                  onChange={(e) => setDraftCfg({ ...draftCfg, exclude_star_bse: e.target.checked })}
                />
                排除科创板 / 北交所（V3.4）
              </label>
              <label className="flex items-center gap-1.5 text-cyan-300 cursor-pointer" title="同步纳入10cm主板冲高≥9%/炸板，以及20cm冲高≥17%/炸板（仅作主线参考，不进S级）">
                <input
                  type="checkbox"
                  checked={draftCfg.include_surge_broken !== false}
                  onChange={(e) => setDraftCfg({ ...draftCfg, include_surge_broken: e.target.checked })}
                />
                纳入冲高≥9%/炸板试盘（含20cm≥17%主线参考）
              </label>
              <label className="flex items-center gap-1.5 text-amber-300 cursor-pointer" title="仅用于盘中研究调试；正常实战建议关闭以严守 14:00 后看形态的纪律">
                <input
                  type="checkbox"
                  checked={draftCfg.allow_early_preview}
                  onChange={(e) => setDraftCfg({ ...draftCfg, allow_early_preview: e.target.checked })}
                />
                早盘调试预览（跳过14:00门禁）
              </label>
            </div>

            <div className="flex items-center gap-2">
              <button
                onClick={handleSaveConfig}
                disabled={savingCfg}
                className="px-4 py-1.5 rounded-lg bg-amber-500/25 hover:bg-amber-500/35 text-amber-100 border border-amber-400/50 font-semibold transition"
              >
                {savingCfg ? '保存重算中...' : '保存并立即重算'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Main Navigation Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center bg-terminal-surface rounded-lg border border-terminal-border p-1 text-xs flex-wrap gap-0.5">
          <button
            onClick={() => setActiveSubTab('special')}
            className={`px-3.5 py-1.5 rounded-md font-semibold flex items-center gap-1.5 transition ${
              activeSubTab === 'special'
                ? 'bg-amber-500/20 text-amber-200 border border-amber-500/45'
                : 'text-slate-400 hover:text-slate-100 border border-transparent'
            }`}
          >
            {isSpecialLocked ? <Lock className="w-3.5 h-3.5 text-amber-400" /> : <Zap className="w-3.5 h-3.5 text-amber-400" />}
            <span>Special 今日缩量十字星</span>
            <span className="font-mono px-1.5 rounded bg-terminal-bg text-amber-300">
              {isSpecialLocked ? '14:00' : state?.summary.special_count ?? 0}
            </span>
          </button>

          <button
            onClick={() => setActiveSubTab('ssp')}
            className={`px-3.5 py-1.5 rounded-md font-semibold flex items-center gap-1.5 transition ${
              activeSubTab === 'ssp'
                ? 'bg-cyan-500/20 text-cyan-200 border border-cyan-500/45'
                : 'text-slate-400 hover:text-slate-100 border border-transparent'
            }`}
          >
            <Shield className="w-3.5 h-3.5 text-cyan-400" />
            <span>SSP 追踪观察池</span>
            <span className="font-mono px-1.5 rounded bg-terminal-bg text-cyan-300">
              {state?.summary.ssp_count ?? 0}
            </span>
            {(state?.summary.ssp_surge_count ?? 0) > 0 && (
              <span className="font-mono text-[10px] px-1 rounded bg-red-500/25 text-red-200">
                🚀{state!.summary.ssp_surge_count}
              </span>
            )}
          </button>

          <button
            onClick={() => setActiveSubTab('audit')}
            className={`px-3 py-1.5 rounded-md font-medium flex items-center gap-1.5 transition ${
              activeSubTab === 'audit'
                ? 'bg-terminal-elevated text-slate-100 border border-terminal-border'
                : 'text-slate-400 hover:text-slate-100 border border-transparent'
            }`}
          >
            <History className="w-3.5 h-3.5" />
            <span>流转与淘汰日志</span>
            <span className="font-mono text-slate-400">({state?.audit_log.length ?? 0})</span>
          </button>

          <button
            onClick={() => setActiveSubTab('backtest')}
            className={`px-3 py-1.5 rounded-md font-medium flex items-center gap-1.5 transition ${
              activeSubTab === 'backtest'
                ? 'bg-red-500/20 text-red-200 border border-red-500/40'
                : 'text-slate-400 hover:text-slate-100 border border-transparent'
            }`}
          >
            <BarChart3 className="w-3.5 h-3.5" />
            <span>历史胜率回测</span>
          </button>
        </div>

        {(activeSubTab === 'special' || activeSubTab === 'ssp') && (
          <div className="flex items-center gap-2 flex-wrap">
            <div className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-terminal-surface border border-terminal-border text-xs">
              <Search className="w-3.5 h-3.5 text-slate-400" />
              <input
                value={searchKw}
                onChange={(e) => setSearchKw(e.target.value)}
                placeholder="搜股票 / 概念 / 行业..."
                className="bg-transparent text-slate-100 placeholder-slate-500 focus:outline-none w-36 sm:w-48"
              />
            </div>

            {activeSubTab === 'special' && !isSpecialLocked && filteredSpecial.length > 0 && (
              <>
                {onSendToRadar && (
                  <button
                    onClick={() =>
                      onSendToRadar(
                        `Special 尾盘缩量星 (${state?.view_date})`,
                        filteredSpecial.map((x) => x.ts_code),
                      )
                    }
                    className="px-2.5 py-1.5 rounded-lg bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 border border-emerald-500/40 text-xs inline-flex items-center gap-1"
                  >
                    <Radio className="w-3.5 h-3.5" /> 送入盘中雷达
                  </button>
                )}
                <button
                  onClick={() =>
                    onOpenStock(specialQueue[0].ts_code, specialQueue, `Special 缩量十字星 (${state?.view_date})`)
                  }
                  className="px-2.5 py-1.5 rounded-lg bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/45 text-xs font-semibold inline-flex items-center gap-1"
                >
                  整组刷图 <ArrowUpRight className="w-3.5 h-3.5" />
                </button>
              </>
            )}

            {activeSubTab === 'ssp' && (
              <>
                <button
                  onClick={handleCleanSsp}
                  className="px-2.5 py-1.5 rounded-lg bg-terminal-surface hover:bg-terminal-hover text-slate-200 border border-terminal-border text-xs inline-flex items-center gap-1"
                  title="立即检查并剔除超10交易日无涨停或破位大阴标的"
                >
                  <RefreshCw className="w-3.5 h-3.5 text-cyan-400" /> 立即巡检淘汰
                </button>
                {filteredSsp.length > 0 && onSendToRadar && (
                  <button
                    onClick={() =>
                      onSendToRadar(
                        'SSP 十字星变盘盯盘',
                        filteredSsp.map((x) => x.ts_code),
                      )
                    }
                    className="px-2.5 py-1.5 rounded-lg bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 border border-emerald-500/40 text-xs inline-flex items-center gap-1"
                  >
                    <Radio className="w-3.5 h-3.5" /> 雷达盯盘SSP
                  </button>
                )}
                {filteredSsp.length > 0 && (
                  <button
                    onClick={() => onOpenStock(sspQueue[0].ts_code, sspQueue, 'SSP 十字星追踪池')}
                    className="px-2.5 py-1.5 rounded-lg bg-cyan-500/20 hover:bg-cyan-500/30 text-cyan-200 border border-cyan-500/45 text-xs font-semibold inline-flex items-center gap-1"
                  >
                    整组刷图 <ArrowUpRight className="w-3.5 h-3.5" />
                  </button>
                )}
              </>
            )}
          </div>
        )}
      </div>

      {/* TAB 1 & TAB 2: 27-Inch Dual-Pane Layout (Left High-Density Pool | Right Live K-Line Inspector) */}
      {(activeSubTab === 'special' || activeSubTab === 'ssp') && (
        <>
          {activeSubTab === 'special' && isSpecialLocked ? (
            <div className="rounded-2xl bg-terminal-surface border border-amber-500/35 p-10 text-center space-y-4">
              <div className="w-14 h-14 rounded-2xl bg-amber-500/15 border border-amber-500/40 flex items-center justify-center mx-auto">
                <Lock className="w-7 h-7 text-amber-400" />
              </div>
              <div className="space-y-1.5">
                <h2 className="text-xl font-bold text-slate-100">
                  Special 分组早盘已闭门 · 今日 {win?.open_time || '14:00'} 自动开放
                </h2>
                <p className="text-sm text-slate-400 max-w-xl mx-auto">
                  为规避早盘十字星假信号，Special 仅在下午 {win?.open_time || '14:00'} 后开放扫描。昨日 Special 中的标的已于早盘自动迁入「SSP 追踪观察池」并完成超期/破位清理。
                </p>
              </div>
              <div className="inline-flex items-center gap-3 px-6 py-3 rounded-xl bg-terminal-bg border border-terminal-border font-mono">
                <span className="text-xs text-slate-400">距 14:00 自动解锁</span>
                <span className="text-2xl font-bold text-amber-300 tabular-nums">{fmtCountdown(countdown)}</span>
              </div>
              <div className="flex items-center justify-center gap-3 pt-2">
                <button
                  onClick={() => setActiveSubTab('ssp')}
                  className="px-4 py-2 rounded-lg bg-cyan-500/20 hover:bg-cyan-500/30 text-cyan-200 border border-cyan-500/50 text-xs font-semibold inline-flex items-center gap-1.5"
                >
                  <Shield className="w-4 h-4" />
                  前往 SSP 盯盘今日变盘点火 ({state?.summary.ssp_count ?? 0} 只)
                  <ArrowRight className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
              {/* Left 7 Cols: Special / SSP Pool List */}
              <div className="xl:col-span-7 space-y-3">
                {activeSubTab === 'special' && (state?.sector_ignition?.length ?? 0) > 0 && (
                  <div className="rounded-xl bg-terminal-surface border border-emerald-500/30 px-3 py-2 space-y-1.5">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="font-semibold text-emerald-300 flex items-center gap-1.5">
                        🌱 板块启动前兆 & 试盘蓄势雷达
                        <span className="text-[10px] font-normal text-slate-400">
                          （近3日冲高9%+/20cm≥17%/炸板聚集 + 今日缩量回调 · 点击筛选板块）
                        </span>
                      </span>
                      {selectedIndustry && (
                        <button
                          onClick={() => setSelectedIndustry('')}
                          className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-amber-300 hover:bg-slate-700"
                        >
                          清除板块筛选: {selectedIndustry} ✕
                        </button>
                      )}
                    </div>
                    <div className="flex items-center gap-1.5 flex-wrap">
                      {(state?.sector_ignition || []).map((ig) => {
                        const activeInd = selectedIndustry === ig.industry;
                        return (
                          <button
                            key={ig.industry}
                            onClick={() => setSelectedIndustry((prev) => (prev === ig.industry ? '' : ig.industry))}
                            title={`近3日试盘总计${ig.pulse_total_3d}只（板${ig.zt_cnt_3d}/冲9% ${ig.surge10_cnt_3d}/炸${ig.broken_cnt_3d}/20cm先锋${ig.pioneer_20cm_cnt_3d}）· 先锋: ${ig.pioneers.join('、')}`}
                            className={`text-[11px] px-2 py-1 rounded-lg border transition flex items-center gap-1.5 ${
                              activeInd
                                ? 'bg-emerald-500/25 text-emerald-100 border-emerald-400 font-semibold'
                                : ig.stage === 'ignition'
                                ? 'bg-emerald-500/10 text-emerald-200 border-emerald-500/35 hover:bg-emerald-500/20'
                                : 'bg-terminal-bg/80 text-slate-300 border-terminal-border hover:border-amber-500/40'
                            }`}
                          >
                            <span>{ig.stage_label}</span>
                            <span className="font-semibold">{ig.industry}</span>
                            <span className="font-mono text-[10px] text-slate-400">
                              试盘{ig.pulse_total_3d} · 回调{ig.match_10cm_cnt}
                              {ig.match_20cm_ref_cnt > 0 ? `+${ig.match_20cm_ref_cnt}参` : ''}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}

                {activeSubTab === 'special' ? (
                  <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
                    <div className="px-3.5 py-2 border-b border-terminal-border bg-terminal-elevated/40 space-y-1.5 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-1 flex-wrap">
                          {(
                            [
                              ['all', `全部 (${state?.special_items.length ?? 0})`],
                              ['S', `仅S级 (${state?.summary.special_s_grade ?? 0})`],
                              ['strong_seal', '强封大单基因'],
                              ['hold', '守起涨位'],
                              ['lower', '长下影星'],
                              ['strict', '纯阶梯缩量'],
                            ] as const
                          ).map(([k, lbl]) => (
                            <button
                              key={k}
                              onClick={() => setSpecialFilter(k)}
                              className={`px-2 py-0.5 rounded-md transition ${
                                specialFilter === k
                                  ? 'bg-amber-500/20 text-amber-200 font-semibold border border-amber-500/45'
                                  : 'text-slate-400 hover:text-slate-200 border border-transparent'
                              }`}
                            >
                              {lbl}
                            </button>
                          ))}
                          <button
                            onClick={() => setHideHighWave((v) => !v)}
                            title="一键隐藏3波+高位与60日翻倍出货区标的（296日回测大面率直降30%）"
                            className={`px-2 py-0.5 rounded-md border transition ${
                              hideHighWave
                                ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45 font-semibold'
                                : 'bg-terminal-bg/60 text-slate-400 border-terminal-border hover:text-slate-200'
                            }`}
                          >
                            🛡️ 屏蔽三波+/翻倍
                          </button>
                          <button
                            onClick={() => setOnlyBurst((v) => !v)}
                            title="只看具备2026实证高涨停/二波基因标的（S级2~4板连板星 / 强封主线<80亿 / 3~4板龙回头），不影响V3.4稳健评分"
                            className={`px-2 py-0.5 rounded-md border transition ${
                              onlyBurst
                                ? 'bg-fuchsia-500/25 text-fuchsia-100 border-fuchsia-400/60 font-semibold'
                                : 'bg-terminal-bg/60 text-fuchsia-300/90 border-fuchsia-500/35 hover:bg-fuchsia-500/15'
                            }`}
                          >
                            🔥 二波/博板 ({state?.summary.burst_count ?? 0})
                          </button>
                          <button
                            onClick={() => setOnlyMa5Hover((v) => !v)}
                            title="只看2026全周期H1&H2双正的「沿5日线悬空蓄势」真涨停标的（全天最低≥MA5，T+1 +0.36% / T+5 +0.57% / 大面仅2.9%；强离MA5>+4% T+1 +0.85%）"
                            className={`px-2 py-0.5 rounded-md border transition ${
                              onlyMa5Hover
                                ? 'bg-teal-500/25 text-teal-100 border-teal-400/60 font-semibold'
                                : 'bg-terminal-bg/60 text-teal-300/90 border-teal-500/35 hover:bg-teal-500/15'
                            }`}
                          >
                            📈 沿5日线 ({state?.summary.ma5_hover_count ?? 0})
                          </button>
                        </div>
                        <div className="flex items-center gap-2">
                          <select
                            value={sortBy}
                            onChange={(e) => setSortBy(e.target.value as any)}
                            title="按客观结构维度透明排序（已取消黑箱打分排序）"
                            className="px-2 py-0.5 rounded bg-terminal-bg border border-terminal-border text-[11px] text-slate-200 focus:outline-none focus:border-amber-500/60"
                          >
                            <option value="default">排序: 结构·MA5·主线</option>
                            <option value="mainline">排序: 主线共振优先</option>
                            <option value="shrink">排序: 缩量最纯</option>
                            <option value="pct">排序: 当日涨幅强→弱</option>
                            <option value="mv">排序: 流通市值小→大</option>
                          </select>
                          <span className="text-[11px] font-mono text-slate-400">
                            命中 {filteredSpecial.length} 只
                          </span>
                        </div>
                      </div>

                      {/* V3.3 Trigger Source Filter Row */}
                      <div className="flex items-center justify-between gap-2 flex-wrap text-[11px]">
                        <div className="flex items-center gap-1 flex-wrap">
                          <span className="text-[10px] text-slate-500 mr-0.5">前驱源:</span>
                          {(
                            [
                              ['all', '全源'],
                              ['zt', `涨停 (${state?.summary.zt_count ?? 0})`],
                              ['surge', `🚀 冲高9%+试盘 (${state?.summary.surge_count ?? 0})`],
                              ['broken', `⚡ 炸板分歧 (${state?.summary.broken_count ?? 0})`],
                            ] as const
                          ).map(([k, lbl]) => (
                            <button
                              key={k}
                              onClick={() => setSourceFilter(k)}
                              className={`px-2 py-0.5 rounded border transition ${
                                sourceFilter === k
                                  ? k === 'surge'
                                    ? 'bg-cyan-500/20 text-cyan-200 border-cyan-500/50 font-semibold'
                                    : k === 'broken'
                                    ? 'bg-purple-500/20 text-purple-200 border-purple-500/50 font-semibold'
                                    : 'bg-amber-500/20 text-amber-200 border-amber-500/45 font-semibold'
                                  : 'bg-terminal-bg/60 text-slate-400 border-terminal-border hover:text-slate-200'
                              }`}
                            >
                              {lbl}
                            </button>
                          ))}
                        </div>
                        <button
                          onClick={() => setHideRef20cm((v) => !v)}
                          title="20cm创业/科创股仅作为识别主线与先锋风向参考，开启后只看可买10cm主板"
                          className={`px-2 py-0.5 rounded border transition text-[11px] ${
                            hideRef20cm
                              ? 'bg-sky-500/20 text-sky-200 border-sky-500/45 font-semibold'
                              : 'bg-terminal-bg/60 text-slate-400 border-terminal-border hover:text-slate-200'
                          }`}
                        >
                          {hideRef20cm ? '仅看10cm可买' : `含20cm参考 (${state?.summary.ref_20cm_count ?? 0})`}
                        </button>
                      </div>
                    </div>

                    <div className="divide-y divide-terminal-border/45 max-h-[calc(100vh-270px)] overflow-y-auto">
                      {loading && !state ? (
                        <div className="py-16 text-center text-sm text-slate-400">正在扫描 10 日涨停缩量十字星...</div>
                      ) : filteredSpecial.length === 0 ? (
                        <div className="py-16 text-center text-sm text-slate-500">
                          当前筛选条件下暂无命中标的，可放宽实体/缩量阈值或切换「全部」
                        </div>
                      ) : (
                        filteredSpecial.map((item) => {
                          const isActive = previewCode === item.ts_code;
                          const board = boardBadgeMeta(item.board_type, false);
                          const gradeCls =
                            item.pattern_grade === 'S'
                              ? 'bg-gradient-to-r from-amber-500/30 to-red-500/30 text-amber-200 border-amber-400/60'
                              : item.pattern_grade === 'A'
                              ? 'bg-cyan-500/20 text-cyan-200 border-cyan-500/45'
                              : 'bg-slate-800 text-slate-300 border-slate-600';
                          return (
                            <div
                              key={item.ts_code}
                              onClick={() => setPreviewCode(item.ts_code)}
                              className={`px-3.5 py-2.5 cursor-pointer transition flex items-center justify-between gap-3 ${
                                isActive
                                  ? 'bg-amber-500/12 border-l-2 border-l-amber-400'
                                  : item.pos_tag === '已破起涨位'
                                  ? 'opacity-75 hover:opacity-100 hover:bg-terminal-hover/60 border-l-2 border-l-transparent'
                                  : 'hover:bg-terminal-hover/60 border-l-2 border-l-transparent'
                              }`}
                            >
                              {/* Left: Identity + Tags */}
                              <div className="min-w-0 flex-1 space-y-1">
                                <div className="flex items-center gap-1.5 flex-wrap">
                                  <span
                                    title="透明三级分级（S=优选 / A=备选 / B=观察，无黑箱打分）"
                                    className={`px-1.5 py-0.5 rounded border font-mono text-[10px] font-bold ${gradeCls}`}
                                  >
                                    {item.pattern_grade}级
                                  </span>
                                  <span className="font-bold text-sm text-slate-100">{item.name}</span>
                                  <span className="font-mono text-[11px] text-slate-400">{item.ts_code.split('.')[0]}</span>
                                  {board && (
                                    <span className={`text-[10px] px-1 rounded border ${board.cls}`}>{board.label}</span>
                                  )}
                                  {item.ref_only && (
                                    <span className="text-[10px] px-1 py-0.2 rounded bg-slate-800/90 text-sky-300 border border-sky-500/40" title="20cm 创业/科创标的仅作主线风向参考，永不评S级">
                                      主线参考
                                    </span>
                                  )}
                                  {item.trigger_type === 'surge' && (
                                    <span
                                      title={`前驱试盘日(${item.last_zt_date}) 最高+${item.trigger_high_pct ?? '--'}% / 收${item.trigger_close_pct != null ? fmtPct(item.trigger_close_pct) : '--'}`}
                                      className="text-[10px] px-1.5 py-0.5 rounded bg-cyan-500/18 text-cyan-200 border border-cyan-500/45 font-medium"
                                    >
                                      🚀 {item.trigger_label || '冲高9%+试盘'}
                                      {item.trigger_high_pct != null ? ` ${item.trigger_high_pct.toFixed(1)}%` : ''}
                                    </span>
                                  )}
                                  {item.trigger_type === 'broken' && (
                                    <span
                                      title={`前驱炸板日(${item.last_zt_date}) 收${item.trigger_close_pct != null ? fmtPct(item.trigger_close_pct) : '--'}`}
                                      className="text-[10px] px-1.5 py-0.5 rounded bg-purple-500/18 text-purple-200 border border-purple-500/45 font-medium"
                                    >
                                      ⚡ {item.trigger_label || '炸板分歧'}
                                    </span>
                                  )}
                                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-terminal-bg text-amber-200 border border-amber-500/35">
                                    {item.doji_shape || '十字星'}
                                  </span>
                                  <span
                                    className={`text-[10px] px-1.5 py-0.5 rounded border ${
                                      item.pos_tag === '守起涨位'
                                        ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                                        : item.pos_tag === '回踩MA10'
                                        ? 'bg-cyan-500/15 text-cyan-300 border-cyan-500/35'
                                        : 'bg-slate-800 text-slate-400 border-slate-700'
                                    }`}
                                  >
                                    {item.pos_tag || '待确认'}
                                  </span>
                                  {item.ma5 != null && item.ma5 > 0 && (
                                    <span
                                      title={`收盘 ${item.close?.toFixed(2)} vs MA5 ${item.ma5.toFixed(2)}`}
                                      className={`text-[10px] px-1.5 py-0.5 rounded border font-medium ${
                                        (item.above_ma5 ?? item.close >= item.ma5)
                                          ? 'bg-teal-500/15 text-teal-200 border-teal-500/40'
                                          : 'bg-amber-500/12 text-amber-300/90 border-amber-500/35'
                                      }`}
                                    >
                                      {(item.above_ma5 ?? item.close >= item.ma5) ? '站MA5' : 'MA5下'}
                                    </span>
                                  )}
                                  {item.theme_resonance && (
                                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-red-500/18 text-red-200 border border-red-500/40 font-medium">
                                      🔥主线共振
                                    </span>
                                  )}
                                  {item.wave_tag && (
                                    <span
                                      title={`近30日涨停/炸板脉冲波：${item.wave_num ?? 1}波 · 近60日低点累计涨幅：${item.runup_60d ?? 0}%`}
                                      className={`text-[10px] px-1.5 py-0.5 rounded border font-medium ${
                                        item.wave_level === 'good'
                                          ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                                          : item.wave_level === 'danger'
                                          ? 'bg-red-500/20 text-red-200 border-red-500/50 font-semibold'
                                          : item.wave_level === 'warn'
                                          ? 'bg-amber-500/15 text-amber-200 border-amber-500/40'
                                          : 'bg-slate-800/80 text-slate-300 border-slate-600/70'
                                      }`}
                                    >
                                      {item.wave_level === 'danger' ? '⚠️' : item.wave_level === 'good' ? '🟢' : ''}
                                      {item.wave_tag}
                                      {item.runup_60d != null ? ` +${Math.round(item.runup_60d)}%` : ''}
                                    </span>
                                  )}
                                  {item.ma5_trend_tag && (
                                    <span
                                      title={item.ma5_trend_tip || '2026全周期实证MA5趋势信号'}
                                      className={`text-[10px] px-1.5 py-0.5 rounded border font-semibold ${
                                        item.ma5_trend_level === 'danger'
                                          ? 'bg-red-500/25 text-red-200 border-red-400/60'
                                          : item.ma5_trend_level === 'elite'
                                          ? 'bg-teal-500/22 text-teal-100 border-teal-400/55'
                                          : 'bg-sky-500/22 text-sky-100 border-sky-400/55'
                                      }`}
                                    >
                                      {item.ma5_trend_tag}
                                    </span>
                                  )}
                                  {item.is_dragon_pullback && !item.burst_tag && (
                                    <span className="text-[10px] px-1.5 py-0.5 rounded border bg-fuchsia-500/20 text-fuchsia-200 border-fuchsia-500/45 font-semibold">
                                      🐉龙回头
                                    </span>
                                  )}
                                  {item.micro_tag && item.micro_tag !== '均衡换手' && (
                                    <span
                                      title={`分时1min微结构 · Top10大单偏度=${item.top10_vol_bias ?? '--'} (负=早盘洗筹/正=偏拉) · 最大3分钟量 ${item.peak_3m_time || '--'} (${item.peak_3m_ret ?? '--'}%)`}
                                      className={`text-[10px] px-1.5 py-0.5 rounded border font-medium ${
                                        item.micro_level === 'good'
                                          ? 'bg-teal-500/18 text-teal-200 border-teal-500/45'
                                          : item.micro_level === 'danger'
                                          ? 'bg-rose-500/22 text-rose-200 border-rose-500/50 font-semibold'
                                          : 'bg-orange-500/15 text-orange-200 border-orange-500/40'
                                      }`}
                                    >
                                      {item.micro_tag === '早盘洗筹'
                                        ? '🧼'
                                        : item.micro_tag === '钓鱼线警报'
                                        ? '🎣'
                                        : '🟠'}
                                      {item.micro_tag}
                                    </span>
                                  )}
                                </div>

                                <div className="flex items-center gap-2 text-[11px] text-slate-400 flex-wrap">
                                  <span className="font-mono">
                                    实体 <b className="text-amber-300">{item.body_pct.toFixed(2)}%</b> · 振幅{' '}
                                    {(item.amp_pct ?? 0).toFixed(1)}%
                                    {item.circ_mv != null ? ` · 流通 ${item.circ_mv.toFixed(0)}亿` : ''}
                                  </span>
                                  <span>·</span>
                                  <span className="font-mono">
                                    爆量 {item.peak_vol_date.slice(5)} → 缩{' '}
                                    <b className="text-cyan-300">{item.shrink_pct}%</b>
                                    {(item.bounce_days ?? 0) === 0 ? ' (纯缩)' : ` (${item.bounce_days}日微放)`}
                                  </span>
                                  <span>·</span>
                                  <span className="font-mono">
                                    {item.trigger_type === 'surge'
                                      ? '试盘日'
                                      : item.trigger_type === 'broken'
                                      ? '炸板日'
                                      : '末涨停'}{' '}
                                    {item.last_zt_date.slice(5)}
                                    {item.trigger_type && item.trigger_type !== 'zt' && item.trigger_close_pct != null
                                      ? ` (收${item.trigger_close_pct > 0 ? '+' : ''}${item.trigger_close_pct.toFixed(1)}%)`
                                      : ''}
                                  </span>
                                  {item.concepts && item.concepts.length > 0 && (
                                    <div className="flex items-center gap-1">
                                      {item.concepts.slice(0, 2).map((cn) => (
                                        <button
                                          key={cn}
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            onOpenConcept?.(cn);
                                          }}
                                          className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-200/90 border border-amber-500/30 hover:bg-amber-500/20"
                                        >
                                          {cn}
                                        </button>
                                      ))}
                                    </div>
                                  )}
                                </div>

                                {/* Prior ZT Board Quality Strip (最大封单 / 收盘封单留存 / 涨停额 / 板上成交) */}
                                {(item.zt_max_seal_amount != null ||
                                  item.zt_seal_amount != null ||
                                  item.zt_turnover_wan != null ||
                                  item.zt_board_turnover_wan != null) && (
                                  <div className="flex items-center gap-2 text-[10px] font-mono text-slate-400 flex-wrap pt-0.5">
                                    {item.zt_quality_tag && (
                                      <span
                                        className={`px-1 py-0.2 rounded border font-sans ${
                                          item.zt_quality_tag === '巨单强封' || item.zt_quality_tag === '强封锁筹'
                                            ? 'bg-red-500/18 text-red-200 border-red-500/40'
                                            : item.zt_quality_tag === '撤单漏单' || item.zt_quality_tag === '放量烂板'
                                            ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                                            : 'bg-terminal-bg text-slate-300 border-terminal-border'
                                        }`}
                                      >
                                        {item.zt_quality_tag}
                                      </span>
                                    )}
                                    <span>
                                      最高封{' '}
                                      <b
                                        className={
                                          (item.zt_max_seal_amount ?? 0) >= 10000 ? 'text-red-300' : 'text-amber-300'
                                        }
                                      >
                                        {fmtSealWan(item.zt_max_seal_amount)}
                                      </b>
                                    </span>
                                    <span>
                                      收封 <b className="text-slate-200">{fmtSealWan(item.zt_seal_amount)}</b>
                                      {item.zt_seal_retain_pct != null && (
                                        <span
                                          className={`ml-0.5 ${
                                            item.zt_seal_retain_pct < 25 ? 'text-emerald-400' : 'text-slate-500'
                                          }`}
                                        >
                                          ({item.zt_seal_retain_pct.toFixed(0)}%)
                                        </span>
                                      )}
                                    </span>
                                    <span>
                                      涨停额 <b className="text-slate-200">{fmtSealWan(item.zt_turnover_wan)}</b>
                                    </span>
                                    {item.zt_board_turnover_wan != null && item.zt_board_turnover_wan > 0 && (
                                      <span>
                                        板上 <b className="text-cyan-300">{fmtSealWan(item.zt_board_turnover_wan)}</b>
                                        {item.zt_board_turnover_pct != null && (
                                          <span className="text-slate-500 ml-0.5">
                                            ({item.zt_board_turnover_pct.toFixed(0)}%)
                                          </span>
                                        )}
                                      </span>
                                    )}
                                  </div>
                                )}
                              </div>

                              {/* Center: Volume Sparkline */}
                              <div className="hidden sm:flex flex-col items-center shrink-0 gap-0.5">
                                <VolumeSparkline bars={item.vol_sparkline} />
                                <span className="text-[9px] font-mono text-slate-500">
                                  连缩 {item.days_after_peak} 日
                                </span>
                              </div>

                              {/* Right: Price + Quick Actions */}
                              <div className="flex items-center gap-2 shrink-0">
                                <div className="text-right font-mono tabular-nums">
                                  <div className="text-sm font-bold text-slate-100">{item.close?.toFixed(2)}</div>
                                  <div className={`text-xs font-semibold ${pctColorClass(item.pct_chg)}`}>
                                    {fmtPct(item.pct_chg)}
                                  </div>
                                </div>

                                {!state?.is_historical_view && (
                                  <div className="flex flex-col gap-1">
                                    <button
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        handleAction('move_to_ssp', item.ts_code, item.name);
                                      }}
                                      className="px-1.5 py-0.5 rounded bg-cyan-500/15 hover:bg-cyan-500/25 text-cyan-200 border border-cyan-500/35 text-[10px]"
                                      title="提前加入 SSP 追踪池"
                                    >
                                      →SSP
                                    </button>
                                    <button
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        handleAction('mute_special', item.ts_code, item.name);
                                      }}
                                      className="px-1.5 py-0.5 rounded bg-terminal-bg hover:bg-red-500/20 text-slate-400 hover:text-red-300 border border-terminal-border text-[10px]"
                                      title="从今日 Special 屏蔽"
                                    >
                                      屏蔽
                                    </button>
                                  </div>
                                )}
                              </div>
                            </div>
                          );
                        })
                      )}
                    </div>

                    {/* Intraday Detached Section (14:00+ hits that suddenly broke out or weakened!) */}
                    {state && state.detached_items.length > 0 && (
                      <div className="border-t border-amber-500/35 bg-amber-500/5">
                        <button
                          onClick={() => setShowDetached((v) => !v)}
                          className="w-full px-3.5 py-2 flex items-center justify-between text-xs font-semibold text-amber-200"
                        >
                          <span className="flex items-center gap-1.5">
                            <Rocket className="w-3.5 h-3.5 text-red-400" />
                            14:00 后曾命中 · 盘中已异动脱离 ({state.detached_items.length} 只)
                          </span>
                          <span className="text-[11px] text-slate-400">{showDetached ? '收起' : '展开'}</span>
                        </button>
                        {showDetached && (
                          <div className="px-3.5 pb-3 grid grid-cols-1 md:grid-cols-2 gap-2">
                            {state.detached_items.map((d) => (
                              <button
                                key={d.ts_code}
                                onClick={() => setPreviewCode(d.ts_code)}
                                className={`text-left rounded-lg px-2.5 py-2 border text-xs flex items-center justify-between gap-2 ${
                                  d.status === 'detached_up'
                                    ? 'bg-red-500/12 border-red-500/45'
                                    : 'bg-terminal-bg border-terminal-border'
                                }`}
                              >
                                <div className="min-w-0">
                                  <div className="font-semibold text-slate-100 truncate">
                                    {d.status === 'detached_up' ? '🚀 ' : '📉 '}
                                    {d.name}{' '}
                                    <span className="font-mono text-[10px] text-slate-400">{d.ts_code.split('.')[0]}</span>
                                  </div>
                                  <div className="text-[10px] text-slate-400 truncate">{d.detach_reason}</div>
                                </div>
                                <span className={`font-mono font-bold ${pctColorClass(d.pct_chg)}`}>
                                  {fmtPct(d.pct_chg)}
                                </span>
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                ) : (
                  /* SSP Tracking Pool Panel */
                  <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
                    <div className="px-3.5 py-2 border-b border-terminal-border bg-terminal-elevated/40 flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div className="flex items-center gap-1 flex-wrap">
                        {(
                          [
                            ['all', `全部追踪 (${state?.ssp_items.length ?? 0})`],
                            ['ignite', `🔥 09:25竞价点火 (${state?.summary.ssp_auction_ignite_count ?? 0})`],
                            ['surge', `🚀 今日放量变盘 (${state?.summary.ssp_surge_count ?? 0})`],
                            ['breakout', `🎉 已涨停爆发 (${state?.summary.ssp_breakout_count ?? 0})`],
                            ['expiring', '即将超10日到期 (≤3天)'],
                          ] as const
                        ).map(([k, lbl]) => (
                          <button
                            key={k}
                            onClick={() => setSspFilter(k)}
                            className={`px-2 py-0.5 rounded-md transition ${
                              sspFilter === k
                                ? 'bg-cyan-500/20 text-cyan-200 font-semibold border border-cyan-500/45'
                                : 'text-slate-400 hover:text-slate-200 border border-transparent'
                            }`}
                          >
                            {lbl}
                          </button>
                        ))}
                        <button
                          onClick={() => setHideHighWave((v) => !v)}
                          title="一键隐藏3波+高位与60日翻倍出货区标的（296日回测大面率直降30%）"
                          className={`px-2 py-0.5 rounded-md border transition ${
                            hideHighWave
                              ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45 font-semibold'
                              : 'bg-terminal-bg/60 text-slate-400 border-terminal-border hover:text-slate-200'
                          }`}
                        >
                          🛡️ 屏蔽三波+/翻倍
                        </button>
                      </div>
                      <span className="text-[11px] font-mono text-slate-400">
                        超 {state?.config.ssp_expire_zt_days ?? 10} 交易日无新涨停自动淘汰
                      </span>
                    </div>

                    <div className="divide-y divide-terminal-border/45 max-h-[calc(100vh-270px)] overflow-y-auto">
                      {filteredSsp.length === 0 ? (
                        <div className="py-16 text-center text-sm text-slate-500">
                          当前 SSP 追踪池暂无匹配标的
                        </div>
                      ) : (
                        filteredSsp.map((item) => {
                          const isActive = previewCode === item.ts_code;
                          const maxD = state?.config.ssp_expire_zt_days ?? 10;
                          const remRatio = Math.max(0, Math.min(100, (item.days_remaining / maxD) * 100));
                          return (
                            <div
                              key={item.ts_code}
                              onClick={() => setPreviewCode(item.ts_code)}
                              className={`px-3.5 py-2.5 cursor-pointer transition flex items-center justify-between gap-3 ${
                                isActive
                                  ? 'bg-cyan-500/12 border-l-2 border-l-cyan-400'
                                  : item.is_live_surge
                                  ? 'bg-red-500/8 hover:bg-red-500/14 border-l-2 border-l-red-500'
                                  : 'hover:bg-terminal-hover/60 border-l-2 border-l-transparent'
                              }`}
                            >
                              <div className="min-w-0 flex-1 space-y-1">
                                <div className="flex items-center gap-1.5 flex-wrap">
                                  <span className="font-bold text-sm text-slate-100">{item.name}</span>
                                  <span className="font-mono text-[11px] text-slate-400">{item.ts_code.split('.')[0]}</span>
                                  {item.is_live_surge && (
                                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-red-500/25 text-red-200 border border-red-400/50 font-semibold">
                                      🚀 {item.is_live_zt ? '涨停爆发' : '放量变盘'}
                                    </span>
                                  )}
                                  {item.status === 'breakout' && !item.is_live_surge && (
                                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-200 border border-amber-500/45 font-semibold">
                                      🎉 已涨停兑现
                                    </span>
                                  )}
                                  {item.hit_count >= 2 && (
                                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-purple-500/20 text-purple-200 border border-purple-500/40 font-mono">
                                      连续{item.hit_count}星
                                    </span>
                                  )}
                                  {item.auction_tag && (
                                    <span
                                      title={`${item.auction_action || ''}（开盘${item.auction_open_pct != null ? fmtPct(item.auction_open_pct) : '--'} · 竞昨比${item.auction_ratio_pct != null ? item.auction_ratio_pct.toFixed(2) + '%' : '--'}${item.auction_mult != null ? ` · 竞价${item.auction_mult.toFixed(1)}x` : ''}）`}
                                      className={`text-[10px] px-1.5 py-0.5 rounded border font-semibold ${
                                        item.auction_level === 'ignite'
                                          ? 'bg-gradient-to-r from-red-500/30 to-amber-500/30 text-amber-100 border-amber-400/60'
                                          : item.auction_level === 'danger'
                                          ? 'bg-rose-500/25 text-rose-200 border-rose-400/60'
                                          : item.auction_level === 'warn'
                                          ? 'bg-amber-500/18 text-amber-200 border-amber-500/45'
                                          : item.auction_level === 'good'
                                          ? 'bg-emerald-500/18 text-emerald-200 border-emerald-500/40'
                                          : 'bg-slate-800/80 text-slate-300 border-slate-600/70'
                                      }`}
                                    >
                                      {item.auction_tag}
                                      {item.auction_ratio_pct != null ? ` ${item.auction_ratio_pct.toFixed(1)}%` : ''}
                                    </span>
                                  )}
                                  {item.burst_tag && (
                                    <span
                                      title={item.burst_tip || '2026实证高涨停/二波基因'}
                                      className="text-[10px] px-1.5 py-0.5 rounded border bg-fuchsia-500/20 text-fuchsia-200 border-fuchsia-400/45 font-semibold"
                                    >
                                      {item.burst_tag}
                                    </span>
                                  )}
                                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-terminal-bg text-slate-300 border border-terminal-border font-mono">
                                    入星 {item.latest_special_date.slice(5)}
                                  </span>
                                </div>

                                <div className="flex items-center gap-2.5 text-[11px] font-mono text-slate-400 flex-wrap">
                                  <span>
                                    触发价 {item.trigger_close?.toFixed(2)} → 累计{' '}
                                    <b className={pctColorClass(item.gain_since_trigger)}>
                                      {fmtPct(item.gain_since_trigger)}
                                    </b>
                                  </span>
                                  <span>·</span>
                                  <span>
                                    原星 {item.body_pct?.toFixed(2)}% / 缩 {item.shrink_pct}%
                                  </span>
                                  <span>·</span>
                                  <span>末涨停 {item.last_zt_date.slice(5)}</span>
                                </div>

                                {(item.zt_max_seal_amount != null ||
                                  item.zt_seal_amount != null ||
                                  item.zt_board_turnover_wan != null) && (
                                  <div className="flex items-center gap-2 text-[10px] font-mono text-slate-400 flex-wrap">
                                    {item.zt_quality_tag && (
                                      <span
                                        className={`px-1 rounded border font-sans ${
                                          item.zt_quality_tag === '巨单强封' || item.zt_quality_tag === '强封锁筹'
                                            ? 'bg-red-500/15 text-red-200 border-red-500/40'
                                            : item.zt_quality_tag === '撤单漏单' || item.zt_quality_tag === '放量烂板'
                                            ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                                            : 'bg-terminal-bg text-slate-300 border-terminal-border'
                                        }`}
                                      >
                                        {item.zt_quality_tag}
                                      </span>
                                    )}
                                    <span>
                                      最高封 <b className="text-red-300">{fmtSealWan(item.zt_max_seal_amount)}</b>
                                    </span>
                                    <span>
                                      收封 <b className="text-amber-300">{fmtSealWan(item.zt_seal_amount)}</b>
                                    </span>
                                    <span>
                                      涨停额 <b className="text-slate-200">{fmtSealWan(item.zt_turnover_wan)}</b>
                                    </span>
                                    {item.zt_board_turnover_wan != null && item.zt_board_turnover_wan > 0 && (
                                      <span>
                                        板上 <b className="text-cyan-300">{fmtSealWan(item.zt_board_turnover_wan)}</b>
                                      </span>
                                    )}
                                  </div>
                                )}
                              </div>

                              {/* Expiration Countdown Bar */}
                              <div className="w-24 shrink-0 space-y-1">
                                <div className="flex items-center justify-between text-[10px] font-mono">
                                  <span className="text-slate-400">有效期</span>
                                  <b
                                    className={
                                      item.days_remaining <= 2
                                        ? 'text-red-400'
                                        : item.days_remaining <= 4
                                        ? 'text-amber-300'
                                        : 'text-emerald-300'
                                    }
                                  >
                                    剩{item.days_remaining}日
                                  </b>
                                </div>
                                <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                                  <div
                                    className={`h-full ${
                                      item.days_remaining <= 2
                                        ? 'bg-red-500'
                                        : item.days_remaining <= 4
                                        ? 'bg-amber-400'
                                        : 'bg-cyan-400'
                                    }`}
                                    style={{ width: `${remRatio}%` }}
                                  />
                                </div>
                              </div>

                              {/* Current Quote + Remove */}
                              <div className="flex items-center gap-2 shrink-0">
                                <div className="text-right font-mono tabular-nums">
                                  <div className="text-sm font-bold text-slate-100">
                                    {item.current_price?.toFixed(2) ?? '--'}
                                  </div>
                                  <div className={`text-xs font-semibold ${pctColorClass(item.current_pct_chg)}`}>
                                    {fmtPct(item.current_pct_chg)}
                                  </div>
                                </div>
                                <button
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    handleAction('remove_ssp', item.ts_code, item.name);
                                  }}
                                  className="p-1.5 rounded text-slate-500 hover:text-red-400 hover:bg-red-500/10 transition"
                                  title="手动移出 SSP"
                                >
                                  <Trash2 className="w-3.5 h-3.5" />
                                </button>
                              </div>
                            </div>
                          );
                        })
                      )}
                    </div>
                  </div>
                )}
              </div>

              {/* Right 5 Cols: Instant Live K-Line & Pattern Anatomy Inspector */}
              <div className="xl:col-span-5 rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-2.5 sticky top-2">
                {!previewCode ? (
                  <div className="py-24 text-center text-xs text-slate-500">
                    点击左侧任意标的，即时预览其日 K 缩量十字星结构
                  </div>
                ) : (
                  <>
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="font-bold text-base text-slate-100 truncate">
                          {previewBundle?.stock.name || activePreviewSpecial?.name || activePreviewSsp?.name || previewCode}
                        </span>
                        <span className="font-mono text-xs text-slate-400">{previewCode}</span>
                        {(activePreviewSpecial?.industry || activePreviewSsp?.industry) && (
                          <span className="text-[11px] px-1.5 py-0.5 rounded bg-terminal-bg text-slate-300 border border-terminal-border">
                            {activePreviewSpecial?.industry || activePreviewSsp?.industry}
                          </span>
                        )}
                      </div>
                      <button
                        onClick={() =>
                          onOpenStock(
                            previewCode,
                            activeSubTab === 'special' ? specialQueue : sspQueue,
                            activeSubTab === 'special' ? 'Special 缩量十字星' : 'SSP 追踪池',
                          )
                        }
                        className="px-2.5 py-1 rounded-md bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/40 text-xs font-medium inline-flex items-center gap-1"
                      >
                        进入完整看图台 <ArrowUpRight className="w-3.5 h-3.5" />
                      </button>
                    </div>

                    {/* Pattern Anatomy Card + Prior ZT Board Quality Anatomy */}
                    {(activePreviewSpecial || activePreviewSsp) && (() => {
                      const ap = activePreviewSpecial || activePreviewSsp!;
                      return (
                        <div className="space-y-1.5">
                          <div className="grid grid-cols-4 gap-2 text-[11px] font-mono">
                            <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                              <div className="text-[10px] text-slate-500">十字星实体</div>
                              <div className="text-sm font-bold text-amber-300">
                                {(ap.body_pct ?? 0).toFixed(2)}%
                              </div>
                            </div>
                            <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                              <div className="text-[10px] text-slate-500">缩量比(vs峰)</div>
                              <div className="text-sm font-bold text-cyan-300">
                                {(ap.shrink_pct ?? 0).toFixed(1)}%
                              </div>
                            </div>
                            <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                              <div className="text-[10px] text-slate-500">爆量基准日</div>
                              <div className="text-xs font-bold text-slate-200 mt-0.5">
                                {(ap.peak_vol_date || '--').slice(5)}
                              </div>
                            </div>
                            <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                              <div className="text-[10px] text-slate-500">最后涨停日</div>
                              <div className="text-xs font-bold text-red-300 mt-0.5">
                                {(ap.last_zt_date || '--').slice(5)}
                                {ap.zt_first_seal_hhmm ? ` ${ap.zt_first_seal_hhmm}` : ''}
                              </div>
                            </div>
                          </div>

                          <div className="grid grid-cols-4 gap-2 text-[11px] font-mono">
                            <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                              <div className="text-[10px] text-slate-500">涨停最大封单</div>
                              <div className="text-xs font-bold text-red-300 mt-0.5">
                                {fmtSealWan(ap.zt_max_seal_amount)}
                              </div>
                            </div>
                            <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                              <div className="text-[10px] text-slate-500">收盘封单 / 留存</div>
                              <div className="text-xs font-bold text-amber-300 mt-0.5">
                                {fmtSealWan(ap.zt_seal_amount)}
                                {ap.zt_seal_retain_pct != null && (
                                  <span
                                    className={`ml-1 text-[10px] ${
                                      ap.zt_seal_retain_pct < 25 ? 'text-emerald-400' : 'text-slate-400'
                                    }`}
                                  >
                                    {ap.zt_seal_retain_pct.toFixed(0)}%
                                  </span>
                                )}
                              </div>
                            </div>
                            <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                              <div className="text-[10px] text-slate-500">涨停全天成交</div>
                              <div className="text-xs font-bold text-slate-200 mt-0.5">
                                {fmtSealWan(ap.zt_turnover_wan)}
                              </div>
                            </div>
                            <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                              <div className="text-[10px] text-slate-500">涨停板上成交</div>
                              <div className="text-xs font-bold text-cyan-300 mt-0.5">
                                {fmtSealWan(ap.zt_board_turnover_wan)}
                                {ap.zt_board_turnover_pct != null && (
                                  <span className="ml-1 text-[10px] text-slate-400">
                                    {ap.zt_board_turnover_pct.toFixed(0)}%
                                  </span>
                                )}
                              </div>
                            </div>
                          </div>
                        </div>
                      );
                    })()}

                    {previewLoading && !previewBundle ? (
                      <div className="h-[460px] flex items-center justify-center text-xs text-slate-500">
                        加载 {previewCode} 日K与成交量...
                      </div>
                    ) : (
                      previewBundle && (
                        <KlineChartCanvas
                          bars={previewBundle.bars}
                          ztMarkers={previewBundle.zt_markers}
                          brokenMarkers={previewBundle.broken_markers}
                          dtMarkers={previewBundle.dt_markers}
                          lhbMarkers={previewBundle.lhb_markers}
                          tradeMarkers={previewBundle.trade_markers}
                          showMA={true}
                          showBoll={false}
                          showZtMarkers={true}
                          showExtraMarkers={true}
                          subMode="vol"
                          height={460}
                        />
                      )
                    )}
                  </>
                )}
              </div>
            </div>
          )}
        </>
      )}

      {/* TAB 3: Audit / Rollover & Expiration Log */}
      {activeSubTab === 'audit' && (
        <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
          <div className="px-4 py-2.5 border-b border-terminal-border flex items-center justify-between text-xs">
            <span className="font-semibold text-slate-100">Special ↔ SSP 自动流转、涨停爆发与超期淘汰审计日志</span>
            <span className="text-slate-400">最近 60 条</span>
          </div>
          <div className="overflow-x-auto max-h-[calc(100vh-270px)] overflow-y-auto">
            <table className="w-full text-xs">
              <thead className="bg-terminal-bg text-slate-400 border-b border-terminal-border sticky top-0">
                <tr>
                  <th className="py-2 px-3 text-left">日期时间</th>
                  <th className="py-2 px-3 text-left">事件类型</th>
                  <th className="py-2 px-3 text-left">标的</th>
                  <th className="py-2 px-3 text-left">详细说明</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-terminal-border/40">
                {(state?.audit_log || []).length === 0 ? (
                  <tr>
                    <td colSpan={4} className="py-12 text-center text-slate-500">
                      暂无流转记录
                    </td>
                  </tr>
                ) : (
                  state!.audit_log.map((log) => {
                    const badgeMap: Record<string, { label: string; cls: string }> = {
                      enter_special: { label: '入 Special', cls: 'bg-amber-500/20 text-amber-200 border-amber-500/40' },
                      move_to_ssp: { label: '迁入 SSP', cls: 'bg-cyan-500/20 text-cyan-200 border-cyan-500/40' },
                      breakout_zt: { label: '🎉 涨停爆发', cls: 'bg-red-500/25 text-red-200 border-red-400/50' },
                      remove_expired: { label: '超10日淘汰', cls: 'bg-slate-800 text-slate-300 border-slate-600' },
                      remove_breakdown: { label: '破位淘汰', cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40' },
                      manual_move: { label: '手动→SSP', cls: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/35' },
                      manual_remove: { label: '手动移出', cls: 'bg-slate-800 text-slate-400 border-slate-700' },
                    };
                    const b = badgeMap[log.action] || {
                      label: log.action,
                      cls: 'bg-slate-800 text-slate-300 border-slate-700',
                    };
                    return (
                      <tr key={log.id} className="hover:bg-terminal-hover/50">
                        <td className="py-2 px-3 font-mono text-slate-400 whitespace-nowrap">
                          {log.event_date} {log.event_time}
                        </td>
                        <td className="py-2 px-3 whitespace-nowrap">
                          <span className={`text-[10px] px-1.5 py-0.5 rounded border font-medium ${b.cls}`}>
                            {b.label}
                          </span>
                        </td>
                        <td className="py-2 px-3 whitespace-nowrap">
                          <span className="font-semibold text-slate-100">{log.name}</span>{' '}
                          <span className="font-mono text-[11px] text-slate-500">{log.ts_code}</span>
                        </td>
                        <td className="py-2 px-3 text-slate-300">{log.reason}</td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* TAB 4: Historical Backtest Verification */}
      {activeSubTab === 'backtest' && (
        <div className="space-y-3">
          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2">
              <TrendingUp className="w-4 h-4 text-red-400" />
              <span className="font-semibold text-slate-100">
                Special 缩量十字星历史实战统计（按当前规则参数实时回测）
              </span>
              {btData && (
                <span className="font-mono text-slate-400">
                  {btData.start_date} ~ {btData.end_date} · 共 {btData.total_signals} 个信号 ({btData.elapsed_ms}ms)
                </span>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              {[20, 40, 60].map((d) => (
                <button
                  key={d}
                  onClick={() => {
                    setBtDays(d);
                    runBacktest(d);
                  }}
                  disabled={btLoading}
                  className={`px-2.5 py-1 rounded-md font-mono border transition ${
                    btDays === d
                      ? 'bg-red-500/20 text-red-200 border-red-500/45 font-bold'
                      : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-slate-200'
                  }`}
                >
                  近{d}日
                </button>
              ))}
            </div>
          </div>

          {btLoading ? (
            <div className="py-16 rounded-xl bg-terminal-surface border border-terminal-border text-center text-sm text-slate-400">
              正在回溯计算历史缩量十字星次日及 3 日收益...
            </div>
          ) : btData ? (
            <>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {[
                  { title: '全量命中信号', m: btData.metrics.all, accent: 'border-terminal-border' },
                  { title: '仅 S 级极品十字星', m: btData.metrics.s_grade, accent: 'border-amber-500/50' },
                  { title: '仅守住涨停起涨位', m: btData.metrics.hold_zt_open, accent: 'border-emerald-500/45' },
                ].map(({ title, m, accent }) => (
                  <div key={title} className={`rounded-xl bg-terminal-surface border ${accent} p-4 space-y-2.5`}>
                    <div className="flex items-center justify-between">
                      <span className="text-sm font-bold text-slate-100">{title}</span>
                      <span className="font-mono text-xs text-slate-400">{m.count} 次信号</span>
                    </div>
                    <div className="grid grid-cols-2 gap-2 font-mono tabular-nums text-xs">
                      <div className="rounded-lg bg-terminal-bg p-2">
                        <div className="text-[10px] text-slate-500">次日收红胜率</div>
                        <div className="text-lg font-bold text-red-400">{m.win_1d_pct}%</div>
                      </div>
                      <div className="rounded-lg bg-terminal-bg p-2">
                        <div className="text-[10px] text-slate-500">3日内再涨停率</div>
                        <div className="text-lg font-bold text-amber-300">{m.zt_3d_rate}%</div>
                      </div>
                      <div className="rounded-lg bg-terminal-bg p-2">
                        <div className="text-[10px] text-slate-500">次日平均冲高</div>
                        <div className={`text-base font-bold ${pctColorClass(m.avg_1d_high)}`}>
                          {fmtPct(m.avg_1d_high)}
                        </div>
                      </div>
                      <div className="rounded-lg bg-terminal-bg p-2">
                        <div className="text-[10px] text-slate-500">3日最高均涨</div>
                        <div className={`text-base font-bold ${pctColorClass(m.avg_3d_max)}`}>
                          {fmtPct(m.avg_3d_max)}
                        </div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
                <div className="px-4 py-2 border-b border-terminal-border text-xs font-semibold text-slate-200">
                  近期历史命中案例明细（点任意行进看图台验证走势）
                </div>
                <div className="overflow-x-auto max-h-[460px] overflow-y-auto">
                  <table className="w-full text-xs font-mono tabular-nums">
                    <thead className="bg-terminal-bg text-slate-400 border-b border-terminal-border sticky top-0">
                      <tr>
                        <th className="py-2 px-3 text-left">信号日</th>
                        <th className="py-2 px-3 text-left">标的</th>
                        <th className="py-2 px-2 text-center">级别</th>
                        <th className="py-2 px-2 text-right">实体/缩量</th>
                        <th className="py-2 px-2 text-left">结构位置</th>
                        <th className="py-2 px-2 text-right">次日收盘</th>
                        <th className="py-2 px-2 text-right">次日冲高</th>
                        <th className="py-2 px-3 text-right">3日最高</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-terminal-border/40">
                      {btData.samples.map((s, idx) => (
                        <tr
                          key={`${s.trade_date}-${s.ts_code}-${idx}`}
                          onClick={() =>
                            onOpenStock(
                              s.ts_code,
                              btData.samples.map((x) => ({
                                ts_code: x.ts_code,
                                name: x.name,
                                badge: `${x.trade_date.slice(5)} ${x.pattern_grade}星`,
                                pct_chg: x.ret_3d_max,
                              })),
                              'Special 历史回测案例',
                            )
                          }
                          className="hover:bg-terminal-hover/60 cursor-pointer"
                        >
                          <td className="py-2 px-3 text-slate-400">{s.trade_date}</td>
                          <td className="py-2 px-3 font-sans">
                            <span className="font-semibold text-slate-100">{s.name}</span>{' '}
                            <span className="font-mono text-[10px] text-slate-500">{s.ts_code}</span>
                            {s.hit_zt_3d && (
                              <span className="ml-1.5 text-[10px] px-1 rounded bg-red-500/20 text-red-300 border border-red-500/40">
                                3日涨停
                              </span>
                            )}
                          </td>
                          <td className="py-2 px-2 text-center">
                            <span className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-200 font-bold">
                              {s.pattern_grade}
                            </span>
                          </td>
                          <td className="py-2 px-2 text-right text-slate-300">
                            {s.body_pct.toFixed(2)}% / {s.shrink_pct}%
                          </td>
                          <td className="py-2 px-2 font-sans text-slate-300">
                            {s.pos_tag} · {s.doji_shape}
                          </td>
                          <td className={`py-2 px-2 text-right font-bold ${pctColorClass(s.ret_1d_close)}`}>
                            {fmtPct(s.ret_1d_close)}
                          </td>
                          <td className={`py-2 px-2 text-right ${pctColorClass(s.ret_1d_high)}`}>
                            {fmtPct(s.ret_1d_high)}
                          </td>
                          <td className={`py-2 px-3 text-right font-bold ${pctColorClass(s.ret_3d_max)}`}>
                            {fmtPct(s.ret_3d_max)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </>
          ) : null}
        </div>
      )}
        </>
      )}
    </div>
  );
};
