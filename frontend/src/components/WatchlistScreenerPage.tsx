import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpRight,
  Calendar,
  ChevronDown,
  ChevronRight,
  Filter,
  Flame,
  FolderPlus,
  Layers,
  Play,
  Plus,
  Radio,
  RefreshCw,
  Sparkles,
  Star,
  Trash2,
} from 'lucide-react';
import { api } from '../api/client';
import type { QueueItem, WatchlistGroup } from '../types/market';
import { fmtPct, pctColorClass } from '../utils/format';

interface WatchlistScreenerPageProps {
  tradeDate: string;
  isLiveMode?: boolean;
  isLiveSession?: boolean;
  focusGroupId?: number | null;
  refreshKey?: number;
  onOpenStock: (tsCode: string, queue: QueueItem[], title: string) => void;
  onOpenConcept?: (conceptName: string) => void;
  onSendToRadar?: (title: string, codes: string[]) => void;
  onOpenPeriodImport?: (conceptName?: string) => void;
}

export const WatchlistScreenerPage: React.FC<WatchlistScreenerPageProps> = ({
  tradeDate,
  isLiveMode = false,
  isLiveSession = false,
  focusGroupId = null,
  refreshKey = 0,
  onOpenStock,
  onOpenConcept,
  onSendToRadar,
  onOpenPeriodImport,
}) => {
  const [subTab, setSubTab] = useState<'watchlist' | 'screener'>('watchlist');

  // Watchlist state
  const [groups, setGroups] = useState<WatchlistGroup[]>([]);
  const [isLiveQuotes, setIsLiveQuotes] = useState(false);
  const [liveTs, setLiveTs] = useState('');
  const [activeGroupId, setActiveGroupId] = useState<number | null>(null);
  const [newGroupName, setNewGroupName] = useState('');
  const [addCode, setAddCode] = useState('');
  const [lookbackDays, setLookbackDays] = useState<number>(5);
  const [runningAuto, setRunningAuto] = useState(false);
  const [autoMsg, setAutoMsg] = useState('');
  const [dailyTypeFilter, setDailyTypeFilter] = useState<'all' | 'daily_zt' | 'daily_zb' | 'daily_dt'>('all');
  const [showOlderDates, setShowOlderDates] = useState(false);
  const [secOpen, setSecOpen] = useState({ concept: true, smart: true, daily: true, manual: true });

  // Screener state
  const [presets, setPresets] = useState<Array<{ id: string; name: string; desc: string; tag: string }>>([]);
  const [activePreset, setActivePreset] = useState('zt_first_pullback');
  const [customMinPct, setCustomMinPct] = useState('-5');
  const [customMaxPct, setCustomMaxPct] = useState('11');
  const [customMaxMv, setCustomMaxMv] = useState('150');
  const [customMinZt10d, setCustomMinZt10d] = useState('1');
  const [customKeyword, setCustomKeyword] = useState('');
  const [customBoard, setCustomBoard] = useState('all');
  const [screenerItems, setScreenerItems] = useState<Array<any>>([]);
  const [screening, setScreening] = useState(false);

  const loadGroups = () => {
    api.getWatchlistGroups(tradeDate, isLiveMode).then((r) => {
      setGroups(r.groups);
      setIsLiveQuotes(Boolean(r.is_live));
      setLiveTs(r.live_timestamp || '');
      if (r.groups.length > 0 && (activeGroupId === null || !r.groups.some((g) => g.id === activeGroupId))) {
        const firstNonEmpty =
          r.groups.find((g) => g.group_type === 'concept_cluster' && g.count > 0) ||
          r.groups.find((g) => g.group_type === 'daily_zt' && g.count > 0) ||
          r.groups[0];
        setActiveGroupId(firstNonEmpty.id);
      }
    });
  };

  const handleRunAutomations = async (days = lookbackDays) => {
    setRunningAuto(true);
    setAutoMsg('');
    try {
      const res = await api.runWatchlistAutomations({
        trade_date: tradeDate || undefined,
        lookback_days: days,
        backfill_recent_days: 5,
      });
      setAutoMsg(
        `已刷新：近${days}日概念池 ${res.concept_clusters?.groups_created ?? 0} 组 · 作战池 4 组 · 每日涨跌停归档 (${res.elapsed_seconds}s)`,
      );
      loadGroups();
    } catch (err: any) {
      setAutoMsg(`刷新失败: ${err.message}`);
    } finally {
      setRunningAuto(false);
    }
  };

  const partitioned = useMemo(() => {
    const special = groups.filter(
      (g) =>
        g.group_type === 'special_live' ||
        g.group_type === 'special_ssp' ||
        g.group_type === 'normal_live' ||
        g.group_type === 'normal_ssn',
    );
    const manual = groups.filter((g) => !g.group_type || g.group_type === 'manual');
    const concept = groups.filter((g) => g.group_type === 'concept_cluster');
    const smart = groups.filter((g) => g.group_type === 'smart_pool');
    const dailyAll = groups.filter((g) =>
      g.group_type === 'daily_zt' || g.group_type === 'daily_zb' || g.group_type === 'daily_dt',
    );
    const dailyFiltered =
      dailyTypeFilter === 'all' ? dailyAll : dailyAll.filter((g) => g.group_type === dailyTypeFilter);
    return { special, manual, concept, smart, dailyAll, dailyFiltered };
  }, [groups, dailyTypeFilter]);

  useEffect(() => {
    loadGroups();
  }, [tradeDate, isLiveMode, refreshKey]);

  useEffect(() => {
    if (focusGroupId) {
      setSubTab('watchlist');
      setActiveGroupId(focusGroupId);
    }
  }, [focusGroupId]);

  // Auto-refresh watchlist live quotes every 10s during live trading session
  useEffect(() => {
    if (!isLiveMode || !isLiveSession || subTab !== 'watchlist') return;
    const timer = setInterval(() => {
      loadGroups();
    }, 10000);
    return () => clearInterval(timer);
  }, [tradeDate, isLiveMode, isLiveSession, subTab]);

  useEffect(() => {
    api.getScreenerPresets().then((r) => setPresets(r.presets));
  }, []);

  const runScreen = async (presetId = activePreset) => {
    if (!tradeDate) return;
    setScreening(true);
    try {
      const params =
        presetId === 'custom'
          ? {
              min_pct: Number(customMinPct),
              max_pct: Number(customMaxPct),
              max_circ_mv: Number(customMaxMv),
              min_zt_10d: Number(customMinZt10d),
              keyword: customKeyword,
              board_filter: customBoard,
            }
          : {};
      const res = await api.runScreener(tradeDate, presetId, params);
      setScreenerItems(res.items);
    } finally {
      setScreening(false);
    }
  };

  useEffect(() => {
    if (subTab === 'screener' && tradeDate) {
      runScreen(activePreset);
    }
  }, [subTab, tradeDate, activePreset]);

  const activeGroup = groups.find((g) => g.id === activeGroupId) || groups[0];

  const handleCreateGroup = async () => {
    if (!newGroupName.trim()) return;
    await api.createWatchlistGroup(newGroupName.trim());
    setNewGroupName('');
    loadGroups();
  };

  const handleQuickAddCode = async () => {
    if (!addCode.trim() || !activeGroup) return;
    const sr = await api.searchStocks(addCode.trim(), 1);
    const code = sr.items[0]?.ts_code || addCode.trim().toUpperCase();
    await api.addWatchlistItem({ group_id: activeGroup.id, ts_code: code, added_date: tradeDate });
    setAddCode('');
    loadGroups();
  };

  return (
    <div className="max-w-[2460px] mx-auto space-y-3">
      {/* Sub-tab header */}
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center bg-terminal-surface rounded-lg border border-terminal-border p-1 text-xs">
          <button
            onClick={() => setSubTab('watchlist')}
            className={`px-3.5 py-1.5 rounded-md font-semibold flex items-center gap-1.5 transition ${
              subTab === 'watchlist' ? 'bg-amber-500/20 text-amber-200 border border-amber-500/40' : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <Star className="w-3.5 h-3.5" /> 短线自选分组
          </button>
          <button
            onClick={() => setSubTab('screener')}
            className={`px-3.5 py-1.5 rounded-md font-semibold flex items-center gap-1.5 transition ${
              subTab === 'screener' ? 'bg-red-500/20 text-red-200 border border-red-500/40' : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <Filter className="w-3.5 h-3.5" /> 短线 5 大战法选股器
          </button>
        </div>

        <div className="flex items-center gap-2 flex-wrap text-xs">
          <div className="flex items-center gap-1 bg-terminal-surface border border-terminal-border rounded-md px-2 py-1 text-[11px]">
            <span className="text-slate-400">概念共振窗口:</span>
            {[3, 5, 10].map((d) => (
              <button
                key={d}
                onClick={() => {
                  setLookbackDays(d);
                  handleRunAutomations(d);
                }}
                disabled={runningAuto}
                className={`px-1.5 py-0.5 rounded font-mono transition ${
                  lookbackDays === d
                    ? 'bg-amber-500/25 text-amber-200 font-bold'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {d}日
              </button>
            ))}
          </div>
          {onOpenPeriodImport && (
            <button
              onClick={() => onOpenPeriodImport('')}
              className="px-3 py-1.5 rounded-md bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/50 inline-flex items-center gap-1.5 text-xs font-semibold transition"
              title="按概念/板块 + 自定义日期段梳理涨停股，一键归入同一个自选分组"
            >
              <FolderPlus className="w-3.5 h-3.5" />
              按概念/板块导入周期涨停
            </button>
          )}
          <button
            onClick={() => handleRunAutomations(lookbackDays)}
            disabled={runningAuto}
            className="px-2.5 py-1.5 rounded-md bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 border border-emerald-500/40 inline-flex items-center gap-1.5 text-xs font-medium disabled:opacity-50"
            title="自动整理当日及近5日涨停/炸板/跌停日期分组、同概念共振池与4大智能作战池"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${runningAuto ? 'animate-spin' : ''}`} />
            刷新全部自动分组
          </button>
          {isLiveQuotes && (
            <span className="inline-flex items-center gap-1 text-[11px] font-mono px-2 py-1 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/40">
              <Radio className="w-3 h-3 animate-pulse" />
              实时行情 {liveTs || ''}
            </span>
          )}
          <span className="text-xs font-mono text-slate-500">基准日：{tradeDate}</span>
        </div>
      </div>

      {autoMsg && (
        <div className="px-3 py-1.5 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-xs text-emerald-200 flex items-center justify-between">
          <span>{autoMsg}</span>
          <button onClick={() => setAutoMsg('')} className="text-slate-400 hover:text-white text-[11px]">
            关闭
          </button>
        </div>
      )}

      {subTab === 'watchlist' ? (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 items-start">
          {/* Left Partitioned Groups Sidebar */}
          <div className="lg:col-span-3 rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-3 max-h-[calc(100vh-148px)] overflow-y-auto">
            {/* Section 0: Pinned Special & SSP Pattern Groups */}
            {partitioned.special.length > 0 && (
              <div className="space-y-1 pb-2.5 border-b border-terminal-border/70">
                <div className="flex items-center justify-between text-[11px] font-semibold text-amber-300 py-0.5">
                  <span className="flex items-center gap-1">
                    <Sparkles className="w-3.5 h-3.5 text-amber-400" />
                    形态猎手专用组 (Special/SSP · Normal/SSN)
                  </span>
                </div>
                <div className="space-y-1 pl-1">
                  {partitioned.special.map((g) => (
                    <div
                      key={g.id}
                      onClick={() => setActiveGroupId(g.id)}
                      className={`px-2.5 py-1.5 rounded-lg cursor-pointer flex items-center justify-between text-xs border transition ${
                        activeGroup?.id === g.id
                          ? 'bg-amber-500/20 border-amber-500/55 text-slate-100'
                          : 'bg-terminal-bg/80 border-amber-500/20 text-slate-200 hover:bg-terminal-hover'
                      }`}
                    >
                      <span className="flex items-center gap-1.5 min-w-0">
                        <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: g.color }} />
                        <span className="truncate font-semibold">{g.name}</span>
                      </span>
                      <span className="font-mono text-[11px] text-amber-300 shrink-0">
                        {g.group_type === 'special_live' && g.meta?.special_open === false ? '🔒14:00' : g.count}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Section 1: Recent Concept Resonance Clusters */}
            <div className="space-y-1">
              <button
                onClick={() => setSecOpen((s) => ({ ...s, concept: !s.concept }))}
                className="w-full flex items-center justify-between text-[11px] font-semibold text-amber-300 py-0.5"
              >
                <span className="flex items-center gap-1">
                  {secOpen.concept ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                  <Flame className="w-3.5 h-3.5 text-orange-400" />
                  近期同概念共振池 ({partitioned.concept.length})
                </span>
              </button>
              {secOpen.concept && (
                <div className="space-y-1 pl-1">
                  {partitioned.concept.length === 0 ? (
                    <div className="text-[11px] text-slate-500 px-2 py-1">点击右上角刷新自动生成</div>
                  ) : (
                    partitioned.concept.map((g) => (
                      <div
                        key={g.id}
                        onClick={() => setActiveGroupId(g.id)}
                        className={`px-2.5 py-1.5 rounded-lg cursor-pointer flex items-center justify-between text-xs border transition ${
                          activeGroup?.id === g.id
                            ? 'bg-orange-500/15 border-orange-500/45 text-slate-100'
                            : 'bg-terminal-bg/60 border-transparent text-slate-300 hover:bg-terminal-hover'
                        }`}
                      >
                        <span className="flex items-center gap-1.5 min-w-0">
                          <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: g.color }} />
                          <span className="truncate font-medium">{g.name}</span>
                        </span>
                        <span className="font-mono text-[11px] text-slate-400 shrink-0">{g.count}</span>
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>

            {/* Section 2: Smart Combat Pools */}
            <div className="space-y-1 border-t border-terminal-border/70 pt-2.5">
              <button
                onClick={() => setSecOpen((s) => ({ ...s, smart: !s.smart }))}
                className="w-full flex items-center justify-between text-[11px] font-semibold text-cyan-300 py-0.5"
              >
                <span className="flex items-center gap-1">
                  {secOpen.smart ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                  <Sparkles className="w-3.5 h-3.5 text-cyan-400" />
                  每日智能作战池 ({partitioned.smart.length})
                </span>
              </button>
              {secOpen.smart && (
                <div className="space-y-1 pl-1">
                  {partitioned.smart.map((g) => (
                    <div
                      key={g.id}
                      onClick={() => setActiveGroupId(g.id)}
                      className={`px-2.5 py-1.5 rounded-lg cursor-pointer flex items-center justify-between text-xs border transition ${
                        activeGroup?.id === g.id
                          ? 'bg-cyan-500/15 border-cyan-500/45 text-slate-100'
                          : 'bg-terminal-bg/60 border-transparent text-slate-300 hover:bg-terminal-hover'
                      }`}
                    >
                      <span className="flex items-center gap-1.5 min-w-0">
                        <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: g.color }} />
                        <span className="truncate font-medium">{g.name}</span>
                      </span>
                      <span className="font-mono text-[11px] text-slate-400 shrink-0">{g.count}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Section 3: Daily Date Archive Groups (ZT / ZB / DT) */}
            <div className="space-y-1.5 border-t border-terminal-border/70 pt-2.5">
              <div className="flex items-center justify-between">
                <button
                  onClick={() => setSecOpen((s) => ({ ...s, daily: !s.daily }))}
                  className="flex items-center gap-1 text-[11px] font-semibold text-red-300 py-0.5"
                >
                  {secOpen.daily ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                  <Calendar className="w-3.5 h-3.5 text-red-400" />
                  每日涨跌停归档 ({partitioned.dailyAll.length})
                </button>
                {secOpen.daily && (
                  <div className="flex items-center gap-0.5 text-[10px]">
                    {(
                      [
                        ['all', '全'],
                        ['daily_zt', '涨'],
                        ['daily_zb', '炸'],
                        ['daily_dt', '跌'],
                      ] as const
                    ).map(([k, lbl]) => (
                      <button
                        key={k}
                        onClick={() => setDailyTypeFilter(k)}
                        className={`px-1.5 py-0.5 rounded ${
                          dailyTypeFilter === k ? 'bg-red-500/25 text-red-200 font-bold' : 'text-slate-500 hover:text-slate-300'
                        }`}
                      >
                        {lbl}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              {secOpen.daily && (
                <div className="space-y-1 pl-1">
                  {(showOlderDates ? partitioned.dailyFiltered : partitioned.dailyFiltered.slice(0, 9)).map((g) => (
                    <div
                      key={g.id}
                      onClick={() => setActiveGroupId(g.id)}
                      className={`px-2.5 py-1.5 rounded-lg cursor-pointer flex items-center justify-between text-xs border transition ${
                        activeGroup?.id === g.id
                          ? 'bg-red-500/15 border-red-500/45 text-slate-100'
                          : 'bg-terminal-bg/60 border-transparent text-slate-300 hover:bg-terminal-hover'
                      }`}
                    >
                      <span className="flex items-center gap-1.5 min-w-0">
                        <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: g.color }} />
                        <span className="truncate font-mono text-[11px]">{g.name}</span>
                      </span>
                      <div className="flex items-center gap-1.5 shrink-0 font-mono text-[10px]">
                        {g.avg_gain_since_added != null && g.ref_date !== tradeDate && (
                          <span className={pctColorClass(g.avg_gain_since_added)}>
                            {fmtPct(g.avg_gain_since_added, 1)}
                          </span>
                        )}
                        <span className="text-slate-500">{g.count}</span>
                      </div>
                    </div>
                  ))}
                  {partitioned.dailyFiltered.length > 9 && (
                    <button
                      onClick={() => setShowOlderDates((v) => !v)}
                      className="w-full py-1 text-[10px] text-amber-400 hover:text-amber-300 text-center"
                    >
                      {showOlderDates ? '收起更早日期' : `展开全部 ${partitioned.dailyFiltered.length} 个日期分组`}
                    </button>
                  )}
                </div>
              )}
            </div>

            {/* Section 4: User Manual Watchlist Groups */}
            <div className="space-y-1.5 border-t border-terminal-border/70 pt-2.5">
              <button
                onClick={() => setSecOpen((s) => ({ ...s, manual: !s.manual }))}
                className="w-full flex items-center justify-between text-[11px] font-semibold text-slate-200 py-0.5"
              >
                <span className="flex items-center gap-1">
                  {secOpen.manual ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                  <Star className="w-3.5 h-3.5 text-amber-400" />
                  我的手动分组 ({partitioned.manual.length})
                </span>
              </button>
              {secOpen.manual && (
                <div className="space-y-1 pl-1">
                  {partitioned.manual.map((g) => (
                    <div
                      key={g.id}
                      onClick={() => setActiveGroupId(g.id)}
                      className={`px-2.5 py-1.5 rounded-lg cursor-pointer flex items-center justify-between text-xs border transition ${
                        activeGroup?.id === g.id
                          ? 'bg-terminal-elevated border-amber-500/40 text-slate-100'
                          : 'bg-terminal-bg/60 border-transparent text-slate-400 hover:bg-terminal-hover'
                      }`}
                    >
                      <span className="flex items-center gap-1.5 min-w-0">
                        <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: g.color }} />
                        <span className="truncate font-medium">{g.name}</span>
                      </span>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <span className="font-mono text-[11px] text-slate-400">{g.count}</span>
                        {g.id > 4 && (
                          <button
                            onClick={async (e) => {
                              e.stopPropagation();
                              await api.deleteWatchlistGroup(g.id);
                              loadGroups();
                            }}
                            className="text-slate-600 hover:text-red-400"
                          >
                            <Trash2 className="w-3 h-3" />
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                  <div className="pt-1.5 flex gap-1.5">
                    <input
                      value={newGroupName}
                      onChange={(e) => setNewGroupName(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && handleCreateGroup()}
                      placeholder="新建手动分组..."
                      className="flex-1 bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-xs text-slate-200 focus:outline-none"
                    />
                    <button
                      onClick={handleCreateGroup}
                      className="px-2 py-1 rounded bg-terminal-elevated border border-terminal-border text-xs text-slate-200 hover:border-amber-500/50"
                    >
                      <Plus className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Right Group Table */}
          <div className="lg:col-span-9 rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
            <div className="px-4 py-2.5 border-b border-terminal-border flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-sm font-bold text-slate-100">{activeGroup?.name || '自选池'}</span>
                <span className="text-xs font-mono text-slate-400">({activeGroup?.count ?? 0} 只)</span>
                {activeGroup?.avg_gain_since_added != null && activeGroup.ref_date !== tradeDate && (
                  <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-terminal-bg border border-terminal-border">
                    入池至今均涨{' '}
                    <b className={pctColorClass(activeGroup.avg_gain_since_added)}>
                      {fmtPct(activeGroup.avg_gain_since_added)}
                    </b>
                    {activeGroup.red_ratio != null && (
                      <span className="text-slate-400 ml-1">· 红盘率 {activeGroup.red_ratio}%</span>
                    )}
                  </span>
                )}
                {activeGroup?.meta?.desc && (
                  <span className="text-[11px] text-slate-500 hidden xl:inline">{activeGroup.meta.desc}</span>
                )}
              </div>

              <div className="flex items-center gap-2 flex-wrap">
                {(!activeGroup?.group_type || activeGroup.group_type === 'manual') && (
                  <>
                    <input
                      value={addCode}
                      onChange={(e) => setAddCode(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && handleQuickAddCode()}
                      placeholder="输入代码/简称回车添加..."
                      className="bg-terminal-bg border border-terminal-border rounded-md px-2.5 py-1 text-xs text-slate-200 w-44 focus:outline-none focus:border-amber-500/60"
                    />
                    <button
                      onClick={handleQuickAddCode}
                      className="px-2.5 py-1 rounded-md bg-amber-500/20 text-amber-200 border border-amber-500/40 text-xs"
                    >
                      添加
                    </button>
                  </>
                )}
                {activeGroup?.meta?.concept_name && onOpenConcept && (
                  <button
                    onClick={() => onOpenConcept(activeGroup.meta!.concept_name)}
                    className="px-2.5 py-1 rounded-md bg-amber-500/15 hover:bg-amber-500/25 text-amber-200 border border-amber-500/40 text-xs flex items-center gap-1"
                    title="打开概念抽屉查看该概念下全部A股成分（含未涨停补涨股）"
                  >
                    <Layers className="w-3.5 h-3.5" /> 查概念全成分
                  </button>
                )}
                {activeGroup && activeGroup.items.length > 0 && onSendToRadar && (
                  <button
                    onClick={() =>
                      onSendToRadar(
                        activeGroup.name,
                        activeGroup.items.map((x) => x.ts_code),
                      )
                    }
                    className="px-2.5 py-1 rounded-md bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 border border-emerald-500/40 text-xs flex items-center gap-1"
                    title="仅监控该分组股票的盘中实时报价与异动预警"
                  >
                    <Radio className="w-3.5 h-3.5" /> 送入盘中雷达
                  </button>
                )}
                {activeGroup && activeGroup.items.length > 0 && (
                  <button
                    onClick={() => {
                      const q: QueueItem[] = activeGroup.items.map((x) => ({
                        ts_code: x.ts_code,
                        name: x.name,
                        badge: x.tag || x.status_badge || '自选',
                        pct_chg: x.pct_chg,
                        subtext: x.remark,
                      }));
                      onOpenStock(q[0].ts_code, q, `分组: ${activeGroup.name}`);
                    }}
                    className="px-2.5 py-1 rounded-md bg-red-500/20 text-red-200 border border-red-500/40 text-xs flex items-center gap-1"
                  >
                    整组刷图 <ArrowUpRight className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-xs font-mono tabular-nums">
                <thead className="bg-terminal-bg/80 text-slate-400 border-b border-terminal-border text-left">
                  <tr>
                    <th className="py-2 px-3">标的</th>
                    <th className="py-2 px-3">状态</th>
                    <th className="py-2 px-3 text-right">{isLiveQuotes ? '现价(实时)' : '收盘价'}</th>
                    <th className="py-2 px-3 text-right">当日涨跌</th>
                    <th className="py-2 px-3 text-right">入池日/价</th>
                    <th className="py-2 px-3 text-right">入池后累计</th>
                    <th className="py-2 px-3 text-right">成交额</th>
                    <th className="py-2 px-3">行业</th>
                    <th className="py-2 px-3 text-right">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-terminal-border/40">
                  {!activeGroup || activeGroup.items.length === 0 ? (
                    <tr>
                      <td colSpan={9} className="py-10 text-center text-slate-500 font-sans">
                        该分组暂无自选股，可在上方快捷添加或在天梯/看图台点击 ⭐ 加入
                      </td>
                    </tr>
                  ) : (
                    activeGroup.items.map((it) => {
                      const q: QueueItem[] = activeGroup.items.map((x) => ({
                        ts_code: x.ts_code,
                        name: x.name,
                        badge: x.status_badge || '自选',
                        pct_chg: x.pct_chg,
                      }));
                      return (
                        <tr
                          key={it.ts_code}
                          onClick={() => onOpenStock(it.ts_code, q, `自选: ${activeGroup.name}`)}
                          className="hover:bg-terminal-hover/60 cursor-pointer transition"
                        >
                          <td className="py-2 px-3 font-sans">
                            <div className="flex items-center gap-1.5">
                              <span className="font-semibold text-slate-100">{it.name}</span>
                              <span className="font-mono text-[11px] text-slate-500">{it.ts_code}</span>
                              {it.risk_ann_count > 0 && (
                                <span className="text-[10px] px-1 rounded bg-red-500/20 text-red-300 flex items-center gap-0.5">
                                  <AlertTriangle className="w-2.5 h-2.5" /> 雷
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="py-2 px-3">
                            <div className="flex items-center gap-1 flex-wrap">
                              {it.tag && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-200 border border-amber-500/35 whitespace-nowrap">
                                  {it.tag}
                                </span>
                              )}
                              {it.status_badge && it.status_badge !== it.tag && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-red-500/20 text-red-300 whitespace-nowrap">
                                  {it.status_badge}
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="py-2 px-3 text-right text-slate-200">{it.close?.toFixed(2) ?? '--'}</td>
                          <td className={`py-2 px-3 text-right font-bold ${pctColorClass(it.pct_chg)}`}>
                            {fmtPct(it.pct_chg)}
                          </td>
                          <td className="py-2 px-3 text-right text-slate-400">
                            {it.added_date ? `${it.added_date.slice(5)} / ${it.added_price?.toFixed(2) ?? '--'}` : '--'}
                          </td>
                          <td className={`py-2 px-3 text-right font-bold ${pctColorClass(it.gain_since_added)}`}>
                            {fmtPct(it.gain_since_added)}
                          </td>
                          <td className="py-2 px-3 text-right text-slate-400">
                            {it.amount_yi != null ? `${it.amount_yi}亿` : '--'}
                          </td>
                          <td className="py-2 px-3 font-sans text-slate-400 max-w-[200px] truncate" title={it.remark || it.industry}>
                            {it.remark || it.industry || '--'}
                          </td>
                          <td className="py-2 px-3 text-right">
                            <button
                              onClick={async (e) => {
                                e.stopPropagation();
                                await api.removeWatchlistItem(activeGroup.id, it.ts_code);
                                loadGroups();
                              }}
                              className="text-slate-500 hover:text-red-400 p-1"
                              title="移出自选"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          {/* 5 Preset Strategy Cards + Custom */}
          <div className="grid grid-cols-1 md:grid-cols-3 xl:grid-cols-6 gap-2">
            {presets.map((p) => (
              <button
                key={p.id}
                onClick={() => setActivePreset(p.id)}
                className={`text-left rounded-xl p-3 border transition ${
                  activePreset === p.id
                    ? 'bg-red-500/12 border-red-500/50'
                    : 'bg-terminal-surface border-terminal-border hover:border-slate-500'
                }`}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="text-xs font-bold text-slate-100">{p.name}</span>
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 shrink-0">
                    {p.tag}
                  </span>
                </div>
                <div className="mt-1 text-[11px] text-slate-400 leading-snug line-clamp-2">{p.desc}</div>
              </button>
            ))}
            <button
              onClick={() => setActivePreset('custom')}
              className={`text-left rounded-xl p-3 border transition ${
                activePreset === 'custom'
                  ? 'bg-cyan-500/12 border-cyan-500/50'
                  : 'bg-terminal-surface border-terminal-border hover:border-slate-500'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold text-slate-100">自定义多因子</span>
                <span className="text-[10px] px-1.5 py-0.5 rounded bg-cyan-500/15 text-cyan-300">自由组合</span>
              </div>
              <div className="mt-1 text-[11px] text-slate-400 leading-snug">
                按涨跌幅、近10日涨停次数、流通市值、板块、题材关键词自由筛选
              </div>
            </button>
          </div>

          {activePreset === 'custom' && (
            <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3 flex flex-wrap items-end gap-2.5 text-xs">
              <div>
                <div className="text-[10px] text-slate-500 mb-1">最小涨幅%</div>
                <input value={customMinPct} onChange={(e) => setCustomMinPct(e.target.value)} className="w-20 bg-terminal-bg border border-terminal-border rounded px-2 py-1 font-mono" />
              </div>
              <div>
                <div className="text-[10px] text-slate-500 mb-1">最大涨幅%</div>
                <input value={customMaxPct} onChange={(e) => setCustomMaxPct(e.target.value)} className="w-20 bg-terminal-bg border border-terminal-border rounded px-2 py-1 font-mono" />
              </div>
              <div>
                <div className="text-[10px] text-slate-500 mb-1">最大流通(亿)</div>
                <input value={customMaxMv} onChange={(e) => setCustomMaxMv(e.target.value)} className="w-24 bg-terminal-bg border border-terminal-border rounded px-2 py-1 font-mono" />
              </div>
              <div>
                <div className="text-[10px] text-slate-500 mb-1">10日最少涨停</div>
                <input value={customMinZt10d} onChange={(e) => setCustomMinZt10d(e.target.value)} className="w-20 bg-terminal-bg border border-terminal-border rounded px-2 py-1 font-mono" />
              </div>
              <div>
                <div className="text-[10px] text-slate-500 mb-1">板块</div>
                <select value={customBoard} onChange={(e) => setCustomBoard(e.target.value)} className="bg-terminal-bg border border-terminal-border rounded px-2 py-1">
                  <option value="all">全部</option>
                  <option value="main">主板10cm</option>
                  <option value="20cm">双创20cm</option>
                  <option value="bse">北交30cm</option>
                </select>
              </div>
              <div>
                <div className="text-[10px] text-slate-500 mb-1">概念/行业词</div>
                <input value={customKeyword} onChange={(e) => setCustomKeyword(e.target.value)} placeholder="如 机器人" className="w-32 bg-terminal-bg border border-terminal-border rounded px-2 py-1" />
              </div>
              <button
                onClick={() => runScreen('custom')}
                className="px-3.5 py-1.5 rounded-md bg-red-500/20 text-red-200 border border-red-500/40 font-semibold flex items-center gap-1"
              >
                <Play className="w-3.5 h-3.5" /> 执行筛选
              </button>
            </div>
          )}

          {/* Results Table */}
          <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
            <div className="px-4 py-2.5 border-b border-terminal-border flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-200">
                筛选结果 ({screenerItems.length} 只) {screening ? '· 计算中...' : ''}
              </span>
              {screenerItems.length > 0 && (
                <button
                  onClick={() => {
                    const q: QueueItem[] = screenerItems.map((x) => ({
                      ts_code: x.ts_code,
                      name: x.name,
                      badge: x.highlight.slice(0, 10),
                      pct_chg: x.pct_chg,
                    }));
                    onOpenStock(q[0].ts_code, q, '选股器结果队列');
                  }}
                  className="px-3 py-1 rounded bg-red-500/20 text-red-200 border border-red-500/40 text-xs flex items-center gap-1"
                >
                  送入看图台 ↑/↓ 逐只过图 <ArrowUpRight className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
            <div className="overflow-x-auto max-h-[540px] overflow-y-auto">
              <table className="w-full text-xs font-mono tabular-nums">
                <thead className="bg-terminal-bg/80 text-slate-400 border-b border-terminal-border sticky top-0 text-left">
                  <tr>
                    <th className="py-2 px-3">标的</th>
                    <th className="py-2 px-3 text-right">收盘</th>
                    <th className="py-2 px-3 text-right">涨跌幅</th>
                    <th className="py-2 px-3 text-right">成交额</th>
                    <th className="py-2 px-3 text-right">流通市值</th>
                    <th className="py-2 px-3">命中特征</th>
                    <th className="py-2 px-3">行业 / 主因</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-terminal-border/40">
                  {screenerItems.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="py-10 text-center text-slate-500 font-sans">
                        当日该战法无命中标的（可切换历史日期或调宽自定义条件）
                      </td>
                    </tr>
                  ) : (
                    screenerItems.map((it) => {
                      const q: QueueItem[] = screenerItems.map((x) => ({
                        ts_code: x.ts_code,
                        name: x.name,
                        badge: '选股',
                        pct_chg: x.pct_chg,
                      }));
                      return (
                        <tr
                          key={it.ts_code}
                          onClick={() => onOpenStock(it.ts_code, q, '选股器结果队列')}
                          className="hover:bg-terminal-hover/60 cursor-pointer"
                        >
                          <td className="py-2 px-3 font-sans">
                            <span className="font-semibold text-slate-100">{it.name}</span>{' '}
                            <span className="font-mono text-[11px] text-slate-500">{it.ts_code}</span>
                          </td>
                          <td className="py-2 px-3 text-right">{it.close?.toFixed(2) ?? '--'}</td>
                          <td className={`py-2 px-3 text-right font-bold ${pctColorClass(it.pct_chg)}`}>
                            {fmtPct(it.pct_chg)}
                          </td>
                          <td className="py-2 px-3 text-right text-slate-300">{it.amount_yi}亿</td>
                          <td className="py-2 px-3 text-right text-slate-400">
                            {it.circ_mv != null ? `${Number(it.circ_mv).toFixed(0)}亿` : '--'}
                          </td>
                          <td className="py-2 px-3 font-sans text-amber-300">{it.highlight}</td>
                          <td className="py-2 px-3 font-sans text-slate-400 truncate max-w-[260px]">
                            {it.reason || it.industry || '--'}
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
