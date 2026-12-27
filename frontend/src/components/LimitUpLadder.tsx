import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpRight,
  Crown,
  Flame,
  FolderPlus,
  Layers,
  List,
  Network,
  Radio,
  RefreshCw,
  Search,
  ShieldAlert,
  Tag,
  X,
  Zap,
} from 'lucide-react';
import { api } from '../api/client';
import { LadderClusterView } from './LadderClusterView';
import type {
  BrokenTrackerResponse,
  IntradayBrokenItem,
  KplAuctionResponse,
  LadderResponse,
  LimitUpStock,
  LiveZtLadderResponse,
  QueueItem,
  ThemeStrengthResponse,
} from '../types/market';
import {
  boardBadgeMeta,
  fmtPct,
  fmtSealWan,
  pctColorClass,
  sealStyleMeta,
} from '../utils/format';

function isTradingHoursNow(): boolean {
  const now = new Date();
  const d = now.getDay();
  if (d === 0 || d === 6) return false;
  const hhmm = now.getHours() * 100 + now.getMinutes();
  return hhmm >= 925 && hhmm <= 1505;
}

interface LimitUpLadderProps {
  ladder: LadderResponse | null;
  broken: BrokenTrackerResponse | null;
  kplAuction?: KplAuctionResponse | null;
  themes?: ThemeStrengthResponse | null;
  themeLevel?: 'reason' | 'industry' | 'concept';
  onChangeThemeLevel?: (lvl: 'reason' | 'industry' | 'concept') => void;
  selectedTheme: { name: string; tsCodes: Set<string> } | null;
  onClearTheme: () => void;
  includeSt: boolean;
  onToggleSt: () => void;
  boardFilter: string;
  onChangeBoardFilter: (val: string) => void;
  excludeYizi: boolean;
  onToggleExcludeYizi: () => void;
  sortBy: string;
  onChangeSortBy: (val: string) => void;
  activeStockCode: string | null;
  onPickStock: (tsCode: string, queue: QueueItem[], queueTitle: string) => void;
  onOpenWorkbenchQueue?: (tsCode: string, queue: QueueItem[], queueTitle: string) => void;
  onOpenConcept?: (conceptName: string) => void;
  onOpenPeriodImport?: (conceptName: string) => void;
}

