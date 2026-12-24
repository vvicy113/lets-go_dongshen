import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  BookOpen,
  Columns2,
  FastForward,
  Flame,
  Keyboard,
  LayoutGrid,
  Link2,
  NotebookPen,
  Radio,
  Save,
  ShieldAlert,
  Sparkles,
  Tag,
} from 'lucide-react';
import { api } from '../api/client';
import { useViewportMetrics } from '../hooks/useDisplayScale';
import type {
  AnchorOverlayResponse,
  AnchorStockItem,
  IntradayResponse,
  KlineBar,
  LiveQuote5Level,
  MinuteBarsResponse,
  QueueItem,
  StockChartBundle,
} from '../types/market';
import {
  boardBadgeMeta,
  fmtAmountFromYuan,
  fmtPct,
  fmtSealWan,
  pctColorClass,
  sealStyleMeta,
} from '../utils/format';
import { AnchorLinkagePanel } from './AnchorLinkagePanel';
import { IntradayChartCanvas } from './IntradayChartCanvas';
import { KlineChartCanvas } from './KlineChartCanvas';
import { OrderBookPanel } from './OrderBookPanel';
import { WatchlistAddButton } from './WatchlistAddButton';

type PeriodMode = 'split' | 'daily' | 'intraday' | '5min' | '15min' | '30min' | '60min' | 'weekly' | 'compare';
type RightTab = 'book' | 'anchors' | 'gene' | 'kpl' | 'extra' | 'note';

function isTradingHoursNow(): boolean {
  const now = new Date();
  const d = now.getDay();
  if (d === 0 || d === 6) return false;
  const hhmm = now.getHours() * 100 + now.getMinutes();
  return hhmm >= 925 && hhmm <= 1505;
}

interface ChartWorkbenchProps {
  tsCode: string;
  queue: QueueItem[];
  queueTitle: string;
  tradeDate: string;
  nextDate: string | null;
  spoilerFree: boolean;
  isTodayLive?: boolean;
  initialMode?: PeriodMode;
  compareCodes?: string[];
  onSelectStock: (tsCode: string) => void;
  onStepNextDay: () => void;
  onJumpDate: (d: string) => void;
  onOpenConcept?: (conceptName: string) => void;
}

