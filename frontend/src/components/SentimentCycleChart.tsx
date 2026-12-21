import React, { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import { ChevronDown, ChevronUp, LineChart } from 'lucide-react';
import type { SentimentPoint } from '../types/market';

interface SentimentCycleChartProps {
  points: SentimentPoint[];
  currentDate: string;
  days: number;
  onChangeDays: (days: number) => void;
  onJumpDate: (date: string) => void;
}

export const SentimentCycleChart: React.FC<SentimentCycleChartProps> = ({
  points,
  currentDate,
  days,
  onChangeDays,
  onJumpDate,
}) => {
  const [collapsed, setCollapsed] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (collapsed || !containerRef.current) return;
    if (!chartRef.current) {
      chartRef.current = echarts.init(containerRef.current, undefined, { renderer: 'canvas' });
    }
    const chart = chartRef.current;

    const dates = points.map((p) => p.trade_date);
    const ztCounts = points.map((p) => ({
      value: p.zt_count,
      itemStyle:
        p.trade_date === currentDate
          ? { color: '#EF4444', borderColor: '#FCA5A5', borderWidth: 1.5 }
          : { color: 'rgba(239, 68, 68, 0.45)' },
    }));
    const brokenCounts = points.map((p) => p.broken_count);
    const maxBoards = points.map((p) => p.max_board);
    const prevZtAvg = points.map((p) => p.prev_zt_avg_pct);

    chart.setOption({
      backgroundColor: 'transparent',
      animationDuration: 280,
      tooltip: {
        trigger: 'axis',
        backgroundColor: '#111622',
        borderColor: '#232C3F',
        textStyle: { color: '#E2E8F0', fontSize: 12 },
        axisPointer: { type: 'cross', lineStyle: { color: '#475569' } },
        formatter: (params: unknown) => {
          const list = params as Array<{ dataIndex: number }>;
          if (!list?.length) return '';
          const p = points[list[0].dataIndex];
          if (!p) return '';
          const phase = p.emotion_phase ? ` <span style="color:#F59E0B">[${p.emotion_phase}]</span>` : '';
          const prem =
            p.prev_zt_avg_pct != null
              ? `${p.prev_zt_avg_pct > 0 ? '+' : ''}${p.prev_zt_avg_pct.toFixed(2)}%`
              : '--';
          return `
            <div style="font-family: ui-monospace, monospace; line-height:1.6;">
              <div style="font-weight:700; margin-bottom:2px;">${p.trade_date}${phase}</div>
              <div>涨停(非ST): <b style="color:#F87171">${p.zt_count}</b> 家 · 炸板: <b>${p.broken_count}</b> (${p.broken_rate.toFixed(0)}%)</div>
              <div>最高空间板: <b style="color:#FBBF24">${p.max_board}板</b> · 连板: <b>${p.lianban_count}</b> 家</div>
              <div>昨涨停今溢价: <b style="color:#38BDF8">${prem}</b> · 大面: <b style="color:#34D399">${p.big_noodle_count}</b></div>
              <div>全A成交额: <b>${p.amount_yi > 0 ? p.amount_yi.toFixed(0) + '亿' : '--'}</b> (点击可跳转该日)</div>
            </div>
          `;
        },
      },
      legend: {
        top: 4,
        left: 'center',
        textStyle: { color: '#CBD5E1', fontSize: 12 },
        itemWidth: 12,
        itemHeight: 9,
      },
      grid: { left: 48, right: 56, top: 38, bottom: 26 },
      xAxis: {
        type: 'category',
        data: dates,
        axisLine: { lineStyle: { color: '#232C3F' } },
        axisLabel: {
          color: '#94A3B8',
          fontSize: 11,
          formatter: (val: string) => val.slice(5),
        },
      },
      yAxis: [
        {
          type: 'value',
          name: '家数',
          nameTextStyle: { color: '#94A3B8', fontSize: 11 },
          splitLine: { lineStyle: { color: '#1A2233' } },
          axisLabel: { color: '#94A3B8', fontSize: 11 },
        },
        {
          type: 'value',
          name: '高度/溢价%',
          nameTextStyle: { color: '#94A3B8', fontSize: 11 },
          splitLine: { show: false },
          axisLabel: { color: '#94A3B8', fontSize: 11 },
        },
      ],
      series: [
        {
          name: '涨停数',
          type: 'bar',
          barMaxWidth: 12,
          data: ztCounts,
        },
        {
          name: '炸板数',
          type: 'bar',
          barMaxWidth: 9,
          itemStyle: { color: 'rgba(251, 146, 60, 0.72)' },
          data: brokenCounts,
        },
        {
          name: '最高板',
          type: 'line',
          yAxisIndex: 1,
          smooth: 0.15,
          symbolSize: 5,
          lineStyle: { color: '#F59E0B', width: 2 },
          itemStyle: { color: '#F59E0B' },
          data: maxBoards,
        },
        {
          name: '昨涨停溢价%',
          type: 'line',
          yAxisIndex: 1,
          smooth: 0.2,
          symbol: 'none',
          lineStyle: { color: '#06B6D4', width: 1.5, type: 'dashed' },
          itemStyle: { color: '#06B6D4' },
          data: prevZtAvg,
        },
      ],
    });

    const handleClick = (params: { dataIndex?: number }) => {
      if (typeof params.dataIndex === 'number' && points[params.dataIndex]) {
        onJumpDate(points[params.dataIndex].trade_date);
      }
    };
    chart.off('click');
    chart.on('click', handleClick);

    const onResize = () => chart.resize();
    window.addEventListener('resize', onResize);
    return () => {
      window.removeEventListener('resize', onResize);
    };
  }, [points, currentDate, collapsed, onJumpDate]);

  useEffect(() => {
    return () => {
      chartRef.current?.dispose();
      chartRef.current = null;
    };
  }, []);

  return (
    <section className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
      <div className="px-3.5 py-2 border-b border-terminal-border/70 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <LineChart className="w-4 h-4 text-amber-400" />
          <span className="text-xs font-semibold text-slate-200">情绪周期趋势图</span>
          <span className="text-[11px] text-slate-500 hidden sm:inline">
            点击任意日期柱子即可切换时光机
          </span>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex items-center bg-terminal-bg rounded-md border border-terminal-border p-0.5 text-[11px]">
            {[30, 60, 120].map((d) => (
              <button
                key={d}
                onClick={() => onChangeDays(d)}
                className={`px-2 py-0.5 rounded transition font-mono ${
                  days === d ? 'bg-terminal-elevated text-amber-300' : 'text-slate-500 hover:text-slate-300'
                }`}
              >
                {d}日
              </button>
            ))}
          </div>
          <button
            onClick={() => setCollapsed((c) => !c)}
            className="p-1 rounded hover:bg-terminal-hover text-slate-400 hover:text-slate-200 transition"
            title={collapsed ? '展开曲线' : '折叠曲线'}
          >
            {collapsed ? <ChevronDown className="w-4 h-4" /> : <ChevronUp className="w-4 h-4" />}
          </button>
        </div>
      </div>

      {!collapsed && <div ref={containerRef} className="w-full h-56 2xl:h-64" />}
    </section>
  );
};
