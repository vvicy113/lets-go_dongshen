import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  ArrowLeft,
  ArrowRight,
  Calendar,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Eye,
  EyeOff,
  History,
  Monitor,
  Radio,
  RefreshCw,
  Search,
  Sparkles,
  Tag,
  Wrench,
  Zap,
} from 'lucide-react';
import { api } from '../api/client';
import { DISPLAY_SCALE_OPTIONS, type DisplayScaleMode } from '../hooks/useDisplayScale';
import type { NavEntry } from '../hooks/useNavHistory';
import type { ConceptTagItem, DataHealthMatrixResponse, DatesResponse, SearchStockItem } from '../types/market';
import { boardBadgeMeta, weekdayLabel } from '../utils/format';

interface TopBarProps {
  tradeDate: string;
  datesMeta: DatesResponse | null;
  prevDate: string | null;
  nextDate: string | null;
  spoilerFree: boolean;
  onToggleSpoilerFree: () => void;
  onSelectDate: (d: string) => void;
  onSelectStock: (tsCode: string, name?: string) => void;
  onSelectConcept?: (conceptName: string) => void;
  isLiveMode?: boolean;
  liveTimestamp?: string;
  autoRefreshSec?: 0 | 5 | 10;
  isRefreshing?: boolean;
  onToggleLiveMode?: () => void;
  onChangeAutoRefresh?: (sec: 0 | 5 | 10) => void;
  onManualRefresh?: () => void;
  displayScaleMode?: DisplayScaleMode;
  displayScalePct?: number;
  onChangeDisplayScale?: (mode: DisplayScaleMode) => void;
  navEntries?: NavEntry[];
  navCursor?: number;
  canGoBack?: boolean;
  canGoForward?: boolean;
  onGoBack?: () => void;
  onGoForward?: () => void;
  onJumpNavIndex?: (idx: number) => void;
}

const PHASE_LABEL: Record<string, string> = {
  pre_market: '盘前',
  pre_open: '即将开盘',
  auction: '集合竞价',
  trading: '盘中实时',
  lunch_break: '午间休市',
  post_close: '今日盘后',
  closed: '休市',
};