export const ChartWorkbench: React.FC<ChartWorkbenchProps> = ({
  tsCode,
  queue,
  queueTitle,
  tradeDate,
  nextDate,
  spoilerFree,
  isTodayLive = false,
  initialMode,
  compareCodes,
  onSelectStock,
  onStepNextDay,
  onJumpDate,
  onOpenConcept,
}) => {
  const [bundle, setBundle] = useState<StockChartBundle | null>(null);
  const [intraday, setIntraday] = useState<IntradayResponse | null>(null);
  const [minuteData, setMinuteData] = useState<MinuteBarsResponse | null>(null);
  const [compareItems, setCompareItems] = useState<IntradayResponse[]>([]);
  const [loading, setLoading] = useState(false);

  // Default to Side-by-Side Split View (Left Daily K + Right Intraday 1min!)
  const [period, setPeriod] = useState<PeriodMode>(initialMode || 'split');
  const [intradayDate, setIntradayDate] = useState<string>(tradeDate);
  const [adj, setAdj] = useState<'qfq' | 'raw'>('qfq');
  const [showMA, setShowMA] = useState(true);
  const [showBoll, setShowBoll] = useState(false);
  const [showZt, setShowZt] = useState(true);
  const [showExtraMarks, setShowExtraMarks] = useState(true);
  const [stitchLive, setStitchLive] = useState<boolean>(() => Boolean(isTodayLive || isTradingHoursNow()));
  const [liveBar, setLiveBar] = useState<KlineBar | null>(null);
  const [liveQuote, setLiveQuote] = useState<LiveQuote5Level | null>(null);
  const [liveTs, setLiveTs] = useState<string>('');
  const [subMode, setSubMode] = useState<'vol' | 'macd'>('vol');
  const [rightTab, setRightTab] = useState<RightTab>('book');
  const [overlayAnchor, setOverlayAnchor] = useState<AnchorStockItem | null>(null);
  const [overlayData, setOverlayData] = useState<AnchorOverlayResponse | null>(null);

  useEffect(() => {
    setOverlayAnchor(null);
    setOverlayData(null);
  }, [tsCode]);

  useEffect(() => {
    const d = intradayDate || tradeDate;
    if (!tsCode || !overlayAnchor || !d) {
      setOverlayData(null);
      return;
    }
    let alive = true;
    api
      .getAnchorOverlay(tsCode, overlayAnchor.ts_code, d)
      .then((res) => {
        if (alive) setOverlayData(res);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [tsCode, overlayAnchor, intradayDate, tradeDate]);

  const [noteText, setNoteText] = useState('');
  const [noteSaved, setNoteSaved] = useState('');
  const { workbenchChartHeight, compareTileHeight } = useViewportMetrics();

  const activeIdx = queue.findIndex((q) => q.ts_code === tsCode);

  useEffect(() => {
    if (initialMode) setPeriod(initialMode);
  }, [initialMode, compareCodes]);

  // Auto-enable live K-line stitching & 1min intraday polling when viewing today (auto-off for historical dates)
  useEffect(() => {
    setStitchLive(Boolean(isTodayLive && !spoilerFree));
  }, [isTodayLive, spoilerFree]);

  // Reset intraday date when global tradeDate or stock changes
  useEffect(() => {
    setIntradayDate(tradeDate);
  }, [tradeDate, tsCode]);

  // Load daily/weekly bundle
  useEffect(() => {
    if (!tsCode) return;
    let alive = true;
    setLoading(true);
    const freq = period === 'weekly' ? 'weekly' : 'daily';
    api
      .getKline(tsCode, adj, spoilerFree ? tradeDate : null, 360, freq)
      .then((res) => {
        if (!alive) return;
        setBundle(res);
        const permNote = res.notes?.find((n) => !n.trade_date);
        setNoteText(permNote?.content || '');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [tsCode, adj, spoilerFree, tradeDate, period === 'weekly']);

  // Always fetch latest 5-level quote snapshot (and poll every 5s + refresh live 1min intraday when stitchLive ON)
  useEffect(() => {
    if (!tsCode || spoilerFree) {
      setLiveBar(null);
      setLiveQuote(null);
      return;
    }
    let alive = true;
    const pull = () => {
      api
        .getLiveBar(tsCode)
        .then((res) => {
          if (!alive) return;
          if (res.quote) setLiveQuote(res.quote);
          setLiveTs(res.timestamp || '');
          if (stitchLive && res.available && res.bar) {
            setLiveBar({
              ...res.bar,
              ma5: null,
              ma10: null,
              ma20: null,
              ma60: null,
              boll_mid: null,
              boll_upper: null,
              boll_lower: null,
              macd_dif: 0,
              macd_dea: 0,
              macd_hist: 0,
            });
          } else if (!stitchLive) {
            setLiveBar(null);
          }
        })
        .catch(() => {});
    };
    pull();
    if (!stitchLive) {
      return () => {
        alive = false;
      };
    }
    const timer = setInterval(() => {
      pull();
      if (period === 'split' || period === 'intraday') {
        const targetD = intradayDate || tradeDate;
        if ((isTodayLive && targetD === tradeDate) || isTradingHoursNow()) {
          api
            .getIntraday(tsCode, targetD, true)
            .then((r) => {
              if (alive && r.available) setIntraday(r);
            })
            .catch(() => {});
        }
      }
    }, 5000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [stitchLive, tsCode, spoilerFree, period, intradayDate, tradeDate, isTodayLive]);

  // Load intraday 1min (for split & intraday modes) or multi-period minute bars or batch compare
  useEffect(() => {
    if (!tsCode || !tradeDate) return;
    let alive = true;
    const targetD = intradayDate || tradeDate;
    const wantLiveIntraday = Boolean(isTodayLive && !spoilerFree && targetD === tradeDate);
    if (period === 'split' || period === 'intraday') {
      api.getIntraday(tsCode, targetD, wantLiveIntraday).then((res) => {
        if (alive) setIntraday(res);
      });
    } else if (period === '5min' || period === '15min' || period === '30min' || period === '60min') {
      api.getMinutes(tsCode, tradeDate, period, period === '5min' ? 5 : 12).then((res) => {
        if (alive) setMinuteData(res);
      });
    } else if (period === 'compare') {
      const codesToCompare =
        compareCodes && compareCodes.length >= 2
          ? compareCodes.slice(0, 6)
          : Array.from(new Set([tsCode, ...queue.map((q) => q.ts_code)])).slice(0, 6);
      api.getBatchIntraday(codesToCompare, targetD, wantLiveIntraday).then((res) => {
        if (alive) setCompareItems(res.items || []);
      });
    }
    return () => {
      alive = false;
    };
  }, [tsCode, tradeDate, intradayDate, period, compareCodes, queue, isTodayLive, spoilerFree]);

  // Stitch liveBar cleanly onto daily bars when enabled
  const effectiveBars = useMemo(() => {
    const base = bundle?.bars || [];
    if (!stitchLive || !liveBar || period === 'weekly' || base.length === 0) return base;
    const last = base[base.length - 1];
    if (liveBar.trade_date < last.trade_date) return base;
    if (liveBar.trade_date === last.trade_date) {
      return [...base.slice(0, -1), { ...last, ...liveBar }];
    }
    return [...base, liveBar];
  }, [bundle, stitchLive, liveBar, period]);

  // Keyboard ↑/↓ / j/k rapid stock flipping
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if ((e.key === 'ArrowDown' || e.key === 'j') && activeIdx >= 0 && activeIdx < queue.length - 1) {
        e.preventDefault();
        onSelectStock(queue[activeIdx + 1].ts_code);
      } else if ((e.key === 'ArrowUp' || e.key === 'k') && activeIdx > 0) {
        e.preventDefault();
        onSelectStock(queue[activeIdx - 1].ts_code);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [activeIdx, queue, onSelectStock]);

  const handleSaveNote = async () => {
    await api.saveStockNote(tsCode, noteText, '');
    setNoteSaved('已保存');
    setTimeout(() => setNoteSaved(''), 2000);
  };

  const lastBar = effectiveBars[effectiveBars.length - 1];
  const badge = bundle ? boardBadgeMeta(bundle.stock.board, bundle.stock.is_st) : null;
  const riskAnns = (bundle?.announcements || []).filter((a) => a.sentiment === 'negative');
  const reg = bundle?.regulatory;

  return (
    <div className="h-full grid grid-cols-1 lg:grid-cols-12 gap-3 min-h-[650px]">
      {/* Left Queue */}
      <div className="lg:col-span-2 rounded-xl bg-terminal-surface border border-terminal-border flex flex-col overflow-hidden max-h-[calc(100vh-84px)]">
        <div className="px-3 py-2 border-b border-terminal-border bg-terminal-elevated/50">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-200 truncate">{queueTitle}</span>
            <span className="text-[11px] font-mono text-slate-500">{queue.length}</span>
          </div>
          <div className="mt-1 flex items-center gap-1 text-[10px] text-slate-500">
            <Keyboard className="w-3 h-3 text-amber-400" />
            <span>键盘 ↑ / ↓ 极速切股</span>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto divide-y divide-terminal-border/40">
          {queue.length === 0 ? (
            <div className="p-4 text-center text-xs text-slate-500">
              从首页/选股器点击股票或顶部搜索即可加入队列
            </div>
          ) : (
            queue.map((item) => {
              const isActive = item.ts_code === tsCode;
              return (
                <button
                  key={item.ts_code}
                  onClick={() => onSelectStock(item.ts_code)}
                  className={`w-full px-2.5 py-2 text-left transition ${
                    isActive
                      ? 'bg-red-500/15 border-l-2 border-l-red-400'
                      : 'hover:bg-terminal-hover/70 border-l-2 border-l-transparent'
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-xs font-semibold text-slate-100 truncate">{item.name}</span>
                    {item.badge && (
                      <span className="text-[10px] font-mono px-1 rounded bg-amber-500/15 text-amber-300 shrink-0">
                        {item.badge}
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 flex items-center justify-between text-[10px] font-mono">
                    <span className="text-slate-500">{item.ts_code.split('.')[0]}</span>
                    {item.pct_chg != null && (
                      <span className={pctColorClass(item.pct_chg)}>{fmtPct(item.pct_chg)}</span>
                    )}
                  </div>
                </button>
              );
            })
          )}
        </div>
      </div>

      {/* Center Chart Area (Expanded to 7 cols; Compare mode can show full 6-grid nicely!) */}
      <div className="lg:col-span-7 flex flex-col gap-2.5">
        <div className="rounded-xl bg-terminal-surface border border-terminal-border px-3.5 py-2.5 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 flex-wrap">
              <h1 className="text-base font-bold text-slate-100">{bundle?.stock.name || tsCode}</h1>
              <span className="font-mono text-xs text-slate-400">{tsCode}</span>
              {badge && <span className={`text-[10px] px-1.5 py-0.5 rounded border ${badge.cls}`}>{badge.label}</span>}
              {bundle?.stock.industry && (
                <span className="text-[11px] px-2 py-0.5 rounded bg-terminal-bg text-slate-400 border border-terminal-border">
                  {bundle.stock.industry}
                </span>
              )}
              {reg && reg.badge && (
                <span
                  className={`inline-flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded border font-mono font-semibold ${
                    reg.risk_level === 'triggered'
                      ? 'bg-red-500/25 text-red-200 border-red-400/60'
                      : reg.risk_level === 'imminent'
                      ? 'bg-amber-500/25 text-amber-200 border-amber-400/60'
                      : 'bg-cyan-500/15 text-cyan-300 border-cyan-500/35'
                  }`}
                  title={`10日偏离: ${reg.dev_10d}% (100%红线) | 30日偏离: ${reg.dev_30d}% (200%红线) | 滚出大涨日剩余: ${reg.rolloff_days_10d ?? '--'}交易日`}
                >
                  <ShieldAlert className="w-3 h-3" />
                  {reg.badge}
                </span>
              )}
              {riskAnns.length > 0 && (
                <button
                  onClick={() => setRightTab('extra')}
                  className="inline-flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded bg-red-500/20 text-red-300 border border-red-500/40"
                >
                  <AlertTriangle className="w-3 h-3" />
                  风险公告({riskAnns.length})
                </button>
              )}
              {bundle?.convertible_bonds && bundle.convertible_bonds.length > 0 && (
                <span className="inline-flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded bg-purple-500/15 text-purple-300 border border-purple-500/35">
                  <Link2 className="w-3 h-3" />
                  {bundle.convertible_bonds[0].bond_name}
                </span>
              )}
            </div>

            <div className="flex items-center gap-2">
              {lastBar && (
                <div className="flex items-center gap-2 font-mono tabular-nums text-xs">
                  <span className={`text-base font-bold ${pctColorClass(lastBar.pct_chg)}`}>
                    {lastBar.close.toFixed(2)}
                  </span>
                  <span className={`font-semibold ${pctColorClass(lastBar.pct_chg)}`}>{fmtPct(lastBar.pct_chg)}</span>
                  <span className="text-slate-400 hidden sm:inline">额 {fmtAmountFromYuan(lastBar.amount)}</span>
                </div>
              )}
              <WatchlistAddButton
                tsCode={tsCode}
                tradeDate={tradeDate}
                memberGroupIds={bundle?.watchlist_group_ids || []}
              />
            </div>
          </div>

          {/* Period & Combat Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-terminal-border/60 text-xs">
            <div className="flex items-center bg-terminal-bg rounded-md border border-terminal-border p-0.5 text-[11px] flex-wrap">
              {(
                [
                  ['split', '日K+分时'],
                  ['daily', '日K'],
                  ['intraday', '分时'],
                  ['5min', '5分'],
                  ['15min', '15分'],
                  ['30min', '30分'],
                  ['60min', '60分'],
                  ['weekly', '周K'],
                  ['compare', '多股对比'],
                ] as Array<[PeriodMode, string]>
              ).map(([k, lbl]) => (
                <button
                  key={k}
                  onClick={() => setPeriod(k)}
                  className={`px-2 py-0.5 rounded transition inline-flex items-center gap-1 ${
                    period === k ? 'bg-red-500/20 text-red-200 font-semibold' : 'text-slate-500 hover:text-slate-200'
                  }`}
                >
                  {k === 'split' && <Columns2 className="w-3 h-3" />}
                  {k === 'compare' && <LayoutGrid className="w-3 h-3" />}
                  {lbl}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {(period === 'split' || period === 'daily' || period === 'weekly') && (
                <>
                  <div className="flex bg-terminal-bg rounded-md border border-terminal-border p-0.5 text-[11px]">
                    <button
                      onClick={() => setAdj('qfq')}
                      className={`px-1.5 py-0.5 rounded ${adj === 'qfq' ? 'bg-terminal-elevated text-amber-300' : 'text-slate-500'}`}
                    >
                      前复权
                    </button>
                    <button
                      onClick={() => setAdj('raw')}
                      className={`px-1.5 py-0.5 rounded ${adj === 'raw' ? 'bg-terminal-elevated text-amber-300' : 'text-slate-500'}`}
                    >
                      不复权
                    </button>
                  </div>
                  <button
                    onClick={() => setShowMA((v) => !v)}
                    className={`px-1.5 py-0.5 rounded text-[11px] border ${
                      showMA ? 'bg-terminal-elevated text-slate-100 border-slate-600' : 'text-slate-500 border-terminal-border'
                    }`}
                  >
                    MA
                  </button>
                  <button
                    onClick={() => setShowBoll((v) => !v)}
                    className={`px-1.5 py-0.5 rounded text-[11px] border ${
                      showBoll ? 'bg-terminal-elevated text-cyan-300 border-cyan-500/40' : 'text-slate-500 border-terminal-border'
                    }`}
                  >
                    BOLL
                  </button>
                  <button
                    onClick={() => setShowZt((v) => !v)}
                    className={`px-1.5 py-0.5 rounded text-[11px] border ${
                      showZt ? 'bg-amber-500/15 text-amber-300 border-amber-500/40' : 'text-slate-500 border-terminal-border'
                    }`}
                  >
                    涨停标
                  </button>
                  <button
                    onClick={() => setShowExtraMarks((v) => !v)}
                    className={`px-1.5 py-0.5 rounded text-[11px] border ${
                      showExtraMarks ? 'bg-purple-500/15 text-purple-300 border-purple-500/40' : 'text-slate-500 border-terminal-border'
                    }`}
                    title="叠加历史炸板(炸)、跌停(跌)和龙虎榜游资(游)标记"
                  >
                    炸/跌/游
                  </button>
                  {!spoilerFree && period !== 'weekly' && (
                    <button
                      onClick={() => setStitchLive((v) => !v)}
                      className={`px-1.5 py-0.5 rounded text-[11px] border inline-flex items-center gap-1 ${
                        stitchLive
                          ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/50'
                          : 'text-slate-500 border-terminal-border hover:text-slate-200'
                      }`}
                      title="实时拼接腾讯盘中最新K线柱（每5秒自动刷新）"
                    >
                      <Radio className={`w-3 h-3 ${stitchLive ? 'animate-pulse' : ''}`} />
                      {stitchLive ? `实时(${liveTs.slice(0, 5) || 'ON'})` : '实时拼接'}
                    </button>
                  )}
                  <div className="flex bg-terminal-bg rounded-md border border-terminal-border p-0.5 text-[11px]">
                    <button
                      onClick={() => setSubMode('vol')}
                      className={`px-1.5 py-0.5 rounded ${subMode === 'vol' ? 'bg-terminal-elevated text-slate-100' : 'text-slate-500'}`}
                    >
                      VOL
                    </button>
                    <button
                      onClick={() => setSubMode('macd')}
                      className={`px-1.5 py-0.5 rounded ${subMode === 'macd' ? 'bg-terminal-elevated text-slate-100' : 'text-slate-500'}`}
                    >
                      MACD
                    </button>
                  </div>
                </>
              )}

              {spoilerFree && nextDate && (
                <button
                  onClick={onStepNextDay}
                  className="flex items-center gap-1 px-2 py-0.5 rounded bg-amber-500/20 text-amber-200 border border-amber-500/40 hover:bg-amber-500/30 text-[11px]"
                >
                  <FastForward className="w-3 h-3" />
                  +1日
                </button>
              )}
            </div>
          </div>
        </div>

        {/* Canvas Area */}
        {period === 'split' ? (
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-2.5 items-start">
            <div className="xl:col-span-7">
              {loading && !bundle ? (
                <div
                  className="rounded-xl bg-terminal-surface border border-terminal-border flex items-center justify-center text-xs text-slate-500"
                  style={{ height: workbenchChartHeight }}
                >
                  正在加载 {tsCode} K线...
                </div>
              ) : (
                bundle && (
                  <KlineChartCanvas
                    bars={effectiveBars}
                    ztMarkers={bundle.zt_markers}
                    brokenMarkers={bundle.broken_markers}
                    dtMarkers={bundle.dt_markers}
                    lhbMarkers={bundle.lhb_markers}
                    tradeMarkers={bundle.trade_markers}
                    showMA={showMA}
                    showBoll={showBoll}
                    showZtMarkers={showZt}
                    showExtraMarkers={showExtraMarks}
                    subMode={subMode}
                    height={workbenchChartHeight}
                    selectedIntradayDate={intradayDate}
                    onSelectBarDate={(d) => setIntradayDate(d)}
                  />
                )
              )}
            </div>
            <div className="xl:col-span-5 space-y-1.5">
              {overlayAnchor && (
                <div className="px-2.5 py-1 rounded-lg bg-purple-500/15 border border-purple-500/40 flex items-center justify-between text-[11px] font-mono text-purple-200">
                  <span>
                    叠画: {overlayAnchor.role_icon} {overlayAnchor.name}
                    {overlayData?.anchor_first_seal ? ` (${overlayData.anchor_first_seal}封)` : ''}
                  </span>
                  <button onClick={() => setOverlayAnchor(null)} className="text-purple-300 hover:underline">
                    取消
                  </button>
                </div>
              )}
              {intradayDate !== tradeDate && (
                <div className="px-2.5 py-1 rounded-lg bg-amber-500/12 border border-amber-500/35 flex items-center justify-between text-[11px] font-mono">
                  <span className="text-amber-200">历史分时透视：{intradayDate}</span>
                  <button
                    onClick={() => setIntradayDate(tradeDate)}
                    className="text-amber-300 hover:underline"
                  >
                    回到 {tradeDate}
                  </button>
                </div>
              )}
              <IntradayChartCanvas
                mode="intraday"
                intraday={intraday}
                overlay={overlayData}
                height={
                  intradayDate !== tradeDate || overlayAnchor
                    ? Math.max(380, workbenchChartHeight - (intradayDate !== tradeDate && overlayAnchor ? 72 : 36))
                    : workbenchChartHeight
                }
              />
            </div>
          </div>
        ) : period === 'compare' ? (
          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs text-slate-400 px-1">
              <span>
                多股分时同屏对比 ({intradayDate || tradeDate} · 共 {compareItems.length} 只核心标的，点击标题切回该股同屏K线)
              </span>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              {compareItems.map((it) => (
                <div key={it.ts_code} className="space-y-1">
                  <div className="flex items-center justify-between px-1 text-xs">
                    <button
                      onClick={() => {
                        onSelectStock(it.ts_code);
                        setPeriod('split');
                      }}
                      className="font-semibold text-slate-100 hover:text-amber-300 transition"
                    >
                      {it.name || it.ts_code}{' '}
                      <span className="font-mono text-[10px] text-slate-500">{it.ts_code}</span>
                    </button>
                    {it.day_micro?.pct_chg != null && (
                      <span className={`font-mono font-bold ${pctColorClass(it.day_micro.pct_chg)}`}>
                        {fmtPct(it.day_micro.pct_chg)}
                      </span>
                    )}
                  </div>
                  <IntradayChartCanvas mode="intraday" intraday={it} height={compareTileHeight} />
                </div>
              ))}
            </div>
          </div>
        ) : period === 'intraday' ? (
          <IntradayChartCanvas mode="intraday" intraday={intraday} overlay={overlayData} height={workbenchChartHeight} />
        ) : period === '5min' || period === '15min' || period === '30min' || period === '60min' ? (
          <IntradayChartCanvas mode="minute" minuteData={minuteData} height={workbenchChartHeight} />
        ) : loading && !bundle ? (
          <div
            className="flex-1 rounded-xl bg-terminal-surface border border-terminal-border flex items-center justify-center text-xs text-slate-500"
            style={{ minHeight: workbenchChartHeight }}
          >
            正在加载 {tsCode} K线...
          </div>
        ) : (
          bundle && (
            <KlineChartCanvas
              bars={effectiveBars}
              ztMarkers={bundle.zt_markers}
              brokenMarkers={bundle.broken_markers}
              dtMarkers={bundle.dt_markers}
              lhbMarkers={bundle.lhb_markers}
              tradeMarkers={bundle.trade_markers}
              showMA={showMA}
              showBoll={showBoll}
              showZtMarkers={showZt}
              showExtraMarkers={showExtraMarks}
              subMode={subMode}
              height={workbenchChartHeight}
              selectedIntradayDate={intradayDate}
              onSelectBarDate={(d) => {
                setIntradayDate(d);
                setPeriod('split');
              }}
            />
          )
        )}
      </div>

      {/* Right Multi-Tab Stock Intelligence Sidebar */}
      <div className="lg:col-span-3 rounded-xl bg-terminal-surface border border-terminal-border flex flex-col overflow-hidden max-h-[calc(100vh-84px)]">
        <div className="grid grid-cols-6 border-b border-terminal-border bg-terminal-elevated/40 text-[11px]">
          {[
            { k: 'book' as const, l: '盘口' },
            { k: 'anchors' as const, l: '锚定' },
            { k: 'gene' as const, l: '基因' },
            { k: 'kpl' as const, l: `逻辑(${bundle?.kpl_logic?.length ?? 0})` },
            { k: 'extra' as const, l: `龙虎(${bundle?.dragon_tiger?.length ?? 0})` },
            { k: 'note' as const, l: '笔记' },
          ].map((t) => (
            <button
              key={t.k}
              onClick={() => setRightTab(t.k)}
              className={`py-2 text-center font-medium transition border-b-2 truncate px-0.5 ${
                rightTab === t.k
                  ? 'border-amber-400 text-amber-300 bg-terminal-surface'
                  : 'border-transparent text-slate-500 hover:text-slate-200'
              }`}
            >
              {t.l}
            </button>
          ))}
        </div>

        <div className="flex-1 overflow-y-auto p-3 space-y-3">
          {rightTab === 'anchors' && (
            <AnchorLinkagePanel
              tsCode={tsCode}
              tradeDate={intradayDate || tradeDate}
              activeOverlayCode={overlayAnchor?.ts_code || null}
              onToggleOverlay={(anch) => {
                setOverlayAnchor(anch);
                if (anch && period !== 'split' && period !== 'intraday') setPeriod('split');
              }}
              onSelectStock={(code) => onSelectStock(code)}
            />
          )}
          {rightTab === 'book' && (
            <>
              <OrderBookPanel quote={liveQuote} isLiveActive={stitchLive} />

              {/* Clickable Enriched Concept Capsules (sorted by today's limit-up heat!) */}
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-[11px]">
                  <span className="font-semibold text-slate-200 flex items-center gap-1">
                    <Tag className="w-3.5 h-3.5 text-amber-400" />
                    所属概念（点概念查全部成分股）
                  </span>
                  <span className="text-[10px] text-slate-500">
                    {(bundle?.stock.concept_tags?.length ?? bundle?.stock.concepts.length ?? 0)}个
                  </span>
                </div>
                {bundle?.stock.concept_tags && bundle.stock.concept_tags.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {bundle.stock.concept_tags.map((ct) => (
                      <button
                        key={`${ct.concept_name}-${ct.source}`}
                        onClick={() => onOpenConcept?.(ct.concept_name)}
                        title={`点击查看「${ct.concept_name}」全部 ${ct.member_count} 只成分股（今日涨停 ${ct.zt_count} 家）`}
                        className={`inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-md border transition ${
                          ct.source === 'kpl'
                            ? 'bg-amber-500/15 text-amber-200 border-amber-500/40 hover:bg-amber-500/25'
                            : ct.zt_count >= 2 && !ct.is_noise
                            ? 'bg-red-500/12 text-red-200 border-red-500/35 hover:bg-red-500/22'
                            : ct.is_noise
                            ? 'bg-terminal-bg/60 text-slate-500 border-terminal-border/60 hover:text-slate-300'
                            : 'bg-terminal-bg text-slate-200 border-terminal-border hover:border-amber-400/60 hover:text-amber-200'
                        }`}
                      >
                        <span>{ct.concept_name}</span>
                        {ct.zt_count > 0 && !ct.is_noise && (
                          <span className="font-mono text-[9px] px-1 rounded bg-red-500/25 text-red-200">
                            {ct.zt_count}板
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                ) : bundle && bundle.stock.concepts.length > 0 ? (
                  <div className="flex flex-wrap gap-1">
                    {bundle.stock.concepts.map((c) => (
                      <button
                        key={c}
                        onClick={() => onOpenConcept?.(c)}
                        className="text-[11px] px-2 py-0.5 rounded bg-terminal-bg text-slate-300 border border-terminal-border hover:border-amber-400/60 hover:text-amber-200"
                      >
                        {c}
                      </button>
                    ))}
                  </div>
                ) : (
                  <div className="text-xs text-slate-500 py-2">暂无概念标签</div>
                )}
              </div>
            </>
          )}
          {/* Regulatory Deviation Countdown Mini-Card */}
          {reg && (
            <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2.5 space-y-1.5 text-[11px]">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-200 flex items-center gap-1">
                  <ShieldAlert className="w-3.5 h-3.5 text-amber-400" />
                  严重异动偏离监控
                </span>
                <span className="font-mono text-[10px] text-slate-500">基准 {reg.benchmark}</span>
              </div>
              <div className="grid grid-cols-2 gap-2 font-mono">
                <div>
                  <div className="flex justify-between text-[10px] text-slate-400 whitespace-nowrap">
                    <span>10日偏离</span>
                    <b className={reg.dev_10d >= 80 ? 'text-red-400' : 'text-slate-200'}>
                      {reg.dev_10d > 0 ? '+' : ''}
                      {reg.dev_10d.toFixed(1)}%
                    </b>
                  </div>
                  <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden mt-0.5">
                    <div
                      className={`h-full ${reg.dev_10d >= 90 ? 'bg-red-500' : 'bg-amber-400'}`}
                      style={{ width: `${Math.max(0, Math.min(100, reg.dev_10d))}%` }}
                    />
                  </div>
                </div>
                <div>
                  <div className="flex justify-between text-[10px] text-slate-400 whitespace-nowrap">
                    <span>30日偏离</span>
                    <b className={reg.dev_30d >= 160 ? 'text-red-400' : 'text-slate-200'}>
                      {reg.dev_30d > 0 ? '+' : ''}
                      {reg.dev_30d.toFixed(1)}%
                    </b>
                  </div>
                  <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden mt-0.5">
                    <div
                      className={`h-full ${reg.dev_30d >= 180 ? 'bg-red-500' : 'bg-cyan-400'}`}
                      style={{ width: `${Math.max(0, Math.min(100, reg.dev_30d / 2))}%` }}
                    />
                  </div>
                </div>
              </div>
              <div className="flex items-center justify-between text-[10px] font-mono text-slate-400">
                <span>
                  明触10日线:{' '}
                  <b className="text-amber-300">
                    {reg.next_day_trigger_10d_pct != null ? fmtPct(reg.next_day_trigger_10d_pct, 1) : '--'}
                  </b>
                </span>
                <span>大涨滚出: {reg.rolloff_days_10d != null ? `${reg.rolloff_days_10d}交易日` : '--'}</span>
              </div>
            </div>
          )}

          {rightTab === 'gene' && (
            <>
              <div className="grid grid-cols-3 gap-2 font-mono tabular-nums text-center">
                <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                  <div className="text-[10px] text-slate-500">历史涨停</div>
                  <div className="text-base font-bold text-red-400">{bundle?.gene.total_zt_count ?? 0}</div>
                </div>
                <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                  <div className="text-[10px] text-slate-500">历史炸板</div>
                  <div className="text-base font-bold text-amber-400">{bundle?.broken_markers?.length ?? 0}</div>
                </div>
                <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                  <div className="text-[10px] text-slate-500">最高连板</div>
                  <div className="text-base font-bold text-slate-100">{bundle?.gene.max_lianban ?? 0}板</div>
                </div>
              </div>

              {bundle && bundle.stock.concepts.length > 0 && (
                <div>
                  <div className="text-[10px] text-slate-500 flex items-center gap-1 mb-1">
                    <Tag className="w-3 h-3" /> 核心概念（点击查全部成分股）
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {(bundle.stock.concept_tags?.slice(0, 14) || bundle.stock.concepts.slice(0, 14).map((c) => ({ concept_name: c, zt_count: 0, is_noise: false }))).map((ct) => (
                      <button
                        key={ct.concept_name}
                        onClick={() => onOpenConcept?.(ct.concept_name)}
                        className="text-[10px] px-1.5 py-0.5 rounded bg-terminal-bg text-slate-300 border border-terminal-border hover:border-amber-400/60 hover:text-amber-200 transition"
                      >
                        {ct.concept_name}
                        {ct.zt_count > 0 && !ct.is_noise ? `·${ct.zt_count}板` : ''}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div className="divide-y divide-terminal-border/40 border-t border-terminal-border/60 pt-1">
                {(bundle?.gene.history || []).length === 0 ? (
                  <div className="py-6 text-center text-xs text-slate-500">暂无涨停记录</div>
                ) : (
                  bundle!.gene.history.map((g) => {
                    const seal = sealStyleMeta(g.seal_style);
                    return (
                      <div
                        key={g.trade_date}
                        onClick={() => {
                          setIntradayDate(g.trade_date);
                          if (period !== 'split') setPeriod('split');
                        }}
                        onDoubleClick={() => onJumpDate(g.trade_date)}
                        title="单击查看该日历史分时，双击切换全局复盘日期"
                        className="py-2 hover:bg-terminal-hover/50 px-1 rounded cursor-pointer space-y-0.5"
                      >
                        <div className="flex items-center justify-between text-[11px] font-mono">
                          <div className="flex items-center gap-1.5">
                            <span className="text-slate-300 font-semibold">{g.trade_date}</span>
                            <span className="px-1 rounded bg-red-500/20 text-red-300 font-bold">
                              {g.lianban_days > 1 ? `${g.lianban_days}板` : '首板'}
                            </span>
                            <span className={`px-1 rounded border text-[10px] ${seal.cls}`}>{seal.label}</span>
                          </div>
                          <span className="text-slate-500">{(g.first_seal_time || '').split(' ').pop()?.slice(0, 5)}</span>
                        </div>
                        <div className="text-[11px] text-amber-200/85 leading-snug">{g.reason}</div>
                        <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5 text-[10px] font-mono text-slate-500">
                          <span>
                            封 <b className="text-amber-300">{fmtSealWan(g.seal_amount)}</b>
                            {g.lu_limit_order != null && g.lu_limit_order > 0 && (
                              <span className="ml-1 text-red-300">高{fmtSealWan(g.lu_limit_order)}</span>
                            )}
                          </span>
                          {g.board_turnover_amount != null && g.board_turnover_amount > 0 && (
                            <span className="text-cyan-300">板{fmtSealWan(g.board_turnover_amount)}</span>
                          )}
                          <span>{g.open_times}开</span>
                          <span>换 {g.turnover_rate != null ? `${g.turnover_rate.toFixed(1)}%` : '--'}</span>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </>
          )}

          {rightTab === 'kpl' && (
            <div className="space-y-2.5">
              <div className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                <BookOpen className="w-3.5 h-3.5 text-amber-400" />
                开盘啦精选题材逻辑小作文
              </div>
              {!bundle?.kpl_logic || bundle.kpl_logic.length === 0 ? (
                <div className="py-8 text-center text-xs text-slate-500">
                  暂无该股开盘啦逻辑小作文（可在「数据设置」执行开盘啦同步更新）
                </div>
              ) : (
                bundle.kpl_logic.map((item) => (
                  <div
                    key={`${item.concept_code}-${item.trade_date}`}
                    className="rounded-lg bg-terminal-bg border border-terminal-border p-2.5 space-y-1.5"
                  >
                    <div className="flex items-center justify-between">
                      <button
                        onClick={() => onOpenConcept?.(item.concept_name)}
                        className="text-xs font-bold text-amber-300 hover:text-amber-200 underline decoration-amber-500/40"
                        title={`查看「${item.concept_name}」全部成分股`}
                      >
                        {item.concept_name}
                      </button>
                      {item.hot_num != null && (
                        <span className="text-[10px] font-mono text-red-400 flex items-center gap-0.5">
                          <Sparkles className="w-2.5 h-2.5" /> 热度 {item.hot_num.toFixed(0)}
                        </span>
                      )}
                    </div>
                    <p className="text-[11px] text-slate-300 leading-relaxed whitespace-pre-wrap">
                      {item.logic_desc || '暂无逻辑描述'}
                    </p>
                    <div className="text-[10px] font-mono text-slate-500">更新于 {item.trade_date}</div>
                  </div>
                ))
              )}
            </div>
          )}

          {rightTab === 'extra' && (
            <div className="space-y-3">
              {bundle?.convertible_bonds && bundle.convertible_bonds.length > 0 && (
                <div className="rounded-lg bg-purple-500/10 border border-purple-500/30 p-2.5 space-y-1">
                  <div className="text-xs font-semibold text-purple-200 flex items-center gap-1">
                    <Link2 className="w-3.5 h-3.5" /> 关联可转债（T+0 联动）
                  </div>
                  {bundle.convertible_bonds.map((cb) => (
                    <div key={cb.bond_code} className="text-xs font-mono text-slate-200 flex justify-between">
                      <span>{cb.bond_name}</span>
                      <span className="text-purple-300">{cb.bond_code}</span>
                    </div>
                  ))}
                </div>
              )}

              {/* Stock's Own Dragon-Tiger List (Buy-5 / Sell-5 Seats!) */}
              <div className="space-y-2">
                <div className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                  <Flame className="w-3.5 h-3.5 text-amber-400" /> 个股龙虎榜明细 ({bundle?.dragon_tiger?.length ?? 0})
                </div>
                {!bundle?.dragon_tiger || bundle.dragon_tiger.length === 0 ? (
                  <div className="text-xs text-slate-500 py-1.5">近期无龙虎榜上榜记录</div>
                ) : (
                  bundle.dragon_tiger.map((dt, di) => (
                    <div
                      key={`${dt.trade_date}-${dt.reason}-${di}`}
                      className="rounded-lg bg-terminal-bg border border-terminal-border p-2 space-y-1.5 text-[11px]"
                    >
                      <div className="flex items-center justify-between font-mono">
                        <span className="font-semibold text-slate-200">{dt.trade_date}</span>
                        <span className={`font-bold ${pctColorClass(dt.net_buy)}`}>
                          净买 {dt.net_buy && dt.net_buy > 0 ? '+' : ''}
                          {dt.net_buy != null ? `${dt.net_buy.toFixed(0)}万` : '--'}
                        </span>
                      </div>
                      <div className="text-[10px] text-amber-200/85 leading-snug">{dt.reason}</div>
                      {dt.seats && dt.seats.length > 0 && (
                        <div className="space-y-0.5 pt-1 border-t border-terminal-border/50 text-[10px]">
                          {dt.seats.map((s, si) => (
                            <div key={si} className="flex items-center justify-between gap-1.5">
                              <span className="truncate text-slate-300" title={s.seat}>
                                <span className={s.side === 'buy' ? 'text-red-400 mr-1' : 'text-emerald-400 mr-1'}>
                                  [{s.side === 'buy' ? '买' : '卖'}]
                                </span>
                                {s.alias && <b className="text-amber-300 mr-1">[{s.alias}]</b>}
                                {s.seat}
                              </span>
                              <span className={`font-mono shrink-0 ${pctColorClass(s.net_wan)}`}>
                                {s.net_wan > 0 ? '+' : ''}
                                {s.net_wan}万
                              </span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  ))
                )}
              </div>

              <div className="space-y-1.5">
                <div className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                  <Flame className="w-3.5 h-3.5 text-red-400" /> 近期游资龙虎榜动向
                </div>
                {!bundle?.hot_money || bundle.hot_money.length === 0 ? (
                  <div className="text-xs text-slate-500 py-2">近期无游资明细记录</div>
                ) : (
                  bundle.hot_money.map((h, i) => (
                    <div
                      key={`${h.trade_date}-${h.hm_name}-${i}`}
                      className="rounded-lg bg-terminal-bg border border-terminal-border p-2 text-xs flex items-center justify-between"
                    >
                      <div>
                        <div className="font-semibold text-amber-300">{h.hm_name}</div>
                        <div className="text-[10px] font-mono text-slate-500">{h.trade_date}</div>
                      </div>
                      <div className="text-right font-mono">
                        <div className={pctColorClass(h.net_amount)}>
                          净 {h.net_amount > 0 ? '+' : ''}
                          {h.net_amount.toFixed(0)}万
                        </div>
                        <div className="text-[10px] text-slate-500">
                          买{h.buy_amount.toFixed(0)} / 卖{h.sell_amount.toFixed(0)}
                        </div>
                      </div>
                    </div>
                  ))
                )}
              </div>

              <div className="space-y-1.5">
                <div className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                  <AlertTriangle className="w-3.5 h-3.5 text-amber-400" /> 近期公告扫雷
                </div>
                {!bundle?.announcements || bundle.announcements.length === 0 ? (
                  <div className="text-xs text-slate-500 py-2">暂无扫描到的公告</div>
                ) : (
                  bundle.announcements.map((a) => (
                    <a
                      key={a.id}
                      href={a.url || '#'}
                      target="_blank"
                      rel="noreferrer"
                      className={`block rounded-lg p-2 border text-xs transition ${
                        a.sentiment === 'negative'
                          ? 'bg-red-500/10 border-red-500/35 text-red-200'
                          : a.sentiment === 'positive'
                          ? 'bg-emerald-500/10 border-emerald-500/35 text-emerald-200'
                          : 'bg-terminal-bg border-terminal-border text-slate-300'
                      }`}
                    >
                      <div className="leading-snug">{a.title}</div>
                      <div className="mt-1 text-[10px] font-mono text-slate-500">{a.trade_date}</div>
                    </a>
                  ))
                )}
              </div>
            </div>
          )}

          {rightTab === 'note' && (
            <div className="space-y-2.5 flex flex-col h-full">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                  <NotebookPen className="w-3.5 h-3.5 text-amber-400" /> 个股专属复盘笔记
                </span>
                <button
                  onClick={handleSaveNote}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-red-500/20 text-red-200 border border-red-500/40 text-xs hover:bg-red-500/30"
                >
                  <Save className="w-3 h-3" /> 保存
                </button>
              </div>
              {noteSaved && <div className="text-xs text-emerald-400">{noteSaved}</div>}
              <textarea
                value={noteText}
                onChange={(e) => setNoteText(e.target.value)}
                rows={12}
                placeholder="记录这只股的核心催化、股性特点、压力支撑位、游资席位风格或复盘反思..."
                className="w-full flex-1 rounded-lg bg-terminal-bg border border-terminal-border p-2.5 text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-amber-500/60 leading-relaxed"
              />
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
