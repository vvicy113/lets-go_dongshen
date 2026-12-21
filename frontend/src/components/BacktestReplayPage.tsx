import React, { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import {
  FastForward,
  FlaskConical,
  Pause,
  Play,
  RotateCcw,
  ShieldCheck,
  Square,
  Wallet,
} from 'lucide-react';
import { api } from '../api/client';
import type { QueueItem } from '../types/market';
import { fmtPct, pctColorClass } from '../utils/format';

interface BacktestReplayPageProps {
  tradeDate: string;
  onOpenStock: (tsCode: string, queue: QueueItem[], title: string) => void;
}

export const BacktestReplayPage: React.FC<BacktestReplayPageProps> = ({
  tradeDate,
  onOpenStock,
}) => {
  const [subTab, setSubTab] = useState<'backtest' | 'replay'>('backtest');

  // === Tab 1: Backtest Lab ===
  const [strategies, setStrategies] = useState<Array<any>>([]);
  const [strategyId, setStrategyId] = useState('lianban_relay');
  const [startDate, setStartDate] = useState('2026-06-01');
  const [endDate, setEndDate] = useState(tradeDate || '2026-12-11');
  const [openMin, setOpenMin] = useState('1.0');
  const [openMax, setOpenMax] = useState('7.5');
  const [maxCircMv, setMaxCircMv] = useState('150');
  const [maxPositions, setMaxPositions] = useState('3');
  const [maxHoldDays, setMaxHoldDays] = useState('3');
  const [stopLossPct, setStopLossPct] = useState('-7.0');
  const [slippageBps, setSlippageBps] = useState('15');
  const [holdWhileZt, setHoldWhileZt] = useState(true);
  const [entryMode, setEntryMode] = useState<'open' | 'board_hit'>('open');
  const [emotionGate, setEmotionGate] = useState(false);
  const [gateMinPrem, setGateMinPrem] = useState('0.0');
  const [gateMaxDt, setGateMaxDt] = useState('15');
  const [gateMaxBr, setGateMaxBr] = useState('42');

  const [runningBt, setRunningBt] = useState(false);
  const [btError, setBtError] = useState('');
  const [btResult, setBtResult] = useState<any>(null);
  const [btRuns, setBtRuns] = useState<Array<any>>([]);

  const chartRef = useRef<HTMLDivElement>(null);
  const ecRef = useRef<echarts.ECharts | null>(null);

  // === Tab 2: Historical 1min Replay & Paper Trading ===
  const [replayDate, setReplayDate] = useState(tradeDate || '2026-12-11');
  const [replayCodesText, setReplayCodesText] = useState('');
  const [replaySpeed, setReplaySpeed] = useState<number>(10);
  const [replayStatus, setReplayStatus] = useState<'idle' | 'playing' | 'paused'>('idle');
  const [replayTime, setReplayTime] = useState('');
  const [replayProgress, setReplayProgress] = useState({ step: 0, total: 0 });
  const [replayQuotes, setReplayQuotes] = useState<Array<any>>([]);
  const [replayAlerts, setReplayAlerts] = useState<Array<any>>([]);
  const [replayError, setReplayError] = useState('');

  // Paper broker state
  const [paperData, setPaperData] = useState<any>(null);
  const [orderCode, setOrderCode] = useState('');
  const [orderSide, setOrderSide] = useState<'buy' | 'sell'>('buy');
  const [orderPrice, setOrderPrice] = useState('');
  const [orderQty, setOrderQty] = useState('1000');
  const [orderFeedback, setOrderFeedback] = useState<{ ok: boolean; msg: string } | null>(null);

  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    if (tradeDate) {
      setEndDate(tradeDate);
      setReplayDate(tradeDate);
    }
  }, [tradeDate]);

  useEffect(() => {
    api.getBacktestStrategies().then((r) => setStrategies(r.strategies || [])).catch(() => {});
    api.getBacktestRuns().then((r) => {
      const items = r.items || [];
      setBtRuns(items);
      if (items.length > 0 && !btResult) {
        api.getBacktestRunDetail(items[0].run_id).then(setBtResult).catch(() => {});
      }
    }).catch(() => {});
    loadPaperSummary(replayDate);
  }, []);

  // Auto-populate replay codes with that day's top leaders if empty
  useEffect(() => {
    if (!replayDate) return;
    api
      .getLadder(replayDate, { includeSt: false })
      .then((res) => {
        const codes = res.items.slice(0, 6).map((x) => x.ts_code);
        if (codes.length > 0) {
          setReplayCodesText(codes.join(', '));
          if (!orderCode) setOrderCode(codes[0]);
        }
      })
      .catch(() => {});
  }, [replayDate]);

  // Cleanup replay WebSocket on unmount
  useEffect(() => {
    return () => {
      if (wsRef.current) {
        try {
          wsRef.current.send(JSON.stringify({ action: 'stop' }));
        } catch {}
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, []);

  // Render Backtest Equity Curve with ECharts
  useEffect(() => {
    if (subTab !== 'backtest' || !btResult?.equity_curve?.length || !chartRef.current) return;
    if (!ecRef.current) {
      ecRef.current = echarts.init(chartRef.current);
    }
    const curve = btResult.equity_curve;
    ecRef.current.setOption({
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        backgroundColor: '#11161F',
        borderColor: '#253042',
        textStyle: { color: '#E2E8F0', fontSize: 11 },
      },
      legend: {
        top: 2,
        left: 'center',
        textStyle: { color: '#94A3B8', fontSize: 11 },
      },
      grid: { left: 48, right: 24, top: 30, bottom: 26 },
      xAxis: {
        type: 'category',
        data: curve.map((p: any) => p.trade_date),
        axisLabel: { color: '#64748B', fontSize: 10 },
        axisLine: { lineStyle: { color: '#253042' } },
      },
      yAxis: {
        type: 'value',
        axisLabel: { color: '#64748B', fontSize: 10, formatter: '{value}%' },
        splitLine: { lineStyle: { color: '#1E293B', type: 'dashed' } },
      },
      series: [
        {
          name: '策略累计收益(%)',
          type: 'line',
          smooth: true,
          showSymbol: false,
          data: curve.map((p: any) => p.return_pct),
          lineStyle: { color: '#F59E0B', width: 2.2 },
          areaStyle: {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: 'rgba(245,158,11,0.28)' },
              { offset: 1, color: 'rgba(245,158,11,0.01)' },
            ]),
          },
        },
        {
          name: '上证基准(%)',
          type: 'line',
          smooth: true,
          showSymbol: false,
          data: curve.map((p: any) => p.benchmark_pct),
          lineStyle: { color: '#38BDF8', width: 1.5, type: 'dashed' },
        },
      ],
    });
    const onResize = () => ecRef.current?.resize();
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [btResult, subTab]);

  const handleSelectStrategy = (id: string) => {
    setStrategyId(id);
    const meta = strategies.find((s) => s.id === id);
    if (meta?.default_params) {
      const p = meta.default_params;
      setOpenMin(String(p.open_pct_min ?? 0));
      setOpenMax(String(p.open_pct_max ?? 7.5));
      setMaxCircMv(String(p.max_circ_mv ?? 150));
      setMaxPositions(String(p.max_positions ?? 3));
      setMaxHoldDays(String(p.max_hold_days ?? 3));
      setStopLossPct(String(p.stop_loss_pct ?? -7.0));
      setSlippageBps(String(p.slippage_bps ?? 15));
      setHoldWhileZt(Boolean(p.hold_while_zt ?? true));
    }
  };

  const handleRunBacktest = async () => {
    setRunningBt(true);
    setBtError('');
    try {
      const res = await api.runBacktest({
        strategy_id: strategyId,
        start_date: startDate,
        end_date: endDate,
        params: {
          entry_mode: entryMode,
          open_pct_min: Number(openMin),
          open_pct_max: Number(openMax),
          max_circ_mv: Number(maxCircMv),
          max_positions: Number(maxPositions),
          max_hold_days: Number(maxHoldDays),
          stop_loss_pct: Number(stopLossPct),
          slippage_bps: Number(slippageBps),
          hold_while_zt: holdWhileZt,
          emotion_gate: emotionGate,
          gate_min_prev_zt_prem: Number(gateMinPrem),
          gate_max_dt_count: Number(gateMaxDt),
          gate_max_broken_rate: Number(gateMaxBr),
        },
      });
      setBtResult(res);
      api.getBacktestRuns().then((r) => setBtRuns(r.items || [])).catch(() => {});
    } catch (e) {
      setBtError(String(e));
    } finally {
      setRunningBt(false);
    }
  };

  const loadPaperSummary = (dt: string) => {
    api.getPaperSummary(dt).then(setPaperData).catch(() => {});
  };

  const startReplay = () => {
    const codes = replayCodesText
      .split(/[,，\s]+/)
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    if (!replayDate || codes.length === 0) {
      setReplayError('请填写回放交易日和至少 1 只股票代码');
      return;
    }
    setReplayError('');
    setReplayAlerts([]);
    setReplayQuotes([]);

    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/feed`);
    wsRef.current = ws;

    ws.onopen = () => {
      ws.send(
        JSON.stringify({
          action: 'start_replay',
          trade_date: replayDate,
          codes: codes.slice(0, 8),
          speed: replaySpeed,
        }),
      );
      setReplayStatus('playing');
    };
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'quotes') {
          setReplayQuotes(msg.quotes || []);
          setReplayTime(msg.timestamp || '');
          setReplayProgress({ step: msg.step || 0, total: msg.total_steps || 0 });
          setReplayStatus((prev) => (prev === 'idle' ? 'playing' : prev));
        } else if (msg.type === 'alerts' && Array.isArray(msg.items)) {
          setReplayAlerts((prev) => [...msg.items, ...prev].slice(0, 40));
        } else if (msg.type === 'status') {
          if (msg.error) setReplayError(msg.error);
          if (msg.mode === 'replay') {
            setReplayStatus(msg.paused ? 'paused' : 'playing');
          } else if (msg.mode === 'idle' && (msg.finished || msg.error)) {
            setReplayStatus('idle');
          } else if (msg.paused === true) {
            setReplayStatus('paused');
          } else if (msg.paused === false) {
            setReplayStatus('playing');
          }
        }
      } catch {}
    };
    ws.onclose = () => {
      setReplayStatus('idle');
      wsRef.current = null;
    };
  };

  const pauseOrResumeReplay = () => {
    if (!wsRef.current) return;
    if (replayStatus === 'playing') {
      wsRef.current.send(JSON.stringify({ action: 'pause_replay' }));
    } else if (replayStatus === 'paused') {
      wsRef.current.send(JSON.stringify({ action: 'resume_replay' }));
    }
  };

  const stopReplay = () => {
    if (wsRef.current) {
      try {
        wsRef.current.send(JSON.stringify({ action: 'stop' }));
      } catch {}
      wsRef.current.close();
      wsRef.current = null;
    }
    setReplayStatus('idle');
  };

  const changeSpeed = (spd: number) => {
    setReplaySpeed(spd);
    if (wsRef.current && replayStatus !== 'idle') {
      wsRef.current.send(JSON.stringify({ action: 'set_speed', speed: spd }));
    }
  };

  const handlePlaceOrder = async () => {
    if (!orderCode || !orderPrice || !orderQty) return;
    setOrderFeedback(null);
    try {
      const res = await api.placePaperOrder({
        ts_code: orderCode.trim().toUpperCase(),
        side: orderSide,
        price: Number(orderPrice),
        qty: Number(orderQty),
        trade_date: replayDate,
        pattern_tag: '1min回放演练',
        note: `模拟回放时刻 ${replayTime || '盘中'}`,
      });
      setOrderFeedback({ ok: Boolean(res.accepted), msg: res.message || res.status });
      loadPaperSummary(replayDate);
    } catch (e) {
      setOrderFeedback({ ok: false, msg: String(e) });
    }
  };

  const handleResetPaper = async () => {
    await api.resetPaperAccount(1000000);
    setOrderFeedback({ ok: true, msg: '模拟账户已重置为 100 万元现金' });
    loadPaperSummary(replayDate);
  };

  const currentStrat = strategies.find((s) => s.id === strategyId);

  return (
    <div className="max-w-[1720px] mx-auto space-y-3">
      {/* Header & Mode Switch */}
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h1 className="text-lg font-bold text-slate-100 flex items-center gap-2">
            <FlaskConical className="w-5 h-5 text-amber-400" />
            短线严谨回测实验室 & 历史 1min 倍速模拟演练
          </h1>
          <p className="text-xs text-slate-400 mt-0.5">
            全本地 T+1 / 一字不可买 / 跌停不可卖 / 滑点印花税回测引擎 + PaperBroker & V3 风控护栏实战模拟盘
          </p>
        </div>

        <div className="flex items-center bg-terminal-surface border border-terminal-border rounded-lg p-1 gap-1">
          <button
            onClick={() => setSubTab('backtest')}
            className={`px-3.5 py-1.5 rounded-md text-xs font-semibold transition ${
              subTab === 'backtest'
                ? 'bg-amber-500/20 text-amber-200 border border-amber-500/40'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            A股严谨短线回测
          </button>
          <button
            onClick={() => setSubTab('replay')}
            className={`px-3.5 py-1.5 rounded-md text-xs font-semibold transition ${
              subTab === 'replay'
                ? 'bg-cyan-500/20 text-cyan-200 border border-cyan-500/40'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            历史 1min 倍速模拟盘 (Paper)
          </button>
        </div>
      </div>

      {/* ==================== TAB 1: BACKTEST LAB ==================== */}
      {subTab === 'backtest' && (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
          {/* Strategy Config Panel */}
          <div className="xl:col-span-4 space-y-3">
            <div className="rounded-xl bg-terminal-surface border border-terminal-border p-4 space-y-3">
              <div className="text-sm font-semibold text-slate-100">策略模型与参数设置</div>

              <div className="space-y-1.5">
                {strategies.map((s) => (
                  <button
                    key={s.id}
                    onClick={() => handleSelectStrategy(s.id)}
                    className={`w-full text-left p-2.5 rounded-lg border transition ${
                      strategyId === s.id
                        ? 'bg-amber-500/15 border-amber-500/50 text-amber-100'
                        : 'bg-terminal-bg border-terminal-border text-slate-300 hover:border-slate-600'
                    }`}
                  >
                    <div className="text-xs font-semibold">{s.name}</div>
                    <div className="text-[11px] text-slate-400 mt-0.5 leading-snug">{s.desc}</div>
                  </button>
                ))}
              </div>

              <div className="grid grid-cols-2 gap-2 text-xs">
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">开始日期</span>
                  <input
                    type="date"
                    value={startDate}
                    onChange={(e) => setStartDate(e.target.value)}
                    className="w-full bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100 [color-scheme:dark]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">结束日期</span>
                  <input
                    type="date"
                    value={endDate}
                    onChange={(e) => setEndDate(e.target.value)}
                    className="w-full bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100 [color-scheme:dark]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">开盘涨幅下限(%)</span>
                  <input
                    type="number"
                    step="0.5"
                    value={openMin}
                    onChange={(e) => setOpenMin(e.target.value)}
                    className="w-full bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">开盘涨幅上限(%)</span>
                  <input
                    type="number"
                    step="0.5"
                    value={openMax}
                    onChange={(e) => setOpenMax(e.target.value)}
                    className="w-full bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">最大流通市值(亿)</span>
                  <input
                    type="number"
                    value={maxCircMv}
                    onChange={(e) => setMaxCircMv(e.target.value)}
                    className="w-full bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">最大同时持仓只数</span>
                  <input
                    type="number"
                    value={maxPositions}
                    onChange={(e) => setMaxPositions(e.target.value)}
                    className="w-full bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">最长持股天数</span>
                  <input
                    type="number"
                    value={maxHoldDays}
                    onChange={(e) => setMaxHoldDays(e.target.value)}
                    className="w-full bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">硬止损线(%) / 滑点(bp)</span>
                  <div className="flex gap-1">
                    <input
                      type="number"
                      step="0.5"
                      value={stopLossPct}
                      onChange={(e) => setStopLossPct(e.target.value)}
                      className="w-1/2 bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100"
                    />
                    <input
                      type="number"
                      value={slippageBps}
                      onChange={(e) => setSlippageBps(e.target.value)}
                      className="w-1/2 bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100"
                    />
                  </div>
                </label>
              </div>

              <div className="space-y-2 pt-1 border-t border-terminal-border text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] text-slate-400">介入方式</span>
                  <div className="flex bg-terminal-bg rounded border border-terminal-border p-0.5 text-[11px]">
                    <button
                      onClick={() => setEntryMode('open')}
                      className={`px-2 py-0.5 rounded ${entryMode === 'open' ? 'bg-amber-500/20 text-amber-200' : 'text-slate-500'}`}
                    >
                      开盘竞价接入
                    </button>
                    <button
                      onClick={() => setEntryMode('board_hit')}
                      className={`px-2 py-0.5 rounded ${entryMode === 'board_hit' ? 'bg-red-500/20 text-red-200' : 'text-slate-500'}`}
                    >
                      盘中触板打板
                    </button>
                  </div>
                </div>

                <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={holdWhileZt}
                    onChange={(e) => setHoldWhileZt(e.target.checked)}
                    className="rounded border-slate-600"
                  />
                  <span>封涨停继续格局持有，断板次日收盘止盈离场</span>
                </label>

                <label className="flex items-center gap-2 text-xs text-cyan-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={emotionGate}
                    onChange={(e) => setEmotionGate(e.target.checked)}
                    className="rounded border-slate-600"
                  />
                  <span>启用情绪周期择时过滤（冰点/退潮期自动空仓避险）</span>
                </label>

                {emotionGate && (
                  <div className="grid grid-cols-3 gap-1.5 text-[10px] pl-4">
                    <label className="space-y-0.5">
                      <span className="text-slate-400">昨自然溢价≥%</span>
                      <input
                        type="number"
                        step="0.5"
                        value={gateMinPrem}
                        onChange={(e) => setGateMinPrem(e.target.value)}
                        className="w-full bg-terminal-bg border border-terminal-border rounded px-1.5 py-1 font-mono text-slate-100"
                      />
                    </label>
                    <label className="space-y-0.5">
                      <span className="text-slate-400">昨跌停≤家</span>
                      <input
                        type="number"
                        value={gateMaxDt}
                        onChange={(e) => setGateMaxDt(e.target.value)}
                        className="w-full bg-terminal-bg border border-terminal-border rounded px-1.5 py-1 font-mono text-slate-100"
                      />
                    </label>
                    <label className="space-y-0.5">
                      <span className="text-slate-400">昨炸板率≤%</span>
                      <input
                        type="number"
                        value={gateMaxBr}
                        onChange={(e) => setGateMaxBr(e.target.value)}
                        className="w-full bg-terminal-bg border border-terminal-border rounded px-1.5 py-1 font-mono text-slate-100"
                      />
                    </label>
                  </div>
                )}
              </div>

              {btError && (
                <div className="rounded-lg bg-red-500/10 border border-red-500/40 px-3 py-2 text-xs text-red-300">
                  {btError}
                </div>
              )}

              <button
                onClick={handleRunBacktest}
                disabled={runningBt}
                className="w-full py-2.5 rounded-lg bg-gradient-to-r from-red-500/85 to-amber-500/85 hover:from-red-500 hover:to-amber-500 text-white text-xs font-semibold flex items-center justify-center gap-1.5 disabled:opacity-40 transition"
              >
                <Play className="w-3.5 h-3.5 fill-current" />
                {runningBt ? '正在按日步进执行回测...' : `运行「${currentStrat?.name || '短线策略'}」回测`}
              </button>
            </div>

            {/* Saved History Runs */}
            <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-2">
              <div className="text-xs font-semibold text-slate-200">历史回测实验记录 ({btRuns.length})</div>
              <div className="space-y-1.5 max-h-48 overflow-y-auto">
                {btRuns.map((r) => (
                  <button
                    key={r.run_id}
                    onClick={() => api.getBacktestRunDetail(r.run_id).then(setBtResult).catch(() => {})}
                    className={`w-full text-left px-2.5 py-2 rounded-lg border text-xs transition ${
                      btResult?.run_id === r.run_id
                        ? 'bg-amber-500/15 border-amber-500/40'
                        : 'bg-terminal-bg border-terminal-border hover:border-slate-600'
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-medium text-slate-200 truncate">{r.strategy_name}</span>
                      <span className={`font-mono font-bold ${pctColorClass(r.metrics?.total_return_pct)}`}>
                        {fmtPct(r.metrics?.total_return_pct)}
                      </span>
                    </div>
                    <div className="flex items-center justify-between text-[10px] font-mono text-slate-500 mt-0.5">
                      <span>
                        {r.start_date} ~ {r.end_date}
                      </span>
                      <span>
                        胜率 {r.metrics?.win_rate}% · {r.metrics?.total_trades}笔
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Right: KPI + Equity Curve + Trades */}
          <div className="xl:col-span-8 space-y-3">
            {btResult?.metrics ? (
              <>
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
                  {[
                    {
                      label: '策略累计收益',
                      val: fmtPct(btResult.metrics.total_return_pct),
                      cls: pctColorClass(btResult.metrics.total_return_pct),
                    },
                    {
                      label: '年化收益',
                      val: fmtPct(btResult.metrics.annual_return_pct),
                      cls: pctColorClass(btResult.metrics.annual_return_pct),
                    },
                    {
                      label: '最大回撤',
                      val: `-${btResult.metrics.max_drawdown_pct}%`,
                      cls: 'text-emerald-400',
                    },
                    {
                      label: '夏普比率',
                      val: String(btResult.metrics.sharpe_ratio),
                      cls: 'text-amber-300',
                    },
                    {
                      label: '胜率 / 笔数',
                      val: `${btResult.metrics.win_rate}% (${btResult.metrics.total_trades})`,
                      cls: 'text-slate-100',
                    },
                    {
                      label: '盈亏比 / 基准',
                      val: `${btResult.metrics.pl_ratio} / ${fmtPct(btResult.metrics.benchmark_return_pct)}`,
                      cls: 'text-cyan-300',
                    },
                  ].map((k) => (
                    <div
                      key={k.label}
                      className="rounded-xl bg-terminal-surface border border-terminal-border p-3"
                    >
                      <div className="text-[11px] text-slate-400">{k.label}</div>
                      <div className={`text-sm font-mono font-bold mt-1 ${k.cls}`}>{k.val}</div>
                    </div>
                  ))}
                </div>

                <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5">
                  <div className="flex items-center justify-between flex-wrap gap-2 mb-1">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-semibold text-slate-200">
                        净值收益曲线 vs 上证基准（{btResult.strategy_name} · {btResult.start_date} ~ {btResult.end_date}）
                      </span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/35 font-mono">
                        去未来函数·前复权
                      </span>
                      {(btResult.metrics.skipped_by_emotion_days ?? 0) > 0 && (
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/35 font-mono">
                          情绪择时空仓避险 {btResult.metrics.skipped_by_emotion_days} 天
                        </span>
                      )}
                    </div>
                    <span className="text-[11px] font-mono text-slate-400">
                      期末权益 ¥{Number(btResult.metrics.final_equity || 0).toLocaleString()}
                    </span>
                  </div>
                  <div ref={chartRef} className="w-full h-64" />
                </div>

                <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
                  <div className="px-3.5 py-2 border-b border-terminal-border text-xs font-semibold text-slate-200">
                    回测逐笔交割明细（最近 {btResult.trades?.length || 0} 笔，点击跳转看图）
                  </div>
                  <div className="overflow-x-auto max-h-72 overflow-y-auto">
                    <table className="w-full text-xs">
                      <thead className="bg-terminal-bg text-slate-400 sticky top-0 border-b border-terminal-border">
                        <tr>
                          <th className="text-left px-3 py-2">标的</th>
                          <th className="text-left px-2 py-2">买入日 / 价</th>
                          <th className="text-left px-2 py-2">卖出日 / 价</th>
                          <th className="text-right px-2 py-2">股数</th>
                          <th className="text-right px-2 py-2">净盈亏</th>
                          <th className="text-right px-2 py-2">收益率</th>
                          <th className="text-right px-3 py-2">离场原因</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-terminal-border/40">
                        {(btResult.trades || []).map((t: any, i: number) => (
                          <tr
                            key={`${t.ts_code}-${t.buy_date}-${i}`}
                            onClick={() =>
                              onOpenStock(
                                t.ts_code,
                                (btResult.trades || []).slice(0, 60).map((x: any) => ({
                                  ts_code: x.ts_code,
                                  name: x.name || x.ts_code,
                                  pct_chg: x.return_pct,
                                })),
                                '回测交割标的',
                              )
                            }
                            className="hover:bg-terminal-hover/60 cursor-pointer"
                          >
                            <td className="px-3 py-1.5">
                              <span className="font-medium text-slate-100">{t.name || t.ts_code}</span>{' '}
                              <span className="font-mono text-[10px] text-slate-500">{t.ts_code}</span>
                            </td>
                            <td className="px-2 py-1.5 font-mono text-slate-300">
                              {t.buy_date} @ {t.buy_price}
                            </td>
                            <td className="px-2 py-1.5 font-mono text-slate-300">
                              {t.sell_date} @ {t.sell_price}
                            </td>
                            <td className="text-right px-2 py-1.5 font-mono text-slate-400">{t.qty}</td>
                            <td className={`text-right px-2 py-1.5 font-mono font-semibold ${pctColorClass(t.pnl)}`}>
                              {t.pnl >= 0 ? `+${t.pnl.toFixed(0)}` : t.pnl.toFixed(0)}
                            </td>
                            <td className={`text-right px-2 py-1.5 font-mono font-bold ${pctColorClass(t.return_pct)}`}>
                              {fmtPct(t.return_pct)}
                            </td>
                            <td className="text-right px-3 py-1.5 text-[11px] text-slate-400">{t.reason}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            ) : (
              <div className="rounded-xl bg-terminal-surface border border-dashed border-terminal-border p-12 text-center text-xs text-slate-500">
                在左侧选择短线策略与日期区间，点击「运行回测」即可生成严谨 T+1 净值曲线与逐笔交割记录。
              </div>
            )}
          </div>
        </div>
      )}

      {/* ==================== TAB 2: 1MIN REPLAY & PAPER TRADING ==================== */}
      {subTab === 'replay' && (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
          {/* Left: Replay Controls + Live Minute Tape */}
          <div className="xl:col-span-7 space-y-3">
            <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-3">
              <div className="flex items-center justify-between flex-wrap gap-2">
                <div className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
                  <FastForward className="w-4 h-4 text-cyan-400" />
                  历史 1min 分时逐分钟倍速回放（WebSocket 驱动）
                </div>
                {replayTime && (
                  <span className="px-2.5 py-0.5 rounded bg-cyan-500/20 text-cyan-200 border border-cyan-500/40 font-mono text-xs font-bold">
                    {replayDate} {replayTime} ({replayProgress.step}/{replayProgress.total})
                  </span>
                )}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-12 gap-2 text-xs">
                <div className="sm:col-span-3">
                  <div className="text-[11px] text-slate-400 mb-1">演练交易日</div>
                  <input
                    type="date"
                    value={replayDate}
                    onChange={(e) => setReplayDate(e.target.value)}
                    className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100 [color-scheme:dark]"
                  />
                </div>
                <div className="sm:col-span-9">
                  <div className="text-[11px] text-slate-400 mb-1">监控回放标的（逗号分隔，最多 8 只，默认填充当日高标）</div>
                  <input
                    value={replayCodesText}
                    onChange={(e) => setReplayCodesText(e.target.value)}
                    placeholder="如 002931.SZ, 600519.SH"
                    className="w-full bg-terminal-bg border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
                  />
                </div>
              </div>

              <div className="flex items-center justify-between flex-wrap gap-2">
                <div className="flex items-center gap-1.5">
                  <button
                    onClick={startReplay}
                    className="px-3.5 py-1.5 rounded-lg bg-cyan-500/20 hover:bg-cyan-500/30 text-cyan-200 border border-cyan-500/50 text-xs font-semibold flex items-center gap-1"
                  >
                    <Play className="w-3.5 h-3.5 fill-current" />
                    {replayStatus === 'idle' ? '开始 1min 回放' : '重新开始'}
                  </button>
                  {replayStatus !== 'idle' && (
                    <>
                      <button
                        onClick={pauseOrResumeReplay}
                        className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-600 text-xs flex items-center gap-1"
                      >
                        {replayStatus === 'playing' ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                        {replayStatus === 'playing' ? '暂停' : '继续'}
                      </button>
                      <button
                        onClick={stopReplay}
                        className="px-3 py-1.5 rounded-lg bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/40 text-xs flex items-center gap-1"
                      >
                        <Square className="w-3.5 h-3.5 fill-current" />
                        停止
                      </button>
                    </>
                  )}
                </div>

                <div className="flex items-center gap-1 text-[11px]">
                  <span className="text-slate-400">倍速:</span>
                  {[1, 5, 10, 20, 30].map((s) => (
                    <button
                      key={s}
                      onClick={() => changeSpeed(s)}
                      className={`px-2 py-0.5 rounded font-mono border ${
                        replaySpeed === s
                          ? 'bg-amber-500/20 text-amber-300 border-amber-500/40'
                          : 'bg-terminal-bg text-slate-400 border-terminal-border'
                      }`}
                    >
                      {s}x
                    </button>
                  ))}
                </div>
              </div>

              {replayError && (
                <div className="rounded-lg bg-red-500/10 border border-red-500/40 px-3 py-2 text-xs text-red-300">
                  {replayError}
                </div>
              )}
            </div>

            {/* Live Replayed Tape */}
            <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
              <div className="px-3.5 py-2 border-b border-terminal-border text-xs font-semibold text-slate-200">
                逐分钟行情模拟盘口（点击行自动填入右侧模拟下单价格）
              </div>
              <table className="w-full text-xs">
                <thead className="bg-terminal-bg text-slate-400 border-b border-terminal-border">
                  <tr>
                    <th className="text-left px-3 py-2">标的</th>
                    <th className="text-right px-2 py-2">现价</th>
                    <th className="text-right px-2 py-2">分时均价</th>
                    <th className="text-right px-2 py-2">涨幅</th>
                    <th className="text-right px-2 py-2">状态</th>
                    <th className="text-right px-3 py-2">累计额</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-terminal-border/40">
                  {replayQuotes.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-10 text-center text-slate-500">
                        点击「开始 1min 回放」从本地分钟库逐分钟推送行情
                      </td>
                    </tr>
                  ) : (
                    replayQuotes.map((q) => (
                      <tr
                        key={q.ts_code}
                        onClick={() => {
                          setOrderCode(q.ts_code);
                          setOrderPrice(String(q.price));
                        }}
                        className="hover:bg-terminal-hover/60 cursor-pointer"
                      >
                        <td className="px-3 py-2">
                          <div className="font-semibold text-slate-100">{q.name}</div>
                          <div className="text-[10px] font-mono text-slate-500">{q.ts_code}</div>
                        </td>
                        <td className="text-right px-2 py-2 font-mono font-bold text-slate-100">
                          {q.price?.toFixed(2)}
                        </td>
                        <td className="text-right px-2 py-2 font-mono text-amber-300/90">
                          {q.vwap?.toFixed(2)}
                        </td>
                        <td className={`text-right px-2 py-2 font-mono font-bold ${pctColorClass(q.pct_chg)}`}>
                          {fmtPct(q.pct_chg)}
                        </td>
                        <td className="text-right px-2 py-2">
                          {q.is_limit_up ? (
                            <span className="px-1.5 py-0.5 rounded bg-red-500/20 text-red-300 text-[10px]">涨停</span>
                          ) : q.is_broken ? (
                            <span className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 text-[10px]">炸板</span>
                          ) : q.is_limit_down ? (
                            <span className="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 text-[10px]">跌停</span>
                          ) : (
                            <span className="text-slate-500 text-[10px]">盘中</span>
                          )}
                        </td>
                        <td className="text-right px-3 py-2 font-mono text-slate-300">
                          {q.amount_wan >= 10000
                            ? `${(q.amount_wan / 10000).toFixed(2)}亿`
                            : `${(q.amount_wan || 0).toFixed(0)}万`}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            {replayAlerts.length > 0 && (
              <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-1.5">
                <div className="text-xs font-semibold text-amber-300">回放触发异动信号 ({replayAlerts.length})</div>
                <div className="max-h-36 overflow-y-auto space-y-1 text-xs">
                  {replayAlerts.map((a, i) => (
                    <div key={i} className="flex items-center justify-between px-2 py-1 rounded bg-terminal-bg text-[11px]">
                      <span className="text-slate-200">{a.message}</span>
                      <span className="font-mono text-slate-500">{a.trigger_time}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Right: PaperBroker Order Ticket + RiskGuard + Positions */}
          <div className="xl:col-span-5 space-y-3">
            {/* Account Summary */}
            <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-3">
              <div className="flex items-center justify-between">
                <div className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
                  <Wallet className="w-4 h-4 text-emerald-400" />
                  模拟盘账户（PaperBroker + RiskGuard）
                </div>
                <button
                  onClick={handleResetPaper}
                  className="text-[11px] text-slate-400 hover:text-amber-300 flex items-center gap-1"
                >
                  <RotateCcw className="w-3 h-3" />
                  重置 100 万
                </button>
              </div>

              {paperData?.summary && (
                <div className="grid grid-cols-3 gap-2 text-center">
                  <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                    <div className="text-[10px] text-slate-400">总资产</div>
                    <div className="text-xs font-mono font-bold text-slate-100 mt-0.5">
                      ¥{Number(paperData.summary.total_asset).toLocaleString()}
                    </div>
                  </div>
                  <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                    <div className="text-[10px] text-slate-400">可用现金</div>
                    <div className="text-xs font-mono font-bold text-amber-300 mt-0.5">
                      ¥{Number(paperData.summary.cash).toLocaleString()}
                    </div>
                  </div>
                  <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                    <div className="text-[10px] text-slate-400">持仓市值</div>
                    <div className="text-xs font-mono font-bold text-cyan-300 mt-0.5">
                      ¥{Number(paperData.summary.market_value).toLocaleString()}
                    </div>
                  </div>
                </div>
              )}

              {/* Order Ticket */}
              <div className="space-y-2 pt-1 border-t border-terminal-border">
                <div className="grid grid-cols-2 gap-1.5">
                  <button
                    onClick={() => setOrderSide('buy')}
                    className={`py-1.5 rounded-lg text-xs font-semibold border transition ${
                      orderSide === 'buy'
                        ? 'bg-red-500/25 text-red-200 border-red-500/50'
                        : 'bg-terminal-bg text-slate-400 border-terminal-border'
                    }`}
                  >
                    模拟买入 (BUY)
                  </button>
                  <button
                    onClick={() => setOrderSide('sell')}
                    className={`py-1.5 rounded-lg text-xs font-semibold border transition ${
                      orderSide === 'sell'
                        ? 'bg-emerald-500/25 text-emerald-200 border-emerald-500/50'
                        : 'bg-terminal-bg text-slate-400 border-terminal-border'
                    }`}
                  >
                    模拟卖出 (SELL)
                  </button>
                </div>

                <div className="grid grid-cols-3 gap-2 text-xs">
                  <input
                    value={orderCode}
                    onChange={(e) => setOrderCode(e.target.value)}
                    placeholder="代码 002931.SZ"
                    className="bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100"
                  />
                  <input
                    type="number"
                    step="0.01"
                    value={orderPrice}
                    onChange={(e) => setOrderPrice(e.target.value)}
                    placeholder="价格"
                    className="bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100"
                  />
                  <input
                    type="number"
                    step="100"
                    value={orderQty}
                    onChange={(e) => setOrderQty(e.target.value)}
                    placeholder="股数(100倍数)"
                    className="bg-terminal-bg border border-terminal-border rounded px-2 py-1.5 font-mono text-slate-100"
                  />
                </div>

                <button
                  onClick={handlePlaceOrder}
                  className="w-full py-2 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/40 text-xs font-semibold flex items-center justify-center gap-1.5 transition"
                >
                  <ShieldCheck className="w-3.5 h-3.5" />
                  经 RiskGuard 风控校验并提交模拟委托
                </button>

                {orderFeedback && (
                  <div
                    className={`text-xs rounded-lg px-2.5 py-1.5 border ${
                      orderFeedback.ok
                        ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/40'
                        : 'bg-red-500/10 text-red-300 border-red-500/40'
                    }`}
                  >
                    {orderFeedback.msg}
                  </div>
                )}
              </div>
            </div>

            {/* Positions & Orders */}
            <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-2">
              <div className="text-xs font-semibold text-slate-200">
                模拟持仓（T+1 可用校验 · {paperData?.positions?.length || 0}只）
              </div>
              {paperData?.positions?.length ? (
                <div className="space-y-1.5">
                  {paperData.positions.map((p: any) => (
                    <div
                      key={p.ts_code}
                      onClick={() => {
                        setOrderCode(p.ts_code);
                        setOrderSide('sell');
                        setOrderPrice(String(p.last_price || p.cost_price));
                        setOrderQty(String(p.available_qty || p.qty));
                      }}
                      className="flex items-center justify-between px-2.5 py-2 rounded-lg bg-terminal-bg border border-terminal-border hover:border-amber-500/40 cursor-pointer text-xs"
                    >
                      <div>
                        <div className="font-semibold text-slate-100">
                          {p.name || p.ts_code}{' '}
                          <span className="text-[10px] font-mono text-slate-500">{p.ts_code}</span>
                        </div>
                        <div className="text-[10px] font-mono text-slate-400">
                          持仓 {p.qty} / 可卖 {p.available_qty} · 成本 {p.cost_price.toFixed(2)}
                        </div>
                      </div>
                      <div className="text-right font-mono">
                        <div className={`font-bold ${pctColorClass(p.pnl_pct)}`}>{fmtPct(p.pnl_pct)}</div>
                        <div className={`text-[10px] ${pctColorClass(p.pnl)}`}>
                          {p.pnl >= 0 ? `+${p.pnl.toFixed(0)}` : p.pnl.toFixed(0)}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="text-xs text-slate-500 py-3 text-center">当前空仓</div>
              )}

              <div className="text-xs font-semibold text-slate-200 pt-2 border-t border-terminal-border">
                最近委托与风控拦截记录 ({paperData?.orders?.length || 0})
              </div>
              <div className="space-y-1 max-h-40 overflow-y-auto text-[11px]">
                {(paperData?.orders || []).slice(0, 12).map((o: any) => (
                  <div
                    key={o.order_id}
                    className="flex items-center justify-between px-2 py-1 rounded bg-terminal-bg font-mono"
                  >
                    <span className={o.side === 'buy' ? 'text-red-300' : 'text-emerald-300'}>
                      {o.side.toUpperCase()} {o.ts_code} {o.qty}@{o.limit_price}
                    </span>
                    <span className={o.status === 'rejected' ? 'text-red-400' : 'text-slate-400'}>
                      {o.status === 'rejected' ? o.risk_reason || '风控拦截' : o.status}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