export const TopBar: React.FC<TopBarProps> = ({
  tradeDate,
  datesMeta,
  prevDate,
  nextDate,
  spoilerFree,
  onToggleSpoilerFree,
  onSelectDate,
  onSelectStock,
  onSelectConcept,
  isLiveMode = false,
  liveTimestamp = '',
  autoRefreshSec = 0,
  isRefreshing = false,
  onToggleLiveMode,
  onChangeAutoRefresh,
  onManualRefresh,
  displayScaleMode = 'auto',
  displayScalePct = 100,
  onChangeDisplayScale,
  navEntries = [],
  navCursor = -1,
  canGoBack = false,
  canGoForward = false,
  onGoBack,
  onGoForward,
  onJumpNavIndex,
}) => {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<SearchStockItem[]>([]);
  const [conceptResults, setConceptResults] = useState<ConceptTagItem[]>([]);
  const [openSearch, setOpenSearch] = useState(false);
  const [openTrail, setOpenTrail] = useState(false);
  const [openScale, setOpenScale] = useState(false);
  const [openHealth, setOpenHealth] = useState(false);
  const [health, setHealth] = useState<DataHealthMatrixResponse | null>(null);
  const [healing, setHealing] = useState(false);
  const [healMsg, setHealMsg] = useState('');
  const [activeIdx, setActiveIdx] = useState(0);
  const searchBoxRef = useRef<HTMLDivElement>(null);
  const trailBoxRef = useRef<HTMLDivElement>(null);
  const scaleBoxRef = useRef<HTMLDivElement>(null);
  const healthBoxRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const loadHealth = () => {
    api
      .getHealthMatrix(5)
      .then((res) => setHealth(res))
      .catch(() => {});
  };

  useEffect(() => {
    loadHealth();
  }, [tradeDate]);

  const handleHealGaps = async () => {
    setHealing(true);
    setHealMsg('正在启动近 3 日缺口自愈...');
    try {
      const res = await api.triggerBackfillRecent(3);
      setHealMsg(`自愈任务 #${res.job_id} 已入队，约 30-90 秒后自动刷新`);
      setTimeout(() => {
        loadHealth();
        setHealing(false);
      }, 6000);
    } catch (e: any) {
      setHealMsg(`触发失败: ${e?.message || String(e)}`);
      setHealing(false);
    }
  };

  // Global Cmd/Ctrl+K shortcut
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        inputRef.current?.focus();
        setOpenSearch(true);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Close dropdown on outside click
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (searchBoxRef.current && !searchBoxRef.current.contains(e.target as Node)) {
        setOpenSearch(false);
      }
      if (trailBoxRef.current && !trailBoxRef.current.contains(e.target as Node)) {
        setOpenTrail(false);
      }
      if (scaleBoxRef.current && !scaleBoxRef.current.contains(e.target as Node)) {
        setOpenScale(false);
      }
      if (healthBoxRef.current && !healthBoxRef.current.contains(e.target as Node)) {
        setOpenHealth(false);
      }
    };
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, []);

  useEffect(() => {
    if (!openSearch) return;
    let alive = true;
    const timer = setTimeout(() => {
      Promise.all([
        api.searchStocks(query, 12).catch(() => ({ items: [] as SearchStockItem[] })),
        onSelectConcept
          ? api.searchConcepts(query, tradeDate || undefined, 6).catch(() => ({ items: [] as ConceptTagItem[] }))
          : Promise.resolve({ items: [] as ConceptTagItem[] }),
      ]).then(([stRes, cnRes]) => {
        if (alive) {
          setResults(stRes.items);
          setConceptResults(cnRes.items);
          setActiveIdx(0);
        }
      });
    }, 100);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [query, openSearch, tradeDate, onSelectConcept]);

  const handleDateInputChange = (val: string) => {
    if (!val || !datesMeta) return;
    // Snap to closest trading date <= val if user picks a weekend/holiday
    const dates = datesMeta.dates;
    if (dates.includes(val)) {
      onSelectDate(val);
      return;
    }
    let candidate = dates[0];
    for (const d of dates) {
      if (d <= val) candidate = d;
      else break;
    }
    if (candidate) onSelectDate(candidate);
  };

  const handleSearchKeyDown = (e: React.KeyboardEvent) => {
    if (!openSearch || results.length === 0) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIdx((i) => Math.min(i + 1, results.length - 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIdx((i) => Math.max(i - 1, 0));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const chosen = results[activeIdx];
      if (chosen) {
        onSelectStock(chosen.ts_code, chosen.name);
        setOpenSearch(false);
        setQuery('');
      }
    } else if (e.key === 'Escape') {
      setOpenSearch(false);
    }
  };

  return (
    <header className="h-12 shrink-0 border-b border-terminal-border bg-terminal-surface/95 backdrop-blur px-3 py-1.5 flex items-center justify-between gap-2 z-30">
      {/* Brand + Global Back/Forward/Trajectory Controls */}
      <div className="flex items-center gap-2 shrink-0">
        <div className="flex items-center gap-2 shrink-0">
          <div className="w-7 h-7 rounded-md bg-gradient-to-br from-red-500 to-amber-500 flex items-center justify-center shadow-lg shadow-red-500/20 shrink-0">
            <Zap className="w-4 h-4 text-white fill-white" />
          </div>
          <div className="leading-tight whitespace-nowrap">
            <div className="flex items-center gap-1.5">
              <span className="font-bold tracking-tight text-slate-100 text-sm">AlphaReview</span>
              <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30 font-medium">
                V3.0
              </span>
            </div>
            <div className="text-[10px] text-slate-500 hidden 2xl:block">A股短线复盘终端</div>
          </div>
        </div>

        {/* Navigation History Back / Forward / Trail Popover */}
        {onGoBack && onGoForward && (
          <div ref={trailBoxRef} className="relative flex items-center bg-terminal-bg border border-terminal-border rounded-lg p-0.5 shrink-0 whitespace-nowrap">
            <button
              disabled={!canGoBack}
              onClick={onGoBack}
              className="p-1.5 rounded text-slate-300 hover:bg-terminal-hover hover:text-white disabled:opacity-25 disabled:cursor-not-allowed transition"
              title="后退一步 (⌘[ 或 Alt+← / 鼠标侧键)"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
            </button>
            <button
              disabled={!canGoForward}
              onClick={onGoForward}
              className="p-1.5 rounded text-slate-300 hover:bg-terminal-hover hover:text-white disabled:opacity-25 disabled:cursor-not-allowed transition"
              title="前进一步 (⌘] 或 Alt+→)"
            >
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
            <button
              onClick={() => setOpenTrail((v) => !v)}
              className={`inline-flex items-center gap-1 px-1.5 py-1 rounded text-[11px] whitespace-nowrap transition ${
                openTrail ? 'bg-amber-500/20 text-amber-200' : 'text-slate-400 hover:text-slate-100 hover:bg-terminal-hover'
              }`}
              title="查看完整浏览轨迹，一键回跳任意历史节点"
            >
              <History className="w-3.5 h-3.5 shrink-0" />
              <span className="hidden 2xl:inline">轨迹</span>
              {navEntries.length > 0 && (
                <span className="font-mono text-[10px] text-slate-500">
                  {navCursor + 1}/{navEntries.length}
                </span>
              )}
            </button>

            {openTrail && (
              <div className="absolute left-0 top-full mt-1.5 w-80 bg-terminal-surface border border-terminal-border rounded-lg shadow-2xl overflow-hidden z-50">
                <div className="px-3 py-1.5 text-[11px] text-slate-400 border-b border-terminal-border flex items-center justify-between bg-terminal-elevated/50">
                  <span className="font-semibold text-slate-200">页面访问轨迹（点任意节点直达）</span>
                  <span className="font-mono text-[10px]">⌘[ / ⌘]</span>
                </div>
                <div className="max-h-80 overflow-y-auto divide-y divide-terminal-border/40">
                  {navEntries.length === 0 ? (
                    <div className="py-6 text-center text-xs text-slate-500">暂无跳转轨迹</div>
                  ) : (
                    [...navEntries].reverse().map((ent, revIdx) => {
                      const origIdx = navEntries.length - 1 - revIdx;
                      const isCurrent = origIdx === navCursor;
                      const kindBadge =
                        ent.kind === 'concept'
                          ? 'bg-amber-500/20 text-amber-300 border-amber-500/40'
                          : ent.kind === 'stock' || ent.kind === 'drawer'
                          ? 'bg-red-500/20 text-red-300 border-red-500/40'
                          : ent.kind === 'date'
                          ? 'bg-cyan-500/20 text-cyan-300 border-cyan-500/40'
                          : 'bg-slate-800 text-slate-300 border-slate-700';
                      const kindTxt =
                        ent.kind === 'concept'
                          ? '概念'
                          : ent.kind === 'stock'
                          ? '看图'
                          : ent.kind === 'drawer'
                          ? '抽屉'
                          : ent.kind === 'date'
                          ? '日期'
                          : '页面';
                      return (
                        <button
                          key={ent.id}
                          onClick={() => {
                            onJumpNavIndex?.(origIdx);
                            setOpenTrail(false);
                          }}
                          className={`w-full px-3 py-2 text-left flex items-center justify-between gap-2 text-xs transition ${
                            isCurrent
                              ? 'bg-amber-500/12 border-l-2 border-l-amber-400'
                              : 'hover:bg-terminal-hover/70 border-l-2 border-l-transparent'
                          }`}
                        >
                          <div className="flex items-center gap-1.5 min-w-0">
                            <span className={`text-[10px] px-1 rounded border shrink-0 ${kindBadge}`}>
                              {kindTxt}
                            </span>
                            <span className={`truncate ${isCurrent ? 'font-bold text-amber-200' : 'text-slate-200'}`}>
                              {ent.label}
                            </span>
                          </div>
                          <span className="font-mono text-[10px] text-slate-500 shrink-0">
                            {isCurrent ? '当前' : ent.timestamp.slice(0, 5)}
                          </span>
                        </button>
                      );
                    })
                  )}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Time Machine + LIVE Controls */}
      <div className="flex items-center gap-1 bg-terminal-bg border border-terminal-border rounded-lg p-0.5 shrink-0 whitespace-nowrap">
        <button
          disabled={!prevDate}
          onClick={() => prevDate && onSelectDate(prevDate)}
          className="flex items-center gap-0.5 px-1.5 py-1 rounded text-xs text-slate-300 hover:bg-terminal-hover disabled:opacity-30 disabled:cursor-not-allowed whitespace-nowrap transition"
          title="上一交易日"
        >
          <ChevronLeft className="w-3.5 h-3.5 shrink-0" />
          <span className="hidden xl:inline">上一日</span>
        </button>

        <div className="relative flex items-center gap-1.5 px-2 py-1 rounded bg-terminal-elevated border border-terminal-border/80 whitespace-nowrap shrink-0">
          <Calendar className="w-3.5 h-3.5 text-amber-400 shrink-0" />
          <input
            type="date"
            value={tradeDate}
            min={datesMeta?.min_date || '2020-01-02'}
            max={datesMeta?.latest_any_date || '2026-12-31'}
            onChange={(e) => handleDateInputChange(e.target.value)}
            className="bg-transparent text-xs font-mono font-semibold text-slate-100 focus:outline-none cursor-pointer [color-scheme:dark]"
          />
          <span className="text-[11px] text-slate-400 font-medium whitespace-nowrap">{weekdayLabel(tradeDate)}</span>
        </div>

        <button
          disabled={!nextDate}
          onClick={() => nextDate && onSelectDate(nextDate)}
          className="flex items-center gap-0.5 px-1.5 py-1 rounded text-xs text-slate-300 hover:bg-terminal-hover disabled:opacity-30 disabled:cursor-not-allowed whitespace-nowrap transition"
          title="下一交易日"
        >
          <span className="hidden xl:inline">下一日</span>
          <ChevronRight className="w-3.5 h-3.5 shrink-0" />
        </button>

        {/* Jump to Today / Latest Date */}
        {datesMeta?.session?.today_active && tradeDate !== datesMeta.session.today ? (
          <button
            onClick={() => onSelectDate(datesMeta.session!.today)}
            className="inline-flex items-center gap-1 px-2 py-1 rounded text-[11px] font-semibold bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/45 whitespace-nowrap shrink-0 transition"
            title={`一键回到今日 (${datesMeta.session.today}) 实时盘面`}
          >
            <Radio className="w-3 h-3 animate-pulse text-red-400 shrink-0" />
            今日实时
          </button>
        ) : (
          datesMeta?.latest_date &&
          tradeDate !== datesMeta.latest_date && (
            <button
              onClick={() => onSelectDate(datesMeta.latest_date)}
              className="px-2 py-1 rounded text-[11px] bg-slate-800 hover:bg-slate-700 text-slate-200 whitespace-nowrap shrink-0 transition"
              title="跳至最新全行情日（含日K与涨跌分布）"
            >
              最新全行情
            </button>
          )
        )}

        {/* LIVE Session / Post-Close Mode Pill when viewing Today */}
        {datesMeta?.session?.today_active && tradeDate === datesMeta.session.today && (
          <div className="flex items-center gap-1 pl-1 border-l border-terminal-border/80 shrink-0 whitespace-nowrap">
            <button
              onClick={onToggleLiveMode}
              disabled={!isLiveMode && !datesMeta.session.today_active}
              className={`inline-flex items-center gap-1.5 px-2 py-1 rounded text-[11px] font-semibold border whitespace-nowrap shrink-0 transition ${
                isLiveMode
                  ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/50 hover:bg-emerald-500/30'
                  : 'bg-terminal-elevated text-slate-300 border-slate-600 hover:border-emerald-500/50 hover:text-emerald-200'
              }`}
              title={
                isLiveMode
                  ? datesMeta.session.today_archived
                    ? '当前展示实时通道快照（点击可切换至本地盘后归档）'
                    : '当前展示今日实时通道快照（盘后自动归档前保持实时）'
                  : '当前展示本地盘后归档（点击可切换至实时接口快照）'
              }
            >
              <span
                className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                  isLiveMode ? 'bg-emerald-400 animate-pulse' : 'bg-amber-400'
                }`}
              />
              <span>
                {isLiveMode
                  ? datesMeta.session.is_live_session
                    ? `LIVE ${PHASE_LABEL[datesMeta.session.phase] || '实时'}`
                    : 'LIVE 实时快照'
                  : PHASE_LABEL[datesMeta.session.phase] || '盘后归档'}
              </span>
              {isLiveMode && liveTimestamp && (
                <span className="font-mono text-[10px] text-emerald-300/90 hidden 2xl:inline">
                  {liveTimestamp}
                </span>
              )}
            </button>

            {isLiveMode && onChangeAutoRefresh && (
              <div className="hidden lg:flex items-center bg-terminal-elevated rounded border border-terminal-border p-0.5 text-[10px] font-mono shrink-0 whitespace-nowrap">
                {([5, 10, 0] as const).map((sec) => (
                  <button
                    key={sec}
                    onClick={() => onChangeAutoRefresh(sec)}
                    className={`px-1.5 py-0.5 rounded whitespace-nowrap transition ${
                      autoRefreshSec === sec
                        ? 'bg-emerald-500/25 text-emerald-200 font-bold'
                        : 'text-slate-500 hover:text-slate-300'
                    }`}
                    title={sec === 0 ? '暂停自动轮询' : `每 ${sec} 秒自动刷新盘面`}
                  >
                    {sec === 0 ? '手动' : `${sec}s`}
                  </button>
                ))}
              </div>
            )}

            {isLiveMode && onManualRefresh && (
              <button
                onClick={onManualRefresh}
                disabled={isRefreshing}
                className="p-1 rounded text-emerald-300 hover:bg-terminal-hover disabled:opacity-40 shrink-0 transition"
                title="立即强制刷新今日实时盘面"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
              </button>
            )}
          </div>
        )}

        {datesMeta?.latest_any_date &&
          datesMeta.latest_any_date !== datesMeta.latest_date &&
          tradeDate !== datesMeta.latest_any_date && (
            <button
              onClick={() => onSelectDate(datesMeta.latest_any_date)}
              className="px-2 py-1 rounded text-[11px] bg-amber-500/15 hover:bg-amber-500/25 text-amber-300 border border-amber-500/30 whitespace-nowrap shrink-0 transition"
              title="跳至最新涨停库日期"
            >
              最新涨停日
            </button>
          )}
      </div>

      {/* Right Tools: Data Health Light + Display Scale + Spoiler-Free Toggle + Global Search */}
      <div className="flex items-center gap-1.5 shrink-0">
        {health && (
          <div ref={healthBoxRef} className="relative">
            <button
              onClick={() => {
                setOpenHealth((v) => !v);
                loadHealth();
              }}
              className={`flex items-center gap-1 px-2 py-1.5 rounded-lg text-xs font-medium border whitespace-nowrap shrink-0 transition ${
                health.overall === 'ok'
                  ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30 hover:bg-emerald-500/20'
                  : health.overall === 'critical'
                  ? 'bg-red-500/15 text-red-200 border-red-500/45 hover:bg-red-500/25'
                  : 'bg-amber-500/12 text-amber-200 border-amber-500/40 hover:bg-amber-500/20'
              }`}
              title="近 5 日数据完整性健康指示灯（点击查看详情与一键自愈）"
            >
              <span
                className={`w-2 h-2 rounded-full shrink-0 ${
                  health.overall === 'ok'
                    ? 'bg-emerald-400'
                    : health.overall === 'critical'
                    ? 'bg-red-400 animate-pulse'
                    : 'bg-amber-400'
                }`}
              />
              <Activity className="w-3.5 h-3.5 shrink-0 hidden 2xl:block" />
              <span className="text-[11px]">
                {health.overall === 'ok' ? '数据完整' : `缺口 ${health.gap_count}日`}
              </span>
            </button>
            {openHealth && (
              <div className="absolute right-0 top-full mt-1.5 w-[380px] bg-terminal-surface border border-terminal-border rounded-xl shadow-2xl overflow-hidden z-50">
                <div className="px-3 py-2 border-b border-terminal-border bg-terminal-elevated/70 flex items-center justify-between">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-100">
                    <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                    近 5 交易日数据健康矩阵
                  </div>
                  <div className="flex items-center gap-1.5 text-[10px]">
                    <span
                      className={`px-1.5 py-0.5 rounded border ${
                        health.ai_configured
                          ? 'bg-cyan-500/15 text-cyan-300 border-cyan-500/35'
                          : 'bg-slate-800 text-slate-400 border-slate-700'
                      }`}
                    >
                      AI: {health.ai_configured ? health.ai_model : '本地规则'}
                    </span>
                  </div>
                </div>
                <div className="p-2.5 space-y-2 max-h-80 overflow-y-auto">
                  {health.matrix.map((row) => (
                    <div
                      key={row.trade_date}
                      className="rounded-lg bg-terminal-bg/80 border border-terminal-border/70 p-2 space-y-1.5"
                    >
                      <div className="flex items-center justify-between text-[11px]">
                        <span className="font-mono font-semibold text-slate-200">{row.trade_date}</span>
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                            row.status === 'ok'
                              ? 'bg-emerald-500/15 text-emerald-300'
                              : row.status === 'critical'
                              ? 'bg-red-500/20 text-red-300'
                              : 'bg-amber-500/20 text-amber-300'
                          }`}
                        >
                          {row.status === 'ok' ? '完整' : row.status === 'critical' ? '核心缺失' : '轻度缺口'}
                        </span>
                      </div>
                      <div className="grid grid-cols-4 gap-1 text-[10px]">
                        {Object.entries(row.layers).map(([k, ly]) => (
                          <div
                            key={k}
                            className={`px-1.5 py-0.5 rounded border text-center truncate ${
                              ly.status === 'ok'
                                ? 'bg-emerald-500/10 border-emerald-500/25 text-emerald-300'
                                : ly.status === 'partial'
                                ? 'bg-amber-500/15 border-amber-500/35 text-amber-200'
                                : 'bg-red-500/15 border-red-500/35 text-red-300'
                            }`}
                            title={`${ly.label}: ${ly.count}`}
                          >
                            {ly.label}
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                  {healMsg && <div className="text-[11px] text-cyan-300 px-1">{healMsg}</div>}
                </div>
                <div className="px-3 py-2 border-t border-terminal-border bg-terminal-elevated/50 flex items-center justify-between gap-2">
                  <span className="text-[10px] text-slate-400">调度器已启用 15min 退避重试与 3 日自愈</span>
                  <button
                    onClick={handleHealGaps}
                    disabled={healing}
                    className="px-2.5 py-1 rounded-md bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-200 border border-emerald-500/45 text-[11px] font-semibold inline-flex items-center gap-1 disabled:opacity-40 transition"
                  >
                    <Wrench className={`w-3 h-3 ${healing ? 'animate-spin' : ''}`} />
                    {healing ? '自愈中...' : '一键补齐近3日'}
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
        {onChangeDisplayScale && (
          <div ref={scaleBoxRef} className="relative">
            <button
              onClick={() => setOpenScale((v) => !v)}
              className={`flex items-center gap-1 px-2 py-1.5 rounded-lg text-xs font-medium border whitespace-nowrap shrink-0 transition ${
                displayScaleMode !== 'standard'
                  ? 'bg-cyan-500/12 text-cyan-200 border-cyan-500/40 hover:bg-cyan-500/20'
                  : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-slate-200 hover:border-slate-600'
              }`}
              title={`27寸大屏显示缩放调节（当前 ${displayScalePct}%）`}
            >
              <Monitor className="w-3.5 h-3.5 shrink-0 text-cyan-400" />
              <span className="font-mono text-[11px]">{displayScalePct}%</span>
            </button>
            {openScale && (
              <div className="absolute right-0 top-full mt-1.5 w-64 bg-terminal-surface border border-terminal-border rounded-lg shadow-2xl overflow-hidden z-50">
                <div className="px-3 py-2 border-b border-terminal-border bg-terminal-elevated/60 flex items-center justify-between text-xs">
                  <span className="font-semibold text-slate-100">屏幕适配 / 字号缩放</span>
                  <span className="font-mono text-[10px] text-cyan-300">当前 {displayScalePct}%</span>
                </div>
                <div className="p-1.5 space-y-1">
                  {DISPLAY_SCALE_OPTIONS.map((opt) => {
                    const active = displayScaleMode === opt.mode;
                    return (
                      <button
                        key={opt.mode}
                        onClick={() => {
                          onChangeDisplayScale(opt.mode);
                          setOpenScale(false);
                        }}
                        className={`w-full text-left px-2.5 py-2 rounded-md border transition ${
                          active
                            ? 'bg-cyan-500/15 border-cyan-500/50 text-cyan-100'
                            : 'bg-terminal-bg/60 border-transparent text-slate-300 hover:bg-terminal-hover'
                        }`}
                      >
                        <div className="flex items-center justify-between text-xs font-semibold">
                          <span>{opt.label}</span>
                          {active && <span className="text-[10px] text-cyan-300">已启用</span>}
                        </div>
                        <div className="text-[10px] text-slate-400 mt-0.5">{opt.desc}</div>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        )}

        <button
          onClick={onToggleSpoilerFree}
          className={`flex items-center gap-1 px-2 py-1.5 rounded-lg text-xs font-medium border whitespace-nowrap shrink-0 transition ${
            spoilerFree
              ? 'bg-amber-500/20 text-amber-200 border-amber-500/50 shadow-sm shadow-amber-500/10'
              : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-slate-200 hover:border-slate-600'
          }`}
          title="开启后 K 线图将隐藏复盘日之后的未来走势，用于历史复盘演练"
        >
          {spoilerFree ? <EyeOff className="w-3.5 h-3.5 text-amber-300 shrink-0" /> : <Eye className="w-3.5 h-3.5 shrink-0" />}
          <span>{spoilerFree ? '防剧透:开' : '防剧透:关'}</span>
        </button>

        {/* Search */}
        <div ref={searchBoxRef} className="relative w-48 xl:w-60 2xl:w-68">
          <div className="flex items-center gap-2 px-2.5 py-1.5 rounded-lg bg-terminal-bg border border-terminal-border focus-within:border-amber-500/60 transition">
            <Search className="w-3.5 h-3.5 text-slate-500 shrink-0" />
            <input
              ref={inputRef}
              value={query}
              onFocus={() => setOpenSearch(true)}
              onChange={(e) => {
                setQuery(e.target.value);
                setOpenSearch(true);
              }}
              onKeyDown={handleSearchKeyDown}
              placeholder="搜股票(代码/拼音) 或 搜概念板块..."
              className="w-full bg-transparent text-xs text-slate-100 placeholder-slate-500 focus:outline-none"
            />
            <kbd className="hidden md:inline-block text-[10px] px-1 py-0.5 rounded bg-terminal-elevated text-slate-500 border border-terminal-border font-mono">
              ⌘K
            </kbd>
          </div>

          {openSearch && (
            <div className="absolute right-0 mt-1.5 w-80 bg-terminal-surface border border-terminal-border rounded-lg shadow-2xl overflow-hidden z-50">
              {onSelectConcept && conceptResults.length > 0 && (
                <div className="p-2 border-b border-terminal-border bg-terminal-elevated/40 space-y-1.5">
                  <div className="text-[10px] text-amber-300/90 font-semibold flex items-center gap-1">
                    <Tag className="w-3 h-3" />
                    {query ? '匹配概念板块（点开查全成分股）' : '当日热门概念板块'}
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {conceptResults.map((c) => (
                      <button
                        key={`${c.concept_name}-${c.source}`}
                        onClick={() => {
                          onSelectConcept(c.concept_name);
                          setOpenSearch(false);
                          setQuery('');
                        }}
                        className="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded bg-terminal-bg text-slate-200 border border-terminal-border hover:border-amber-400/70 hover:text-amber-200 transition"
                      >
                        <span>{c.concept_name}</span>
                        {c.zt_count > 0 && (
                          <span className="font-mono text-[9px] text-red-300">{c.zt_count}板</span>
                        )}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              <div className="px-3 py-1.5 text-[11px] text-slate-500 border-b border-terminal-border flex items-center justify-between">
                <span>{query ? `股票匹配 "${query}"` : '高股性活跃标的'}</span>
                <span>↑↓ 选择 · Enter 看图</span>
              </div>
              <div className="max-h-72 overflow-y-auto divide-y divide-terminal-border/40">
                {results.length === 0 ? (
                  <div className="px-3 py-6 text-center text-xs text-slate-500">未找到匹配标的</div>
                ) : (
                  results.map((item, idx) => {
                    const badge = boardBadgeMeta(item.board, item.is_st);
                    return (
                      <button
                        key={item.ts_code}
                        onMouseEnter={() => setActiveIdx(idx)}
                        onClick={() => {
                          onSelectStock(item.ts_code, item.name);
                          setOpenSearch(false);
                          setQuery('');
                        }}
                        className={`w-full px-3 py-2 text-left flex items-center justify-between text-xs transition ${
                          idx === activeIdx ? 'bg-terminal-hover' : 'hover:bg-terminal-hover/60'
                        }`}
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="font-mono text-slate-400 text-[11px]">{item.symbol}</span>
                          <span className="font-medium text-slate-100 truncate">
                            {item.name || item.ts_code}
                          </span>
                          {badge && (
                            <span className={`text-[10px] px-1 rounded border ${badge.cls}`}>{badge.label}</span>
                          )}
                        </div>
                        <div className="flex items-center gap-2 shrink-0 text-[11px] text-slate-500">
                          {item.industry && <span className="truncate max-w-[72px]">{item.industry}</span>}
                          {item.activity_score ? (
                            <span className="font-mono text-amber-400/80 flex items-center gap-0.5">
                              <Sparkles className="w-2.5 h-2.5" />
                              {item.activity_score.toFixed(0)}
                            </span>
                          ) : null}
                        </div>
                      </button>
                    );
                  })
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
};
