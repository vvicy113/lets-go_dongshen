import React, { useEffect, useMemo, useState } from 'react';
import {
  ArrowUpRight,
  BookOpen,
  ChevronDown,
  ChevronUp,
  FastForward,
  Flame,
  Link2,
  Sparkles,
  Tag,
  X,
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

type DrawerPeriod = 'intraday' | '5min' | '15min' | 'daily' | 'weekly';

interface QuickChartDrawerProps {
  tsCode: string | null;
  queue: QueueItem[];
  queueTitle: string;
  tradeDate: string;
  nextDate: string | null;
  spoilerFree: boolean;
  isTodayLive?: boolean;
  onSelectStock: (tsCode: string) => void;
  onClose: () => void;
  onOpenFullWorkbench: (tsCode: string) => void;
  onStepNextDay: () => void;
  onJumpDate: (d: string) => void;
  onOpenConcept?: (conceptName: string) => void;
}

export const QuickChartDrawer: React.FC<QuickChartDrawerProps> = ({
  tsCode,
  queue,
  queueTitle,
  tradeDate,
  nextDate,
  spoilerFree,
  isTodayLive = false,
  onSelectStock,
  onClose,
  onOpenFullWorkbench,
  onStepNextDay,
  onJumpDate,
  onOpenConcept,
}) => {
  const [bundle, setBundle] = useState<StockChartBundle | null>(null);
  const [intraday, setIntraday] = useState<IntradayResponse | null>(null);
  const [minuteData, setMinuteData] = useState<MinuteBarsResponse | null>(null);
  const [liveQuote, setLiveQuote] = useState<LiveQuote5Level | null>(null);
  const [liveBar, setLiveBar] = useState<KlineBar | null>(null);
  const [loading, setLoading] = useState(false);

  const [period, setPeriod] = useState<DrawerPeriod>('daily');
  const [adj, setAdj] = useState<'qfq' | 'raw'>('qfq');
  const [showMA, setShowMA] = useState(true);
  const [showBoll, setShowBoll] = useState(false);
  const [showZt, setShowZt] = useState(true);
  const [subMode, setSubMode] = useState<'vol' | 'macd'>('vol');
  // P2: Collapsible Anchor Linkage Panel (default collapsed per user preference!)
  const [showAnchors, setShowAnchors] = useState(false);
  const [overlayAnchor, setOverlayAnchor] = useState<AnchorStockItem | null>(null);
  const [overlayData, setOverlayData] = useState<AnchorOverlayResponse | null>(null);
  const { drawerChartHeight } = useViewportMetrics();

  useEffect(() => {
    setShowAnchors(false);
    setOverlayAnchor(null);
    setOverlayData(null);
  }, [tsCode, tradeDate]);

  useEffect(() => {
    if (!tsCode || !overlayAnchor || !tradeDate) {
      setOverlayData(null);
      return;
    }
    let alive = true;
    api
      .getAnchorOverlay(tsCode, overlayAnchor.ts_code, tradeDate)
      .then((res) => {
        if (alive) setOverlayData(res);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [tsCode, overlayAnchor, tradeDate]);

  const currentIdx = tsCode ? queue.findIndex((q) => q.ts_code === tsCode) : -1;

  useEffect(() => {
    if (!tsCode) return;
    let alive = true;
    setLoading(true);
    api
      .getKline(tsCode, adj, spoilerFree ? tradeDate : null, 280, period === 'weekly' ? 'weekly' : 'daily')
      .then((res) => {
        if (alive) setBundle(res);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [tsCode, adj, spoilerFree, tradeDate, period === 'weekly']);

  useEffect(() => {
    if (!tsCode || spoilerFree) {
      setLiveQuote(null);
      setLiveBar(null);
      return;
    }
    let alive = true;
    const pull = () => {
      api
        .getLiveBar(tsCode)
        .then((res) => {
          if (!alive) return;
          if (res.quote) setLiveQuote(res.quote);
          if (isTodayLive && res.available && res.bar) {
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
          } else {
            setLiveBar(null);
          }
        })
        .catch(() => {});
    };
    pull();
    if (!isTodayLive) {
      return () => {
        alive = false;
      };
    }
    const timer = setInterval(() => {
      pull();
      if (period === 'intraday' && tradeDate) {
        api.getIntraday(tsCode, tradeDate, true).then((r) => alive && r.available && setIntraday(r)).catch(() => {});
      }
    }, 5000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [tsCode, spoilerFree, isTodayLive, period, tradeDate]);

  useEffect(() => {
    if (!tsCode || !tradeDate) return;
    let alive = true;
    if (period === 'intraday') {
      api.getIntraday(tsCode, tradeDate, Boolean(isTodayLive && !spoilerFree)).then((r) => alive && setIntraday(r));
    } else if (period === '5min' || period === '15min') {
      api.getMinutes(tsCode, tradeDate, period, 5).then((r) => alive && setMinuteData(r));
    }
    return () => {
      alive = false;
    };
  }, [tsCode, tradeDate, period, isTodayLive, spoilerFree]);

  const effectiveBars = useMemo(() => {
    const base = bundle?.bars || [];
    if (!isTodayLive || spoilerFree || !liveBar || period === 'weekly' || base.length === 0) return base;
    const last = base[base.length - 1];
    if (liveBar.trade_date < last.trade_date) return base;
    if (liveBar.trade_date === last.trade_date) {
      return [...base.slice(0, -1), { ...last, ...liveBar }];
    }
    return [...base, liveBar];
  }, [bundle, isTodayLive, spoilerFree, liveBar, period]);

  useEffect(() => {
    if (!tsCode) return;
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.key === 'Escape') {
        onClose();
      } else if (e.key === 'ArrowDown' && currentIdx >= 0 && currentIdx < queue.length - 1) {
        e.preventDefault();
        onSelectStock(queue[currentIdx + 1].ts_code);
      } else if (e.key === 'ArrowUp' && currentIdx > 0) {
        e.preventDefault();
        onSelectStock(queue[currentIdx - 1].ts_code);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [tsCode, currentIdx, queue, onClose, onSelectStock]);

  if (!tsCode) return null;

  const lastBar = effectiveBars[effectiveBars.length - 1];
  const boardBadge = bundle ? boardBadgeMeta(bundle.stock.board, bundle.stock.is_st) : null;

  return (
    <div className="fixed inset-y-0 right-0 w-full max-w-[880px] 2xl:max-w-[1140px] bg-terminal-surface border-l border-terminal-border shadow-2xl z-40 flex flex-col">
      {/* Header */}
      <div className="px-4 py-2.5 border-b border-terminal-border flex items-center justify-between gap-2 bg-terminal-elevated/60">
        <div className="flex items-center gap-2 min-w-0">
          <span className="font-bold text-base text-slate-100 truncate">
            {bundle?.stock.name || tsCode}
          </span>
          <span className="font-mono text-xs text-slate-400">{tsCode}</span>
          {boardBadge && (
            <span className={`text-[10px] px-1.5 py-0.5 rounded border ${boardBadge.cls}`}>
              {boardBadge.label}
            </span>
          )}
          {lastBar && (
            <span className={`font-mono text-sm font-bold ${pctColorClass(lastBar.pct_chg)}`}>
              {lastBar.close.toFixed(2)} ({fmtPct(lastBar.pct_chg)})
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          <WatchlistAddButton
            tsCode={tsCode}
            tradeDate={tradeDate}
            memberGroupIds={bundle?.watchlist_group_ids || []}
          />

          {queue.length > 1 && currentIdx >= 0 && (
            <div className="flex items-center gap-1 bg-terminal-bg border border-terminal-border rounded-md px-1.5 py-0.5 text-[11px] font-mono text-slate-400">
              <span>
                {currentIdx + 1}/{queue.length}
              </span>
              <button
                disabled={currentIdx <= 0}
                onClick={() => onSelectStock(queue[currentIdx - 1].ts_code)}
                className="p-0.5 hover:text-white disabled:opacity-30"
              >
                <ChevronUp className="w-3.5 h-3.5" />
              </button>
              <button
                disabled={currentIdx >= queue.length - 1}
                onClick={() => onSelectStock(queue[currentIdx + 1].ts_code)}
                className="p-0.5 hover:text-white disabled:opacity-30"
              >
                <ChevronDown className="w-3.5 h-3.5" />
              </button>
            </div>
          )}

          <button
            onClick={() => onOpenFullWorkbench(tsCode)}
            className="flex items-center gap-1 px-2.5 py-1 rounded-md text-xs bg-red-500/15 text-red-300 border border-red-500/35 hover:bg-red-500/25 transition"
          >
            <span>完整看图台</span>
            <ArrowUpRight className="w-3.5 h-3.5" />
          </button>

          <button
            onClick={onClose}
            className="p-1.5 rounded-md text-slate-400 hover:text-white hover:bg-terminal-hover transition"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* Controls */}
      <div className="px-4 py-2 border-b border-terminal-border/70 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-1.5">
          <div className="flex bg-terminal-bg rounded border border-terminal-border p-0.5 text-[11px]">
            {(
              [
                ['intraday', '分时'],
                ['5min', '5分'],
                ['15min', '15分'],
                ['daily', '日K'],
                ['weekly', '周K'],
              ] as Array<[DrawerPeriod, string]>
            ).map(([k, lbl]) => (
              <button
                key={k}
                onClick={() => setPeriod(k)}
                className={`px-2 py-0.5 rounded ${
                  period === k ? 'bg-red-500/20 text-red-200 font-semibold' : 'text-slate-500 hover:text-slate-200'
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>

          {(period === 'daily' || period === 'weekly') && (
            <>
              <div className="flex bg-terminal-bg rounded border border-terminal-border p-0.5 text-[11px]">
                <button
                  onClick={() => setAdj('qfq')}
                  className={`px-2 py-0.5 rounded ${adj === 'qfq' ? 'bg-terminal-elevated text-amber-300' : 'text-slate-500'}`}
                >
                  前复权
                </button>
                <button
                  onClick={() => setAdj('raw')}
                  className={`px-2 py-0.5 rounded ${adj === 'raw' ? 'bg-terminal-elevated text-amber-300' : 'text-slate-500'}`}
                >
                  不复权
                </button>
              </div>
              <button
                onClick={() => setShowMA((v) => !v)}
                className={`px-2 py-0.5 rounded text-[11px] border ${
                  showMA ? 'bg-terminal-elevated text-slate-100 border-slate-600' : 'text-slate-500 border-terminal-border'
                }`}
              >
                MA
              </button>
              <button
                onClick={() => setShowBoll((v) => !v)}
                className={`px-2 py-0.5 rounded text-[11px] border ${
                  showBoll ? 'bg-terminal-elevated text-cyan-300 border-cyan-500/40' : 'text-slate-500 border-terminal-border'
                }`}
              >
                BOLL
              </button>
              <button
                onClick={() => setShowZt((v) => !v)}
                className={`px-2 py-0.5 rounded text-[11px] border ${
                  showZt ? 'bg-amber-500/15 text-amber-300 border-amber-500/40' : 'text-slate-500 border-terminal-border'
                }`}
              >
                涨停标
              </button>
              <div className="flex bg-terminal-bg rounded border border-terminal-border p-0.5 text-[11px]">
                <button
                  onClick={() => setSubMode('vol')}
                  className={`px-2 py-0.5 rounded ${subMode === 'vol' ? 'bg-terminal-elevated text-slate-100' : 'text-slate-500'}`}
                >
                  成交量
                </button>
                <button
                  onClick={() => setSubMode('macd')}
                  className={`px-2 py-0.5 rounded ${subMode === 'macd' ? 'bg-terminal-elevated text-slate-100' : 'text-slate-500'}`}
                >
                  MACD
                </button>
              </div>
            </>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <button
            onClick={() => setShowAnchors((v) => !v)}
            className={`inline-flex items-center gap-1 px-2 py-1 rounded border text-[11px] font-semibold transition ${
              showAnchors
                ? 'bg-purple-500/20 text-purple-200 border-purple-500/50'
                : 'bg-terminal-bg text-slate-300 border-terminal-border hover:border-purple-500/45 hover:text-purple-200'
            }`}
            title="展开/折叠该股五角色锚定联防栏（支持双股分时叠画）"
          >
            <Link2 className="w-3 h-3 text-purple-400" />
            <span>{showAnchors ? '收起锚定' : '锚定联防'}</span>
          </button>

          {spoilerFree && nextDate && (
            <button
              onClick={onStepNextDay}
              className="flex items-center gap-1 px-2 py-1 rounded bg-amber-500/20 text-amber-200 border border-amber-500/40 text-[11px]"
            >
              <FastForward className="w-3 h-3" /> 推进 +1日
            </button>
          )}
        </div>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-y-auto p-4 space-y-3.5">
        {overlayAnchor && period === 'intraday' && (
          <div className="px-2.5 py-1 rounded-lg bg-purple-500/15 border border-purple-500/40 flex items-center justify-between text-[11px] text-purple-200">
            <span>
              分时叠画对比中：<b>{overlayAnchor.role_icon} {overlayAnchor.name}</b> ({overlayAnchor.ts_code.slice(0, 6)})
              {overlayData?.anchor_first_seal ? ` · ${overlayData.anchor_first_seal}封板` : ''}
            </span>
            <button onClick={() => setOverlayAnchor(null)} className="text-purple-300 hover:text-white">
              取消叠画
            </button>
          </div>
        )}
        {period === 'intraday' ? (
          <IntradayChartCanvas mode="intraday" intraday={intraday} overlay={overlayData} height={drawerChartHeight} />
        ) : period === '5min' || period === '15min' ? (
          <IntradayChartCanvas mode="minute" minuteData={minuteData} height={drawerChartHeight} />
        ) : loading && !bundle ? (
          <div
            className="flex items-center justify-center text-xs text-slate-500"
            style={{ height: drawerChartHeight }}
          >
            加载 K 线中...
          </div>
        ) : (
          bundle && (
            <KlineChartCanvas
              bars={effectiveBars}
              ztMarkers={bundle.zt_markers}
              tradeMarkers={bundle.trade_markers}
              showMA={showMA}
              showBoll={showBoll}
              showZtMarkers={showZt}
              subMode={subMode}
              height={drawerChartHeight}
            />
          )
        )}

        {/* P2 Collapsible 5-Role Anchor Linkage Panel */}
        {showAnchors && tsCode && (
          <div className="max-h-72">
            <AnchorLinkagePanel
              tsCode={tsCode}
              tradeDate={tradeDate}
              compact
              activeOverlayCode={overlayAnchor?.ts_code || null}
              onToggleOverlay={(anch) => {
                setOverlayAnchor(anch);
                if (anch && period !== 'intraday') setPeriod('intraday');
              }}
              onSelectStock={(code) => onSelectStock(code)}
            />
          </div>
        )}

        {/* Clickable Concepts Bar -> Reverse-lookup all stocks in that concept */}
        {bundle && ((bundle.stock.concept_tags && bundle.stock.concept_tags.length > 0) || bundle.stock.concepts.length > 0) && (
          <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2.5 space-y-1.5">
            <div className="text-[11px] font-semibold text-slate-300 flex items-center justify-between">
              <span className="flex items-center gap-1.5">
                <Tag className="w-3.5 h-3.5 text-amber-400" />
                所属概念（点击概念看同概念全部股票）
              </span>
              <span className="text-[10px] text-slate-500 font-normal">按当日涨停热度排序</span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {(bundle.stock.concept_tags && bundle.stock.concept_tags.length > 0
                ? bundle.stock.concept_tags.slice(0, 18)
                : bundle.stock.concepts.slice(0, 16).map((c) => ({
                    concept_name: c,
                    source: 'ths',
                    zt_count: 0,
                    member_count: 0,
                    is_noise: false,
                  }))
              ).map((ct) => (
                <button
                  key={`${ct.concept_name}-${ct.source}`}
                  onClick={() => onOpenConcept?.(ct.concept_name)}
                  className={`inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded border transition ${
                    ct.source === 'kpl'
                      ? 'bg-amber-500/15 text-amber-200 border-amber-500/40 hover:bg-amber-500/25'
                      : ct.zt_count >= 2 && !ct.is_noise
                      ? 'bg-red-500/12 text-red-200 border-red-500/35 hover:bg-red-500/22'
                      : 'bg-terminal-surface text-slate-300 border-terminal-border hover:border-amber-400/60 hover:text-amber-200'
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
          </div>
        )}

        {/* 5-Level Order Book + Key Valuation + Recent Stock LHB */}
        {!spoilerFree && liveQuote && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <OrderBookPanel quote={liveQuote} />
            <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2.5 flex flex-col">
              <div className="text-xs font-semibold text-slate-200 flex items-center justify-between pb-1.5 border-b border-terminal-border/60">
                <span className="flex items-center gap-1.5">
                  <Flame className="w-3.5 h-3.5 text-amber-400" />
                  近期龙虎榜买五/卖五
                </span>
                <span className="font-mono text-[10px] text-slate-500">
                  {bundle?.dragon_tiger?.length ?? 0}次上榜
                </span>
              </div>
              <div className="flex-1 overflow-y-auto max-h-56 divide-y divide-terminal-border/40 pt-1">
                {!bundle?.dragon_tiger || bundle.dragon_tiger.length === 0 ? (
                  <div className="py-10 text-center text-xs text-slate-500">近期无龙虎榜明细</div>
                ) : (
                  bundle.dragon_tiger.slice(0, 3).map((dt, idx) => (
                    <div key={`${dt.trade_date}-${idx}`} className="py-1.5 space-y-1 text-[11px]">
                      <div className="flex items-center justify-between font-mono">
                        <span className="text-slate-200 font-semibold">{dt.trade_date}</span>
                        <span className={`font-bold ${pctColorClass(dt.net_buy)}`}>
                          净买 {dt.net_buy && dt.net_buy > 0 ? '+' : ''}
                          {dt.net_buy != null ? `${dt.net_buy.toFixed(0)}万` : '--'}
                        </span>
                      </div>
                      <div className="text-[10px] text-amber-200/80 truncate">{dt.reason}</div>
                      {(dt.seats || []).slice(0, 6).map((s, si) => (
                        <div key={si} className="flex items-center justify-between gap-1 text-[10px]">
                          <span className="truncate text-slate-300">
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
                  ))
                )}
              </div>
            </div>
          </div>
        )}

        {/* KPL Logic Essay preview */}
        {bundle?.kpl_logic && bundle.kpl_logic.length > 0 && (
          <div className="rounded-lg bg-amber-500/8 border border-amber-500/30 p-3 space-y-1.5">
            <div className="flex items-center justify-between text-xs">
              <button
                onClick={() => onOpenConcept?.(bundle.kpl_logic![0].concept_name)}
                className="font-semibold text-amber-200 hover:text-amber-100 flex items-center gap-1.5 underline decoration-amber-500/40"
              >
                <BookOpen className="w-3.5 h-3.5 text-amber-400" />
                开盘啦官方逻辑 · {bundle.kpl_logic[0].concept_name}
              </button>
              {bundle.kpl_logic[0].hot_num != null && (
                <span className="font-mono text-[11px] text-red-300">
                  热度 {bundle.kpl_logic[0].hot_num.toFixed(0)}
                </span>
              )}
            </div>
            <p className="text-xs text-slate-300 leading-relaxed">{bundle.kpl_logic[0].logic_desc}</p>
          </div>
        )}

        {bundle && (
          <>
            <div className="grid grid-cols-4 gap-2">
              <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2.5">
                <div className="text-[10px] text-slate-500">历史涨停</div>
                <div className="text-lg font-bold font-mono text-red-400">{bundle.gene.total_zt_count}次</div>
              </div>
              <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2.5">
                <div className="text-[10px] text-slate-500">当年涨停</div>
                <div className="text-lg font-bold font-mono text-slate-100">{bundle.gene.year_zt_count}次</div>
              </div>
              <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2.5">
                <div className="text-[10px] text-slate-500">最高连板</div>
                <div className="text-lg font-bold font-mono text-amber-400">{bundle.gene.max_lianban}板</div>
              </div>
              <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2.5">
                <div className="text-[10px] text-slate-500">股性 / 流通</div>
                <div className="text-sm font-bold font-mono text-slate-200 flex items-center gap-1 mt-0.5">
                  <Sparkles className="w-3.5 h-3.5 text-amber-400" />
                  {bundle.stock.activity_score ? bundle.stock.activity_score.toFixed(1) : '--'}
                  <span className="text-slate-500 font-normal text-xs">
                    /{bundle.stock.circ_mv ? `${bundle.stock.circ_mv.toFixed(0)}亿` : '--'}
                  </span>
                </div>
              </div>
            </div>

            <div className="rounded-lg bg-terminal-bg border border-terminal-border overflow-hidden">
              <div className="px-3 py-2 border-b border-terminal-border/70 flex items-center justify-between text-xs">
                <span className="font-semibold text-slate-200 flex items-center gap-1.5">
                  <Flame className="w-3.5 h-3.5 text-amber-400" />
                  历史涨停履历 ({bundle.gene.history.length})
                </span>
                <span className="text-[11px] text-slate-500">点日期切时光机</span>
              </div>
              <div className="max-h-48 overflow-y-auto divide-y divide-terminal-border/40">
                {bundle.gene.history.slice(0, 15).map((g) => {
                  const seal = sealStyleMeta(g.seal_style);
                  return (
                    <div
                      key={g.trade_date}
                      onClick={() => onJumpDate(g.trade_date)}
                      className="px-3 py-2 hover:bg-terminal-hover/60 cursor-pointer flex items-center justify-between gap-2 text-xs"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="font-mono text-slate-400 shrink-0">{g.trade_date}</span>
                        <span className="px-1.5 py-0.5 rounded bg-red-500/15 text-red-300 font-mono text-[10px] font-bold shrink-0">
                          {g.lianban_days > 1 ? `${g.lianban_days}板` : '首板'}
                        </span>
                        <span className={`px-1 rounded border text-[10px] shrink-0 ${seal.cls}`}>{seal.label}</span>
                        <span className="text-slate-200 truncate">{g.reason}</span>
                      </div>
                      <div className="font-mono text-[11px] text-slate-400 shrink-0 flex items-center gap-2">
                        <span>封 {fmtSealWan(g.seal_amount)}</span>
                        {g.lu_limit_order != null && g.lu_limit_order > 0 && (
                          <span className="text-red-300">高封 {fmtSealWan(g.lu_limit_order)}</span>
                        )}
                        {g.board_turnover_amount != null && g.board_turnover_amount > 0 && (
                          <span className="text-cyan-300">板上 {fmtSealWan(g.board_turnover_amount)}</span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
};
