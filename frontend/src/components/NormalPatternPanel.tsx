import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowUpRight,
  BarChart3,
  Clock,
  Compass,
  Flame,
  History,
  Leaf,
  Radio,
  RefreshCw,
  Rocket,
  Search,
  Settings2,
  Trash2,
  TrendingUp,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  NormalBacktestResponse,
  NormalDashboardState,
  NormalPatternConfig,
  NormalPatternItem,
  QueueItem,
  SpecialVolumeBar,
  SsnTrackItem,
  StockChartBundle,
} from '../types/market';
import { boardBadgeMeta, fmtPct, fmtSealWan, pctColorClass } from '../utils/format';
import { KlineChartCanvas } from './KlineChartCanvas';

interface NormalPatternPanelProps {
  tradeDate: string;
  onOpenStock: (tsCode: string, queue: QueueItem[], title: string) => void;
  onOpenConcept?: (conceptName: string) => void;
  onSendToRadar?: (title: string, codes: string[]) => void;
  onGroupsChanged?: () => void;
  onCountsUpdate?: (counts: { normalSa: number; normalAll: number; ssn: number; ssnSurge: number }) => void;
}

const SUBTYPE_BADGE: Record<string, { label: string; cls: string }> = {
  N1: { label: '🔥 N1 首阴急缩', cls: 'bg-red-500/20 text-red-200 border-red-500/45' },
  N2: { label: '⚡ N2 探底/假阴', cls: 'bg-amber-500/20 text-amber-200 border-amber-500/45' },
  N3: { label: '📐 N3 回踩均线', cls: 'bg-cyan-500/20 text-cyan-200 border-cyan-500/45' },
  N4: { label: '🌱 N4 横盘/企稳', cls: 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45' },
};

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
          ? 'bg-emerald-400 ring-1 ring-emerald-200/70'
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

export const NormalPatternPanel: React.FC<NormalPatternPanelProps> = ({
  tradeDate,
  onOpenStock,
  onOpenConcept,
  onSendToRadar,
  onGroupsChanged,
  onCountsUpdate,
}) => {
  const [state, setState] = useState<NormalDashboardState | null>(null);
  const [loading, setLoading] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [activeSubTab, setActiveSubTab] = useState<'normal' | 'ssn' | 'audit' | 'backtest'>('normal');

  // Filters (default: S+A精选 per user confirmation!)
  const [gradeFilter, setGradeFilter] = useState<'SA' | 'S' | 'ALL'>('SA');
  const [subtypeFilter, setSubtypeFilter] = useState<'all' | 'N1' | 'N2' | 'N3' | 'N4' | 'strong_seal'>('all');
  const [sourceFilter, setSourceFilter] = useState<'all' | 'zt' | 'surge' | 'broken'>('all');
  const [hideRef20cm, setHideRef20cm] = useState(false);
  const [selectedIndustry, setSelectedIndustry] = useState<string>('');
  const [hideHighWave, setHideHighWave] = useState(false);
  const [onlyBurst, setOnlyBurst] = useState(false);
  const [onlyMa5Hover, setOnlyMa5Hover] = useState(false);
  const [sortBy, setSortBy] = useState<'default' | 'mainline' | 'shrink' | 'pct' | 'mv'>('default');
  const [ssnFilter, setSsnFilter] = useState<'all' | 'ignite' | 'surge' | 'breakout' | 'expiring'>('all');
  const [searchKw, setSearchKw] = useState('');
  const [showDetached, setShowDetached] = useState(true);

  // Right live K-line preview pane
  const [previewCode, setPreviewCode] = useState<string>('');
  const [previewBundle, setPreviewBundle] = useState<StockChartBundle | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  // Config drawer
  const [showConfig, setShowConfig] = useState(false);
  const [draftCfg, setDraftCfg] = useState<NormalPatternConfig | null>(null);
  const [savingCfg, setSavingCfg] = useState(false);
  const [toastMsg, setToastMsg] = useState('');

  // Backtest tab
  const [btDays, setBtDays] = useState<number>(20);
  const [btData, setBtData] = useState<NormalBacktestResponse | null>(null);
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
        const res = await api.getNormalState(tradeDate || undefined, forceScan);
        setState(res);
        setDraftCfg(res.config);
        onCountsUpdate?.({
          normalSa: res.summary.normal_sa_grade,
          normalAll: res.summary.normal_count,
          ssn: res.summary.ssn_count,
          ssnSurge: res.summary.ssn_surge_count,
        });
        if (!previewCode) {
          const first = res.normal_items[0]?.ts_code || res.ssn_items[0]?.ts_code || '';
          if (first) setPreviewCode(first);
        }
        if (forceScan) onGroupsChanged?.();
      } catch (err: any) {
        flash(`加载 Normal 失败: ${err?.message || String(err)}`);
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

  // Auto-refresh every 30s during live trading session
  useEffect(() => {
    if (!state || state.is_historical_view) return;
    if (!state.window.is_live_session) return;
    if (activeSubTab !== 'normal' && activeSubTab !== 'ssn') return;
    const t = setInterval(() => {
      loadState(state.window.is_live_scan && activeSubTab === 'normal');
    }, 30000);
    return () => clearInterval(t);
  }, [state?.window.is_live_scan, state?.window.is_live_session, state?.is_historical_view, activeSubTab, loadState]);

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

  const runBacktest = useCallback(
    async (d = btDays) => {
      setBtLoading(true);
      try {
        const res = await api.getNormalBacktest(tradeDate || undefined, d);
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

  const filteredNormal = useMemo(() => {
    let list = [...(state?.normal_items || [])];
    if (onlyBurst || onlyMa5Hover) {
      if (onlyBurst) list = list.filter((x) => Boolean(x.burst_tag));
      if (onlyMa5Hover) list = list.filter((x) => Boolean(x.is_ma5_hover));
    } else if (gradeFilter === 'SA') {
      list = list.filter((x) => x.pattern_grade === 'S' || x.pattern_grade === 'A');
    } else if (gradeFilter === 'S') {
      list = list.filter((x) => x.pattern_grade === 'S');
    }

    if (subtypeFilter === 'strong_seal') {
      list = list.filter(
        (x) =>
          x.zt_quality_tag === '巨单强封' ||
          x.zt_quality_tag === '强封锁筹' ||
          (x.zt_max_seal_amount ?? 0) >= 10000,
      );
    } else if (subtypeFilter !== 'all') {
      list = list.filter((x) => x.subtype_code === subtypeFilter || (x.matched_subtypes || []).includes(subtypeFilter));
    }

    if (sourceFilter !== 'all') list = list.filter((x) => (x.trigger_type || 'zt') === sourceFilter);
    if (hideRef20cm) list = list.filter((x) => !x.ref_only && x.board_type === 'main');
    if (selectedIndustry) list = list.filter((x) => x.industry === selectedIndustry);
    if (hideHighWave) list = list.filter((x) => !x.high_risk_pos && (x.wave_num ?? 1) < 3 && (x.runup_60d ?? 0) < 100);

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
      list.sort((a, b) => (a.shrink_pct ?? 999) - (b.shrink_pct ?? 999));
    } else if (sortBy === 'pct') {
      list.sort((a, b) => (b.pct_chg ?? -99) - (a.pct_chg ?? -99));
    } else if (sortBy === 'mv') {
      list.sort((a, b) => (a.circ_mv ?? 999999) - (b.circ_mv ?? 999999));
    }
    return list;
  }, [state?.normal_items, gradeFilter, subtypeFilter, sourceFilter, hideRef20cm, selectedIndustry, hideHighWave, onlyBurst, onlyMa5Hover, searchKw, sortBy]);

  const filteredSsn = useMemo(() => {
    let list = [...(state?.ssn_items || [])];
    if (ssnFilter === 'ignite') list = list.filter((x) => x.auction_level === 'ignite');
    else if (ssnFilter === 'surge') list = list.filter((x) => x.is_live_surge);
    else if (ssnFilter === 'breakout') list = list.filter((x) => x.status === 'breakout');
    else if (ssnFilter === 'expiring') list = list.filter((x) => x.days_remaining <= 2);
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
    return list;
  }, [state?.ssn_items, ssnFilter, onlyBurst, onlyMa5Hover, searchKw]);

  // Keyboard ↑/↓ rapid preview flipping
  useEffect(() => {
    const activeList = activeSubTab === 'normal' ? filteredNormal : activeSubTab === 'ssn' ? filteredSsn : [];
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
  }, [activeSubTab, filteredNormal, filteredSsn, previewCode]);

  const normalQueue: QueueItem[] = useMemo(
    () =>
      filteredNormal.map((x) => ({
        ts_code: x.ts_code,
        name: x.name,
        badge: `${x.pattern_grade}·${x.subtype_code}`,
        pct_chg: x.pct_chg,
        subtext: `缩${x.shrink_pct}% · ${x.pos_tag || ''}`,
      })),
    [filteredNormal],
  );

  const ssnQueue: QueueItem[] = useMemo(
    () =>
      filteredSsn.map((x) => ({
        ts_code: x.ts_code,
        name: x.name,
        badge: x.status === 'breakout' ? '已爆发' : `剩${x.days_remaining}天`,
        pct_chg: x.current_pct_chg,
        subtext: `${x.latest_normal_date.slice(5)} ${x.subtype_code || '回调'}`,
      })),
    [filteredSsn],
  );

  const handleSaveConfig = async () => {
    if (!draftCfg) return;
    setSavingCfg(true);
    try {
      const res = await api.saveNormalConfig(draftCfg);
      setState(res.state);
      setDraftCfg(res.config);
      setShowConfig(false);
      flash('Normal / SSN 参数已保存并重算完成');
      onGroupsChanged?.();
    } catch (err: any) {
      flash(`保存失败: ${err?.message || String(err)}`);
    } finally {
      setSavingCfg(false);
    }
  };

  const handleAction = async (action: 'move_to_ssn' | 'mute_normal' | 'remove_ssn', tsCode: string, name: string) => {
    await api.normalItemAction(action, tsCode);
    flash(
      action === 'move_to_ssn'
        ? `已将 ${name} 加入 SSN 回调追踪池`
        : action === 'mute_normal'
        ? `已从今日 Normal 屏蔽 ${name}`
        : `已从 SSN 移除 ${name}`,
    );
    await loadState(false);
    onGroupsChanged?.();
  };

  const handleCleanSsn = async () => {
    const res = await api.triggerSsnClean();
    flash(
      `SSN 巡检完成：检查 ${res.checked} 只 · 超期剔除 ${res.expired} · 破位剔除 ${res.breakdown} · 新涨停爆发 ${res.breakout}`,
    );
    await loadState(false);
    onGroupsChanged?.();
  };

  const win = state?.window;
  const bHiddenCount = Math.max(0, (state?.summary.normal_count ?? 0) - (state?.summary.normal_sa_grade ?? 0));

  const activePreviewNormal: NormalPatternItem | undefined = useMemo(
    () =>
      state?.normal_items.find((x) => x.ts_code === previewCode) ||
      state?.detached_items.find((x) => x.ts_code === previewCode),
    [state, previewCode],
  );
  const activePreviewSsn: SsnTrackItem | undefined = useMemo(
    () => state?.ssn_items.find((x) => x.ts_code === previewCode),
    [state, previewCode],
  );

  return (
    <div className="space-y-3">
      {/* Top Status Banner */}
      <div className="rounded-xl bg-terminal-surface border border-emerald-500/35 p-3.5 flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2.5 flex-wrap">
            <h2 className="text-base font-bold text-slate-100 flex items-center gap-2">
              <Leaf className="w-5 h-5 text-emerald-400" />
              Normal 普通缩量回调 &amp; SSN 追踪池 · V3.2
            </h2>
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
            ) : win?.is_live_scan ? (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-emerald-500/20 text-emerald-200 border border-emerald-500/50">
                <Radio className="w-3.5 h-3.5 text-emerald-400 animate-pulse" />
                全天实时开放中（30s 自动刷新）· 进度 {Math.round((win.vol_progress_ratio || 1) * 100)}%
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium bg-emerald-500/15 text-emerald-200 border border-emerald-500/40">
                <Clock className="w-3.5 h-3.5 text-emerald-400" />
                全天开放 · {win?.phase_label || '就绪'}（展示日 {state?.view_date || '--'}）
              </span>
            )}
          </div>
          <p className="text-xs text-slate-400">
            形态定义：近 <b className="text-slate-200">{state?.config.zt_lookback_days ?? 7}</b> 日低位{' '}
            <b className="text-emerald-300">1~{state?.config.max_prior_lianban ?? 2}板</b> 涨停 + 爆量后缩量（≤
            {Math.round((state?.config.max_shrink_ratio ?? 0.7) * 100)}%）+ 常规回调实体（
            {state?.config.min_body_pct ?? 1.0}%~{state?.config.max_body_pct ?? 5.5}%，与 Special 互斥）· 每日{' '}
            <b className="text-blue-300">{state?.config.rollover_time ?? '09:15'}</b> 将{' '}
            <b className="text-amber-300">{state?.config.ssn_auto_min_grade ?? 'S'}级</b> 自动滚入 SSN（跟踪{' '}
            {state?.config.ssn_expire_track_days ?? 5} 日淘汰）
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {state && (
            <div className="hidden xl:flex items-center gap-2 text-xs font-mono bg-terminal-bg border border-terminal-border rounded-lg px-3 py-1.5">
              <span className="text-slate-400">
                Normal S+A <b className="text-emerald-300">{state.summary.normal_sa_grade}</b>
                {state.summary.normal_s_grade > 0 && (
                  <span className="text-red-300 ml-1">(S级 {state.summary.normal_s_grade})</span>
                )}
              </span>
              <span className="text-slate-600">|</span>
              <span className="text-slate-400">
                SSN <b className="text-blue-300">{state.summary.ssn_count}</b>
                {state.summary.ssn_surge_count > 0 && (
                  <span className="text-red-400 ml-1">(今变盘 {state.summary.ssn_surge_count})</span>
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
            {scanning ? '扫描刷新中...' : '立即扫描刷新'}
          </button>

          <button
            onClick={() => setShowConfig((v) => !v)}
            className={`px-3 py-1.5 rounded-lg border text-xs font-medium inline-flex items-center gap-1.5 transition ${
              showConfig
                ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/50'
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

      {/* Collapsible Config Drawer */}
      {showConfig && draftCfg && (
        <div className="rounded-xl bg-terminal-surface border border-emerald-500/45 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-sm font-bold text-emerald-200 flex items-center gap-1.5">
              <Settings2 className="w-4 h-4" />
              Normal 缩量回调与 SSN 追踪淘汰参数设置（保存后立即重算）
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
                min={4}
                max={15}
                value={draftCfg.zt_lookback_days}
                onChange={(e) => setDraftCfg({ ...draftCfg, zt_lookback_days: Number(e.target.value) })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">前期最高连板上限</span>
              <input
                type="number"
                min={1}
                max={10}
                value={draftCfg.max_prior_lianban}
                onChange={(e) => setDraftCfg({ ...draftCfg, max_prior_lianban: Number(e.target.value) })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">缩量比例上限 (vs峰)</span>
              <input
                type="number"
                step="0.02"
                min={0.3}
                max={0.92}
                value={draftCfg.max_shrink_ratio}
                onChange={(e) => setDraftCfg({ ...draftCfg, max_shrink_ratio: Number(e.target.value) })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">最低成交额 (亿)</span>
              <input
                type="number"
                step="0.2"
                min={0.2}
                max={10}
                value={draftCfg.min_amount_yi}
                onChange={(e) => setDraftCfg({ ...draftCfg, min_amount_yi: Number(e.target.value) })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">早盘自动滚入 SSN</span>
              <select
                value={draftCfg.ssn_auto_min_grade}
                onChange={(e) => setDraftCfg({ ...draftCfg, ssn_auto_min_grade: e.target.value })}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              >
                <option value="S">仅 S 级 (推荐精选)</option>
                <option value="A">S + A 级</option>
                <option value="ALL">全部 (含B级)</option>
              </select>
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">SSN 跟踪淘汰 (交易日)</span>
              <input
                type="number"
                min={2}
                max={15}
                value={draftCfg.ssn_expire_track_days}
                onChange={(e) => setDraftCfg({ ...draftCfg, ssn_expire_track_days: Number(e.target.value) })}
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
                盘中按 U 型进度折算全天预测成交量
              </label>
              <label className="flex items-center gap-1.5 text-slate-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={draftCfg.ssn_remove_on_breakdown}
                  onChange={(e) => setDraftCfg({ ...draftCfg, ssn_remove_on_breakdown: e.target.checked })}
                />
                SSN 放量破位大阴（≤{draftCfg.ssn_breakdown_pct}% 跌破低点）自动淘汰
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
              <label className="flex items-center gap-1.5 text-amber-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={draftCfg.exclude_leaky_zt}
                  onChange={(e) => setDraftCfg({ ...draftCfg, exclude_leaky_zt: e.target.checked })}
                />
                硬剔除「撤单漏单 / 放量烂板」基因
              </label>
            </div>
            <button
              onClick={handleSaveConfig}
              disabled={savingCfg}
              className="px-4 py-1.5 rounded-lg bg-emerald-500/25 hover:bg-emerald-500/35 text-emerald-100 border border-emerald-400/50 font-semibold transition"
            >
              {savingCfg ? '保存重算中...' : '保存并立即重算'}
            </button>
          </div>
        </div>
      )}

      {/* Sub-Navigation Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center bg-terminal-surface rounded-lg border border-terminal-border p-1 text-xs flex-wrap gap-0.5">
          <button
            onClick={() => setActiveSubTab('normal')}
            className={`px-3.5 py-1.5 rounded-md font-semibold flex items-center gap-1.5 transition ${
              activeSubTab === 'normal'
                ? 'bg-emerald-500/20 text-emerald-200 border border-emerald-500/45'
                : 'text-slate-400 hover:text-slate-100 border border-transparent'
            }`}
          >
            <Leaf className="w-3.5 h-3.5 text-emerald-400" />
            <span>Normal 今日缩量回调</span>
            <span className="font-mono px-1.5 rounded bg-terminal-bg text-emerald-300">
              {state?.summary.normal_sa_grade ?? 0}
            </span>
          </button>

          <button
            onClick={() => setActiveSubTab('ssn')}
            className={`px-3.5 py-1.5 rounded-md font-semibold flex items-center gap-1.5 transition ${
              activeSubTab === 'ssn'
                ? 'bg-blue-500/20 text-blue-200 border border-blue-500/45'
                : 'text-slate-400 hover:text-slate-100 border border-transparent'
            }`}
          >
            <Compass className="w-3.5 h-3.5 text-blue-400" />
            <span>SSN 回调追踪池</span>
            <span className="font-mono px-1.5 rounded bg-terminal-bg text-blue-300">
              {state?.summary.ssn_count ?? 0}
            </span>
            {(state?.summary.ssn_surge_count ?? 0) > 0 && (
              <span className="font-mono text-[10px] px-1 rounded bg-red-500/25 text-red-200">
                🚀{state!.summary.ssn_surge_count}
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
            <span>分型历史回测</span>
          </button>
        </div>

        {(activeSubTab === 'normal' || activeSubTab === 'ssn') && (
          <div className="flex items-center gap-2 flex-wrap">
            <div className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-terminal-surface border border-terminal-border text-xs">
              <Search className="w-3.5 h-3.5 text-slate-400" />
              <input
                value={searchKw}
                onChange={(e) => setSearchKw(e.target.value)}
                placeholder="搜股票 / 概念 / 行业..."
                className="bg-transparent text-slate-100 placeholder-slate-500 focus:outline-none w-36 sm:w-44"
              />
            </div>

            {activeSubTab === 'normal' && filteredNormal.length > 0 && (
              <>
                {onSendToRadar && (
                  <button
                    onClick={() =>
                      onSendToRadar(
                        `Normal 缩量回调 (${state?.view_date})`,
                        filteredNormal.map((x) => x.ts_code),
                      )
                    }
                    className="px-2.5 py-1.5 rounded-lg bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 border border-emerald-500/40 text-xs inline-flex items-center gap-1"
                  >
                    <Radio className="w-3.5 h-3.5" /> 送入盘中雷达
                  </button>
                )}
                <button
                  onClick={() =>
                    onOpenStock(normalQueue[0].ts_code, normalQueue, `Normal 缩量回调 (${state?.view_date})`)
                  }
                  className="px-2.5 py-1.5 rounded-lg bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/45 text-xs font-semibold inline-flex items-center gap-1"
                >
                  整组刷图 <ArrowUpRight className="w-3.5 h-3.5" />
                </button>
              </>
            )}

            {activeSubTab === 'ssn' && (
              <>
                <button
                  onClick={handleCleanSsn}
                  className="px-2.5 py-1.5 rounded-lg bg-terminal-surface hover:bg-terminal-hover text-slate-200 border border-terminal-border text-xs inline-flex items-center gap-1"
                >
                  <RefreshCw className="w-3.5 h-3.5 text-blue-400" /> 立即巡检淘汰
                </button>
                {filteredSsn.length > 0 && onSendToRadar && (
                  <button
                    onClick={() =>
                      onSendToRadar(
                        'SSN 回调反包盯盘',
                        filteredSsn.map((x) => x.ts_code),
                      )
                    }
                    className="px-2.5 py-1.5 rounded-lg bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 border border-emerald-500/40 text-xs inline-flex items-center gap-1"
                  >
                    <Radio className="w-3.5 h-3.5" /> 雷达盯盘SSN
                  </button>
                )}
                {filteredSsn.length > 0 && (
                  <button
                    onClick={() => onOpenStock(ssnQueue[0].ts_code, ssnQueue, 'SSN 回调追踪池')}
                    className="px-2.5 py-1.5 rounded-lg bg-blue-500/20 hover:bg-blue-500/30 text-blue-200 border border-blue-500/45 text-xs font-semibold inline-flex items-center gap-1"
                  >
                    整组刷图 <ArrowUpRight className="w-3.5 h-3.5" />
                  </button>
                )}
              </>
            )}
          </div>
        )}
      </div>

      {/* TAB 1 & TAB 2: Dual-Pane Layout */}
      {(activeSubTab === 'normal' || activeSubTab === 'ssn') && (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
          {/* Left 7 Cols */}
          <div className="xl:col-span-7 space-y-3">
            {activeSubTab === 'normal' && (state?.sector_ignition?.length ?? 0) > 0 && (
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

            {activeSubTab === 'normal' ? (
              <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
                <div className="px-3.5 py-2 border-b border-terminal-border bg-terminal-elevated/40 space-y-1.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    {/* Grade switcher (default S+A!) */}
                    <div className="flex items-center gap-1 flex-wrap">
                      {(
                        [
                          ['SA', `S+A精选 (${state?.summary.normal_sa_grade ?? 0})`],
                          ['S', `仅S级 (${state?.summary.normal_s_grade ?? 0})`],
                          ['ALL', `含B级全部 (${state?.summary.normal_count ?? 0})`],
                        ] as const
                      ).map(([k, lbl]) => (
                        <button
                          key={k}
                          onClick={() => setGradeFilter(k)}
                          className={`px-2 py-0.5 rounded-md transition ${
                            gradeFilter === k
                              ? 'bg-emerald-500/20 text-emerald-200 font-semibold border border-emerald-500/45'
                              : 'text-slate-400 hover:text-slate-200 border border-transparent'
                          }`}
                        >
                          {lbl}
                        </button>
                      ))}
                      {gradeFilter === 'SA' && bHiddenCount > 0 && (
                        <button
                          onClick={() => setGradeFilter('ALL')}
                          className="text-[10px] text-slate-500 hover:text-slate-300 ml-1"
                        >
                          +{bHiddenCount}只B级已折叠
                        </button>
                      )}
                    </div>
                    <span className="text-[11px] font-mono text-slate-400">
                      键盘 ↑/↓ 切图 · 显示 {filteredNormal.length} 只
                    </span>
                  </div>

                  {/* 4 Subtype Pills + Strong Seal Filter */}
                  <div className="flex items-center gap-1 flex-wrap text-[11px]">
                    {(
                      [
                        ['all', '全部子型'],
                        ['N1', `🔥 N1首阴 (${state?.summary.subtype_counts?.N1 ?? 0})`],
                        ['N2', `⚡ N2探底/假阴 (${state?.summary.subtype_counts?.N2 ?? 0})`],
                        ['N3', `📐 N3回踩均线 (${state?.summary.subtype_counts?.N3 ?? 0})`],
                        ['N4', `🌱 N4横盘/企稳 (${state?.summary.subtype_counts?.N4 ?? 0})`],
                        ['strong_seal', '强封大单基因'],
                      ] as const
                    ).map(([k, lbl]) => (
                      <button
                        key={k}
                        onClick={() => setSubtypeFilter(k)}
                        className={`px-2 py-0.5 rounded border transition ${
                          subtypeFilter === k
                            ? 'bg-amber-500/20 text-amber-200 border-amber-500/45 font-semibold'
                            : 'bg-terminal-bg/60 text-slate-400 border-terminal-border hover:text-slate-200'
                        }`}
                      >
                        {lbl}
                      </button>
                    ))}
                    <button
                      onClick={() => setHideHighWave((v) => !v)}
                      title="一键隐藏3波+高位与60日翻倍出货区标的"
                      className={`px-2 py-0.5 rounded border transition ${
                        hideHighWave
                          ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45 font-semibold'
                          : 'bg-terminal-bg/60 text-slate-400 border-terminal-border hover:text-slate-200'
                      }`}
                    >
                      🛡️ 屏蔽三波+/翻倍
                    </button>
                    <button
                      onClick={() => setOnlyBurst((v) => !v)}
                      title="只看具备2026实证高涨停/二波基因标的（N1 2板首阴反包 / 1~2波60~99%趋势中段二波），不影响V3.4稳健评分"
                      className={`px-2 py-0.5 rounded border transition ${
                        onlyBurst
                          ? 'bg-fuchsia-500/25 text-fuchsia-100 border-fuchsia-400/60 font-semibold'
                          : 'bg-terminal-bg/60 text-fuchsia-300/90 border-fuchsia-500/35 hover:bg-fuchsia-500/15'
                      }`}
                    >
                      🔥 二波/博板 ({state?.summary.burst_count ?? 0})
                    </button>
                    <button
                      onClick={() => setOnlyMa5Hover((v) => !v)}
                      title="只看2026实证H1&H2双正的「N1沿5日线悬空」标的（全天最低≥MA5，震荡市T+1 +0.41%/T+3 +0.60%；≥100亿中军T+1 +0.48%/T+3 +1.00%/大面仅3.8%）"
                      className={`px-2 py-0.5 rounded border transition ${
                        onlyMa5Hover
                          ? 'bg-teal-500/25 text-teal-100 border-teal-400/60 font-semibold'
                          : 'bg-terminal-bg/60 text-teal-300/90 border-teal-500/35 hover:bg-teal-500/15'
                      }`}
                    >
                      📈 沿5日线 ({state?.summary.ma5_hover_count ?? 0})
                    </button>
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
                                : 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45 font-semibold'
                              : 'bg-terminal-bg/60 text-slate-400 border-terminal-border hover:text-slate-200'
                          }`}
                        >
                          {lbl}
                        </button>
                      ))}
                    </div>
                    <div className="flex items-center gap-2">
                      <select
                        value={sortBy}
                        onChange={(e) => setSortBy(e.target.value as any)}
                        title="按客观结构维度透明排序（已取消黑箱打分排序）"
                        className="px-2 py-0.5 rounded bg-terminal-bg border border-terminal-border text-[11px] text-slate-200 focus:outline-none focus:border-emerald-500/60"
                      >
                        <option value="default">排序: 结构·MA5·主线</option>
                        <option value="mainline">排序: 主线共振优先</option>
                        <option value="shrink">排序: 缩量最纯</option>
                        <option value="pct">排序: 当日涨幅强→弱</option>
                        <option value="mv">排序: 流通市值小→大</option>
                      </select>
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
                </div>

                <div className="divide-y divide-terminal-border/45 max-h-[calc(100vh-290px)] overflow-y-auto">
                  {loading && !state ? (
                    <div className="py-16 text-center text-sm text-slate-400">正在扫描 7 日低位涨停缩量回调...</div>
                  ) : filteredNormal.length === 0 ? (
                    <div className="py-16 text-center text-sm text-slate-500">
                      当前筛选条件下暂无命中标的，可切换「含B级全部」或放宽缩量参数
                    </div>
                  ) : (
                    filteredNormal.map((item) => {
                      const isActive = previewCode === item.ts_code;
                      const board = boardBadgeMeta(item.board_type, false);
                      const sub = SUBTYPE_BADGE[item.subtype_code] || {
                        label: item.subtype_label,
                        cls: 'bg-slate-800 text-slate-300 border-slate-600',
                      };
                      const gradeCls =
                        item.pattern_grade === 'S'
                          ? 'bg-gradient-to-r from-amber-500/30 to-red-500/30 text-amber-200 border-amber-400/60'
                          : item.pattern_grade === 'A'
                          ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45'
                          : 'bg-slate-800 text-slate-300 border-slate-600';
                      return (
                        <div
                          key={item.ts_code}
                          onClick={() => setPreviewCode(item.ts_code)}
                          className={`px-3.5 py-2.5 cursor-pointer transition flex items-center justify-between gap-3 ${
                            isActive
                              ? 'bg-emerald-500/12 border-l-2 border-l-emerald-400'
                              : 'hover:bg-terminal-hover/60 border-l-2 border-l-transparent'
                          }`}
                        >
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
                              <span className={`text-[10px] px-1.5 py-0.5 rounded border font-medium ${sub.cls}`}>
                                {sub.label}
                              </span>
                              <span className="text-[10px] px-1.5 py-0.5 rounded border bg-cyan-500/12 text-cyan-200 border-cyan-500/35">
                                {item.pos_tag}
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
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-red-500/18 text-red-200 border border-red-500/40 inline-flex items-center gap-0.5">
                                  <Flame className="w-2.5 h-2.5" /> 主线共振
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
                                  title={item.ma5_trend_tip || 'MA5趋势信号'}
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
                              {item.micro_tag && item.micro_tag !== '均衡换手' && (
                                <span
                                  title={`分时1min微结构 · Top10大单偏度=${item.top10_vol_bias ?? '--'} · 最大3分钟量 ${item.peak_3m_time || '--'} (${item.peak_3m_ret ?? '--'}%)`}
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
                                实体 <b className="text-amber-300">{item.body_pct.toFixed(1)}%</b> · 下影{' '}
                                {(item.lower_shadow_pct ?? 0).toFixed(1)}%
                                {item.circ_mv != null ? ` · 流通 ${item.circ_mv.toFixed(0)}亿` : ''}
                              </span>
                              <span>·</span>
                              <span className="font-mono">
                                爆量 {item.peak_vol_date.slice(5)} → 缩{' '}
                                <b className="text-emerald-300">{item.shrink_pct}%</b>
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

                            {/* Prior ZT Board Quality Strip */}
                            {(item.zt_max_seal_amount != null ||
                              item.zt_seal_amount != null ||
                              item.zt_board_turnover_wan != null) && (
                              <div className="flex items-center gap-2 text-[10px] font-mono text-slate-400 flex-wrap">
                                {item.zt_quality_tag && (
                                  <span
                                    className={`px-1 rounded border font-sans ${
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
                                  <b className={(item.zt_max_seal_amount ?? 0) >= 10000 ? 'text-red-300' : 'text-amber-300'}>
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
                                      <span className="text-slate-500 ml-0.5">({item.zt_board_turnover_pct.toFixed(0)}%)</span>
                                    )}
                                  </span>
                                )}
                              </div>
                            )}
                          </div>

                          <div className="hidden sm:flex flex-col items-center shrink-0 gap-0.5">
                            <VolumeSparkline bars={item.vol_sparkline} />
                            <span className="text-[9px] font-mono text-slate-500">缩 {item.days_after_peak} 日</span>
                          </div>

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
                                    handleAction('move_to_ssn', item.ts_code, item.name);
                                  }}
                                  className="px-1.5 py-0.5 rounded bg-blue-500/18 hover:bg-blue-500/28 text-blue-200 border border-blue-500/40 text-[10px]"
                                  title="加入 SSN 回调追踪池"
                                >
                                  →SSN
                                </button>
                                <button
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    handleAction('mute_normal', item.ts_code, item.name);
                                  }}
                                  className="px-1.5 py-0.5 rounded bg-terminal-bg hover:bg-red-500/20 text-slate-400 hover:text-red-300 border border-terminal-border text-[10px]"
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

                {state && state.detached_items.length > 0 && (
                  <div className="border-t border-emerald-500/30 bg-emerald-500/5">
                    <button
                      onClick={() => setShowDetached((v) => !v)}
                      className="w-full px-3.5 py-2 flex items-center justify-between text-xs font-semibold text-emerald-200"
                    >
                      <span className="flex items-center gap-1.5">
                        <Rocket className="w-3.5 h-3.5 text-red-400" />
                        盘中曾命中 · 已放量反包或波动脱离 ({state.detached_items.length} 只)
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
                                {d.name} <span className="font-mono text-[10px] text-slate-400">{d.ts_code.split('.')[0]}</span>
                              </div>
                              <div className="text-[10px] text-slate-400 truncate">{d.detach_reason}</div>
                            </div>
                            <span className={`font-mono font-bold ${pctColorClass(d.pct_chg)}`}>{fmtPct(d.pct_chg)}</span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ) : (
              /* SSN Tracking Pool Panel */
              <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
                <div className="px-3.5 py-2 border-b border-terminal-border bg-terminal-elevated/40 flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-1 flex-wrap">
                    {(
                      [
                        ['all', `全部追踪 (${state?.ssn_items.length ?? 0})`],
                        ['ignite', `🔥 09:25竞价点火 (${state?.summary.ssn_auction_ignite_count ?? 0})`],
                        ['surge', `🚀 今日放量变盘 (${state?.summary.ssn_surge_count ?? 0})`],
                        ['breakout', `🎉 已涨停反包 (${state?.summary.ssn_breakout_count ?? 0})`],
                        ['expiring', '即将到期 (≤2天)'],
                      ] as const
                    ).map(([k, lbl]) => (
                      <button
                        key={k}
                        onClick={() => setSsnFilter(k)}
                        className={`px-2 py-0.5 rounded-md transition ${
                          ssnFilter === k
                            ? 'bg-blue-500/20 text-blue-200 font-semibold border border-blue-500/45'
                            : 'text-slate-400 hover:text-slate-200 border border-transparent'
                        }`}
                      >
                        {lbl}
                      </button>
                    ))}
                    <button
                      onClick={() => setHideHighWave((v) => !v)}
                      title="一键隐藏3波+高位与60日翻倍出货区标的"
                      className={`px-2 py-0.5 rounded border transition ${
                        hideHighWave
                          ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45 font-semibold'
                          : 'bg-terminal-bg/60 text-slate-400 border-terminal-border hover:text-slate-200'
                      }`}
                    >
                      🛡️ 屏蔽三波+/翻倍
                    </button>
                    <button
                      onClick={() => setOnlyBurst((v) => !v)}
                      title="只看具备2026实证高涨停/二波基因标的（N1 2板首阴反包 / 1~2波60~99%趋势中段二波），不影响V3.4稳健评分"
                      className={`px-2 py-0.5 rounded border transition ${
                        onlyBurst
                          ? 'bg-fuchsia-500/25 text-fuchsia-100 border-fuchsia-400/60 font-semibold'
                          : 'bg-terminal-bg/60 text-fuchsia-300/90 border-fuchsia-500/35 hover:bg-fuchsia-500/15'
                      }`}
                    >
                      🔥 二波/博板 ({(state?.ssn_items || []).filter((x) => Boolean(x.burst_tag)).length})
                    </button>
                    <button
                      onClick={() => setOnlyMa5Hover((v) => !v)}
                      title="只看2026实证H1&H2双正的「N1沿5日线悬空」标的（全天最低≥MA5，震荡市T+1 +0.41%/T+3 +0.60%；≥100亿中军T+1 +0.48%/T+3 +1.00%/大面仅3.8%）"
                      className={`px-2 py-0.5 rounded border transition ${
                        onlyMa5Hover
                          ? 'bg-teal-500/25 text-teal-100 border-teal-400/60 font-semibold'
                          : 'bg-terminal-bg/60 text-teal-300/90 border-teal-500/35 hover:bg-teal-500/15'
                      }`}
                    >
                      📈 沿5日线 ({(state?.ssn_items || []).filter((x) => Boolean(x.is_ma5_hover)).length})
                    </button>
                  </div>
                  <span className="text-[11px] font-mono text-slate-400">
                    跟踪超 {state?.config.ssn_expire_track_days ?? 5} 交易日未爆发自动淘汰
                  </span>
                </div>

                <div className="divide-y divide-terminal-border/45 max-h-[calc(100vh-290px)] overflow-y-auto">
                  {filteredSsn.length === 0 ? (
                    <div className="py-16 text-center text-sm text-slate-500">当前 SSN 回调追踪池暂无匹配标的</div>
                  ) : (
                    filteredSsn.map((item) => {
                      const isActive = previewCode === item.ts_code;
                      const maxT = state?.config.ssn_expire_track_days ?? 5;
                      const remRatio = Math.max(0, Math.min(100, (item.days_remaining / maxT) * 100));
                      const sub = item.subtype_code ? SUBTYPE_BADGE[item.subtype_code] : null;
                      return (
                        <div
                          key={item.ts_code}
                          onClick={() => setPreviewCode(item.ts_code)}
                          className={`px-3.5 py-2.5 cursor-pointer transition flex items-center justify-between gap-3 ${
                            isActive
                              ? 'bg-blue-500/12 border-l-2 border-l-blue-400'
                              : item.is_live_surge
                              ? 'bg-red-500/8 hover:bg-red-500/14 border-l-2 border-l-red-500'
                              : 'hover:bg-terminal-hover/60 border-l-2 border-l-transparent'
                          }`}
                        >
                          <div className="min-w-0 flex-1 space-y-1">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span className="px-1.5 py-0.5 rounded bg-blue-500/20 text-blue-200 border border-blue-500/40 font-mono text-[10px] font-bold">
                                {item.pattern_grade}级
                              </span>
                              <span className="font-bold text-sm text-slate-100">{item.name}</span>
                              <span className="font-mono text-[11px] text-slate-400">{item.ts_code.split('.')[0]}</span>
                              {sub && (
                                <span className={`text-[10px] px-1.5 py-0.5 rounded border ${sub.cls}`}>{sub.label}</span>
                              )}
                              {item.is_live_surge && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-red-500/25 text-red-200 border border-red-400/50 font-semibold">
                                  🚀 {item.is_live_zt ? '反包涨停' : '放量反包'}
                                </span>
                              )}
                              {item.status === 'breakout' && !item.is_live_surge && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-200 border border-amber-500/45 font-semibold">
                                  🎉 已涨停兑现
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
                              {item.ma5_trend_tag && (
                                <span
                                  title={item.ma5_trend_tip || '2026全周期实证MA5趋势信号'}
                                  className={`text-[10px] px-1.5 py-0.5 rounded border font-semibold ${
                                    item.ma5_trend_level === 'danger'
                                      ? 'bg-red-500/25 text-red-200 border-red-400/60'
                                      : 'bg-teal-500/20 text-teal-200 border-teal-400/45'
                                  }`}
                                >
                                  {item.ma5_trend_tag}
                                </span>
                              )}
                              <span className="text-[10px] px-1.5 py-0.5 rounded bg-terminal-bg text-slate-300 border border-terminal-border font-mono">
                                回调日 {item.latest_normal_date.slice(5)}
                              </span>
                            </div>

                            <div className="flex items-center gap-2.5 text-[11px] font-mono text-slate-400 flex-wrap">
                              <span>
                                触发价 {item.trigger_close?.toFixed(2)} → 累计{' '}
                                <b className={pctColorClass(item.gain_since_trigger)}>{fmtPct(item.gain_since_trigger)}</b>
                              </span>
                              <span>·</span>
                              <span>缩 {item.shrink_pct}%</span>
                              <span>·</span>
                              <span>末涨停 {item.last_zt_date.slice(5)}</span>
                            </div>

                            {(item.zt_max_seal_amount != null || item.zt_seal_amount != null) && (
                              <div className="flex items-center gap-2 text-[10px] font-mono text-slate-400 flex-wrap">
                                {item.zt_quality_tag && (
                                  <span className="px-1 rounded border bg-terminal-bg text-slate-300 border-terminal-border font-sans">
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

                          <div className="w-24 shrink-0 space-y-1">
                            <div className="flex items-center justify-between text-[10px] font-mono">
                              <span className="text-slate-400">有效期</span>
                              <b
                                className={
                                  item.days_remaining <= 1
                                    ? 'text-red-400'
                                    : item.days_remaining <= 2
                                    ? 'text-amber-300'
                                    : 'text-blue-300'
                                }
                              >
                                剩{item.days_remaining}日
                              </b>
                            </div>
                            <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                              <div
                                className={`h-full ${
                                  item.days_remaining <= 1
                                    ? 'bg-red-500'
                                    : item.days_remaining <= 2
                                    ? 'bg-amber-400'
                                    : 'bg-blue-400'
                                }`}
                                style={{ width: `${remRatio}%` }}
                              />
                            </div>
                          </div>

                          <div className="flex items-center gap-2 shrink-0">
                            <div className="text-right font-mono tabular-nums">
                              <div className="text-sm font-bold text-slate-100">{item.current_price?.toFixed(2) ?? '--'}</div>
                              <div className={`text-xs font-semibold ${pctColorClass(item.current_pct_chg)}`}>
                                {fmtPct(item.current_pct_chg)}
                              </div>
                            </div>
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                handleAction('remove_ssn', item.ts_code, item.name);
                              }}
                              className="p-1.5 rounded text-slate-500 hover:text-red-400 hover:bg-red-500/10 transition"
                              title="手动移出 SSN"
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

          {/* Right 5 Cols: Live K-Line & 8-Cell Anatomy Inspector */}
          <div className="xl:col-span-5 rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-2.5 sticky top-2">
            {!previewCode ? (
              <div className="py-24 text-center text-xs text-slate-500">点击左侧任意标的，即时预览其日 K 缩量回调结构</div>
            ) : (
              <>
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="font-bold text-base text-slate-100 truncate">
                      {previewBundle?.stock.name || activePreviewNormal?.name || activePreviewSsn?.name || previewCode}
                    </span>
                    <span className="font-mono text-xs text-slate-400">{previewCode}</span>
                    {(activePreviewNormal?.subtype_label || activePreviewSsn?.subtype_label) && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-200 border border-emerald-500/35">
                        {activePreviewNormal?.subtype_label || activePreviewSsn?.subtype_label}
                      </span>
                    )}
                  </div>
                  <button
                    onClick={() =>
                      onOpenStock(
                        previewCode,
                        activeSubTab === 'normal' ? normalQueue : ssnQueue,
                        activeSubTab === 'normal' ? 'Normal 缩量回调' : 'SSN 回调追踪池',
                      )
                    }
                    className="px-2.5 py-1 rounded-md bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/40 text-xs font-medium inline-flex items-center gap-1"
                  >
                    进入完整看图台 <ArrowUpRight className="w-3.5 h-3.5" />
                  </button>
                </div>

                {(activePreviewNormal || activePreviewSsn) &&
                  (() => {
                    const ap = activePreviewNormal || activePreviewSsn!;
                    return (
                      <div className="space-y-1.5">
                        <div className="grid grid-cols-4 gap-2 text-[11px] font-mono">
                          <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                            <div className="text-[10px] text-slate-500">回调实体</div>
                            <div className="text-sm font-bold text-amber-300">{(ap.body_pct ?? 0).toFixed(2)}%</div>
                          </div>
                          <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                            <div className="text-[10px] text-slate-500">缩量比(vs峰)</div>
                            <div className="text-sm font-bold text-emerald-300">{(ap.shrink_pct ?? 0).toFixed(1)}%</div>
                          </div>
                          <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                            <div className="text-[10px] text-slate-500">支撑结构</div>
                            <div className="text-xs font-bold text-cyan-300 mt-0.5 truncate">{ap.pos_tag || '--'}</div>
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
                            <div className="text-xs font-bold text-red-300 mt-0.5">{fmtSealWan(ap.zt_max_seal_amount)}</div>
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
                            <div className="text-xs font-bold text-slate-200 mt-0.5">{fmtSealWan(ap.zt_turnover_wan)}</div>
                          </div>
                          <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                            <div className="text-[10px] text-slate-500">涨停板上成交</div>
                            <div className="text-xs font-bold text-cyan-300 mt-0.5">
                              {fmtSealWan(ap.zt_board_turnover_wan)}
                              {ap.zt_board_turnover_pct != null && (
                                <span className="ml-1 text-[10px] text-slate-400">{ap.zt_board_turnover_pct.toFixed(0)}%</span>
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

      {/* TAB 3: Audit Log */}
      {activeSubTab === 'audit' && (
        <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
          <div className="px-4 py-2.5 border-b border-terminal-border flex items-center justify-between text-xs">
            <span className="font-semibold text-slate-100">Normal ↔ SSN 自动流转、反包爆发与超期淘汰审计日志</span>
            <span className="text-slate-400">最近 60 条</span>
          </div>
          <div className="overflow-x-auto max-h-[calc(100vh-290px)] overflow-y-auto">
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
                      暂无 Normal / SSN 流转记录
                    </td>
                  </tr>
                ) : (
                  state!.audit_log.map((log) => {
                    const badgeMap: Record<string, { label: string; cls: string }> = {
                      enter_normal: { label: '入 Normal', cls: 'bg-emerald-500/20 text-emerald-200 border-emerald-500/40' },
                      move_to_ssn: { label: '迁入 SSN', cls: 'bg-blue-500/20 text-blue-200 border-blue-500/40' },
                      manual_move_ssn: { label: '手动→SSN', cls: 'bg-blue-500/15 text-blue-300 border-blue-500/35' },
                      breakout_ssn: { label: '🎉 反包涨停', cls: 'bg-red-500/25 text-red-200 border-red-400/50' },
                      remove_ssn_expired: { label: '超期淘汰', cls: 'bg-slate-800 text-slate-300 border-slate-600' },
                      remove_ssn_breakdown: { label: '破位淘汰', cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40' },
                      manual_remove_ssn: { label: '手动移出', cls: 'bg-slate-800 text-slate-400 border-slate-700' },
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
                          <span className={`text-[10px] px-1.5 py-0.5 rounded border font-medium ${b.cls}`}>{b.label}</span>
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

      {/* TAB 4: Subtype Historical Backtest */}
      {activeSubTab === 'backtest' && (
        <div className="space-y-3">
          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2">
              <TrendingUp className="w-4 h-4 text-emerald-400" />
              <span className="font-semibold text-slate-100">Normal 缩量回调 4 大子型历史实战统计</span>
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
                      ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45 font-bold'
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
              正在按当前参数回溯计算 4 大子型次日与 3 日收益...
            </div>
          ) : btData ? (
            <>
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
                {[
                  { title: '🔥 仅 S 级核心精选', m: btData.metrics.s_grade, accent: 'border-amber-500/50' },
                  { title: '🌿 S+A 级默认主池', m: btData.metrics.sa_grade, accent: 'border-emerald-500/50' },
                  { title: '🔥 N1 首阴急缩', m: btData.metrics.N1, accent: 'border-red-500/45' },
                  { title: '⚡ N2 探底 / 假阴真阳', m: btData.metrics.N2, accent: 'border-amber-500/35' },
                  { title: '📐 N3 阶梯回踩均线', m: btData.metrics.N3, accent: 'border-cyan-500/35' },
                  { title: '🌱 N4 横盘 / 企稳小阳', m: btData.metrics.N4, accent: 'border-terminal-border' },
                ].map(({ title, m, accent }) => (
                  <div key={title} className={`rounded-xl bg-terminal-surface border ${accent} p-3.5 space-y-2`}>
                    <div className="flex items-center justify-between">
                      <span className="text-sm font-bold text-slate-100">{title}</span>
                      <span className="font-mono text-xs text-slate-400">{m.count} 次</span>
                    </div>
                    <div className="grid grid-cols-4 gap-1.5 font-mono tabular-nums text-xs">
                      <div className="rounded bg-terminal-bg p-1.5">
                        <div className="text-[9px] text-slate-500">次日胜率</div>
                        <div className="text-sm font-bold text-red-400">{m.win_1d_pct}%</div>
                      </div>
                      <div className="rounded bg-terminal-bg p-1.5">
                        <div className="text-[9px] text-slate-500">次日均收</div>
                        <div className={`text-sm font-bold ${pctColorClass(m.avg_1d_close)}`}>{fmtPct(m.avg_1d_close, 1)}</div>
                      </div>
                      <div className="rounded bg-terminal-bg p-1.5">
                        <div className="text-[9px] text-slate-500">3日最高</div>
                        <div className={`text-sm font-bold ${pctColorClass(m.avg_3d_max)}`}>{fmtPct(m.avg_3d_max, 1)}</div>
                      </div>
                      <div className="rounded bg-terminal-bg p-1.5">
                        <div className="text-[9px] text-slate-500">3日再板</div>
                        <div className="text-sm font-bold text-amber-300">{m.zt_3d_rate}%</div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
                <div className="px-4 py-2 border-b border-terminal-border text-xs font-semibold text-slate-200">
                  近期历史命中案例明细（点任意行进看图台验证走势）
                </div>
                <div className="overflow-x-auto max-h-[420px] overflow-y-auto">
                  <table className="w-full text-xs font-mono tabular-nums">
                    <thead className="bg-terminal-bg text-slate-400 border-b border-terminal-border sticky top-0">
                      <tr>
                        <th className="py-2 px-3 text-left">信号日</th>
                        <th className="py-2 px-3 text-left">标的</th>
                        <th className="py-2 px-2 text-center">级别/子型</th>
                        <th className="py-2 px-2 text-right">缩量/封板</th>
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
                                badge: `${x.trade_date.slice(5)} ${x.subtype_code}`,
                                pct_chg: x.ret_3d_max,
                              })),
                              'Normal 历史回测案例',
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
                            <span className="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-200 font-bold">
                              {s.pattern_grade} · {s.subtype_code}
                            </span>
                          </td>
                          <td className="py-2 px-2 text-right text-slate-300">
                            {s.shrink_pct}% {s.zt_quality_tag ? `· ${s.zt_quality_tag}` : ''}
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
    </div>
  );
};
