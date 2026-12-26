import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpRight,
  Flame,
  Layers,
  Radio,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Zap,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  D1AuctionItem,
  D1AuctionScanResponse,
  QueueItem,
  StockChartBundle,
} from '../types/market';
import { fmtPct, fmtSealWan, pctColorClass } from '../utils/format';
import { KlineChartCanvas } from './KlineChartCanvas';

interface AuctionMonitorPanelProps {
  tradeDate: string;
  onOpenStock: (tsCode: string, queue: QueueItem[], title: string) => void;
  onOpenConcept?: (conceptName: string) => void;
  onSendToRadar?: (title: string, codes: string[]) => void;
  onCountUpdate?: (igniteTotal: number, nuclearTotal: number) => void;
}

const LEVEL_BADGE_STYLE: Record<string, string> = {
  ignite: 'bg-amber-500/20 text-amber-200 border-amber-500/50',
  good: 'bg-emerald-500/18 text-emerald-200 border-emerald-500/45',
  warn: 'bg-orange-500/18 text-orange-200 border-orange-500/45',
  danger: 'bg-red-500/20 text-red-200 border-red-500/50',
  neutral: 'bg-slate-800/80 text-slate-300 border-slate-600/70',
};

function fmtAmtWan(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '--';
  if (Math.abs(v) >= 10000) return `${(v / 10000).toFixed(2)}亿`;
  return `${Math.round(v)}万`;
}