export const LimitUpLadder: React.FC<LimitUpLadderProps> = ({
  ladder,
  broken,
  kplAuction,
  themes,
  themeLevel = 'reason',
  onChangeThemeLevel,
  selectedTheme,
  onClearTheme,
  includeSt,
  onToggleSt,
  boardFilter,
  onChangeBoardFilter,
  excludeYizi,
  onToggleExcludeYizi,
  sortBy,
  onChangeSortBy,
  activeStockCode,
  onPickStock,
  onOpenWorkbenchQueue,
  onOpenConcept,
  onOpenPeriodImport,
}) => {
  const [expandFirstBoard, setExpandFirstBoard] = useState(false);
  const [expandBroken, setExpandBroken] = useState(false);
  const [expandAuction, setExpandAuction] = useState(false);
  const [lossTab, setLossTab] = useState<'broken' | 'auction' | 'prev_lb' | 'dt'>('broken');
  const [brokenSort, setBrokenSort] = useState<'core' | 'drawdown' | 'times'>('core');

  // Live full-market limit-up pool mode & 3 view modes (ladder / concept echelon / flat list)
  const [liveMode, setLiveMode] = useState<boolean>(() => isTradingHoursNow());
  const [liveData, setLiveData] = useState<LiveZtLadderResponse | null>(null);
  const [liveLoading, setLiveLoading] = useState(false);
  const [viewMode, setViewMode] = useState<'ladder' | 'concept' | 'cluster' | 'list'>('ladder');
  const [conceptFilterText, setConceptFilterText] = useState('');
  const [expandSingleConceptGroups, setExpandSingleConceptGroups] = useState(false);

  const fetchLive = () => {
    setLiveLoading(true);
    api
      .getLiveZtLadder({ includeSt, boardFilter, excludeYizi, sortBy })
      .then((res) => setLiveData(res))
      .catch(() => {})
      .finally(() => setLiveLoading(false));
  };

  useEffect(() => {
    if (!liveMode) return;
    fetchLive();
    const timer = setInterval(fetchLive, 10000);
    return () => clearInterval(timer);
  }, [liveMode, includeSt, boardFilter, excludeYizi, sortBy]);

  const effectiveLadder: LadderResponse | null = liveMode && liveData?.ok
    ? {
        trade_date: liveData.trade_date,
        total: liveData.total,
        tiers: liveData.tiers,
        items: liveData.items,
        trend_leaders: ladder?.trend_leaders,
      }
    : ladder;

  const effectiveBroken: BrokenTrackerResponse | null = liveMode && liveData?.ok
    ? {
        trade_date: liveData.trade_date,
        prev_trade_date: broken?.prev_trade_date ?? null,
        prev_lb_promoted_count: broken?.prev_lb_promoted_count ?? 0,
        prev_lb_broken: broken?.prev_lb_broken ?? [],
        broken_source: 'official',
        broken_avg_pct: null,
        broken_avg_drawdown: null,
        intraday_broken: liveData.broken_items,
        intraday_broken_total: liveData.broken_total,
        dt_source: 'official',
        limit_down_stocks: liveData.dt_items,
        limit_down_total: liveData.dt_total,
      }
    : broken;

  const ladderQueue: QueueItem[] = (effectiveLadder?.items || [])
    .filter((s) => (!selectedTheme ? true : selectedTheme.tsCodes.has(s.ts_code)))
    .map((s) => ({
      ts_code: s.ts_code,
      name: s.name,
      badge: s.lianban_days > 1 ? `${s.lianban_days}板` : '首板',
      pct_chg: s.pct_chg,
      subtext: s.reason,
    }));

  const sortedBroken = useMemo(() => {
    const list = [...(effectiveBroken?.intraday_broken || [])];
    if (brokenSort === 'drawdown') {
      list.sort((a, b) => a.drawdown_from_high - b.drawdown_from_high);
    } else if (brokenSort === 'times') {
      list.sort((a, b) => (b.open_times || 1) - (a.open_times || 1) || b.amount_yi - a.amount_yi);
    } else {
      list.sort(
        (a, b) =>
          (b.prev_lianban_days || 0) - (a.prev_lianban_days || 0) || b.amount_yi - a.amount_yi,
      );
    }
    return list;
  }, [effectiveBroken, brokenSort]);

  const brokenQueue: QueueItem[] = sortedBroken.map((x) => ({
    ts_code: x.ts_code,
    name: x.name,
    badge: x.prev_lianban_days && x.prev_lianban_days >= 2 ? `昨${x.prev_lianban_days}板炸` : '炸板',
    pct_chg: x.pct_chg,
    subtext: `回落 ${x.drawdown_from_high}%`,
  }));

  const handleCardClick = (stock: LimitUpStock) => {
    const title = selectedTheme ? `题材: ${selectedTheme.name}` : '当日涨停梯队';
    onPickStock(stock.ts_code, ladderQueue, title);
  };

  // Build Same-Concept / Same-Module Internal Echelon Tree for `按概念梳理` view
  const conceptEchelons = useMemo(() => {
    const allStocks = (effectiveLadder?.items || []).filter((s) =>
      selectedTheme ? selectedTheme.tsCodes.has(s.ts_code) : true,
    );
    if (allStocks.length === 0) return [];

    const stockByCode = new Map<string, LimitUpStock>();
    for (const s of allStocks) stockByCode.set(s.ts_code, s);
    const brokenList = effectiveBroken?.intraday_broken || [];

    type ConceptGroup = {
      name: string;
      subThemes: string[];
      healthTag?: string;
      totalAmountYi?: number;
      activeDays?: number;
      stocks: LimitUpStock[];
      tiers: Array<{ lianban: number; stocks: LimitUpStock[] }>;
      brokenStocks: IntradayBrokenItem[];
      maxBoard: number;
      totalSealWan: number;
      isFallback?: boolean;
    };

    const groups: ConceptGroup[] = [];
    const covered = new Set<string>();

    const buildTiers = (arr: LimitUpStock[]) => {
      const byLb = new Map<number, LimitUpStock[]>();
      for (const s of arr) {
        const lb = s.lianban_days || 1;
        if (!byLb.has(lb)) byLb.set(lb, []);
        byLb.get(lb)!.push(s);
      }
      return Array.from(byLb.entries())
        .sort((a, b) => b[0] - a[0])
        .map(([lianban, stks]) => ({
          lianban,
          stocks: [...stks].sort(
            (a, b) =>
              (a.first_seal_hhmm || '99:99').localeCompare(b.first_seal_hhmm || '99:99') ||
              (b.seal_amount || 0) - (a.seal_amount || 0),
          ),
        }));
    };

    const matchBroken = (gName: string, subThemes: string[]) => {
      const kws = [gName, ...subThemes].filter((k) => k && k.length >= 2);
      if (kws.length === 0) return [];
      return brokenList.filter((b) => {
        const blob = `${b.kpl_theme || ''} ${b.industry || ''}`;
        return kws.some((kw) => blob.includes(kw));
      });
    };

    // 1. Primary buckets from `themes.themes` (cluster / industry / concept aware!)
    if (themes?.themes && themes.themes.length > 0) {
      for (const th of themes.themes) {
        const stks = th.ts_codes
          .map((c) => stockByCode.get(c))
          .filter((x): x is LimitUpStock => Boolean(x));
        if (stks.length === 0) continue;
        stks.forEach((s) => covered.add(s.ts_code));
        groups.push({
          name: th.theme_name,
          subThemes: th.sub_themes || [],
          healthTag: th.health_tag,
          totalAmountYi: th.total_amount_yi,
          activeDays: th.active_days,
          stocks: stks,
          tiers: buildTiers(stks),
          brokenStocks: matchBroken(th.theme_name, th.sub_themes || []),
          maxBoard: Math.max(...stks.map((s) => s.lianban_days || 1)),
          totalSealWan: stks.reduce((acc, s) => acc + (s.seal_amount || 0), 0),
        });
      }
    }

    // 2. Group remaining uncovered limit-up stocks by their primary reason/industry so none are missed
    const leftovers = allStocks.filter((s) => !covered.has(s.ts_code));
    if (leftovers.length > 0) {
      const byBucket = new Map<string, LimitUpStock[]>();
      for (const s of leftovers) {
        const key =
          themeLevel === 'industry'
            ? s.industry || '其他行业'
            : (s.reason_themes && s.reason_themes[0]) || s.industry || '独立题材与个股';
        if (!byBucket.has(key)) byBucket.set(key, []);
        byBucket.get(key)!.push(s);
      }
      for (const [bName, stks] of byBucket.entries()) {
        groups.push({
          name: bName,
          subThemes: [],
          stocks: stks,
          tiers: buildTiers(stks),
          brokenStocks: matchBroken(bName, []),
          maxBoard: Math.max(...stks.map((s) => s.lianban_days || 1)),
          totalSealWan: stks.reduce((acc, s) => acc + (s.seal_amount || 0), 0),
          isFallback: stks.length === 1,
        });
      }
    }

    groups.sort(
      (a, b) =>
        b.stocks.length - a.stocks.length ||
        b.maxBoard - a.maxBoard ||
        (b.totalAmountYi || 0) - (a.totalAmountYi || 0),
    );

    const kw = conceptFilterText.trim().toLowerCase();
    if (!kw) return groups;
    return groups.filter(
      (g) =>
        g.name.toLowerCase().includes(kw) ||
        g.subThemes.some((t) => t.toLowerCase().includes(kw)) ||
        g.stocks.some((s) => s.name.toLowerCase().includes(kw) || s.ts_code.toLowerCase().includes(kw)),
    );
  }, [effectiveLadder, effectiveBroken, themes, themeLevel, selectedTheme, conceptFilterText]);

  const visibleBroken = expandBroken ? sortedBroken : sortedBroken.slice(0, 9);

  return (
    <div className="space-y-3">
      {/* Prominent Broken-Board / Divergence Spotlight Panel (Placed ABOVE Ladder so Broken Boards stand out!) */}
      <div className="rounded-xl bg-terminal-surface border border-amber-500/35 overflow-hidden shadow-sm shadow-amber-500/5">
        <div className="px-3.5 py-2 border-b border-terminal-border bg-amber-500/8 flex items-center justify-between flex-wrap gap-2">
          <div className="flex items-center gap-2 flex-wrap">
            <Zap className="w-4 h-4 text-amber-400 shrink-0" />
            <div className="flex items-center gap-1 text-xs">
              <button
                onClick={() => setLossTab('broken')}
                className={`px-2.5 py-1 rounded-md font-semibold transition flex items-center gap-1.5 ${
                  lossTab === 'broken'
                    ? 'bg-amber-500/20 text-amber-200 border border-amber-500/45'
                    : 'text-slate-400 hover:text-slate-200 border border-transparent'
                }`}
              >
                <span>今日炸板池</span>
                <span className="font-mono text-amber-300">{effectiveBroken?.intraday_broken_total ?? 0}</span>
              </button>
              <button
                onClick={() => setLossTab('auction')}
                className={`px-2.5 py-1 rounded-md font-semibold transition flex items-center gap-1.5 ${
                  lossTab === 'auction'
                    ? 'bg-red-500/20 text-red-200 border border-red-500/45'
                    : 'text-slate-400 hover:text-slate-200 border border-transparent'
                }`}
              >
                <span>竞价抢筹榜</span>
                <span className="font-mono text-red-300">{kplAuction?.total ?? 0}</span>
              </button>
              <button
                onClick={() => setLossTab('prev_lb')}
                className={`px-2.5 py-1 rounded-md font-medium transition flex items-center gap-1.5 ${
                  lossTab === 'prev_lb'
                    ? 'bg-terminal-elevated text-slate-100 border border-terminal-border'
                    : 'text-slate-400 hover:text-slate-200 border border-transparent'
                }`}
              >
                <span>昨日连板断板</span>
                <span className="font-mono">{broken?.prev_lb_broken.length ?? 0}</span>
              </button>
              <button
                onClick={() => setLossTab('dt')}
                className={`px-2.5 py-1 rounded-md font-medium transition flex items-center gap-1.5 ${
                  lossTab === 'dt'
                    ? 'bg-emerald-500/15 text-emerald-200 border border-emerald-500/40'
                    : 'text-slate-400 hover:text-slate-200 border border-transparent'
                }`}
              >
                <span>今日跌停池</span>
                <span className="font-mono">{effectiveBroken?.limit_down_total ?? 0}</span>
              </button>
            </div>
          </div>

          <div className="flex items-center gap-2 text-[11px]">
            {lossTab === 'broken' && broken && (
              <>
                <span
                  className={`px-1.5 py-0.5 rounded border font-mono ${
                    broken.broken_source === 'official'
                      ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                      : 'bg-slate-800 text-slate-400 border-slate-700'
                  }`}
                >
                  {broken.broken_source === 'official' ? '官方炸板池' : '日K反算'}
                </span>
                {broken.broken_avg_pct != null && (
                  <span className="font-mono text-slate-400 hidden md:inline">
                    均涨{' '}
                    <b className={pctColorClass(broken.broken_avg_pct)}>
                      {fmtPct(broken.broken_avg_pct, 1)}
                    </b>
                    {' · '}均回落 <b className="text-emerald-400">{broken.broken_avg_drawdown}%</b>
                  </span>
                )}
                <select
                  value={brokenSort}
                  onChange={(e) => setBrokenSort(e.target.value as 'core' | 'drawdown' | 'times')}
                  className="bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5 text-[11px] text-slate-300 focus:outline-none"
                >
                  <option value="core">高标/成交额</option>
                  <option value="drawdown">大面回落最深</option>
                  <option value="times">炸板次数最多</option>
                </select>
              </>
            )}
            {lossTab === 'prev_lb' && broken?.prev_trade_date && (
              <span className="text-slate-400 font-mono">
                昨日连板晋级 {broken.prev_lb_promoted_count} · 断板 {broken.prev_lb_broken.length}
              </span>
            )}
          </div>
        </div>

        <div className="p-2.5">
          {lossTab === 'broken' && (
            <div className="space-y-2">
              {sortedBroken.length === 0 ? (
                <div className="py-5 text-center text-xs text-slate-500">当日暂无炸板记录</div>
              ) : (
                <>
                  <div className="grid grid-cols-1 md:grid-cols-2 2xl:grid-cols-3 gap-2">
                    {visibleBroken.map((item) => {
                      const board = boardBadgeMeta(item.board_type, false);
                      const isHighBroken = (item.prev_lianban_days || 0) >= 2;
                      const isBigNoodle = item.drawdown_from_high <= -7 || item.pct_chg <= 0;
                      const isActive = activeStockCode === item.ts_code;

                      return (
                        <button
                          key={item.ts_code}
                          onClick={() => onPickStock(item.ts_code, brokenQueue, '今日炸板池')}
                          className={`text-left rounded-lg p-2 border transition ${
                            isActive
                              ? 'bg-amber-500/15 border-amber-400/70'
                              : isHighBroken
                              ? 'bg-amber-500/10 border-amber-500/45 hover:bg-amber-500/15'
                              : isBigNoodle
                              ? 'bg-emerald-500/8 border-emerald-500/35 hover:border-emerald-400/60'
                              : 'bg-terminal-bg/80 border-terminal-border hover:border-slate-500'
                          }`}
                        >
                          <div className="flex items-center justify-between gap-1.5">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="font-semibold text-xs text-slate-100 truncate">
                                {item.name}
                              </span>
                              <span className="font-mono text-[10px] text-slate-500 shrink-0">
                                {item.ts_code.split('.')[0]}
                              </span>
                              {board && (
                                <span className={`text-[10px] px-1 rounded border shrink-0 ${board.cls}`}>
                                  {board.label}
                                </span>
                              )}
                              {isHighBroken && (
                                <span className="text-[10px] px-1 rounded bg-amber-500/25 text-amber-200 border border-amber-400/50 font-mono shrink-0 whitespace-nowrap">
                                  昨{item.prev_lianban_days}板炸
                                </span>
                              )}
                              {!isHighBroken && item.up_stat && (
                                <span className="text-[10px] px-1 rounded bg-slate-800 text-amber-300 border border-slate-700 font-mono shrink-0">
                                  {item.up_stat}
                                </span>
                              )}
                            </div>

                            <span className={`font-mono text-xs font-bold shrink-0 ${pctColorClass(item.pct_chg)}`}>
                              {fmtPct(item.pct_chg)}
                            </span>
                          </div>

                          <div className="mt-1 flex items-center justify-between text-[10px] font-mono tabular-nums text-slate-400">
                            <div className="flex items-center gap-2 min-w-0">
                              <span className="text-emerald-400 font-semibold">
                                回落 {item.drawdown_from_high.toFixed(1)}%
                              </span>
                              {item.first_seal_hhmm && (
                                <span>
                                  封{item.first_seal_hhmm}
                                  {item.open_hhmm ? `→炸${item.open_hhmm}` : ''}
                                </span>
                              )}
                              {item.open_times ? (
                                <span className="text-amber-300">炸{item.open_times}次</span>
                              ) : null}
                            </div>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <span>{item.amount_yi}亿</span>
                              {item.turnover_rate != null && <span>换{item.turnover_rate.toFixed(0)}%</span>}
                            </div>
                          </div>

                          {(item.kpl_theme || item.industry) && (
                            <div className="mt-0.5 text-[10px] text-slate-500 truncate flex items-center justify-between gap-2">
                              <span className="truncate text-amber-200/75">{item.kpl_theme || item.industry}</span>
                              {item.net_change != null ? (
                                <span className={`font-mono shrink-0 ${pctColorClass(item.net_change)}`}>
                                  主力{item.net_change > 0 ? '+' : ''}
                                  {Math.abs(item.net_change) >= 10000
                                    ? `${(item.net_change / 10000).toFixed(1)}亿`
                                    : `${item.net_change.toFixed(0)}万`}
                                </span>
                              ) : item.circ_mv != null ? (
                                <span className="font-mono shrink-0">流通 {item.circ_mv.toFixed(0)}亿</span>
                              ) : null}
                            </div>
                          )}
                        </button>
                      );
                    })}
                  </div>
                  {sortedBroken.length > 9 && (
                    <div className="text-center pt-0.5">
                      <button
                        onClick={() => setExpandBroken((e) => !e)}
                        className="text-[11px] text-amber-400 hover:text-amber-300 transition"
                      >
                        {expandBroken ? '收起炸板池' : `展开全部今日炸板 (${sortedBroken.length} 家)`}
                      </button>
                    </div>
                  )}
                </>
              )}
            </div>
          )}

          {lossTab === 'auction' && (
            <div className="space-y-2">
              {!kplAuction || kplAuction.items.length === 0 ? (
                <div className="py-5 text-center text-xs text-slate-500">
                  当日暂无开盘啦竞价抢筹榜数据（可在「数据设置」执行开盘啦同步回补）
                </div>
              ) : (
                <>
                  <div className="flex items-center justify-between text-[11px] font-mono text-slate-400 px-1">
                    <span>
                      竞价异动 {kplAuction.total} 只 · 成板 <b className="text-red-400">{kplAuction.sealed_count}</b> · 兑现大面{' '}
                      <b className="text-emerald-400">{kplAuction.noodle_count}</b>
                    </span>
                    <span>点击卡片看K线与分时承接</span>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 2xl:grid-cols-3 gap-2">
                    {(expandAuction ? kplAuction.items : kplAuction.items.slice(0, 9)).map((item) => {
                      const aucQ: QueueItem[] = kplAuction.items.map((x) => ({
                        ts_code: x.ts_code,
                        name: x.name,
                        badge: x.result_tag || '竞价',
                        pct_chg: x.rt_pct_chg,
                        subtext: x.theme,
                      }));
                      const isNoodle = item.result_tag === '兑现大面';
                      const isSealed = Boolean(item.lianban_days);
                      return (
                        <button
                          key={item.ts_code}
                          onClick={() => onPickStock(item.ts_code, aucQ, '开盘啦竞价抢筹榜')}
                          className={`text-left rounded-lg p-2 border transition ${
                            isSealed
                              ? 'bg-red-500/8 border-red-500/35 hover:border-red-400/60'
                              : isNoodle
                              ? 'bg-emerald-500/8 border-emerald-500/35 hover:border-emerald-400/60'
                              : 'bg-terminal-bg/80 border-terminal-border hover:border-slate-500'
                          }`}
                        >
                          <div className="flex items-center justify-between gap-1.5">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="font-semibold text-xs text-slate-100 truncate">{item.name}</span>
                              <span className="font-mono text-[10px] text-slate-500">{item.ts_code.split('.')[0]}</span>
                              {item.result_tag && (
                                <span
                                  className={`text-[10px] px-1 rounded border shrink-0 ${
                                    isSealed
                                      ? 'bg-red-500/20 text-red-200 border-red-500/40'
                                      : isNoodle
                                      ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40'
                                      : 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                                  }`}
                                >
                                  {item.result_tag}
                                </span>
                              )}
                            </div>
                            <span className="font-mono text-[11px] shrink-0">
                              <span className={pctColorClass(item.bid_pct_chg)}>
                                竞{item.bid_pct_chg != null ? `${item.bid_pct_chg > 0 ? '+' : ''}${item.bid_pct_chg.toFixed(1)}%` : '--'}
                              </span>
                              <span className="text-slate-600 mx-1">→</span>
                              <b className={pctColorClass(item.rt_pct_chg)}>{fmtPct(item.rt_pct_chg, 1)}</b>
                            </span>
                          </div>
                          <div className="mt-1 flex items-center justify-between text-[10px] font-mono text-slate-400">
                            <span>竞额 {fmtSealWan(item.bid_amount)}</span>
                            <span>竞换 {item.bid_turnover != null ? `${item.bid_turnover.toFixed(2)}%` : '--'}</span>
                            <span>委买 {fmtSealWan(item.lu_bid_vol)}</span>
                          </div>
                          {item.theme && (
                            <div className="mt-0.5 text-[10px] text-amber-200/75 truncate">{item.theme}</div>
                          )}
                        </button>
                      );
                    })}
                  </div>
                  {kplAuction.items.length > 9 && (
                    <div className="text-center pt-0.5">
                      <button
                        onClick={() => setExpandAuction((e) => !e)}
                        className="text-[11px] text-red-300 hover:text-red-200"
                      >
                        {expandAuction ? '收起竞价榜' : `展开全部竞价抢筹 (${kplAuction.items.length} 只)`}
                      </button>
                    </div>
                  )}
                </>
              )}
            </div>
          )}

          {lossTab === 'prev_lb' && (
            <div className="grid grid-cols-1 md:grid-cols-2 2xl:grid-cols-3 gap-2">
              {(broken?.prev_lb_broken || []).length === 0 ? (
                <div className="col-span-full py-4 text-center text-xs text-slate-500">
                  无昨日连板断板数据
                </div>
              ) : (
                broken!.prev_lb_broken.map((item) => {
                  const q: QueueItem[] = broken!.prev_lb_broken.map((x) => ({
                    ts_code: x.ts_code,
                    name: x.name,
                    badge: `昨${x.lianban_days}板`,
                    pct_chg: x.pct_chg,
                    subtext: x.reason,
                  }));
                  const isNuke = (item.pct_chg ?? 0) <= -7;
                  return (
                    <button
                      key={item.ts_code}
                      onClick={() => onPickStock(item.ts_code, q, '昨日连板断板追踪')}
                      className={`text-left rounded-lg p-2 border transition flex items-center justify-between gap-2 ${
                        isNuke
                          ? 'bg-emerald-500/10 border-emerald-500/40 hover:bg-emerald-500/15'
                          : 'bg-terminal-bg/70 border-terminal-border hover:border-slate-500'
                      }`}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-amber-300 border border-slate-700 shrink-0 whitespace-nowrap">
                            昨{item.lianban_days}板
                          </span>
                          <span className="text-xs font-semibold text-slate-100 truncate">{item.name}</span>
                          {isNuke && (
                            <span className="text-[10px] px-1 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 shrink-0 whitespace-nowrap">
                              核按钮
                            </span>
                          )}
                        </div>
                        <div className="mt-0.5 text-[11px] text-slate-500 truncate">{item.reason}</div>
                      </div>
                      <div className="text-right font-mono tabular-nums shrink-0">
                        <div className={`text-sm font-bold ${pctColorClass(item.pct_chg)}`}>
                          {fmtPct(item.pct_chg)}
                        </div>
                        <div className="text-[10px] text-slate-500">
                          开 {fmtPct(item.open_pct, 1)} · {item.amount_yi}亿
                        </div>
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          )}

          {lossTab === 'dt' && (
            <div className="grid grid-cols-1 md:grid-cols-2 2xl:grid-cols-3 gap-2 max-h-64 overflow-y-auto pr-1">
              {(effectiveBroken?.limit_down_stocks || []).length === 0 ? (
                <div className="col-span-full py-4 text-center text-xs text-slate-500">今日无非ST跌停股</div>
              ) : (
                effectiveBroken!.limit_down_stocks.map((item) => {
                  const q: QueueItem[] = effectiveBroken!.limit_down_stocks.map((x) => ({
                    ts_code: x.ts_code,
                    name: x.name,
                    badge: x.continuous_days && x.continuous_days > 1 ? `${x.continuous_days}跌停` : '跌停',
                    pct_chg: x.pct_chg,
                    subtext: x.industry,
                  }));
                  return (
                    <button
                      key={item.ts_code}
                      onClick={() => onPickStock(item.ts_code, q, '今日跌停股池')}
                      className="text-left rounded-lg p-2 bg-emerald-500/5 border border-emerald-500/30 hover:border-emerald-400/60 transition flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="text-xs font-semibold text-slate-100 truncate">{item.name}</span>
                          {item.continuous_days && item.continuous_days > 1 && (
                            <span className="text-[10px] font-mono px-1 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 shrink-0">
                              {item.continuous_days}连跌停
                            </span>
                          )}
                        </div>
                        <div className="text-[10px] text-slate-500 font-mono">
                          {item.ts_code.split('.')[0]} · {item.industry || '--'}
                          {item.last_seal_hhmm ? ` · 末封${item.last_seal_hhmm}` : ''}
                        </div>
                      </div>
                      <div className="text-right font-mono tabular-nums shrink-0">
                        <div className="text-xs font-bold text-emerald-400">{fmtPct(item.pct_chg)}</div>
                        <div className="text-[10px] text-slate-500">
                          {item.seal_amount ? `封${fmtSealWan(item.seal_amount)}` : `${item.amount_yi}亿`}
                        </div>
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          )}
        </div>
      </div>

      {/* Main Limit-Up Ladder Card */}
      <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
        {/* Toolbar */}
        <div className="px-3.5 py-2.5 border-b border-terminal-border flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 flex-wrap">
            <Flame className="w-4 h-4 text-red-400" />
            <h2 className="text-sm font-semibold text-slate-100">
              {liveMode ? '实时涨停梯队' : '连板天梯'}
            </h2>
            <span className="text-xs font-mono text-slate-400">共 {effectiveLadder?.total ?? 0} 家</span>

            {/* Live vs Archive Toggle */}
            <button
              onClick={() => setLiveMode((v) => !v)}
              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium border transition ${
                liveMode
                  ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/50'
                  : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-slate-100'
              }`}
              title="切换东财全市场实时涨停池（盘中每10秒自动刷新，无需等盘后归档）"
            >
              <Radio className={`w-3 h-3 ${liveMode ? 'text-emerald-400 animate-pulse' : ''}`} />
              {liveMode
                ? `LIVE ${liveData?.trade_date || ''} ${liveData?.timestamp?.slice(0, 5) || ''}`
                : '切实时涨停池'}
            </button>
            {liveMode && (
              <button
                onClick={fetchLive}
                disabled={liveLoading}
                className="p-1 rounded bg-terminal-bg border border-terminal-border text-slate-400 hover:text-white"
                title="立即刷新实时涨停池"
              >
                <RefreshCw className={`w-3 h-3 ${liveLoading ? 'animate-spin' : ''}`} />
              </button>
            )}

            {/* Ladder vs Concept Echelon Tree vs Flat List Switch */}
            <div className="flex items-center bg-terminal-bg rounded-md border border-terminal-border p-0.5 text-[11px]">
              <button
                onClick={() => setViewMode('ladder')}
                className={`px-2 py-0.5 rounded inline-flex items-center gap-1 transition ${
                  viewMode === 'ladder' ? 'bg-red-500/20 text-red-200 font-semibold' : 'text-slate-500 hover:text-slate-200'
                }`}
              >
                <Layers className="w-3 h-3" /> 连板梯队
              </button>
              <button
                onClick={() => setViewMode('concept')}
                className={`px-2 py-0.5 rounded inline-flex items-center gap-1 transition ${
                  viewMode === 'concept'
                    ? 'bg-amber-500/20 text-amber-200 font-semibold'
                    : 'text-slate-400 hover:text-amber-200'
                }`}
                title="按概念/板块梳理当日所有涨停股的内部高→低梯队，支持一键将周期同概念涨停加入自选"
              >
                <Network className="w-3 h-3" /> 按概念梳理
              </button>
              <button
                onClick={() => setViewMode('cluster')}
                className={`px-2 py-0.5 rounded inline-flex items-center gap-1 transition ${
                  viewMode === 'cluster'
                    ? 'bg-cyan-500/20 text-cyan-200 font-semibold'
                    : 'text-slate-400 hover:text-cyan-200'
                }`}
                title="V3.4.4 五维智能聚类：题材梯队 × 游资席位暗线/腾笼换鸟 × 玄学字辈 × 事件/巨链 × 跨维桥梁与孤狼板"
              >
                <Zap className="w-3 h-3" /> 多维聚类
              </button>
              <button
                onClick={() => setViewMode('list')}
                className={`px-2 py-0.5 rounded inline-flex items-center gap-1 transition ${
                  viewMode === 'list' ? 'bg-red-500/20 text-red-200 font-semibold' : 'text-slate-500 hover:text-slate-200'
                }`}
              >
                <List className="w-3 h-3" /> 涨停列表
              </button>
            </div>

            {selectedTheme && (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-amber-500/20 text-amber-200 border border-amber-500/40">
                主线高亮: {selectedTheme.name} ({selectedTheme.tsCodes.size})
                <button onClick={onClearTheme} className="hover:text-white">
                  <X className="w-3 h-3" />
                </button>
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            {/* Board Filter */}
            <div className="flex items-center bg-terminal-bg rounded-md border border-terminal-border p-0.5 text-[11px]">
              {[
                { k: 'all', l: '全部' },
                { k: 'main', l: '10cm' },
                { k: '20cm', l: '20cm' },
                { k: 'bse', l: '30cm' },
              ].map((b) => (
                <button
                  key={b.k}
                  onClick={() => onChangeBoardFilter(b.k)}
                  className={`px-2 py-0.5 rounded transition ${
                    boardFilter === b.k ? 'bg-terminal-elevated text-slate-100' : 'text-slate-500 hover:text-slate-300'
                  }`}
                >
                  {b.l}
                </button>
              ))}
            </div>

            <label className="flex items-center gap-1 text-[11px] text-slate-400 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={excludeYizi}
                onChange={onToggleExcludeYizi}
                className="rounded border-slate-600 bg-terminal-bg text-amber-500 focus:ring-0"
              />
              过滤一字
            </label>

            <label className="flex items-center gap-1 text-[11px] text-slate-400 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={includeSt}
                onChange={onToggleSt}
                className="rounded border-slate-600 bg-terminal-bg text-amber-500 focus:ring-0"
              />
              含ST
            </label>

            <select
              value={sortBy}
              onChange={(e) => onChangeSortBy(e.target.value)}
              className="bg-terminal-bg border border-terminal-border rounded-md px-2 py-1 text-[11px] text-slate-300 focus:outline-none focus:border-amber-500/50"
            >
              <option value="first_seal_time">按首封时间</option>
              <option value="max_seal_amount">按最大封单额</option>
              <option value="seal_amount">按收盘封单额</option>
              <option value="board_turnover">按板上成交额</option>
              <option value="turnover_amount">按全天成交额</option>
              <option value="popularity_rank">按人气排名</option>
              <option value="auction_pct">按竞价涨幅</option>
            </select>
          </div>
        </div>

        {/* N天M板总龙头 & 严重异动监管红线专区 */}
        {ladder?.trend_leaders && ladder.trend_leaders.length > 0 && !selectedTheme && (
          <div className="px-3.5 py-2.5 border-b border-terminal-border bg-gradient-to-r from-amber-500/8 via-red-500/5 to-transparent space-y-1.5">
            <div className="flex items-center justify-between text-[11px]">
              <span className="font-semibold text-amber-300 flex items-center gap-1.5">
                <Crown className="w-3.5 h-3.5 text-amber-400" />
                N天M板总龙头 / 趋势反包 & 严重异动监控
              </span>
              <span className="text-[10px] text-slate-500">近15日≥3板高辨识度核心（含断板趋势龙）</span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {ladder.trend_leaders.slice(0, 8).map((tl) => {
                const tlQueue: QueueItem[] = ladder.trend_leaders!.map((x) => ({
                  ts_code: x.ts_code,
                  name: x.name,
                  badge: x.multi_board_tag,
                  pct_chg: x.pct_chg,
                  subtext: x.reason,
                }));
                const reg = tl.regulatory;
                return (
                  <button
                    key={tl.ts_code}
                    onClick={() => onPickStock(tl.ts_code, tlQueue, 'N天M板总龙头')}
                    className={`px-2 py-1 rounded-lg border text-left transition flex items-center gap-1.5 text-[11px] ${
                      tl.is_today_zt
                        ? 'bg-red-500/12 border-red-500/40 hover:border-red-400/70'
                        : 'bg-terminal-bg border-terminal-border hover:border-slate-500'
                    }`}
                    title={`${tl.name} (${tl.ts_code}) ${tl.multi_board_tag} | ${tl.reason}`}
                  >
                    <span className="font-semibold text-slate-100">{tl.name}</span>
                    <span className="px-1 rounded bg-amber-500/20 text-amber-200 font-mono font-bold text-[10px]">
                      {tl.multi_board_tag}
                    </span>
                    {tl.pct_chg != null && (
                      <span className={`font-mono text-[10px] font-semibold ${pctColorClass(tl.pct_chg)}`}>
                        {fmtPct(tl.pct_chg, 1)}
                      </span>
                    )}
                    {reg?.badge && (
                      <span
                        className={`inline-flex items-center gap-0.5 px-1 rounded text-[9px] font-mono border ${
                          reg.risk_level === 'triggered'
                            ? 'bg-red-500/25 text-red-200 border-red-400/60'
                            : reg.risk_level === 'imminent'
                            ? 'bg-amber-500/25 text-amber-200 border-amber-400/60'
                            : 'bg-cyan-500/15 text-cyan-300 border-cyan-500/35'
                        }`}
                      >
                        <ShieldAlert className="w-2.5 h-2.5" />
                        {reg.badge}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* Tiers OR Same-Concept Echelon Tree OR Flat Sortable Limit-Up List */}
        <div className="p-3 space-y-3">
          {!effectiveLadder || effectiveLadder.items.length === 0 ? (
            <div className="py-12 text-center text-xs text-slate-500">
              {liveLoading ? '正在拉取全市场实时涨停池...' : '当前筛选条件下无涨停记录'}
            </div>
          ) : viewMode === 'cluster' ? (
            <LadderClusterView
              tradeDate={effectiveLadder?.trade_date || ladder?.trade_date || ''}
              liveMode={liveMode}
              includeSt={includeSt}
              activeStockCode={activeStockCode}
              onPickStock={onPickStock}
              onOpenConcept={onOpenConcept}
            />
          ) : viewMode === 'concept' ? (
            <div className="space-y-3">
              {/* Concept Grouping Toolbar */}
              <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-lg bg-terminal-bg/80 border border-terminal-border text-xs">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-amber-300 font-semibold flex items-center gap-1">
                    <Network className="w-3.5 h-3.5" />
                    概念/板块梯队梳理 ({conceptEchelons.length} 个模块)
                  </span>
                  {onChangeThemeLevel && (
                    <div className="flex items-center bg-terminal-surface rounded-md border border-terminal-border p-0.5 text-[11px]">
                      {[
                        { k: 'reason' as const, l: '主因聚类' },
                        { k: 'concept' as const, l: '细分概念' },
                        { k: 'industry' as const, l: '所属行业' },
                      ].map((lv) => (
                        <button
                          key={lv.k}
                          onClick={() => onChangeThemeLevel(lv.k)}
                          className={`px-2 py-0.5 rounded transition ${
                            themeLevel === lv.k
                              ? 'bg-amber-500/20 text-amber-200 font-semibold'
                              : 'text-slate-400 hover:text-slate-200'
                          }`}
                        >
                          {lv.l}
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  <div className="flex items-center gap-1.5 px-2 py-1 rounded-md bg-terminal-surface border border-terminal-border">
                    <Search className="w-3.5 h-3.5 text-slate-400" />
                    <input
                      value={conceptFilterText}
                      onChange={(e) => setConceptFilterText(e.target.value)}
                      placeholder="过滤概念或个股..."
                      className="bg-transparent text-xs text-slate-100 placeholder-slate-500 focus:outline-none w-32 sm:w-44"
                    />
                  </div>
                  {onOpenPeriodImport && (
                    <button
                      onClick={() => onOpenPeriodImport(conceptEchelons[0]?.name || '')}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/45 font-medium transition"
                    >
                      <FolderPlus className="w-3.5 h-3.5" />
                      自定义周期入自选
                    </button>
                  )}
                </div>
              </div>

              {conceptEchelons.length === 0 ? (
                <div className="py-10 text-center text-xs text-slate-500">未找到匹配的概念或板块模块</div>
              ) : (
                <>
                  {conceptEchelons
                    .filter((g) => expandSingleConceptGroups || conceptFilterText.trim() || g.stocks.length >= 2)
                    .map((grp) => {
                      const grpQueue: QueueItem[] = grp.stocks.map((s) => ({
                        ts_code: s.ts_code,
                        name: s.name,
                        badge: s.lianban_days > 1 ? `${s.lianban_days}板` : '首板',
                        pct_chg: s.pct_chg,
                        subtext: s.reason,
                      }));
                      return (
                        <div
                          key={grp.name}
                          className="rounded-xl border border-terminal-border bg-terminal-bg/65 overflow-hidden"
                        >
                          {/* Concept Block Header */}
                          <div className="px-3.5 py-2 border-b border-terminal-border/80 bg-terminal-elevated/45 flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2 flex-wrap min-w-0">
                              <span className="font-bold text-sm text-slate-100">{grp.name}</span>
                              <span className="font-mono text-xs font-bold text-red-400">
                                {grp.stocks.length}家涨停
                              </span>
                              <span className="font-mono text-xs text-amber-300">
                                最高{grp.maxBoard}板
                              </span>
                              {grp.totalAmountYi != null && grp.totalAmountYi > 0 && (
                                <span className="font-mono text-[11px] text-cyan-300">
                                  吸金{grp.totalAmountYi.toFixed(1)}亿
                                </span>
                              )}
                              {grp.brokenStocks.length > 0 && (
                                <span className="font-mono text-[11px] text-amber-400">
                                  炸{grp.brokenStocks.length}
                                </span>
                              )}
                              {grp.healthTag && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-red-500/15 text-red-200 border border-red-500/35">
                                  {grp.healthTag}
                                </span>
                              )}
                              {grp.subThemes.length > 0 && (
                                <span className="text-[10px] text-slate-400 hidden xl:inline truncate max-w-[260px]">
                                  含：{grp.subThemes.join(' / ')}
                                </span>
                              )}
                            </div>

                            <div className="flex items-center gap-1.5 shrink-0 text-[11px]">
                              {onOpenPeriodImport && (
                                <button
                                  onClick={() => onOpenPeriodImport(grp.name)}
                                  className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-amber-500/18 hover:bg-amber-500/30 text-amber-200 border border-amber-500/45 font-medium transition"
                                  title={`梳理「${grp.name}」近N日全部涨停梯队并一键加入自选分组`}
                                >
                                  <FolderPlus className="w-3 h-3" />
                                  周期涨停入自选
                                </button>
                              )}
                              {onOpenWorkbenchQueue && grpQueue.length > 0 && (
                                <button
                                  onClick={() =>
                                    onOpenWorkbenchQueue(grpQueue[0].ts_code, grpQueue, `概念梯队: ${grp.name}`)
                                  }
                                  className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-red-500/15 hover:bg-red-500/25 text-red-200 border border-red-500/40 transition"
                                  title="把该概念今日涨停梯队整组送入极速看图逐只过图"
                                >
                                  整组刷图
                                  <ArrowUpRight className="w-3 h-3" />
                                </button>
                              )}
                              {onOpenConcept && (
                                <button
                                  onClick={() => onOpenConcept(grp.name)}
                                  className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-terminal-surface hover:bg-terminal-hover text-slate-300 border border-terminal-border transition"
                                  title="查看该概念全部A股成分（含未涨停补涨股）"
                                >
                                  <Layers className="w-3 h-3" />
                                  全成分
                                </button>
                              )}
                            </div>
                          </div>

                          {/* Internal Vertical Echelons (Highest Board -> 2-Board -> First-Board) */}
                          <div className="p-2.5 space-y-2">
                            {grp.tiers.map((t) => {
                              const tBadge =
                                t.lianban >= 4
                                  ? 'bg-gradient-to-r from-amber-500/30 to-red-500/30 text-amber-200 border-amber-400/50'
                                  : t.lianban >= 2
                                  ? 'bg-red-500/20 text-red-200 border-red-500/40'
                                  : 'bg-slate-800 text-slate-200 border-slate-700';
                              return (
                                <div key={t.lianban} className="flex flex-col sm:flex-row sm:items-start gap-2">
                                  <div className="sm:w-20 shrink-0 pt-0.5 flex sm:flex-col items-center sm:items-start gap-1">
                                    <span
                                      className={`inline-flex items-center px-2 py-0.5 rounded text-[11px] font-bold font-mono border ${tBadge}`}
                                    >
                                      {t.lianban > 1 ? `${t.lianban}连板` : '首板'}
                                    </span>
                                    <span className="text-[10px] font-mono text-slate-500">
                                      {t.stocks.length} 家
                                    </span>
                                  </div>

                                  <div className="flex-1 grid grid-cols-1 md:grid-cols-2 2xl:grid-cols-3 gap-1.5">
                                    {t.stocks.map((stock) => {
                                      const seal = sealStyleMeta(stock.seal_style);
                                      const board = boardBadgeMeta(stock.board_type, stock.is_st);
                                      const isActive = activeStockCode === stock.ts_code;
                                      return (
                                        <button
                                          key={stock.ts_code}
                                          onClick={() =>
                                            onPickStock(stock.ts_code, grpQueue, `概念梯队: ${grp.name}`)
                                          }
                                          className={`text-left rounded-lg px-2.5 py-2 border transition ${
                                            isActive
                                              ? 'bg-red-500/15 border-red-500/60'
                                              : 'bg-terminal-surface/90 border-terminal-border hover:border-amber-500/50 hover:bg-terminal-elevated'
                                          }`}
                                        >
                                          <div className="flex items-center justify-between gap-1">
                                            <div className="flex items-center gap-1.5 min-w-0">
                                              <span className="font-semibold text-xs text-slate-100 truncate">
                                                {stock.name}
                                              </span>
                                              <span className="font-mono text-[10px] text-slate-500">
                                                {stock.ts_code.split('.')[0]}
                                              </span>
                                              {board && (
                                                <span className={`text-[9px] px-1 rounded border ${board.cls}`}>
                                                  {board.label}
                                                </span>
                                              )}
                                              <span className={`text-[9px] px-1 rounded border ${seal.cls}`}>
                                                {seal.label}
                                              </span>
                                            </div>
                                            <span className="font-mono text-[11px] text-slate-400 shrink-0">
                                              {stock.first_seal_hhmm || '--:--'}
                                            </span>
                                          </div>
                                          <div className="mt-1 flex items-center justify-between text-[10px] font-mono text-slate-400 gap-1.5">
                                            <span className="text-amber-300 truncate">
                                              封 {fmtSealWan(stock.seal_amount)}
                                              {stock.lu_limit_order != null && stock.lu_limit_order > 0
                                                ? ` / 高${fmtSealWan(stock.lu_limit_order)}`
                                                : ''}
                                            </span>
                                            <span className="text-cyan-300 shrink-0">
                                              {stock.board_turnover_amount != null && stock.board_turnover_amount > 0
                                                ? `板${fmtSealWan(stock.board_turnover_amount)}`
                                                : `额${fmtSealWan(stock.turnover_amount)}`}
                                            </span>
                                            <span className="shrink-0">
                                              换 {stock.turnover_rate != null ? `${stock.turnover_rate.toFixed(1)}%` : '--'}
                                            </span>
                                          </div>
                                        </button>
                                      );
                                    })}
                                  </div>
                                </div>
                              );
                            })}

                            {/* Same-concept intraday broken stocks strip */}
                            {grp.brokenStocks.length > 0 && (
                              <div className="pt-1.5 border-t border-terminal-border/50 flex flex-wrap items-center gap-1.5 text-[11px]">
                                <span className="text-amber-400 font-semibold shrink-0">同概念炸板:</span>
                                {grp.brokenStocks.slice(0, 6).map((b) => (
                                  <button
                                    key={b.ts_code}
                                    onClick={() => onPickStock(b.ts_code, brokenQueue, `概念炸板: ${grp.name}`)}
                                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-amber-500/10 hover:bg-amber-500/20 border border-amber-500/35 text-slate-200 transition"
                                  >
                                    <span>{b.name}</span>
                                    <span className={`font-mono font-semibold ${pctColorClass(b.pct_chg)}`}>
                                      {fmtPct(b.pct_chg, 1)}
                                    </span>
                                  </button>
                                ))}
                              </div>
                            )}
                          </div>
                        </div>
                      );
                    })}

                  {!conceptFilterText.trim() && conceptEchelons.some((g) => g.stocks.length < 2) && (
                    <div className="text-center pt-1">
                      <button
                        onClick={() => setExpandSingleConceptGroups((v) => !v)}
                        className="text-xs text-amber-400 hover:text-amber-300 transition"
                      >
                        {expandSingleConceptGroups
                          ? '收起单只独苗概念'
                          : `展开其余单只独苗概念 (${conceptEchelons.filter((g) => g.stocks.length < 2).length} 个)`}
                      </button>
                    </div>
                  )}
                </>
              )}
            </div>
          ) : viewMode === 'list' ? (
            <div className="overflow-x-auto -mx-3">
              <table className="w-full text-xs">
                <thead className="bg-terminal-bg/80 border-y border-terminal-border text-slate-400 text-[11px]">
                  <tr>
                    <th className="py-2 px-3 text-left font-medium">股票</th>
                    <th className="py-2 px-2 text-center font-medium">梯队</th>
                    <th className="py-2 px-2 text-right font-medium">现价/涨幅</th>
                    <th className="py-2 px-2 text-center font-medium">首封/末封</th>
                    <th className="py-2 px-2 text-right font-medium">收盘封单 / 最大封单</th>
                    <th className="py-2 px-2 text-right font-medium">全天额 / 板上成交</th>
                    <th className="py-2 px-2 text-right font-medium">换手/市值</th>
                    <th className="py-2 px-3 text-left font-medium">涨停概念（点胶囊查同概念全部股票）</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-terminal-border/40">
                  {effectiveLadder.items
                    .filter((s) => (!selectedTheme ? true : selectedTheme.tsCodes.has(s.ts_code)))
                    .map((stock) => {
                      const seal = sealStyleMeta(stock.seal_style);
                      const board = boardBadgeMeta(stock.board_type, stock.is_st);
                      const isActive = activeStockCode === stock.ts_code;
                      const concepts = (stock.concepts_list && stock.concepts_list.length > 0
                        ? stock.concepts_list
                        : stock.reason_themes
                      ).slice(0, 4);
                      return (
                        <tr
                          key={stock.ts_code}
                          onClick={() => handleCardClick(stock)}
                          className={`cursor-pointer transition ${
                            isActive ? 'bg-red-500/12' : 'hover:bg-terminal-hover/60'
                          }`}
                        >
                          <td className="py-2 px-3 whitespace-nowrap">
                            <div className="flex items-center gap-1.5">
                              <span className="font-semibold text-slate-100">{stock.name}</span>
                              <span className="font-mono text-[10px] text-slate-500">{stock.ts_code.split('.')[0]}</span>
                              {board && (
                                <span className={`text-[9px] px-1 rounded border ${board.cls}`}>{board.label}</span>
                              )}
                              <span className={`text-[9px] px-1 rounded border ${seal.cls}`}>{seal.label}</span>
                            </div>
                          </td>
                          <td className="py-2 px-2 text-center font-mono whitespace-nowrap">
                            <span
                              className={`px-1.5 py-0.5 rounded text-[10px] font-bold border ${
                                stock.lianban_days >= 3
                                  ? 'bg-red-500/20 text-red-200 border-red-500/40'
                                  : stock.lianban_days === 2
                                  ? 'bg-rose-500/15 text-rose-300 border-rose-500/30'
                                  : 'bg-slate-800 text-slate-300 border-slate-700'
                              }`}
                            >
                              {stock.lianban_days > 1 ? `${stock.lianban_days}板` : '首板'}
                            </span>
                            {stock.open_times > 0 && (
                              <span className="ml-1 text-[10px] text-cyan-300">{stock.open_times}开</span>
                            )}
                          </td>
                          <td className="py-2 px-2 text-right font-mono tabular-nums whitespace-nowrap">
                            <span className="text-slate-200 mr-1">
                              {stock.close_price != null ? stock.close_price.toFixed(2) : '--'}
                            </span>
                            <span className="text-red-400 font-bold">{fmtPct(stock.pct_chg)}</span>
                          </td>
                          <td className="py-2 px-2 text-center font-mono text-[11px] text-slate-400 whitespace-nowrap">
                            {stock.first_seal_hhmm || '--'}
                            {stock.last_seal_hhmm && stock.last_seal_hhmm !== stock.first_seal_hhmm
                              ? `→${stock.last_seal_hhmm}`
                              : ''}
                          </td>
                          <td className="py-2 px-2 text-right font-mono tabular-nums whitespace-nowrap">
                            <div className="text-amber-300">{fmtSealWan(stock.seal_amount)}</div>
                            <div className="text-[10px] text-slate-400">
                              {stock.lu_limit_order != null && stock.lu_limit_order > 0 ? (
                                <>
                                  <span className="text-red-300">高{fmtSealWan(stock.lu_limit_order)}</span>
                                  {stock.seal_retain_ratio != null && (
                                    <span
                                      className={`ml-1 ${
                                        stock.seal_retain_ratio < 25 ? 'text-emerald-400' : 'text-slate-500'
                                      }`}
                                    >
                                      ({stock.seal_retain_ratio.toFixed(0)}%)
                                    </span>
                                  )}
                                </>
                              ) : (
                                '--'
                              )}
                            </div>
                          </td>
                          <td className="py-2 px-2 text-right font-mono tabular-nums whitespace-nowrap">
                            <div className="text-slate-200">{fmtSealWan(stock.turnover_amount)}</div>
                            <div className="text-[10px] text-cyan-300">
                              {stock.board_turnover_amount != null && stock.board_turnover_amount > 0
                                ? `板${fmtSealWan(stock.board_turnover_amount)}${
                                    stock.board_turnover_ratio != null
                                      ? `(${stock.board_turnover_ratio.toFixed(0)}%)`
                                      : ''
                                  }`
                                : '--'}
                            </div>
                          </td>
                          <td className="py-2 px-2 text-right font-mono tabular-nums text-slate-400 whitespace-nowrap">
                            {stock.turnover_rate != null ? `${stock.turnover_rate.toFixed(1)}%` : '--'}
                            {' / '}
                            {stock.circ_mv != null ? `${stock.circ_mv.toFixed(0)}亿` : '--'}
                          </td>
                          <td className="py-2 px-3">
                            <div className="flex flex-wrap items-center gap-1">
                              {concepts.map((c) => (
                                <button
                                  key={c}
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    onOpenConcept?.(c);
                                  }}
                                  className="inline-flex items-center gap-0.5 text-[10px] px-1.5 py-0.5 rounded bg-amber-500/12 text-amber-200 border border-amber-500/30 hover:bg-amber-500/25 hover:border-amber-400 transition"
                                  title={`查看「${c}」概念全部成分股`}
                                >
                                  <Tag className="w-2.5 h-2.5 opacity-70" />
                                  {c}
                                </button>
                              ))}
                              {concepts.length === 0 && (
                                <span className="text-[11px] text-slate-500 truncate max-w-[200px]">
                                  {stock.reason || stock.industry || '—'}
                                </span>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                </tbody>
              </table>
            </div>
          ) : (
            effectiveLadder.tiers.map((tier) => {
              const isFirstBoard = tier.lianban_days === 1;
              const filteredStocks = selectedTheme
                ? tier.stocks.filter((s) => selectedTheme.tsCodes.has(s.ts_code))
                : tier.stocks;

              if (selectedTheme && filteredStocks.length === 0) return null;

              const visibleStocks =
                isFirstBoard && !expandFirstBoard && !selectedTheme
                  ? filteredStocks.slice(0, 12)
                  : filteredStocks;

              const tierBadgeCls =
                tier.lianban_days >= 5
                  ? 'bg-gradient-to-r from-amber-500/30 to-red-500/30 text-amber-200 border-amber-400/50'
                  : tier.lianban_days >= 3
                  ? 'bg-red-500/20 text-red-200 border-red-500/40'
                  : tier.lianban_days === 2
                  ? 'bg-rose-500/15 text-rose-300 border-rose-500/30'
                  : 'bg-slate-800 text-slate-300 border-slate-700';

              return (
                <div key={tier.lianban_days} className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span
                        className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-xs font-bold font-mono border ${tierBadgeCls}`}
                      >
                        <Layers className="w-3 h-3" />
                        {tier.lianban_days === 1 ? '首板' : `${tier.lianban_days}连板`}
                      </span>
                      <span className="text-[11px] font-mono text-slate-500">
                        {filteredStocks.length} 家
                      </span>
                    </div>
                    {isFirstBoard && !selectedTheme && filteredStocks.length > 12 && (
                      <button
                        onClick={() => setExpandFirstBoard((e) => !e)}
                        className="text-[11px] text-amber-400 hover:text-amber-300 transition"
                      >
                        {expandFirstBoard ? '收起首板' : `展开全部首板 (${filteredStocks.length})`}
                      </button>
                    )}
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 2xl:grid-cols-3 gap-2">
                    {visibleStocks.map((stock) => {
                      const seal = sealStyleMeta(stock.seal_style);
                      const board = boardBadgeMeta(stock.board_type, stock.is_st);
                      const isActive = activeStockCode === stock.ts_code;

                      return (
                        <button
                          key={stock.ts_code}
                          onClick={() => handleCardClick(stock)}
                          className={`text-left rounded-lg p-2.5 border transition group ${
                            isActive
                              ? 'bg-red-500/10 border-red-500/60 shadow-md shadow-red-500/10'
                              : 'bg-terminal-bg/80 border-terminal-border hover:border-slate-500 hover:bg-terminal-elevated/90'
                          }`}
                        >
                          <div className="flex items-center justify-between gap-1">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="font-semibold text-sm text-slate-100 group-hover:text-white truncate">
                                {stock.name}
                              </span>
                              <span className="font-mono text-[11px] text-slate-500">
                                {stock.ts_code.split('.')[0]}
                              </span>
                              {board && (
                                <span className={`text-[10px] px-1 rounded border ${board.cls}`}>
                                  {board.label}
                                </span>
                              )}
                              <span className={`text-[10px] px-1 rounded border ${seal.cls}`}>
                                {seal.label}
                              </span>
                              {stock.multi_board_tag && stock.multi_board_tag.includes('天') && (
                                <span className="text-[10px] px-1 rounded bg-amber-500/20 text-amber-200 border border-amber-500/40 font-mono shrink-0">
                                  {stock.multi_board_tag}
                                </span>
                              )}
                            </div>

                            <span className="font-mono text-[11px] text-slate-400 shrink-0">
                              {stock.first_seal_hhmm || '--:--'}
                            </span>
                          </div>

                          {stock.regulatory?.badge && (
                            <div className="mt-1">
                              <span
                                className={`inline-flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded border font-mono ${
                                  stock.regulatory.risk_level === 'triggered'
                                    ? 'bg-red-500/20 text-red-200 border-red-500/50'
                                    : stock.regulatory.risk_level === 'imminent'
                                    ? 'bg-amber-500/20 text-amber-200 border-amber-500/50'
                                    : 'bg-cyan-500/10 text-cyan-300 border-cyan-500/30'
                                }`}
                              >
                                <ShieldAlert className="w-2.5 h-2.5" />
                                {stock.regulatory.badge} (10日{stock.regulatory.dev_10d > 0 ? '+' : ''}
                                {stock.regulatory.dev_10d.toFixed(0)}%)
                              </span>
                            </div>
                          )}

                          <div
                            className="mt-1 text-[11px] text-amber-200/85 truncate"
                            title={stock.reason}
                          >
                            {stock.reason || stock.industry || '—'}
                          </div>

                          {/* Clickable Concept Capsules -> Reverse-lookup all stocks in that concept */}
                          {onOpenConcept && ((stock.concepts_list && stock.concepts_list.length > 0) || stock.reason_themes.length > 0) && (
                            <div className="mt-1.5 flex flex-wrap gap-1">
                              {(stock.concepts_list && stock.concepts_list.length > 0
                                ? stock.concepts_list
                                : stock.reason_themes
                              )
                                .slice(0, 4)
                                .map((c) => (
                                  <span
                                    key={c}
                                    role="button"
                                    tabIndex={0}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      onOpenConcept(c);
                                    }}
                                    onKeyDown={(e) => {
                                      if (e.key === 'Enter') {
                                        e.stopPropagation();
                                        onOpenConcept(c);
                                      }
                                    }}
                                    className="inline-flex items-center gap-0.5 text-[10px] px-1.5 py-0.5 rounded bg-terminal-surface text-slate-300 border border-terminal-border/90 hover:border-amber-400/70 hover:text-amber-200 hover:bg-amber-500/15 transition"
                                    title={`点击查看「${c}」概念下所有股票`}
                                  >
                                    {c}
                                  </span>
                                ))}
                            </div>
                          )}

                          <div className="mt-1.5 pt-1 border-t border-terminal-border/50 space-y-0.5 text-[10px] font-mono tabular-nums text-slate-400">
                            <div className="flex items-center justify-between gap-1.5">
                              <div className="flex items-center gap-1.5 min-w-0 truncate">
                                <span title="收盘封单金额">
                                  封 <b className="text-amber-300">{fmtSealWan(stock.seal_amount)}</b>
                                </span>
                                {stock.lu_limit_order != null && stock.lu_limit_order > 0 && (
                                  <span title="盘中最大封单金额（及收盘封单留存率）">
                                    高{' '}
                                    <b
                                      className={
                                        stock.lu_limit_order >= 10000 ? 'text-red-300' : 'text-slate-200'
                                      }
                                    >
                                      {fmtSealWan(stock.lu_limit_order)}
                                    </b>
                                    {stock.seal_retain_ratio != null && (
                                      <span
                                        className={`ml-0.5 ${
                                          stock.seal_retain_ratio < 25
                                            ? 'text-emerald-400'
                                            : stock.seal_retain_ratio >= 60
                                            ? 'text-amber-300/90'
                                            : 'text-slate-500'
                                        }`}
                                      >
                                        ({stock.seal_retain_ratio.toFixed(0)}%)
                                      </span>
                                    )}
                                  </span>
                                )}
                              </div>
                              <div className="flex items-center gap-1.5 shrink-0">
                                {stock.zt_quality_tag &&
                                  (stock.zt_quality_tag === '巨单强封' ||
                                    stock.zt_quality_tag === '强封锁筹' ||
                                    stock.zt_quality_tag === '撤单漏单' ||
                                    stock.zt_quality_tag === '放量烂板') && (
                                    <span
                                      className={`px-1 rounded text-[9px] border ${
                                        stock.zt_quality_tag === '巨单强封' || stock.zt_quality_tag === '强封锁筹'
                                          ? 'bg-red-500/15 text-red-200 border-red-500/40'
                                          : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                                      }`}
                                    >
                                      {stock.zt_quality_tag}
                                    </span>
                                  )}
                                <span>
                                  {stock.open_times > 0 ? (
                                    <span className="text-cyan-300">{stock.open_times}开</span>
                                  ) : (
                                    '0开'
                                  )}
                                </span>
                              </div>
                            </div>

                            <div className="flex items-center justify-between gap-1.5">
                              <span title="涨停日全天成交额">额 {fmtSealWan(stock.turnover_amount)}</span>
                              <span
                                className="text-cyan-300/90"
                                title={`涨停价位板上成交额${
                                  stock.board_turnover_ratio != null
                                    ? `（占全天 ${stock.board_turnover_ratio.toFixed(0)}%）`
                                    : ''
                                }${
                                  stock.seal_to_turnover != null ? ` · 封成比 ${stock.seal_to_turnover}` : ''
                                }`}
                              >
                                板上 {fmtSealWan(stock.board_turnover_amount)}
                              </span>
                              <span>
                                换 {stock.turnover_rate != null ? `${stock.turnover_rate.toFixed(1)}%` : '--'}
                              </span>
                              <span>
                                竞{' '}
                                <span className={pctColorClass(stock.auction_pct)}>
                                  {stock.auction_pct != null
                                    ? `${stock.auction_pct > 0 ? '+' : ''}${stock.auction_pct.toFixed(1)}%`
                                    : '--'}
                                </span>
                              </span>
                              <span>{stock.circ_mv != null ? `${stock.circ_mv.toFixed(0)}亿` : '--'}</span>
                            </div>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
};
