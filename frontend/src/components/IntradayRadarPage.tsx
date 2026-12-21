import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  Bell,
  ClipboardCheck,
  Flame,
  Play,
  Radio,
  RefreshCw,
  Square,
  Volume2,
  VolumeX,
  Zap,
} from 'lucide-react';
import { api } from '../api/client';
import type { QueueItem } from '../types/market';
import { fmtPct, pctColorClass } from '../utils/format';

interface IntradayRadarPageProps {
  tradeDate: string;
  isLiveSession?: boolean;
  onOpenStock: (tsCode: string, queue: QueueItem[], title: string) => void;
  customPool?: { title: string; codes: string[] } | null;
  onClearCustomPool?: () => void;
}

function playAlertBeep(urgent = false) {
  try {
    const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = urgent ? 'sawtooth' : 'sine';
    osc.frequency.setValueAtTime(urgent ? 880 : 660, ctx.currentTime);
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + (urgent ? 0.35 : 0.2));
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + (urgent ? 0.36 : 0.22));
  } catch {}
}

export const IntradayRadarPage: React.FC<IntradayRadarPageProps> = ({
  tradeDate,
  isLiveSession = false,
  onOpenStock,
  customPool,
  onClearCustomPool,
}) => {
  const [indices, setIndices] = useState<Array<any>>([]);
  const [quotes, setQuotes] = useState<Array<any>>([]);
  const [alerts, setAlerts] = useState<Array<any>>([]);
  const [rules, setRules] = useState<Array<any>>([]);
  const [plansBundle, setPlansBundle] = useState<{ plan_date: string; plans: Array<any>; latest_diary_plan: any } | null>(null);
  const [auctionBurst, setAuctionBurst] = useState<any>(null);
  const [wsLive, setWsLive] = useState(false);
  const [soundEnabled, setSoundEnabled] = useState(true);
  const [desktopNotify, setDesktopNotify] = useState(false);
  const [includeMovers, setIncludeMovers] = useState(true);
  const [dynamicMoverCnt, setDynamicMoverCnt] = useState(0);
  const [loadingSnap, setLoadingSnap] = useState(false);
  const [loadingAuction, setLoadingAuction] = useState(false);
  const [lastUpdate, setLastUpdate] = useState<string>('');
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [filterMode, setFilterMode] = useState<'all' | 'zt' | 'broken' | 'dt' | 'movers'>('all');
  const [sortBy, setSortBy] = useState<'pct_chg' | 'amount_wan' | 'bid1_amount_wan'>('pct_chg');

  const wsRef = useRef<WebSocket | null>(null);
  const soundRef = useRef(soundEnabled);
  soundRef.current = soundEnabled;
  const notifyRef = useRef(desktopNotify);
  notifyRef.current = desktopNotify;

  const notifyNewAlerts = (newItems: Array<any>) => {
    if (!newItems || newItems.length === 0) return;
    const isUrgent = newItems.some((a) =>
      ['board_break', 'seal_order_drop', 'auction_cancel', 'nuclear_drop'].includes(a.rule_type),
    );
    if (soundRef.current) playAlertBeep(isUrgent);
    if (notifyRef.current && 'Notification' in window && Notification.permission === 'granted') {
      new Notification('AlphaReview 盘中预警', { body: newItems[0].message });
    }
  };

  const loadRulesAndEvents = () => {
    api.getAlertRules().then((r) => setRules(r.items || [])).catch(() => {});
    api.getAlertEvents().then((r) => setAlerts(r.items || [])).catch(() => {});
    api.getRadarPlans().then(setPlansBundle).catch(() => {});
  };

  const fetchSnapshot = async () => {
    setLoadingSnap(true);
    try {
      const codesOverride = customPool?.codes?.length ? customPool.codes : undefined;
      const snap = await api.getRadarSnapshot(codesOverride, codesOverride ? false : includeMovers);
      setIndices(snap.indices || []);
      setQuotes(snap.quotes || []);
      setDynamicMoverCnt(snap.dynamic_mover_count || 0);
      setLastUpdate(snap.timestamp || '');
      setLatencyMs(snap.latency_ms ?? null);
      if (snap.alerts?.length) {
        setAlerts((prev) => [...snap.alerts, ...prev].slice(0, 80));
        notifyNewAlerts(snap.alerts);
      }
    } catch {
      // ignore transient errors
    } finally {
      setLoadingSnap(false);
    }
  };

  const autoStartedRef = useRef(false);

  useEffect(() => {
    loadRulesAndEvents();
    fetchSnapshot();
    if (isLiveSession && !autoStartedRef.current && !wsRef.current) {
      autoStartedRef.current = true;
      setTimeout(() => {
        if (!wsRef.current) toggleLiveStream();
      }, 250);
    }
    return () => {
      if (wsRef.current) {
        try {
          wsRef.current.send(JSON.stringify({ action: 'stop' }));
        } catch {}
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [customPool, isLiveSession]);

  const toggleDesktopNotify = async () => {
    if (!desktopNotify && 'Notification' in window && Notification.permission === 'default') {
      await Notification.requestPermission();
    }
    setDesktopNotify((v) => !v);
  };

  const toggleLiveStream = () => {
    if (wsLive) {
      if (wsRef.current) {
        try {
          wsRef.current.send(JSON.stringify({ action: 'stop' }));
        } catch {}
        wsRef.current.close();
        wsRef.current = null;
      }
      setWsLive(false);
      return;
    }

    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/feed`);
    wsRef.current = ws;

    ws.onopen = () => {
      ws.send(
        JSON.stringify({
          action: 'start_live',
          codes: customPool?.codes?.length ? customPool.codes : [],
          interval: 3.0,
        }),
      );
      setWsLive(true);
    };
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'quotes' && Array.isArray(msg.quotes)) {
          setQuotes(msg.quotes);
          setLastUpdate(msg.timestamp || '');
          if (msg.latency_ms !== undefined) setLatencyMs(msg.latency_ms);
        } else if (msg.type === 'alerts' && Array.isArray(msg.items)) {
          setAlerts((prev) => [...msg.items, ...prev].slice(0, 100));
          notifyNewAlerts(msg.items);
        } else if (msg.type === 'status' && msg.mode === 'live') {
          setWsLive(true);
        } else if (msg.type === 'status' && msg.mode === 'idle' && msg.finished) {
          setWsLive(false);
        }
      } catch {}
    };
    ws.onclose = () => {
      setWsLive(false);
      wsRef.current = null;
    };
    ws.onerror = () => {
      setWsLive(false);
    };
  };

  const handleAuctionBurst = async () => {
    setLoadingAuction(true);
    try {
      const res = await api.triggerAuctionBurst(tradeDate);
      setAuctionBurst(res);
    } finally {
      setLoadingAuction(false);
    }
  };

  const handleToggleRule = async (ruleId: number, currentEnabled: number) => {
    const next = !Boolean(currentEnabled);
    await api.toggleAlertRule(ruleId, next);
    setRules((prev) => prev.map((r) => (r.id === ruleId ? { ...r, enabled: next ? 1 : 0 } : r)));
  };

  const quoteMap = useMemo(() => {
    const m = new Map<string, any>();
    for (const q of quotes) m.set(q.ts_code, q);
    return m;
  }, [quotes]);

  const filteredQuotes = [...quotes]
    .filter((q) => {
      if (filterMode === 'zt') return q.is_limit_up;
      if (filterMode === 'broken') return q.is_broken;
      if (filterMode === 'dt') return q.is_limit_down;
      if (filterMode === 'movers') return Boolean(q.is_dynamic_mover);
      return true;
    })
    .sort((a, b) => (b[sortBy] ?? -999) - (a[sortBy] ?? -999));

  const quoteQueue: QueueItem[] = filteredQuotes.map((q) => ({
    ts_code: q.ts_code,
    name: q.name || q.ts_code,
    badge: q.is_limit_up ? '涨停' : q.is_broken ? '炸板' : q.is_limit_down ? '跌停' : undefined,
    pct_chg: q.pct_chg,
  }));

  const hasPinnedPlans =
    (plansBundle?.plans && plansBundle.plans.length > 0) || Boolean(plansBundle?.latest_diary_plan?.tomorrow_plan);

  return (
    <div className="max-w-[2460px] mx-auto space-y-3">
      {/* Custom Group Focus Banner (when sent from Watchlist / Auto-Groups) */}
      {customPool && (
        <div className="rounded-xl bg-amber-500/12 border border-amber-500/45 px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2">
            <Radio className="w-4 h-4 text-amber-400" />
            <span className="font-semibold text-amber-200">
              当前专注盯盘分组：{customPool.title}
            </span>
            <span className="font-mono text-[11px] text-amber-300/80">({customPool.codes.length} 只标的)</span>
          </div>
          {onClearCustomPool && (
            <button
              onClick={onClearCustomPool}
              className="px-2.5 py-1 rounded bg-terminal-surface border border-amber-500/40 text-amber-200 hover:bg-amber-500/20 text-[11px]"
            >
              退出专注 · 恢复默认全池
            </button>
          )}
        </div>
      )}

      {/* Header Bar */}
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h1 className="text-lg font-bold text-slate-100 flex items-center gap-2">
            <Radio className={`w-5 h-5 ${wsLive ? 'text-emerald-400 animate-pulse' : 'text-amber-400'}`} />
            盘中作战终端 & 09:25 竞价异动雷达
          </h1>
          <p className="text-xs text-slate-400 mt-0.5">
            腾讯极速直连 + 全市场异动新星动态发现 + 买一封单骤降/9:20撤单/20cm炸板实时报警 + 昨日预案置顶执行
          </p>
        </div>

        <div className="flex items-center gap-1.5 flex-wrap">
          {lastUpdate && (
            <span className="text-[11px] font-mono text-slate-400 px-2 py-1 rounded bg-terminal-surface border border-terminal-border">
              {lastUpdate} {latencyMs !== null ? `· ${latencyMs}ms` : ''}
            </span>
          )}
          <button
            onClick={() => setSoundEnabled((v) => !v)}
            className={`px-2 py-1.5 rounded-lg border text-xs flex items-center gap-1 transition ${
              soundEnabled
                ? 'bg-amber-500/15 text-amber-200 border-amber-500/40'
                : 'bg-terminal-surface text-slate-500 border-terminal-border'
            }`}
            title="预警触发声音提示"
          >
            {soundEnabled ? <Volume2 className="w-3.5 h-3.5" /> : <VolumeX className="w-3.5 h-3.5" />}
            声音
          </button>
          <button
            onClick={toggleDesktopNotify}
            className={`px-2 py-1.5 rounded-lg border text-xs flex items-center gap-1 transition ${
              desktopNotify
                ? 'bg-cyan-500/15 text-cyan-200 border-cyan-500/40'
                : 'bg-terminal-surface text-slate-500 border-terminal-border'
            }`}
            title="浏览器桌面系统弹窗提醒"
          >
            <Bell className="w-3.5 h-3.5" />
            弹窗
          </button>
          <button
            onClick={fetchSnapshot}
            disabled={loadingSnap}
            className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-600 text-xs font-medium flex items-center gap-1 disabled:opacity-40 transition"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loadingSnap ? 'animate-spin' : ''}`} />
            刷新快照
          </button>
          <button
            onClick={toggleLiveStream}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 border transition ${
              wsLive
                ? 'bg-red-500/20 hover:bg-red-500/30 text-red-200 border-red-500/50'
                : 'bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-200 border-emerald-500/50'
            }`}
          >
            {wsLive ? <Square className="w-3.5 h-3.5 fill-current" /> : <Play className="w-3.5 h-3.5 fill-current" />}
            {wsLive ? '停止盯盘' : '开启 WS 盯盘 (3s)'}
          </button>
          <button
            onClick={handleAuctionBurst}
            disabled={loadingAuction}
            className="px-2.5 py-1.5 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/40 text-xs font-medium flex items-center gap-1 disabled:opacity-40 transition"
          >
            <Zap className="w-3.5 h-3.5" />
            {loadingAuction ? '拉取中...' : '09:25 全A竞价'}
          </button>
        </div>
      </div>

      {/* Pinned Yesterday Combat Plan Cards (Closed-Loop Plan -> Execution!) */}
      {hasPinnedPlans && (
        <div className="rounded-xl bg-gradient-to-r from-red-500/10 via-amber-500/8 to-terminal-surface border border-red-500/35 p-3 space-y-2">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <span className="text-xs font-bold text-red-200 flex items-center gap-1.5">
              <ClipboardCheck className="w-4 h-4 text-amber-400" />
              昨日作战预案置顶对照（知行合一 · 严格按条件单执行）
            </span>
            <span className="text-[11px] font-mono text-slate-400">
              预案日：{plansBundle?.plan_date || plansBundle?.latest_diary_plan?.trade_date}
            </span>
          </div>

          {plansBundle?.plans && plansBundle.plans.length > 0 && (
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-2">
              {plansBundle.plans.map((p) => {
                const liveQ = quoteMap.get(p.ts_code);
                return (
                  <div
                    key={p.id}
                    onClick={() => onOpenStock(p.ts_code, quoteQueue, '昨日预案标的')}
                    className="rounded-lg bg-terminal-bg/90 border border-terminal-border hover:border-amber-500/50 p-2.5 cursor-pointer space-y-1 transition"
                  >
                    <div className="flex items-center justify-between gap-1">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="text-xs font-bold text-slate-100 truncate">{p.name}</span>
                        <span className="text-[10px] px-1 rounded bg-amber-500/20 text-amber-200 border border-amber-500/35 shrink-0">
                          {p.plan_type}
                        </span>
                      </div>
                      {liveQ ? (
                        <span className={`font-mono text-xs font-bold shrink-0 ${pctColorClass(liveQ.pct_chg)}`}>
                          {liveQ.price.toFixed(2)} ({fmtPct(liveQ.pct_chg, 1)})
                        </span>
                      ) : (
                        <span className="font-mono text-[10px] text-slate-500">{p.ts_code}</span>
                      )}
                    </div>
                    {p.buy_condition && (
                      <div className="text-[11px] text-emerald-300 leading-snug">✓ 买点：{p.buy_condition}</div>
                    )}
                    {p.abort_condition && (
                      <div className="text-[11px] text-red-300 leading-snug">✕ 放弃：{p.abort_condition}</div>
                    )}
                    {p.target_position_pct != null && (
                      <div className="text-[10px] font-mono text-slate-400">
                        计划仓位上限：{p.target_position_pct}%
                        {liveQ?.bid1_amount_wan > 0 ? ` · 买一 ${liveQ.bid1_amount_wan.toFixed(0)}万` : ''}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {plansBundle?.latest_diary_plan?.tomorrow_plan && (
            <div className="text-[11px] text-slate-300 bg-terminal-bg/60 rounded-lg px-2.5 py-1.5 border border-terminal-border/70 whitespace-pre-wrap">
              <span className="text-amber-300 font-semibold mr-1.5">
                [{plansBundle.latest_diary_plan.trade_date} 复盘纪律]
              </span>
              {plansBundle.latest_diary_plan.tomorrow_plan}
            </div>
          )}
        </div>
      )}

      {/* Live 6-Index Strip */}
      {indices.length > 0 && (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
          {indices.map((idx) => (
            <div
              key={idx.ts_code}
              className="rounded-lg bg-terminal-surface border border-terminal-border px-3 py-2 flex items-center justify-between"
            >
              <div className="min-w-0">
                <div className="text-[11px] text-slate-400 truncate">{idx.name}</div>
                <div className="text-sm font-mono font-bold text-slate-100">{idx.price?.toFixed(2)}</div>
              </div>
              <div className={`text-xs font-mono font-semibold ${pctColorClass(idx.pct_chg)}`}>
                {fmtPct(idx.pct_chg)}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Optional 09:25 Full-A Auction Burst Results */}
      {auctionBurst && (
        <div className="rounded-xl bg-terminal-surface border border-amber-500/40 p-3 space-y-2">
          <div className="flex items-center justify-between">
            <div className="text-xs font-semibold text-amber-300 flex items-center gap-1.5">
              <Zap className="w-3.5 h-3.5" />
              全A竞价爆量前排 ({auctionBurst.trade_date || tradeDate}) ·
              {auctionBurst.ok
                ? ` 共 ${auctionBurst.total} 只，耗时 ${auctionBurst.latency_ms}ms`
                : ` ${auctionBurst.message || '暂无当日竞价数据'}`}
            </div>
            <button
              onClick={() => setAuctionBurst(null)}
              className="text-[11px] text-slate-400 hover:text-slate-200"
            >
              收起
            </button>
          </div>
          {auctionBurst.ok && auctionBurst.items?.length > 0 && (
            <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-6 gap-2 max-h-48 overflow-y-auto pr-1">
              {auctionBurst.items.slice(0, 24).map((it: any) => (
                <button
                  key={it.ts_code}
                  onClick={() =>
                    onOpenStock(
                      it.ts_code,
                      auctionBurst.items.slice(0, 50).map((x: any) => ({
                        ts_code: x.ts_code,
                        name: x.name,
                        pct_chg: x.pct_chg,
                      })),
                      '09:25全A竞价榜',
                    )
                  }
                  className="text-left rounded-lg bg-terminal-bg border border-terminal-border hover:border-amber-500/50 px-2.5 py-1.5 transition"
                >
                  <div className="flex items-center justify-between gap-1 text-xs">
                    <span className="font-semibold text-slate-100 truncate">{it.name}</span>
                    <span className={`font-mono font-bold shrink-0 ${pctColorClass(it.pct_chg)}`}>
                      {fmtPct(it.pct_chg)}
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-[10px] font-mono text-slate-500 mt-0.5">
                    <span>{it.ts_code.slice(0, 6)}</span>
                    <span className="text-amber-300/90">竞额 {(it.amount_wan / 10000).toFixed(2)}亿</span>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Main Split: Left Live Quotes Table | Right Alerts & Rules */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
        <div className="xl:col-span-8 rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
          <div className="px-3.5 py-2.5 border-b border-terminal-border flex items-center justify-between flex-wrap gap-2">
            <div className="flex items-center gap-2 text-xs flex-wrap">
              <Activity className="w-4 h-4 text-red-400" />
              <span className="font-semibold text-slate-100">实时作战股池 ({filteredQuotes.length})</span>
              <div className="flex items-center bg-terminal-bg rounded-md p-0.5 border border-terminal-border">
                {[
                  { id: 'all', label: '全部' },
                  { id: 'zt', label: '涨停' },
                  { id: 'broken', label: '炸板' },
                  { id: 'dt', label: '跌停' },
                  { id: 'movers', label: `动态新星(${dynamicMoverCnt})` },
                ].map((f) => (
                  <button
                    key={f.id}
                    onClick={() => setFilterMode(f.id as any)}
                    className={`px-2 py-0.5 rounded text-[11px] transition ${
                      filterMode === f.id
                        ? 'bg-amber-500/20 text-amber-300 font-medium'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
              <label className="flex items-center gap-1 text-[11px] text-slate-400 cursor-pointer">
                <input
                  type="checkbox"
                  checked={includeMovers}
                  onChange={(e) => setIncludeMovers(e.target.checked)}
                />
                全市场异动扫描
              </label>
            </div>
            <div className="flex items-center gap-1 text-[11px] text-slate-400">
              <span>排序:</span>
              {[
                { id: 'pct_chg', l: '涨幅' },
                { id: 'bid1_amount_wan', l: '买一封单' },
                { id: 'amount_wan', l: '成交额' },
              ].map((s) => (
                <button
                  key={s.id}
                  onClick={() => setSortBy(s.id as any)}
                  className={`px-2 py-0.5 rounded border ${
                    sortBy === s.id
                      ? 'bg-slate-700 text-slate-100 border-slate-500'
                      : 'border-terminal-border hover:text-slate-200'
                  }`}
                >
                  {s.l}
                </button>
              ))}
            </div>
          </div>

          <div className="overflow-x-auto max-h-[560px] overflow-y-auto">
            <table className="w-full text-xs">
              <thead className="bg-terminal-bg text-slate-400 sticky top-0 z-10 border-b border-terminal-border">
                <tr>
                  <th className="text-left px-3 py-2 font-medium">标的</th>
                  <th className="text-right px-2 py-2 font-medium">现价</th>
                  <th className="text-right px-2 py-2 font-medium">涨跌幅</th>
                  <th className="text-right px-2 py-2 font-medium">状态</th>
                  <th className="text-right px-2 py-2 font-medium">买一封单额</th>
                  <th className="text-right px-2 py-2 font-medium">成交额</th>
                  <th className="text-right px-3 py-2 font-medium">换手/流通</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-terminal-border/40">
                {filteredQuotes.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-10 text-center text-slate-500">
                      暂无匹配实时行情，点击右上角「刷新快照」或「开启 WS 盯盘」
                    </td>
                  </tr>
                ) : (
                  filteredQuotes.map((q) => (
                    <tr
                      key={q.ts_code}
                      onClick={() => onOpenStock(q.ts_code, quoteQueue, '盘中盯盘股池')}
                      className="hover:bg-terminal-hover/60 cursor-pointer transition"
                    >
                      <td className="px-3 py-2">
                        <div className="flex items-center gap-1.5">
                          <span className="font-semibold text-slate-100">{q.name || q.ts_code}</span>
                          {q.is_dynamic_mover && (
                            <span className="text-[9px] px-1 rounded bg-purple-500/20 text-purple-300 border border-purple-500/40 inline-flex items-center gap-0.5">
                              <Flame className="w-2.5 h-2.5" /> 新星
                            </span>
                          )}
                        </div>
                        <div className="text-[10px] font-mono text-slate-500">{q.ts_code}</div>
                      </td>
                      <td className="text-right px-2 py-2 font-mono font-semibold text-slate-100">
                        {q.price?.toFixed(2)}
                      </td>
                      <td className={`text-right px-2 py-2 font-mono font-bold ${pctColorClass(q.pct_chg)}`}>
                        {fmtPct(q.pct_chg)}
                      </td>
                      <td className="text-right px-2 py-2">
                        {q.is_limit_up ? (
                          <span className="px-1.5 py-0.5 rounded bg-red-500/20 text-red-300 border border-red-500/40 text-[10px] font-semibold">
                            封涨停
                          </span>
                        ) : q.is_broken ? (
                          <span className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40 text-[10px] font-semibold">
                            已炸板
                          </span>
                        ) : q.is_limit_down ? (
                          <span className="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 text-[10px] font-semibold">
                            跌停
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-500">交易中</span>
                        )}
                      </td>
                      <td className="text-right px-2 py-2 font-mono text-[11px]">
                        {q.bid1_amount_wan >= 10000 ? (
                          <span className="text-red-300 font-bold">{(q.bid1_amount_wan / 10000).toFixed(2)}亿</span>
                        ) : q.bid1_amount_wan > 0 ? (
                          <span className={q.is_limit_up ? 'text-amber-300 font-semibold' : 'text-slate-400'}>
                            {q.bid1_amount_wan.toFixed(0)}万
                          </span>
                        ) : (
                          <span className="text-slate-600">--</span>
                        )}
                      </td>
                      <td className="text-right px-2 py-2 font-mono text-slate-200">
                        {q.amount_wan >= 10000
                          ? `${(q.amount_wan / 10000).toFixed(2)}亿`
                          : `${(q.amount_wan || 0).toFixed(0)}万`}
                      </td>
                      <td className="text-right px-3 py-2 font-mono text-[11px] text-slate-400">
                        {q.turnover_rate ? `${q.turnover_rate.toFixed(1)}%` : '--'}
                        {q.circ_mv ? ` / ${q.circ_mv.toFixed(0)}亿` : ''}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Right: Alert Rules & Live Events */}
        <div className="xl:col-span-4 space-y-3">
          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-2">
            <div className="text-xs font-semibold text-slate-100 flex items-center gap-1.5">
              <Bell className="w-4 h-4 text-amber-400" />
              盘中异动预警规则（含封单骤降/9:20撤单/20cm炸板）
            </div>
            <div className="space-y-1.5">
              {rules.map((r) => (
                <div
                  key={r.id}
                  className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-terminal-bg border border-terminal-border"
                >
                  <div className="min-w-0">
                    <div className="text-xs font-medium text-slate-200 truncate">{r.name}</div>
                    <div className="text-[10px] font-mono text-slate-500">{r.rule_type}</div>
                  </div>
                  <button
                    onClick={() => handleToggleRule(r.id, r.enabled)}
                    className={`px-2 py-0.5 rounded text-[10px] font-semibold border transition shrink-0 ${
                      r.enabled
                        ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40'
                        : 'bg-slate-800 text-slate-500 border-slate-700'
                    }`}
                  >
                    {r.enabled ? '已启用' : '已暂停'}
                  </button>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-100">实时异动告警日志 ({alerts.length})</span>
              <button
                onClick={loadRulesAndEvents}
                className="text-[11px] text-slate-400 hover:text-slate-200"
              >
                刷新
              </button>
            </div>
            <div className="space-y-1.5 max-h-72 overflow-y-auto pr-0.5">
              {alerts.length === 0 ? (
                <div className="py-8 text-center text-xs text-slate-500">
                  暂无触发记录，开启 WS 盯盘后将自动实时播报封单骤降/炸板/冲板/急拉/核按钮
                </div>
              ) : (
                alerts.map((a, idx) => (
                  <button
                    key={a.id || `${a.ts_code}-${idx}`}
                    onClick={() => onOpenStock(a.ts_code, quoteQueue, '异动告警标的')}
                    className="w-full text-left rounded-lg bg-terminal-bg border border-terminal-border hover:border-amber-500/40 px-2.5 py-2 transition"
                  >
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-semibold text-slate-100">
                        {a.name || a.ts_code}{' '}
                        <span className="font-mono text-[10px] text-slate-500">{a.ts_code}</span>
                      </span>
                      <span className="text-[10px] font-mono text-amber-300">
                        {a.trigger_time || a.triggered_at || ''}
                      </span>
                    </div>
                    <div className="text-[11px] text-slate-300 mt-0.5">{a.message}</div>
                  </button>
                ))
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