export const AuctionMonitorPanel: React.FC<AuctionMonitorPanelProps> = ({
  tradeDate,
  onOpenStock,
  onOpenConcept,
  onSendToRadar,
  onCountUpdate,
}) => {
  const [data, setData] = useState<D1AuctionScanResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [include20cm, setInclude20cm] = useState(false);

  // Multi-axis filters
  const [signalFilter, setSignalFilter] = useState<'all' | 'gold' | 'yizi' | 'sweet' | 'danger'>('all');
  const [boardFilter, setBoardFilter] = useState<'all' | '1B' | '2B' | '3B+'>('all');
  const [heightFilter, setHeightFilter] = useState<'all' | 'low_mid' | 'high'>('all');
  const [sealFilter, setSealFilter] = useState<'all' | 'turnover' | 'yizi'>('all');
  const [tierKeyFilter, setTierKeyFilter] = useState<string>('');
  const [industryFilter, setIndustryFilter] = useState<string>('');
  const [searchKw, setSearchKw] = useState('');

  // Quick K-line preview
  const [previewCode, setPreviewCode] = useState('');
  const [previewBundle, setPreviewBundle] = useState<StockChartBundle | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  const onCountUpdateRef = React.useRef(onCountUpdate);
  onCountUpdateRef.current = onCountUpdate;

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getD1AuctionScan({
        tradeDate: tradeDate || undefined,
        include20cm,
        includeContext: true,
      });
      setData(res);
      const th = res.thermometer;
      const pbIgnite = res.context?.summary?.pullback_ignite_count ?? 0;
      onCountUpdateRef.current?.(
        (th.golden_lock_cnt || 0) + (th.high_strong_cnt || 0) + pbIgnite,
        (th.nuclear_cnt || 0) + (th.high_bleed_cnt || 0),
      );
      if (res.items.length > 0) {
        setPreviewCode((prev) => (prev && res.items.some((x) => x.ts_code === prev) ? prev : res.items[0].ts_code));
      } else {
        setPreviewCode('');
      }
    } catch (err) {
      console.error('Failed to load D+1 auction scan', err);
    } finally {
      setLoading(false);
    }
  }, [tradeDate, include20cm]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    if (!previewCode) {
      setPreviewBundle(null);
      return;
    }
    let alive = true;
    setPreviewLoading(true);
    api
      .getKline(previewCode, 'qfq', tradeDate || null, 90, 'daily')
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
  }, [previewCode, tradeDate]);

  const filteredItems = useMemo(() => {
    let list = [...(data?.items || [])];
    if (tierKeyFilter) {
      if (tierKeyFilter === '1B_turnover') {
        list = list.filter((x) => !x.ref_only && x.board_tier === '1B' && x.height_tier === 'low_mid' && !x.is_yizi_prev);
      } else if (tierKeyFilter === '1B_yizi') {
        list = list.filter((x) => !x.ref_only && x.board_tier === '1B' && x.height_tier === 'low_mid' && x.is_yizi_prev);
      } else if (tierKeyFilter === '2B_low_mid') {
        list = list.filter((x) => !x.ref_only && x.board_tier === '2B' && x.height_tier === 'low_mid');
      } else if (tierKeyFilter === '3B_plus') {
        list = list.filter((x) => !x.ref_only && x.board_tier === '3B+');
      } else if (tierKeyFilter === 'high_60d') {
        list = list.filter((x) => !x.ref_only && x.board_tier !== '3B+' && x.height_tier === 'high');
      }
    }
    if (signalFilter === 'gold') {
      list = list.filter((x) => x.auction_tag === '✨黄金锁仓接力' || x.auction_tag === '👑高位承接转强');
    } else if (signalFilter === 'yizi') {
      list = list.filter((x) => x.auction_tag === '🔒一字顶死');
    } else if (signalFilter === 'sweet') {
      list = list.filter((x) => x.auction_tag === '🔥温和放量冲板' || x.auction_tag === '⚡缩量强高开');
    } else if (signalFilter === 'danger') {
      list = list.filter((x) => x.auction_level === 'danger');
    }
    if (boardFilter !== 'all') list = list.filter((x) => x.board_tier === boardFilter);
    if (heightFilter !== 'all') list = list.filter((x) => x.height_tier === heightFilter);
    if (sealFilter !== 'all') list = list.filter((x) => x.seal_tier === sealFilter);
    if (industryFilter) list = list.filter((x) => x.industry === industryFilter);

    const kw = searchKw.trim().toLowerCase();
    if (kw) {
      list = list.filter(
        (x) =>
          x.name.toLowerCase().includes(kw) ||
          x.ts_code.toLowerCase().includes(kw) ||
          (x.industry || '').toLowerCase().includes(kw) ||
          (x.reason || '').toLowerCase().includes(kw) ||
          (x.auction_tag || '').toLowerCase().includes(kw),
      );
    }
    return list;
  }, [data?.items, tierKeyFilter, signalFilter, boardFilter, heightFilter, sealFilter, industryFilter, searchKw]);

  const queue: QueueItem[] = useMemo(
    () =>
      filteredItems.map((x) => ({
        ts_code: x.ts_code,
        name: x.name,
        badge: `${x.prev_lb}B · ${x.auction_tag || '竞价'}`,
        pct_chg: x.cur_pct_chg ?? x.open_pct ?? undefined,
      })),
    [filteredItems],
  );

  const previewItem: D1AuctionItem | null = useMemo(
    () => (data?.items || []).find((x) => x.ts_code === previewCode) || null,
    [data?.items, previewCode],
  );

  const hasActiveFilter = Boolean(
    tierKeyFilter ||
      signalFilter !== 'all' ||
      boardFilter !== 'all' ||
      heightFilter !== 'all' ||
      sealFilter !== 'all' ||
      industryFilter ||
      searchKw.trim(),
  );

  const resetFilters = () => {
    setTierKeyFilter('');
    setSignalFilter('all');
    setBoardFilter('all');
    setHeightFilter('all');
    setSealFilter('all');
    setIndustryFilter('');
    setSearchKw('');
  };

  const th = data?.thermometer;
  const holdings = data?.context?.holdings || [];
  const pbIgnites = data?.context?.pullback_ignites || [];
  const pbAlerts = data?.context?.pullback_alerts || [];

  const handleOpenContextStock = (tsCode: string, name: string, tag: string) => {
    onOpenStock(tsCode, [{ ts_code: tsCode, name, badge: tag }], `09:25 竞价体检 · ${name}`);
  };

  return (
    <div className="space-y-3">
      {/* Top Header & Thermometer */}
      <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-1">
            <div className="flex items-center gap-2 flex-wrap">
              <h2 className="text-base font-bold text-slate-100 flex items-center gap-2">
                <Zap className="w-5 h-5 text-cyan-400" />
                09:25 集合竞价监控台 · 昨涨停 D+1 分层 + 持仓/回调点火
              </h2>
              {th && (
                <span
                  className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-semibold border ${
                    LEVEL_BADGE_STYLE[th.sentiment_level] || LEVEL_BADGE_STYLE.neutral
                  }`}
                >
                  {th.sentiment_verdict}
                </span>
              )}
              {data && (
                <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-terminal-bg border border-terminal-border text-slate-400">
                  竞价日 <b className="text-cyan-300">{data.trade_date}</b> ← 昨涨停{' '}
                  <b className="text-slate-200">{data.prev_trade_date || '--'}</b>
                </span>
              )}
            </div>
            <p className="text-xs text-slate-400">
              基于 2026 全年 25,202 条精确竞价实证：低中位换手 1~2 板（甜点 <b className="text-emerald-300">3~10%</b> /
              黄金锁仓 <b className="text-amber-300">+2~5%×&lt;3%</b> / 核雷 <b className="text-red-300">≥10%</b>）·
              一字/T字板阈值 <b className="text-fuchsia-300">×3</b> · 高位(60日≥60%)/3板+{' '}
              <b className="text-cyan-300">逻辑反转（≥5%强承接 / &lt;2%失血）</b>
            </p>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            <label className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-terminal-bg border border-terminal-border text-xs text-slate-300 cursor-pointer hover:border-slate-500">
              <input
                type="checkbox"
                checked={include20cm}
                onChange={(e) => setInclude20cm(e.target.checked)}
              />
              含 20cm 参考
            </label>
            {onSendToRadar && filteredItems.length > 0 && (
              <button
                onClick={() =>
                  onSendToRadar(
                    `09:25 竞价筛选 (${filteredItems.length})`,
                    filteredItems.slice(0, 20).map((x) => x.ts_code),
                  )
                }
                className="px-2.5 py-1.5 rounded-lg text-xs font-medium bg-emerald-500/15 text-emerald-200 border border-emerald-500/40 hover:bg-emerald-500/25 inline-flex items-center gap-1.5 transition"
              >
                <Radio className="w-3.5 h-3.5" />
                推入盘中雷达 ({Math.min(20, filteredItems.length)})
              </button>
            )}
            <button
              onClick={loadData}
              disabled={loading}
              className="px-3 py-1.5 rounded-lg text-xs font-medium bg-cyan-500/15 text-cyan-200 border border-cyan-500/45 hover:bg-cyan-500/25 inline-flex items-center gap-1.5 transition disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
              {loading ? '扫描中...' : '刷新竞价'}
            </button>
          </div>
        </div>

        {/* 6-KPI Thermometer Strip */}
        {th && (
          <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-2.5">
            <div className="rounded-lg bg-terminal-bg/90 border border-terminal-border/80 px-3 py-2">
              <div className="text-[11px] text-slate-400">昨 10cm(≥30亿) 池</div>
              <div className="text-lg font-bold font-mono text-slate-100 mt-0.5">
                {th.checked_cnt}
                <span className="text-xs font-normal text-slate-500"> / {th.total_10cm}</span>
              </div>
              <div className="text-[10px] text-slate-500">
                已排除 &lt;30亿 {th.excluded_small_cap} · 科创北交 {th.excluded_star_bse}
              </div>
            </div>

            <div className="rounded-lg bg-terminal-bg/90 border border-terminal-border/80 px-3 py-2">
              <div className="text-[11px] text-slate-400">竞价均开 / 红开率</div>
              <div className={`text-lg font-bold font-mono mt-0.5 ${pctColorClass(th.avg_open_pct ?? 0)}`}>
                {th.avg_open_pct !== null ? fmtPct(th.avg_open_pct) : '--'}
                <span className="text-xs font-normal text-slate-400 ml-1.5">
                  红 {th.red_open_rate !== null ? `${th.red_open_rate}%` : '--'}
                </span>
              </div>
              <div className="text-[10px] text-slate-500">
                中位数 {th.median_open_pct !== null ? fmtPct(th.median_open_pct) : '--'}
              </div>
            </div>

            <button
              onClick={() => setSignalFilter((v) => (v === 'gold' ? 'all' : 'gold'))}
              className={`text-left rounded-lg border px-3 py-2 transition ${
                signalFilter === 'gold'
                  ? 'bg-amber-500/20 border-amber-400/70'
                  : 'bg-terminal-bg/90 border-terminal-border/80 hover:border-amber-500/40'
              }`}
            >
              <div className="text-[11px] text-amber-300">✨ 黄金接力 / 👑 高标承接</div>
              <div className="text-lg font-bold font-mono text-amber-200 mt-0.5">
                {th.golden_lock_cnt + th.high_strong_cnt}
                <span className="text-xs font-normal text-slate-400 ml-1.5">
                  黄金{th.golden_lock_cnt} · 高标{th.high_strong_cnt}
                </span>
              </div>
              <div className="text-[10px] text-slate-500">温和放量甜点 +{th.sweet_cnt} 只</div>
            </button>

            <button
              onClick={() => setSignalFilter((v) => (v === 'yizi' ? 'all' : 'yizi'))}
              className={`text-left rounded-lg border px-3 py-2 transition ${
                signalFilter === 'yizi'
                  ? 'bg-fuchsia-500/20 border-fuchsia-400/70'
                  : 'bg-terminal-bg/90 border-terminal-border/80 hover:border-fuchsia-500/40'
              }`}
            >
              <div className="text-[11px] text-fuchsia-300">🔒 一字顶死风向标</div>
              <div className="text-lg font-bold font-mono text-fuchsia-200 mt-0.5">{th.yizi_lock_cnt}</div>
              <div className="text-[10px] text-slate-500">点击查看领涨题材锚定</div>
            </button>

            <button
              onClick={() => setSignalFilter((v) => (v === 'danger' ? 'all' : 'danger'))}
              className={`text-left rounded-lg border px-3 py-2 transition ${
                signalFilter === 'danger'
                  ? 'bg-red-500/20 border-red-400/70'
                  : 'bg-terminal-bg/90 border-terminal-border/80 hover:border-red-500/40'
              }`}
            >
              <div className="text-[11px] text-red-300">💣 天量核雷 / ❄️ 高标失血</div>
              <div className="text-lg font-bold font-mono text-red-300 mt-0.5">
                {th.nuclear_cnt + th.high_bleed_cnt}
                <span className="text-xs font-normal text-red-400/80 ml-1.5">
                  {th.danger_rate !== null ? `${th.danger_rate}%` : '--'}
                </span>
              </div>
              <div className="text-[10px] text-slate-500">
                核雷{th.nuclear_cnt} · 失血/核杀{th.high_bleed_cnt}
              </div>
            </button>

            <div className="rounded-lg bg-terminal-bg/90 border border-terminal-border/80 px-3 py-2">
              <div className="text-[11px] text-slate-400">当日连板晋级追踪</div>
              <div className="text-lg font-bold font-mono text-emerald-300 mt-0.5">
                {th.promoted_cnt !== null ? `${th.promoted_cnt} 只` : '竞价中'}
                {th.promotion_rate !== null && (
                  <span className="text-xs font-normal text-slate-400 ml-1.5">{th.promotion_rate}%</span>
                )}
              </div>
              <div className="text-[10px] text-slate-500">
                {data?.has_outcome ? '含实盘/收盘开→收验真' : '09:30 开盘后自动跟踪'}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Section A & B: Active Holdings & SSP/SSN Morning Context */}
      {(holdings.length > 0 || pbIgnites.length > 0 || pbAlerts.length > 0) && (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          {/* Active Holdings 09:25 Decision Card */}
          <div className="xl:col-span-5 rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-slate-100 flex items-center gap-1.5">
                <ShieldCheck className="w-4 h-4 text-emerald-400" />
                实盘持仓 09:25 留卖指令 ({holdings.length})
              </span>
              <span className="text-[10px] text-slate-500">防 0~+1.5% 放量滞涨陷阱 · 忌低开带量地板割</span>
            </div>
            {holdings.length === 0 ? (
              <div className="text-xs text-slate-500 py-2">当前无在途实盘持仓</div>
            ) : (
              <div className="space-y-1.5">
                {holdings.map((h) => (
                  <div
                    key={h.ts_code}
                    onClick={() => handleOpenContextStock(h.ts_code, h.name, h.auction_tag)}
                    className="rounded-lg bg-terminal-bg/90 border border-terminal-border/80 hover:border-cyan-500/45 p-2.5 cursor-pointer transition space-y-1"
                  >
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <div className="flex items-center gap-2">
                        <span className="font-bold text-slate-100 text-xs">{h.name}</span>
                        <span className="font-mono text-[10px] text-slate-500">{h.ts_code}</span>
                        <span
                          className={`text-[10px] px-1.5 py-0.5 rounded border font-semibold ${
                            LEVEL_BADGE_STYLE[h.auction_level] || LEVEL_BADGE_STYLE.neutral
                          }`}
                        >
                          {h.auction_tag || '待量'}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 font-mono text-xs">
                        <span className={pctColorClass(h.open_pct ?? 0)}>
                          开 {h.open_pct !== null ? fmtPct(h.open_pct) : '--'}
                        </span>
                        <span className="text-slate-400">竞昨 {h.auc_ratio_pct ?? '--'}%</span>
                        <span className="text-cyan-300">{h.auc_mult !== null ? `${h.auc_mult}x` : '--'}</span>
                        {h.open_pnl_pct !== null && (
                          <span className={`text-[10px] ${pctColorClass(h.open_pnl_pct)}`}>
                            浮盈 {fmtPct(h.open_pnl_pct)}
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="text-[11px] text-slate-300 leading-snug">{h.auction_action}</div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* SSP / SSN Morning Pullback Ignites & Alerts */}
          <div className="xl:col-span-7 rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-2">
            <div className="flex items-center justify-between flex-wrap gap-2">
              <span className="text-xs font-bold text-slate-100 flex items-center gap-1.5">
                <Flame className="w-4 h-4 text-amber-400" />
                活跃 SSP / SSN 早盘反包点火 ({pbIgnites.length}) &amp; 滞涨出货排雷 ({pbAlerts.length})
              </span>
              <span className="text-[10px] text-slate-500">点击卡片直达 K 线/分时</span>
            </div>

            {pbIgnites.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {pbIgnites.slice(0, 8).map((p) => (
                  <button
                    key={`${p.pool}-${p.ts_code}`}
                    onClick={() => handleOpenContextStock(p.ts_code, p.name, `${p.pool} ${p.auction_tag}`)}
                    title={p.auction_action}
                    className="px-2 py-1 rounded-lg bg-amber-500/12 border border-amber-500/40 hover:bg-amber-500/20 text-left transition inline-flex items-center gap-1.5 text-[11px]"
                  >
                    <span className="px-1 rounded bg-terminal-bg text-[9px] font-mono text-amber-300">{p.pool}</span>
                    <span className="font-semibold text-slate-100">{p.name}</span>
                    {p.days_since_zt !== null && (
                      <span className="text-[10px] font-mono text-slate-400">D+{p.days_since_zt}</span>
                    )}
                    <span className={`font-mono ${pctColorClass(p.open_pct ?? 0)}`}>
                      {p.open_pct !== null ? fmtPct(p.open_pct) : '--'}
                    </span>
                    <span className="font-mono text-[10px] text-cyan-300">
                      {p.auc_ratio_pct !== null ? `${p.auc_ratio_pct}%` : ''}
                      {p.auc_mult !== null ? `/${p.auc_mult}x` : ''}
                    </span>
                    <span className="text-amber-200 font-medium">{p.auction_tag}</span>
                  </button>
                ))}
              </div>
            )}

            {pbAlerts.length > 0 && (
              <div className="flex flex-wrap gap-1.5 pt-1 border-t border-terminal-border/60">
                {pbAlerts.slice(0, 8).map((p) => (
                  <button
                    key={`al-${p.pool}-${p.ts_code}`}
                    onClick={() => handleOpenContextStock(p.ts_code, p.name, `${p.pool} ${p.auction_tag}`)}
                    title={p.auction_action}
                    className="px-2 py-1 rounded-lg bg-red-500/10 border border-red-500/35 hover:bg-red-500/20 text-left transition inline-flex items-center gap-1.5 text-[11px]"
                  >
                    <span className="px-1 rounded bg-terminal-bg text-[9px] font-mono text-slate-400">{p.pool}</span>
                    <span className="font-medium text-slate-200">{p.name}</span>
                    <span className={`font-mono ${pctColorClass(p.open_pct ?? 0)}`}>
                      {p.open_pct !== null ? fmtPct(p.open_pct) : '--'}
                    </span>
                    <span className="font-mono text-[10px] text-red-300">
                      {p.auc_mult !== null ? `${p.auc_mult}x` : `${p.auc_ratio_pct ?? '--'}%`}
                    </span>
                    <span className="text-red-300">{p.auction_tag}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Section C: 5-Tier Stratified Matrix & Sector Auction Strength Rank */}
      {data && (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          {/* 5-Tier Matrix */}
          <div className="xl:col-span-7 rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-slate-100 flex items-center gap-1.5">
                <Layers className="w-4 h-4 text-cyan-400" />
                分板数 × 分高度 × 分一字/换手 5 档分层矩阵（点击行一键过滤下表）
              </span>
              {tierKeyFilter && (
                <button
                  onClick={() => setTierKeyFilter('')}
                  className="text-[11px] text-cyan-300 hover:underline"
                >
                  清除分层筛选
                </button>
              )}
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-[11px] text-slate-500 border-b border-terminal-border/80">
                    <th className="text-left py-1.5 pr-2 font-medium">分层与差异化竞昨比阈值</th>
                    <th className="text-right py-1.5 px-2 font-medium">家数</th>
                    <th className="text-right py-1.5 px-2 font-medium">均开</th>
                    <th className="text-right py-1.5 px-2 font-medium">均竞昨</th>
                    <th className="text-right py-1.5 px-2 font-medium">强承接</th>
                    <th className="text-right py-1.5 px-2 font-medium">核雷/失血</th>
                    {data.has_outcome && <th className="text-right py-1.5 pl-2 font-medium">晋级率</th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-terminal-border/50">
                  {data.tier_matrix.map((row) => {
                    const active = tierKeyFilter === row.key;
                    return (
                      <tr
                        key={row.key}
                        onClick={() => setTierKeyFilter((prev) => (prev === row.key ? '' : row.key))}
                        className={`cursor-pointer transition ${
                          active ? 'bg-cyan-500/15' : 'hover:bg-terminal-hover/60'
                        }`}
                      >
                        <td className="py-1.5 pr-2">
                          <div className="font-semibold text-slate-100">{row.label}</div>
                          <div className="text-[10px] text-slate-500">{row.rule_tip}</div>
                        </td>
                        <td className="py-1.5 px-2 text-right font-mono text-slate-200">{row.count}</td>
                        <td className={`py-1.5 px-2 text-right font-mono ${pctColorClass(row.avg_open_pct ?? 0)}`}>
                          {row.avg_open_pct !== null ? fmtPct(row.avg_open_pct) : '--'}
                        </td>
                        <td className="py-1.5 px-2 text-right font-mono text-slate-300">
                          {row.avg_auc_ratio !== null ? `${row.avg_auc_ratio}%` : '--'}
                        </td>
                        <td className="py-1.5 px-2 text-right font-mono text-amber-300">
                          {row.golden_cnt + row.good_cnt}
                        </td>
                        <td className="py-1.5 px-2 text-right font-mono text-red-400">{row.danger_cnt}</td>
                        {data.has_outcome && (
                          <td className="py-1.5 pl-2 text-right font-mono text-emerald-300">
                            {row.promotion_rate !== null ? `${row.promoted_cnt}/${row.count} (${row.promotion_rate}%)` : '--'}
                          </td>
                        )}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {/* Sector Auction Strength Rank */}
          <div className="xl:col-span-5 rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-slate-100 flex items-center gap-1.5">
                <Sparkles className="w-4 h-4 text-amber-400" />
                09:25 板块竞价强弱榜（点击过滤板块）
              </span>
              {industryFilter && (
                <button
                  onClick={() => setIndustryFilter('')}
                  className="text-[11px] text-amber-300 hover:underline"
                >
                  清除: {industryFilter}
                </button>
              )}
            </div>
            <div className="space-y-1.5 max-h-[215px] overflow-y-auto pr-1">
              {data.sector_auction_rank.slice(0, 8).map((sec) => {
                const active = industryFilter === sec.industry;
                return (
                  <div
                    key={sec.industry}
                    onClick={() => setIndustryFilter((prev) => (prev === sec.industry ? '' : sec.industry))}
                    className={`rounded-lg border px-2.5 py-1.5 cursor-pointer transition ${
                      active
                        ? 'bg-amber-500/18 border-amber-400/60'
                        : 'bg-terminal-bg/85 border-terminal-border/70 hover:border-slate-500'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="font-bold text-slate-100 truncate">{sec.industry}</span>
                        <span className="text-[10px] font-mono text-slate-400">{sec.count}只</span>
                        {sec.strong_cnt > 0 && (
                          <span className="text-[10px] px-1 rounded bg-amber-500/20 text-amber-200 font-mono">
                            强{sec.strong_cnt}
                          </span>
                        )}
                        {sec.nuclear_cnt > 0 && (
                          <span className="text-[10px] px-1 rounded bg-red-500/20 text-red-300 font-mono">
                            雷{sec.nuclear_cnt}
                          </span>
                        )}
                      </div>
                      <span className={`font-mono font-semibold ${pctColorClass(sec.avg_open_pct ?? 0)}`}>
                        均开 {sec.avg_open_pct !== null ? fmtPct(sec.avg_open_pct) : '--'}
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5 mt-1">
                      {sec.leaders.map((l) => (
                        <span
                          key={l.ts_code}
                          className="text-[10px] px-1.5 py-0.5 rounded bg-terminal-surface border border-terminal-border/70 text-slate-300 font-mono"
                        >
                          {l.name}({l.prev_lb}B){' '}
                          <span className={pctColorClass(l.open_pct ?? 0)}>
                            {l.open_pct !== null ? fmtPct(l.open_pct, 1) : '--'}
                          </span>
                        </span>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}

      {/* Section D: Main Filter Bar + Stratified D+1 Auction Table + Quick K-Line Preview */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
        <div className="xl:col-span-8 rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-2.5">
          {/* Multi-Axis Filter Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              {/* Signal Filter */}
              {(
                [
                  ['all', '全部'],
                  ['gold', '✨黄金/👑强承接'],
                  ['yizi', '🔒一字顶死'],
                  ['sweet', '🔥温和甜点'],
                  ['danger', '💣核雷/❄️失血'],
                ] as const
              ).map(([k, lbl]) => (
                <button
                  key={k}
                  onClick={() => setSignalFilter(k)}
                  className={`px-2 py-1 rounded-md border transition ${
                    signalFilter === k
                      ? 'bg-cyan-500/20 text-cyan-200 border-cyan-400/60 font-semibold'
                      : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-slate-200'
                  }`}
                >
                  {lbl}
                </button>
              ))}

              <span className="text-slate-700">|</span>

              {/* Board Tier */}
              {(['all', '1B', '2B', '3B+'] as const).map((b) => (
                <button
                  key={b}
                  onClick={() => setBoardFilter(b)}
                  className={`px-2 py-1 rounded-md border font-mono transition ${
                    boardFilter === b
                      ? 'bg-amber-500/20 text-amber-200 border-amber-400/60 font-semibold'
                      : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-slate-200'
                  }`}
                >
                  {b === 'all' ? '全板' : b}
                </button>
              ))}

              <span className="text-slate-700">|</span>

              {/* Height Tier */}
              {(
                [
                  ['all', '全高度'],
                  ['low_mid', '低中位'],
                  ['high', '高位≥60%'],
                ] as const
              ).map(([h, lbl]) => (
                <button
                  key={h}
                  onClick={() => setHeightFilter(h)}
                  className={`px-2 py-1 rounded-md border transition ${
                    heightFilter === h
                      ? 'bg-fuchsia-500/20 text-fuchsia-200 border-fuchsia-400/60 font-semibold'
                      : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-slate-200'
                  }`}
                >
                  {lbl}
                </button>
              ))}

              {/* Seal Tier */}
              {(
                [
                  ['all', '全形态'],
                  ['turnover', '换手板'],
                  ['yizi', '一字/T'],
                ] as const
              ).map(([s, lbl]) => (
                <button
                  key={s}
                  onClick={() => setSealFilter(s)}
                  className={`px-2 py-1 rounded-md border transition ${
                    sealFilter === s
                      ? 'bg-emerald-500/20 text-emerald-200 border-emerald-400/60 font-semibold'
                      : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-slate-200'
                  }`}
                >
                  {lbl}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-2">
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2 top-1/2 -translate-y-1/2" />
                <input
                  value={searchKw}
                  onChange={(e) => setSearchKw(e.target.value)}
                  placeholder="搜代码/名称/行业/标签"
                  className="pl-7 pr-2 py-1 rounded-md bg-terminal-bg border border-terminal-border text-xs text-slate-200 w-40 focus:outline-none focus:border-cyan-500/60"
                />
              </div>
              {hasActiveFilter && (
                <button
                  onClick={resetFilters}
                  className="text-[11px] px-2 py-1 rounded bg-slate-800 text-slate-300 hover:text-white border border-slate-600"
                >
                  重置
                </button>
              )}
              <span className="text-[11px] font-mono text-slate-400">{filteredItems.length} 只</span>
            </div>
          </div>

          {/* Main Table */}
          <div className="overflow-x-auto max-h-[600px] overflow-y-auto">
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-terminal-surface z-10 border-b border-terminal-border">
                <tr className="text-[11px] text-slate-500">
                  <th className="text-left py-2 pr-2 font-medium">标的 / 行业</th>
                  <th className="text-center py-2 px-1.5 font-medium">昨板 / 形态</th>
                  <th className="text-right py-2 px-1.5 font-medium">60日高度</th>
                  <th className="text-right py-2 px-1.5 font-medium">09:25 开盘</th>
                  <th className="text-right py-2 px-1.5 font-medium">竞昨比 / 倍量</th>
                  <th className="text-left py-2 px-2 font-medium">09:25 量化诊断 &amp; 适用阈值</th>
                  {data?.has_outcome && <th className="text-right py-2 px-1.5 font-medium">当日实况</th>}
                  <th className="text-right py-2 pl-1.5 font-medium">流通</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-terminal-border/50">
                {filteredItems.length === 0 ? (
                  <tr>
                    <td colSpan={data?.has_outcome ? 8 : 7} className="py-10 text-center text-slate-500">
                      {loading ? '正在拉取 09:25 集合竞价数据...' : '当前筛选条件下无匹配标的'}
                    </td>
                  </tr>
                ) : (
                  filteredItems.map((it) => {
                    const selected = previewCode === it.ts_code;
                    const arDangerCut = it.height_tier === 'high' ? 999 : it.is_yizi_prev ? 15 : 10;
                    const arClass =
                      it.auc_ratio_pct === null
                        ? 'text-slate-500'
                        : it.height_tier === 'high'
                        ? it.auc_ratio_pct >= 5
                          ? 'text-amber-300 font-bold'
                          : it.auc_ratio_pct < 2
                          ? 'text-red-400 font-bold'
                          : 'text-slate-200'
                        : it.auc_ratio_pct >= arDangerCut
                        ? 'text-red-400 font-bold'
                        : it.auc_ratio_pct >= (it.is_yizi_prev ? 5 : 3)
                        ? 'text-emerald-300 font-semibold'
                        : 'text-cyan-300';

                    return (
                      <tr
                        key={it.ts_code}
                        onClick={() => setPreviewCode(it.ts_code)}
                        onDoubleClick={() => onOpenStock(it.ts_code, queue, `09:25 竞价监控 · ${data?.trade_date || ''}`)}
                        className={`cursor-pointer transition ${
                          selected ? 'bg-cyan-500/12' : 'hover:bg-terminal-hover/60'
                        }`}
                      >
                        <td className="py-2 pr-2">
                          <div className="flex items-center gap-1.5">
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                onOpenStock(it.ts_code, queue, `09:25 竞价监控 · ${data?.trade_date || ''}`);
                              }}
                              className="font-bold text-slate-100 hover:text-cyan-300 inline-flex items-center gap-0.5"
                              title="点击打开完整 K 线/分时抽屉"
                            >
                              {it.name}
                              <ArrowUpRight className="w-3 h-3 text-slate-500" />
                            </button>
                            {it.ref_only && (
                              <span className="text-[9px] px-1 py-0.2 rounded bg-purple-500/20 text-purple-200 border border-purple-500/40">
                                20cm参考
                              </span>
                            )}
                          </div>
                          <div className="text-[10px] text-slate-500 flex items-center gap-1.5 mt-0.5">
                            <span className="font-mono">{it.ts_code.slice(0, 6)}</span>
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                if (onOpenConcept && it.industry) onOpenConcept(it.industry);
                              }}
                              className="text-slate-400 hover:text-amber-300 truncate max-w-[85px]"
                            >
                              {it.industry}
                            </button>
                          </div>
                        </td>

                        <td className="py-2 px-1.5 text-center">
                          <div className="inline-flex items-center gap-1">
                            <span
                              className={`px-1.5 py-0.5 rounded font-mono text-[10px] font-bold border ${
                                it.prev_lb >= 3
                                  ? 'bg-fuchsia-500/20 text-fuchsia-200 border-fuchsia-500/45'
                                  : it.prev_lb === 2
                                  ? 'bg-amber-500/20 text-amber-200 border-amber-500/45'
                                  : 'bg-slate-800 text-slate-300 border-slate-600/70'
                              }`}
                            >
                              {it.prev_lb}B
                            </span>
                            <span
                              className={`text-[10px] px-1 py-0.5 rounded ${
                                it.is_yizi_prev
                                  ? 'bg-purple-500/20 text-purple-200'
                                  : 'bg-terminal-bg text-slate-400'
                              }`}
                            >
                              {it.is_yizi_prev ? '一字/T' : '换手'}
                            </span>
                          </div>
                          <div className="text-[10px] text-slate-500 font-mono mt-0.5">
                            封{it.prev_seal_wan ? fmtSealWan(it.prev_seal_wan) : '--'}
                          </div>
                        </td>

                        <td className="py-2 px-1.5 text-right font-mono">
                          <div
                            className={
                              it.height_tier === 'high' ? 'text-fuchsia-300 font-semibold' : 'text-slate-300'
                            }
                          >
                            +{it.runup_60d.toFixed(0)}%
                          </div>
                          <div className="text-[10px] text-slate-500">{it.wave_tag || (it.height_tier === 'high' ? '高位' : '低中位')}</div>
                        </td>

                        <td className="py-2 px-1.5 text-right font-mono">
                          <div className={`font-semibold ${pctColorClass(it.open_pct ?? 0)}`}>
                            {it.open_pct !== null ? fmtPct(it.open_pct) : '--'}
                          </div>
                          <div className="text-[10px] text-slate-400">{fmtAmtWan(it.auc_amt_wan)}</div>
                        </td>

                        <td className="py-2 px-1.5 text-right font-mono">
                          <div className={arClass}>
                            {it.auc_ratio_pct !== null ? `${it.auc_ratio_pct.toFixed(1)}%` : '--'}
                          </div>
                          <div className="text-[10px] text-slate-500">
                            {it.auc_mult !== null ? `${it.auc_mult.toFixed(2)}x` : `昨${it.prev_turnover_yi ?? '--'}亿`}
                          </div>
                        </td>

                        <td className="py-2 px-2">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span
                              className={`text-[10px] px-1.5 py-0.5 rounded border font-semibold ${
                                LEVEL_BADGE_STYLE[it.auction_level] || LEVEL_BADGE_STYLE.neutral
                              }`}
                            >
                              {it.auction_tag || '待量'}
                            </span>
                            <span className="text-[10px] text-slate-500 truncate max-w-[175px]" title={it.threshold_rule}>
                              {it.threshold_rule}
                            </span>
                          </div>
                          <div className="text-[10px] text-slate-400 mt-0.5 line-clamp-1" title={it.auction_action}>
                            {it.auction_action}
                          </div>
                        </td>

                        {data?.has_outcome && (
                          <td className="py-2 px-1.5 text-right font-mono">
                            <div className={`font-semibold ${pctColorClass(it.cur_pct_chg ?? 0)}`}>
                              {it.cur_pct_chg !== null ? fmtPct(it.cur_pct_chg) : '--'}
                            </div>
                            <div className="text-[10px] flex items-center justify-end gap-1 mt-0.5">
                              {it.is_zt_today ? (
                                <span className="px-1 rounded bg-red-500/25 text-red-200 font-bold">晋级</span>
                              ) : it.is_broken_today ? (
                                <span className="px-1 rounded bg-amber-500/20 text-amber-300">炸板</span>
                              ) : (
                                <span className={pctColorClass(it.open_to_close_pct ?? 0)}>
                                  开→收{it.open_to_close_pct !== null ? fmtPct(it.open_to_close_pct, 1) : '--'}
                                </span>
                              )}
                            </div>
                          </td>
                        )}

                        <td className="py-2 pl-1.5 text-right font-mono text-slate-300">
                          {it.circ_mv !== null ? `${Math.round(it.circ_mv)}亿` : '--'}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Right Quick K-Line Preview */}
        <div className="xl:col-span-4 rounded-xl bg-terminal-surface border border-terminal-border p-3 flex flex-col gap-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="text-xs font-bold text-slate-100 truncate">
                {previewItem ? `${previewItem.name} (${previewItem.ts_code})` : '点击左侧行预览 K 线'}
              </div>
              {previewItem && (
                <div className="text-[10px] text-slate-400 mt-0.5 truncate" title={previewItem.reason}>
                  {previewItem.industry} · 昨{previewItem.prev_lb}板 · {previewItem.reason || '无题材备注'}
                </div>
              )}
            </div>
            {previewItem && (
              <button
                onClick={() =>
                  onOpenStock(previewItem.ts_code, queue, `09:25 竞价监控 · ${data?.trade_date || ''}`)
                }
                className="px-2 py-1 rounded-md bg-cyan-500/15 text-cyan-200 border border-cyan-500/40 text-[11px] hover:bg-cyan-500/25 shrink-0 inline-flex items-center gap-1"
              >
                深度看图
                <ArrowUpRight className="w-3 h-3" />
              </button>
            )}
          </div>

          {previewItem && (
            <div className="rounded-lg bg-terminal-bg/90 border border-terminal-border/80 p-2.5 space-y-1.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span
                  className={`text-[11px] px-2 py-0.5 rounded border font-semibold ${
                    LEVEL_BADGE_STYLE[previewItem.auction_level] || LEVEL_BADGE_STYLE.neutral
                  }`}
                >
                  {previewItem.auction_tag || '待量'}
                </span>
                <span className="text-[10px] font-mono text-slate-400">{previewItem.threshold_rule}</span>
              </div>
              <div className="grid grid-cols-3 gap-2 font-mono text-[11px] pt-1">
                <div>
                  <div className="text-[10px] text-slate-500">09:25 开盘</div>
                  <div className={`font-bold ${pctColorClass(previewItem.open_pct ?? 0)}`}>
                    {previewItem.open_pct !== null ? fmtPct(previewItem.open_pct) : '--'}
                  </div>
                </div>
                <div>
                  <div className="text-[10px] text-slate-500">竞昨比 / 金额</div>
                  <div className="text-cyan-300 font-bold">
                    {previewItem.auc_ratio_pct !== null ? `${previewItem.auc_ratio_pct}%` : '--'}{' '}
                    <span className="text-[10px] font-normal text-slate-400">
                      ({fmtAmtWan(previewItem.auc_amt_wan)})
                    </span>
                  </div>
                </div>
                <div>
                  <div className="text-[10px] text-slate-500">60日涨幅 / 市值</div>
                  <div className="text-slate-200">
                    +{previewItem.runup_60d.toFixed(0)}% / {previewItem.circ_mv ? `${Math.round(previewItem.circ_mv)}亿` : '--'}
                  </div>
                </div>
              </div>
              <div className="text-[11px] text-slate-300 pt-1 border-t border-terminal-border/60 leading-relaxed">
                {previewItem.auction_action}
              </div>
            </div>
          )}

          <div className="h-[320px] rounded-lg bg-terminal-bg/80 border border-terminal-border/70 overflow-hidden">
            {previewLoading ? (
              <div className="h-full flex items-center justify-center text-xs text-slate-500">加载 K 线中...</div>
            ) : previewBundle?.bars && previewBundle.bars.length > 0 ? (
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
                height={320}
              />
            ) : (
              <div className="h-full flex items-center justify-center text-xs text-slate-500">
                暂无 K 线预览数据
              </div>
            )}
          </div>

          <div className="rounded-lg bg-terminal-bg/60 border border-terminal-border/60 p-2 text-[10px] text-slate-400 space-y-1">
            <div className="font-semibold text-slate-300 flex items-center gap-1">
              <AlertTriangle className="w-3 h-3 text-amber-400" />
              09:25 竞价三条铁律速查
            </div>
            <div>① <b>低中位换手 1~2 板</b>：+2~5%配缩量&lt;3% 黄金接力（高走70.3%）；竞昨≥10% 天量核雷禁追！</div>
            <div>② <b>一字/T字缩量板</b>：因昨日成交极小，竞昨比阈值自动 ×3（5~15% 正常，≥15% 警惕）。</div>
            <div>③ <b>高位(≥60%) / 3板+</b>：逻辑彻底反转！≥5%放量承接封板率32%~38%，&lt;2%缩量即冷清死亡。</div>
          </div>
        </div>
      </div>
    </div>
  );
};
