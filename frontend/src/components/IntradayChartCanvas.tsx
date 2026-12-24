import React, { useEffect, useRef } from 'react';
import * as echarts from 'echarts';
import type { AnchorOverlayResponse, IntradayResponse, MinuteBarsResponse } from '../types/market';

interface IntradayChartCanvasProps {
  mode: 'intraday' | 'minute';
  intraday?: IntradayResponse | null;
  minuteData?: MinuteBarsResponse | null;
  overlay?: AnchorOverlayResponse | null;
  height?: number;
}

export const IntradayChartCanvas: React.FC<IntradayChartCanvasProps> = ({
  mode,
  intraday,
  minuteData,
  overlay,
  height = 490,
}) => {
  const elRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!elRef.current) return;
    if (!chartRef.current) {
      chartRef.current = echarts.init(elRef.current, undefined, { renderer: 'canvas' });
    }
    const chart = chartRef.current;

    if (mode === 'intraday') {
      const pts = intraday?.points || [];
      if (pts.length === 0) {
        chart.clear();
        return;
      }
      const preClose = intraday?.pre_close || pts[0].open;
      const times = pts.map((p) => p.time);
      const prices = pts.map((p) => p.price);
      const vwaps = pts.map((p) => p.vwap);
      // Map anchor overlay pct_chg onto the same preClose price coordinate so % axis matches 1:1!
      const overlayPctMap = new Map<string, number>();
      if (overlay?.points?.length) {
        for (const op of overlay.points) {
          if (op.anchor_pct != null) overlayPctMap.set(op.time, op.anchor_pct);
        }
      }
      const overlayPrices: Array<number | null> = overlay
        ? times.map((t) => {
            const pct = overlayPctMap.get(t);
            return pct != null ? Number((preClose * (1 + pct / 100)).toFixed(3)) : null;
          })
        : [];
      const vols = pts.map((p, idx) => {
        const prevP = idx > 0 ? pts[idx - 1].price : preClose;
        return {
          value: p.vol,
          itemStyle: { color: p.price >= prevP ? 'rgba(239,68,68,0.75)' : 'rgba(16,185,129,0.75)' },
        };
      });

      const validOverlayDevs = overlayPrices
        .filter((v): v is number => v != null)
        .map((v) => Math.abs(v - preClose));
      const maxDev = Math.max(
        preClose * 0.02,
        ...prices.map((p) => Math.abs(p - preClose)),
        ...validOverlayDevs,
      );
      const yMin = Number((preClose - maxDev * 1.08).toFixed(2));
      const yMax = Number((preClose + maxDev * 1.08).toFixed(2));

      const compact = height <= 260;
      const markLines: any[] = [
        {
          yAxis: preClose,
          lineStyle: { color: '#64748B', type: 'dashed', width: 1 },
          label: { show: !compact, formatter: `昨收 ${preClose.toFixed(2)}`, color: '#94A3B8', fontSize: 10 },
        },
      ];

      for (const ev of intraday?.events || []) {
        let matchedTime = times.includes(ev.time) ? ev.time : '';
        // When rendering 5min fallback bars, snap exact HH:MM seal time to the containing/nearest 5min bucket
        if (!matchedTime && times.length > 0 && ev.time >= '09:25' && ev.time <= '15:00') {
          matchedTime = times.find((t) => t >= ev.time) || times[times.length - 1];
        }
        if (matchedTime) {
          markLines.push({
            xAxis: matchedTime,
            lineStyle: {
              color: ev.type === 'board_break' ? '#F59E0B' : '#EF4444',
              type: 'dashed',
              width: 1.5,
            },
            label: {
              formatter: ev.label,
              color: ev.type === 'board_break' ? '#FCD34D' : '#FCA5A5',
              backgroundColor: '#111622',
              padding: [2, 4],
              borderRadius: 3,
              fontSize: 10,
            },
          });
        }
      }

      if (overlay?.anchor_first_seal) {
        const aTime = times.includes(overlay.anchor_first_seal)
          ? overlay.anchor_first_seal
          : times.find((t) => t >= overlay.anchor_first_seal) || '';
        if (aTime) {
          markLines.push({
            xAxis: aTime,
            lineStyle: { color: '#C084FC', type: 'dotted', width: 1.5 },
            label: {
              formatter: `⚡${overlay.anchor_name} ${overlay.anchor_first_seal}封`,
              color: '#E9D5FF',
              backgroundColor: '#1E1B4B',
              padding: [2, 4],
              borderRadius: 3,
              fontSize: 10,
            },
          });
        }
      }

      chart.setOption(
        {
          backgroundColor: '#0B0F17',
          animation: false,
          tooltip: {
            trigger: 'axis',
            backgroundColor: '#111622',
            borderColor: '#232C3F',
            textStyle: { color: '#E2E8F0', fontSize: 11, fontFamily: 'ui-monospace, monospace' },
            axisPointer: { type: 'cross', lineStyle: { color: '#475569' } },
            formatter: (params: any) => {
              const idx = params?.[0]?.dataIndex;
              if (idx == null || !pts[idx]) return '';
              const p = pts[idx];
              const col = p.pct_chg >= 0 ? '#F87171' : '#34D399';
              const aPct = overlay ? overlayPctMap.get(p.time) : undefined;
              const aRow =
                overlay && aPct != null
                  ? `<div><span style="color:#C084FC">叠画 ${overlay.anchor_name}:</span> <b style="color:${aPct >= 0 ? '#F87171' : '#34D399'}">${aPct > 0 ? '+' : ''}${aPct.toFixed(2)}%</b></div>`
                  : '';
              return `
                <div><b>${intraday?.trade_date} ${p.time}</b></div>
                <div>现价: <b style="color:${col}">${p.price.toFixed(2)} (${p.pct_chg > 0 ? '+' : ''}${p.pct_chg.toFixed(2)}%)</b></div>
                <div>均价: <b style="color:#FBBF24">${p.vwap.toFixed(2)}</b></div>
                ${aRow}
                <div>量: <b>${p.vol.toFixed(0)}手</b> · 额: <b>${(p.amount / 1e4).toFixed(0)}万</b></div>
              `;
            },
          },
          axisPointer: { link: [{ xAxisIndex: 'all' }] },
          grid: [
            { left: compact ? 44 : 56, right: compact ? 44 : 54, top: compact ? 14 : 24, height: compact ? '58%' : '62%' },
            { left: compact ? 44 : 56, right: compact ? 44 : 54, top: compact ? '73%' : '74%', height: compact ? '17%' : '18%' },
          ],
          xAxis: [
            {
              type: 'category',
              data: times,
              gridIndex: 0,
              axisLine: { lineStyle: { color: '#232C3F' } },
              axisLabel: { show: false },
            },
            {
              type: 'category',
              data: times,
              gridIndex: 1,
              axisLine: { lineStyle: { color: '#232C3F' } },
              axisLabel: {
                color: '#64748B',
                fontSize: compact ? 9 : 10,
                interval: pts.length <= 60 ? 11 : 59,
              },
            },
          ],
          yAxis: [
            {
              type: 'value',
              min: yMin,
              max: yMax,
              gridIndex: 0,
              splitLine: { lineStyle: { color: '#161E2E' } },
              axisLabel: {
                color: (val: string) => {
                  const v = Number(val);
                  return v > preClose ? '#F87171' : v < preClose ? '#34D399' : '#94A3B8';
                },
                fontSize: 10,
                formatter: (v: number) => v.toFixed(2),
              },
            },
            {
              type: 'value',
              min: yMin,
              max: yMax,
              gridIndex: 0,
              position: 'right',
              splitLine: { show: false },
              axisLabel: {
                color: (val: string) => {
                  const v = Number(val);
                  return v > preClose ? '#F87171' : v < preClose ? '#34D399' : '#94A3B8';
                },
                fontSize: 10,
                formatter: (v: number) => {
                  const pct = ((v / preClose - 1) * 100).toFixed(1);
                  return `${Number(pct) > 0 ? '+' : ''}${pct}%`;
                },
              },
            },
            {
              type: 'value',
              gridIndex: 1,
              splitNumber: 2,
              splitLine: { lineStyle: { color: '#161E2E' } },
              axisLabel: { color: '#64748B', fontSize: 9 },
            },
          ],
          series: [
            {
              name: '分时价',
              type: 'line',
              xAxisIndex: 0,
              yAxisIndex: 0,
              showSymbol: false,
              lineStyle: { color: '#E2E8F0', width: 1.5 },
              areaStyle: {
                color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                  { offset: 0, color: 'rgba(148, 163, 184, 0.20)' },
                  { offset: 1, color: 'rgba(148, 163, 184, 0.01)' },
                ]),
              },
              data: prices,
              markLine: { silent: true, symbol: 'none', data: markLines },
            },
            {
              name: '均价VWAP',
              type: 'line',
              xAxisIndex: 0,
              yAxisIndex: 0,
              showSymbol: false,
              lineStyle: { color: '#F59E0B', width: 1.4 },
              data: vwaps,
            },
            ...(overlay
              ? [
                  {
                    name: `叠画:${overlay.anchor_name}`,
                    type: 'line',
                    xAxisIndex: 0,
                    yAxisIndex: 0,
                    showSymbol: false,
                    connectNulls: true,
                    lineStyle: { color: '#C084FC', width: 1.6, type: 'dashed' },
                    data: overlayPrices,
                  },
                ]
              : []),
            {
              name: '分时成交量',
              type: 'bar',
              xAxisIndex: 1,
              yAxisIndex: 2,
              data: vols,
            },
          ],
        },
        true,
      );
    } else {
      // Multi-period minute candlesticks (5m / 15m / 30m / 60m)
      const bars = minuteData?.bars || [];
      if (bars.length === 0) {
        chart.clear();
        return;
      }
      const labels = bars.map((b) => `${b.date.slice(5)} ${b.time}`);
      const ohlc = bars.map((b) => [b.open, b.close, b.low, b.high]);
      const vols = bars.map((b) => ({
        value: b.vol,
        itemStyle: { color: b.close >= b.open ? 'rgba(239,68,68,0.72)' : 'rgba(16,185,129,0.72)' },
      }));

      chart.setOption(
        {
          backgroundColor: '#0B0F17',
          animation: false,
          tooltip: {
            trigger: 'axis',
            backgroundColor: '#111622',
            borderColor: '#232C3F',
            textStyle: { color: '#E2E8F0', fontSize: 11, fontFamily: 'ui-monospace, monospace' },
            axisPointer: { type: 'cross' },
          },
          axisPointer: { link: [{ xAxisIndex: 'all' }] },
          dataZoom: [
            { type: 'inside', xAxisIndex: [0, 1], start: Math.max(0, 100 - Math.round((80 / Math.max(bars.length, 1)) * 100)), end: 100 },
          ],
          grid: [
            { left: 54, right: 20, top: 24, height: '62%' },
            { left: 54, right: 20, top: '74%', height: '18%' },
          ],
          xAxis: [
            { type: 'category', data: labels, gridIndex: 0, axisLabel: { show: false }, axisLine: { lineStyle: { color: '#232C3F' } } },
            { type: 'category', data: labels, gridIndex: 1, axisLabel: { color: '#64748B', fontSize: 10 }, axisLine: { lineStyle: { color: '#232C3F' } } },
          ],
          yAxis: [
            { scale: true, gridIndex: 0, splitLine: { lineStyle: { color: '#161E2E' } }, axisLabel: { color: '#94A3B8', fontSize: 10 } },
            { scale: true, gridIndex: 1, splitNumber: 2, splitLine: { lineStyle: { color: '#161E2E' } }, axisLabel: { color: '#64748B', fontSize: 9 } },
          ],
          series: [
            {
              name: minuteData?.period || '分钟K',
              type: 'candlestick',
              xAxisIndex: 0,
              yAxisIndex: 0,
              data: ohlc,
              itemStyle: {
                color: '#EF4444',
                color0: '#10B981',
                borderColor: '#EF4444',
                borderColor0: '#10B981',
              },
            },
            {
              name: 'MA5',
              type: 'line',
              xAxisIndex: 0,
              yAxisIndex: 0,
              showSymbol: false,
              lineStyle: { width: 1, color: '#E2E8F0' },
              data: bars.map((b) => b.ma5),
            },
            {
              name: 'MA10',
              type: 'line',
              xAxisIndex: 0,
              yAxisIndex: 0,
              showSymbol: false,
              lineStyle: { width: 1, color: '#F59E0B' },
              data: bars.map((b) => b.ma10),
            },
            {
              name: 'MA20',
              type: 'line',
              xAxisIndex: 0,
              yAxisIndex: 0,
              showSymbol: false,
              lineStyle: { width: 1, color: '#A855F7' },
              data: bars.map((b) => b.ma20),
            },
            {
              name: 'VOL(手)',
              type: 'bar',
              xAxisIndex: 1,
              yAxisIndex: 1,
              data: vols,
            },
          ],
        },
        true,
      );
    }

    chart.resize();
    const onResize = () => chart.resize();
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [mode, intraday, minuteData, overlay, height]);

  useEffect(() => {
    return () => {
      chartRef.current?.dispose();
      chartRef.current = null;
    };
  }, []);

  const empty =
    (mode === 'intraday' && (!intraday || !intraday.available)) ||
    (mode === 'minute' && (!minuteData || !minuteData.available));
  const micro = intraday?.day_micro;

  return (
    <div className="relative bg-[#0B0F17] rounded-lg border border-terminal-border overflow-hidden">
      <div className="px-3 py-1.5 border-b border-terminal-border/70 bg-terminal-surface/70 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[11px] font-mono">
        {mode === 'intraday' ? (
          <>
            <div className="flex items-center gap-2.5 flex-wrap">
              <span className="text-slate-200 font-semibold">分时 ({intraday?.trade_date || '--'})</span>
              {intraday?.resolution === '5min' && (
                <span
                  className="px-1.5 py-0.2 rounded bg-amber-500/15 text-amber-300 border border-amber-500/35 text-[10px]"
                  title="该日期未命中本地1min存档且超出近5日1min窗口，已自动用免费5分钟数据补全分时走势与均价"
                >
                  5分补全
                </span>
              )}
              <span className="text-slate-400">─价</span>
              <span className="text-amber-400">─均</span>
              {intraday?.events && intraday.events.length > 0 && (
                <span className="text-red-300">
                  {intraday.events.map((e) => e.label).join(' / ')}
                </span>
              )}
            </div>
            {micro && (
              <div className="flex items-center gap-2.5 text-[10px] text-slate-400 flex-wrap">
                {micro.auction_pct != null && (
                  <span>
                    竞价{' '}
                    <b className={micro.auction_pct >= 0 ? 'text-red-400' : 'text-emerald-400'}>
                      {micro.auction_pct > 0 ? '+' : ''}
                      {micro.auction_pct.toFixed(2)}%
                    </b>
                  </span>
                )}
                {micro.auction_amount_wan != null && (
                  <span>
                    竞额{' '}
                    <b className="text-amber-300">
                      {micro.auction_amount_wan >= 10000
                        ? `${(micro.auction_amount_wan / 10000).toFixed(2)}亿`
                        : `${micro.auction_amount_wan.toFixed(0)}万`}
                    </b>
                  </span>
                )}
                {micro.volume_ratio != null && (
                  <span>
                    量比 <b className="text-cyan-300">{micro.volume_ratio.toFixed(2)}</b>
                  </span>
                )}
                {micro.turnover_rate != null && (
                  <span>
                    换手 <b className="text-slate-200">{micro.turnover_rate.toFixed(1)}%</b>
                  </span>
                )}
                {(micro.free_float || micro.circ_mv) != null && (
                  <span title="剔除大股东后的实际流通盘优先显示">
                    实流 <b className="text-slate-200">{(micro.free_float || micro.circ_mv)!.toFixed(1)}亿</b>
                  </span>
                )}
              </div>
            )}
          </>
        ) : (
          <div className="flex items-center gap-3">
            <span className="text-slate-200 font-semibold">
              {minuteData?.period} 分钟K线 (截至 {minuteData?.end_date} · 共 {minuteData?.bars.length ?? 0} 根)
            </span>
            <span className="text-slate-400">滚轮缩放 / 拖拽平移</span>
          </div>
        )}
      </div>

      <div className="relative w-full" style={{ height }}>
        <div ref={elRef} style={{ height }} className="w-full" />
        {empty && (
          <div className="absolute inset-0 z-10 bg-[#0B0F17] flex flex-col items-center justify-center text-xs text-slate-500 gap-1 px-4 text-center">
            <span>该交易日暂无本地或近30日免费分时数据</span>
            <span className="text-[11px] text-slate-600">
              近 5 个交易日自动拉取 1min 分时并缓存，6~30 日内空档自动以 5min 分时补全；历史 1min 覆盖 2022–2026-12-11
            </span>
          </div>
        )}
      </div>
    </div>
  );
};
