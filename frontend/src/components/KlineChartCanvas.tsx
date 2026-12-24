import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ColorType,
  CrosshairMode,
  LineStyle,
  createChart,
  type IChartApi,
  type IPriceLine,
  type SeriesMarker,
  type Time,
} from 'lightweight-charts';
import { Minus, Ruler, Trash2 } from 'lucide-react';
import type {
  BrokenMarker,
  DtMarker,
  KlineBar,
  LhbMarker,
  TradeMarker,
  ZtMarker,
} from '../types/market';
import { fmtAmountFromYuan, fmtPct, fmtSealWan, pctColorClass } from '../utils/format';

interface KlineChartCanvasProps {
  bars: KlineBar[];
  ztMarkers: ZtMarker[];
  brokenMarkers?: BrokenMarker[];
  dtMarkers?: DtMarker[];
  lhbMarkers?: LhbMarker[];
  tradeMarkers: TradeMarker[];
  showMA: boolean;
  showBoll: boolean;
  showZtMarkers: boolean;
  showExtraMarkers?: boolean;
  subMode: 'vol' | 'macd';
  height?: number;
  selectedIntradayDate?: string;
  onSelectBarDate?: (tradeDate: string) => void;
}

export const KlineChartCanvas: React.FC<KlineChartCanvasProps> = ({
  bars,
  ztMarkers,
  brokenMarkers = [],
  dtMarkers = [],
  lhbMarkers = [],
  tradeMarkers,
  showMA,
  showBoll,
  showZtMarkers,
  showExtraMarkers = true,
  subMode,
  height = 460,
  selectedIntradayDate,
  onSelectBarDate,
}) => {
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const candleSeriesRef = useRef<any>(null);
  const priceLinesRef = useRef<IPriceLine[]>([]);
  const [hoveredBar, setHoveredBar] = useState<KlineBar | null>(null);

  // Interactive drawing / ruler tools
  const [toolMode, setToolMode] = useState<'none' | 'hline' | 'ruler'>('none');
  const [hLines, setHLines] = useState<number[]>([]);
  const [rulerPoints, setRulerPoints] = useState<[string, string | null] | null>(null);

  const toolModeRef = useRef(toolMode);
  toolModeRef.current = toolMode;
  const onSelectBarDateRef = useRef(onSelectBarDate);
  onSelectBarDateRef.current = onSelectBarDate;

  const barByDate = useMemo(() => {
    const m = new Map<string, KlineBar>();
    for (const b of bars) m.set(b.trade_date, b);
    return m;
  }, [bars]);

  const ztByDate = useMemo(() => {
    const m = new Map<string, ZtMarker>();
    for (const z of ztMarkers) m.set(z.time, z);
    return m;
  }, [ztMarkers]);

  const zbByDate = useMemo(() => {
    const m = new Map<string, BrokenMarker>();
    for (const z of brokenMarkers) m.set(z.time, z);
    return m;
  }, [brokenMarkers]);

  // Reset drawings when switching stock (bars first date / last close changes significantly)
  const stockSig = bars.length > 0 ? `${bars[0].trade_date}_${bars[0].close}` : '';
  useEffect(() => {
    setHLines([]);
    setRulerPoints(null);
    setToolMode('none');
  }, [stockSig]);

  useEffect(() => {
    setHoveredBar(bars.length > 0 ? bars[bars.length - 1] : null);
  }, [bars]);

  useEffect(() => {
    const el = chartContainerRef.current;
    if (!el) return;

    // Single unified chart instance guarantees 100% pixel-exact horizontal alignment
    // between upper candlesticks/MA/BOLL and lower VOL/MACD bars across every zoom/pan/resize!
    const chart: IChartApi = createChart(el, {
      width: el.clientWidth,
      height,
      layout: {
        background: { type: ColorType.Solid, color: '#0B0F17' },
        textColor: '#94A3B8',
        fontSize: 12,
      },
      grid: {
        vertLines: { color: '#161E2E' },
        horzLines: { color: '#161E2E' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: '#475569', labelBackgroundColor: '#1E293B' },
        horzLine: { color: '#475569', labelBackgroundColor: '#1E293B' },
      },
      rightPriceScale: {
        borderColor: '#232C3F',
        minimumWidth: 62,
        scaleMargins: {
          top: 0.06,
          bottom: 0.30,
        },
      },
      timeScale: {
        borderColor: '#232C3F',
        rightOffset: 6,
        barSpacing: 7,
      },
    });

    const candleSeries = chart.addCandlestickSeries({
      upColor: '#EF4444',
      downColor: '#10B981',
      borderUpColor: '#EF4444',
      borderDownColor: '#10B981',
      wickUpColor: '#EF4444',
      wickDownColor: '#10B981',
    });
    candleSeriesRef.current = candleSeries;
    priceLinesRef.current = [];

    candleSeries.setData(
      bars.map((b) => ({
        time: b.trade_date as Time,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      })),
    );

    // Markers: Limit-up + Broken-board + Limit-down + LHB/Hot-Money + Real B/S trades
    const combinedMarkers: SeriesMarker<Time>[] = [];
    if (showZtMarkers) {
      for (const z of ztMarkers) {
        combinedMarkers.push({
          time: z.time as Time,
          position: 'aboveBar',
          color: z.lianban_days >= 3 ? '#F59E0B' : '#EF4444',
          shape: 'arrowDown',
          text: z.label,
        });
      }
    }
    if (showExtraMarkers) {
      for (const zb of brokenMarkers) {
        combinedMarkers.push({
          time: zb.time as Time,
          position: 'aboveBar',
          color: '#FBBF24',
          shape: 'circle',
          text: '炸',
        });
      }
      for (const dt of dtMarkers) {
        combinedMarkers.push({
          time: dt.time as Time,
          position: 'belowBar',
          color: '#10B981',
          shape: 'arrowUp',
          text: dt.label,
        });
      }
      for (const lhb of lhbMarkers) {
        combinedMarkers.push({
          time: lhb.time as Time,
          position: 'belowBar',
          color: lhb.net_amount >= 0 ? '#C084FC' : '#38BDF8',
          shape: 'square',
          text: lhb.label.length > 7 ? '游' : lhb.label,
        });
      }
    }
    for (const tr of tradeMarkers) {
      combinedMarkers.push({
        time: tr.trade_date as Time,
        position: tr.side === 'buy' ? 'belowBar' : 'aboveBar',
        color: tr.side === 'buy' ? '#38BDF8' : '#A855F7',
        shape: tr.side === 'buy' ? 'arrowUp' : 'arrowDown',
        text: tr.side === 'buy' ? 'B' : 'S',
      });
    }
    combinedMarkers.sort((a, b) => String(a.time).localeCompare(String(b.time)));
    if (combinedMarkers.length > 0) {
      candleSeries.setMarkers(combinedMarkers);
    }

    if (showMA) {
      const maDefs: Array<{ key: keyof KlineBar; color: string }> = [
        { key: 'ma5', color: '#E2E8F0' },
        { key: 'ma10', color: '#F59E0B' },
        { key: 'ma20', color: '#A855F7' },
        { key: 'ma60', color: '#06B6D4' },
      ];
      for (const def of maDefs) {
        const ls = chart.addLineSeries({
          color: def.color,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        });
        ls.setData(
          bars
            .filter((b) => b[def.key] != null)
            .map((b) => ({ time: b.trade_date as Time, value: b[def.key] as number })),
        );
      }
    }

    if (showBoll) {
      const bollDefs: Array<{ key: keyof KlineBar; color: string; style: LineStyle }> = [
        { key: 'boll_upper', color: '#38BDF8', style: LineStyle.Dashed },
        { key: 'boll_mid', color: '#94A3B8', style: LineStyle.Dotted },
        { key: 'boll_lower', color: '#38BDF8', style: LineStyle.Dashed },
      ];
      for (const def of bollDefs) {
        const ls = chart.addLineSeries({
          color: def.color,
          lineWidth: 1,
          lineStyle: def.style,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        });
        ls.setData(
          bars
            .filter((b) => b[def.key] != null)
            .map((b) => ({ time: b.trade_date as Time, value: b[def.key] as number })),
        );
      }
    }

    // Sub-pane series on dedicated 'sub' price scale inside the SAME chart canvas (76%..98% height)
    if (subMode === 'vol') {
      const volSeries = chart.addHistogramSeries({
        priceScaleId: 'sub',
        priceFormat: { type: 'volume' },
        priceLineVisible: false,
        lastValueVisible: false,
      });
      volSeries.setData(
        bars.map((b) => ({
          time: b.trade_date as Time,
          value: b.vol,
          color: b.close >= b.open ? 'rgba(239, 68, 68, 0.78)' : 'rgba(16, 185, 129, 0.78)',
        })),
      );
    } else {
      const histSeries = chart.addHistogramSeries({
        priceScaleId: 'sub',
        priceLineVisible: false,
        lastValueVisible: false,
      });
      histSeries.setData(
        bars.map((b) => ({
          time: b.trade_date as Time,
          value: b.macd_hist,
          color: b.macd_hist >= 0 ? 'rgba(239, 68, 68, 0.8)' : 'rgba(16, 185, 129, 0.8)',
        })),
      );
      histSeries.createPriceLine({
        price: 0,
        color: 'rgba(148, 163, 184, 0.25)',
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: false,
      });
      const difSeries = chart.addLineSeries({
        priceScaleId: 'sub',
        color: '#F59E0B',
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
      difSeries.setData(bars.map((b) => ({ time: b.trade_date as Time, value: b.macd_dif })));
      const deaSeries = chart.addLineSeries({
        priceScaleId: 'sub',
        color: '#06B6D4',
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
      deaSeries.setData(bars.map((b) => ({ time: b.trade_date as Time, value: b.macd_dea })));
    }

    chart.priceScale('sub').applyOptions({
      scaleMargins: {
        top: 0.76,
        bottom: 0.02,
      },
      borderVisible: false,
    });

    if (bars.length > 90) {
      chart.timeScale().setVisibleLogicalRange({ from: bars.length - 95, to: bars.length + 3 });
    } else {
      chart.timeScale().fitContent();
    }

    chart.subscribeCrosshairMove((param) => {
      if (!param.time) {
        if (bars.length > 0) setHoveredBar(bars[bars.length - 1]);
        return;
      }
      const b = barByDate.get(String(param.time));
      if (b) setHoveredBar(b);
    });

    // Click handler: Horizontal pressure line / Range ruler / Jump intraday chart to clicked bar date!
    chart.subscribeClick((param) => {
      if (!param.time) return;
      const clickedDate = String(param.time);
      const b = barByDate.get(clickedDate);
      if (toolModeRef.current === 'hline' && param.point) {
        const price = candleSeries.coordinateToPrice(param.point.y);
        if (price && price > 0) {
          const rounded = Number(price.toFixed(2));
          setHLines((prev) => [...prev, rounded]);
          setToolMode('none');
        }
        return;
      }
      if (toolModeRef.current === 'ruler' && b) {
        setRulerPoints((prev) => {
          if (!prev || prev[1] !== null) return [clickedDate, null];
          return [prev[0], clickedDate];
        });
        return;
      }
      if (onSelectBarDateRef.current) {
        onSelectBarDateRef.current(clickedDate);
      }
    });

    const ro = new ResizeObserver(() => {
      if (el) {
        chart.applyOptions({ width: el.clientWidth });
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      candleSeriesRef.current = null;
      priceLinesRef.current = [];
      chart.remove();
    };
  }, [
    bars,
    ztMarkers,
    brokenMarkers,
    dtMarkers,
    lhbMarkers,
    tradeMarkers,
    showMA,
    showBoll,
    showZtMarkers,
    showExtraMarkers,
    subMode,
    height,
    barByDate,
  ]);

  // Sync user-drawn horizontal pressure/support lines onto candleSeries
  useEffect(() => {
    const cs = candleSeriesRef.current;
    if (!cs) return;
    for (const pl of priceLinesRef.current) {
      try {
        cs.removePriceLine(pl);
      } catch {}
    }
    priceLinesRef.current = hLines.map((p) =>
      cs.createPriceLine({
        price: p,
        color: '#38BDF8',
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: `压力/支撑 ${p.toFixed(2)}`,
      }),
    );
  }, [hLines, bars]);

  // Compute Range Ruler metrics between two clicked bars
  const rulerStats = useMemo(() => {
    if (!rulerPoints || !rulerPoints[0] || !rulerPoints[1]) return null;
    const i1 = bars.findIndex((b) => b.trade_date === rulerPoints[0]);
    const i2 = bars.findIndex((b) => b.trade_date === rulerPoints[1]);
    if (i1 < 0 || i2 < 0) return null;
    const lo = Math.min(i1, i2);
    const hi = Math.max(i1, i2);
    const slice = bars.slice(lo, hi + 1);
    const startB = slice[0];
    const endB = slice[slice.length - 1];
    const retPct = startB.close > 0 ? ((endB.close / startB.close - 1) * 100) : 0;
    const maxH = Math.max(...slice.map((x) => x.high));
    const minL = Math.min(...slice.map((x) => x.low));
    const ampPct = minL > 0 ? ((maxH / minL - 1) * 100) : 0;
    const totalAmt = slice.reduce((acc, x) => acc + (x.amount || 0), 0);
    return {
      from: startB.trade_date,
      to: endB.trade_date,
      days: slice.length,
      retPct,
      ampPct,
      totalAmt,
    };
  }, [rulerPoints, bars]);

  const activeZt = hoveredBar ? ztByDate.get(hoveredBar.trade_date) : undefined;
  const activeZb = hoveredBar ? zbByDate.get(hoveredBar.trade_date) : undefined;

  return (
    <div className="relative flex flex-col bg-[#0B0F17] rounded-lg border border-terminal-border overflow-hidden">
      {/* Crisp Live OHLCV + Drawing Tools Bar */}
      <div className="px-3 py-1.5 border-b border-terminal-border/70 bg-terminal-surface/70 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[11px] font-mono tabular-nums">
        {hoveredBar ? (
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="text-slate-300 font-semibold">{hoveredBar.trade_date}</span>
            <span>
              开 <b className="text-slate-200">{hoveredBar.open.toFixed(2)}</b>
            </span>
            <span>
              高 <b className="text-red-400">{hoveredBar.high.toFixed(2)}</b>
            </span>
            <span>
              低 <b className="text-emerald-400">{hoveredBar.low.toFixed(2)}</b>
            </span>
            <span>
              收 <b className={pctColorClass(hoveredBar.pct_chg)}>{hoveredBar.close.toFixed(2)}</b>
            </span>
            <span className={`font-bold ${pctColorClass(hoveredBar.pct_chg)}`}>
              {fmtPct(hoveredBar.pct_chg)}
            </span>
            <span className="text-slate-400">额 {fmtAmountFromYuan(hoveredBar.amount)}</span>
          </div>
        ) : (
          <span className="text-slate-500">暂无K线数据</span>
        )}

        <div className="flex items-center gap-1.5 text-[10px]">
          {onSelectBarDate && (
            <span className="text-slate-500 hidden xl:inline" title="直接点击任意历史K线柱即可切换右侧历史分时">
              点击K线→切历史分时
              {selectedIntradayDate ? ` (${selectedIntradayDate.slice(5)})` : ''}
            </span>
          )}
          <button
            onClick={() => setToolMode((m) => (m === 'hline' ? 'none' : 'hline'))}
            className={`px-1.5 py-0.5 rounded border inline-flex items-center gap-0.5 transition ${
              toolMode === 'hline'
                ? 'bg-cyan-500/25 text-cyan-200 border-cyan-500/50'
                : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-slate-200'
            }`}
            title="点击图表任意价位画水平压力/支撑线"
          >
            <Minus className="w-2.5 h-2.5" />
            画线
          </button>
          <button
            onClick={() => {
              setToolMode((m) => (m === 'ruler' ? 'none' : 'ruler'));
              setRulerPoints(null);
            }}
            className={`px-1.5 py-0.5 rounded border inline-flex items-center gap-0.5 transition ${
              toolMode === 'ruler'
                ? 'bg-amber-500/25 text-amber-200 border-amber-500/50'
                : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-slate-200'
            }`}
            title="依次点击两根K线测算区间涨跌幅与成交总额"
          >
            <Ruler className="w-2.5 h-2.5" />
            测距
          </button>
          {(hLines.length > 0 || rulerPoints) && (
            <button
              onClick={() => {
                setHLines([]);
                setRulerPoints(null);
                setToolMode('none');
              }}
              className="p-0.5 rounded text-slate-500 hover:text-red-300"
              title="清除画线与测距"
            >
              <Trash2 className="w-3 h-3" />
            </button>
          )}
        </div>
      </div>

      {/* Ruler / Tool hint banner */}
      {(toolMode !== 'none' || rulerStats) && (
        <div className="px-3 py-1 bg-cyan-500/10 border-b border-cyan-500/30 flex items-center justify-between gap-2 text-[11px] font-mono">
          {rulerStats ? (
            <span className="text-cyan-200">
              📏 区间 {rulerStats.from} → {rulerStats.to}（{rulerStats.days}日）：涨跌{' '}
              <b className={pctColorClass(rulerStats.retPct)}>{fmtPct(rulerStats.retPct)}</b> · 振幅{' '}
              <b>{rulerStats.ampPct.toFixed(1)}%</b> · 总额 <b>{fmtAmountFromYuan(rulerStats.totalAmt)}</b>
            </span>
          ) : toolMode === 'hline' ? (
            <span className="text-cyan-300">画线模式：点击 K 线图任意价格高度放置水平压力/支撑线</span>
          ) : (
            <span className="text-amber-300">
              测距模式：{rulerPoints?.[0] ? `已选起点 ${rulerPoints[0]}，请点击终点K线` : '请依次点击起点和终点两根K线'}
            </span>
          )}
          <button
            onClick={() => {
              setToolMode('none');
              setRulerPoints(null);
            }}
            className="text-slate-400 hover:text-slate-200 text-[10px]"
          >
            关闭
          </button>
        </div>
      )}

      {/* Constant-height contextual ZT/ZB Gene Strip (0px layout shift so clicking ZT bars never jumps!) */}
      <div
        className={`h-7 px-3 border-b flex items-center justify-between gap-2 text-[11px] overflow-hidden ${
          activeZt
            ? 'bg-amber-500/12 border-amber-500/30'
            : activeZb
            ? 'bg-amber-500/8 border-amber-500/25'
            : 'bg-terminal-bg/60 border-terminal-border/50'
        }`}
      >
        {activeZt ? (
          <>
            <div className="flex items-center gap-2 min-w-0">
              <span className="px-1.5 py-0.5 rounded bg-amber-500/25 text-amber-200 font-bold font-mono shrink-0">
                {activeZt.label}
              </span>
              <span className="text-amber-100 truncate">{activeZt.reason}</span>
            </div>
            <div className="font-mono text-amber-200/90 shrink-0 flex items-center gap-2 whitespace-nowrap">
              <span>
                首封 {activeZt.first_seal_hhmm || '--'} · {activeZt.open_times}开
              </span>
              <span>封 {fmtSealWan(activeZt.seal_amount)}</span>
              {activeZt.lu_limit_order != null && activeZt.lu_limit_order > 0 && (
                <span className="text-red-300 font-semibold">
                  最高封 {fmtSealWan(activeZt.lu_limit_order)}
                </span>
              )}
              {activeZt.board_turnover_amount != null && activeZt.board_turnover_amount > 0 && (
                <span className="text-cyan-300">
                  板上 {fmtSealWan(activeZt.board_turnover_amount)}
                </span>
              )}
            </div>
          </>
        ) : activeZb ? (
          <>
            <span className="text-amber-300 font-mono truncate">
              ⚡ 炸板日：收 {fmtPct(activeZb.pct_chg)} · 回落{' '}
              {activeZb.drawdown != null ? `${activeZb.drawdown.toFixed(1)}%` : '--'} · {activeZb.open_times}次开板
            </span>
            {activeZb.open_time && (
              <span className="text-slate-400 font-mono shrink-0">炸板时间 {activeZb.open_time}</span>
            )}
          </>
        ) : (
          <div className="flex items-center justify-between w-full text-[10px] text-slate-500">
            <span className="truncate">点击任意 K 线柱切换右侧历史分时 · 悬停涨停/炸板柱查看封单与板上成交</span>
            {selectedIntradayDate && (
              <span className="font-mono text-slate-400 shrink-0">当前分时日 {selectedIntradayDate}</span>
            )}
          </div>
        )}
      </div>

      <div className="relative w-full">
        <div ref={chartContainerRef} className="w-full" />
        {/* Clean visual separator + live sub-pane readout right between K-line and VOL/MACD */}
        <div
          className="absolute left-0 right-[62px] z-10 border-t border-terminal-border/80 pointer-events-none flex items-center gap-3 px-2.5 pt-1 text-[11px] font-mono tabular-nums"
          style={{ top: Math.round((height - 28) * 0.72) }}
        >
          {subMode === 'vol' ? (
            <>
              <span className="text-slate-400">VOL</span>
              {hoveredBar && (
                <span className={hoveredBar.close >= hoveredBar.open ? 'text-red-400' : 'text-emerald-400'}>
                  {hoveredBar.vol >= 10000
                    ? `${(hoveredBar.vol / 10000).toFixed(2)}万手`
                    : `${hoveredBar.vol.toFixed(0)}手`}
                </span>
              )}
              {hoveredBar && (
                <span className="text-slate-400">额 {fmtAmountFromYuan(hoveredBar.amount)}</span>
              )}
            </>
          ) : (
            <>
              <span className="text-slate-400">MACD(12,26,9)</span>
              {hoveredBar && (
                <>
                  <span className="text-amber-400">DIF {hoveredBar.macd_dif.toFixed(3)}</span>
                  <span className="text-cyan-400">DEA {hoveredBar.macd_dea.toFixed(3)}</span>
                  <span className={hoveredBar.macd_hist >= 0 ? 'text-red-400' : 'text-emerald-400'}>
                    HIST {hoveredBar.macd_hist >= 0 ? '+' : ''}
                    {hoveredBar.macd_hist.toFixed(3)}
                  </span>
                </>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
