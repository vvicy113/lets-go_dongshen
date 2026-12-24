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
import type { QueueItem, WatchlistGroup } from '../types/market';
import { fmtPct, pctColorClass } from '../utils/format';
import { HoldingRiskCockpit } from './HoldingRiskCockpit';
import { MarketRegimeBar } from './MarketRegimeBar';

const ALERT_TYPE_LABELS: Record<string, string> = {
  hit_limit_up: '封板',
  board_break: '炸板',
  seal_order_drop: '封单骤降',
  rapid_rally: '急拉',
  nuclear_drop: '核按钮',
  auction_surge: '竞价爆量',
  auction_cancel: '竞价撤单',
  regime_shift: '周期切换',
  high_board_break: '高标炸板',
  broken_rate_spike: '炸板飙升',
  anchor_nuclear: '锚定核按钮',
  anchor_break: '锚定炸板',
  anchor_surge: '锚定脉冲',
};

const ALERT_TYPE_STYLES: Record<string, string> = {
  hit_limit_up: 'border-red-500/40 bg-red-500/15 text-red-300',
  board_break: 'border-amber-500/40 bg-amber-500/15 text-amber-300',
  seal_order_drop: 'border-orange-500/40 bg-orange-500/15 text-orange-300',
  rapid_rally: 'border-fuchsia-500/40 bg-fuchsia-500/15 text-fuchsia-300',
  nuclear_drop: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
  auction_surge: 'border-yellow-500/40 bg-yellow-500/15 text-yellow-300',
  auction_cancel: 'border-sky-500/40 bg-sky-500/15 text-sky-300',
  regime_shift: 'border-cyan-500/45 bg-cyan-500/20 text-cyan-200',
  high_board_break: 'border-rose-500/45 bg-rose-500/20 text-rose-200',
  broken_rate_spike: 'border-orange-500/45 bg-orange-500/20 text-orange-200',
  anchor_nuclear: 'border-rose-500/55 bg-rose-500/25 text-rose-100',
  anchor_break: 'border-amber-500/50 bg-amber-500/20 text-amber-200',
  anchor_surge: 'border-purple-500/50 bg-purple-500/20 text-purple-200',
};

const GROUP_TYPE_LABELS: Record<string, string> = {
  concept_cluster: '题材聚类',
  smart_pool: '智能池',
  manual: '自选组',
  daily_zt: '当日涨停',
  daily_zb: '当日炸板',
  daily_dt: '当日跌停',
};

const GROUP_TYPE_ORDER: Record<string, number> = {
  concept_cluster: 0,
  smart_pool: 1,
  manual: 2,
  daily_zt: 3,
  daily_zb: 4,
  daily_dt: 5,
};

function alertKey(a: any): string {
  return [a.trade_date || '', a.trigger_time || '', a.ts_code || '', a.rule_type || ''].join('|');
}

function shortSealTime(raw?: string): string {
  if (!raw) return '';
  const part = raw.includes(' ') ? raw.split(' ').slice(-1)[0] : raw;
  return part.slice(0, 5);
}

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
  const [pollingLive, setPollingLive] = useState(false);
  const [soundEnabled, setSoundEnabled] = useState(true);
  const [desktopNotify, setDesktopNotify] = useState(false);
  const [includeMovers, setIncludeMovers] = useState(true);
  const [dynamicMoverCnt, setDynamicMoverCnt] = useState(0);
  const [loadingSnap, setLoadingSnap] = useState(false);
  const [loadingAuction, setLoadingAuction] = useState(false);
  const [lastUpdate, setLastUpdate] = useState<string>('');
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [filterMode, setFilterMode] = useState<'all' | 'zt' | 'broken' | 'dt' | 'movers'>('all');
  const [sortBy, setSortBy] = useState<'pct_chg' | 'amount_wan' | 'bid1_amount_wan' | 'board'>('pct_chg');
  const [groups, setGroups] = useState<WatchlistGroup[]>([]);
  const [selectedGroupId, setSelectedGroupId] = useState<number | null>(null);
  const [liveLadder, setLiveLadder] = useState<Record<string, any>>({});

  const wsRef = useRef<WebSocket | null>(null);
  const lastEventIdRef = useRef(0);
  const soundRef = useRef(soundEnabled);
  soundRef.current = soundEnabled;
  const notifyRef = useRef(desktopNotify);
  notifyRef.current = desktopNotify;

  const selectedGroup = useMemo(
    () => groups.find((g) => g.id === selectedGroupId) || null,
    [groups, selectedGroupId],
  );
  const groupItemMap = useMemo(() => {
    const m = new Map<string, any>();
    for (const it of selectedGroup?.items || []) m.set(it.ts_code, it);
    return m;
  }, [selectedGroup]);
  const activePool = useMemo(() => {
    if (selectedGroup && selectedGroup.items.length > 0) {
      return { title: selectedGroup.name, codes: selectedGroup.items.map((it) => it.ts_code) };
    }
    if (customPool?.codes?.length) return { title: customPool.title, codes: customPool.codes };
    return null;
  }, [selectedGroup, customPool]);
  const activePoolKey = activePool ? activePool.codes.join(',') : '';
  const sortedGroups = useMemo(
    () =>
      groups
        .filter((g) => g.count > 0)
        .slice()
        .sort((a, b) => {
          const ao = GROUP_TYPE_ORDER[a.group_type || 'manual'] ?? 99;
          const bo = GROUP_TYPE_ORDER[b.group_type || 'manual'] ?? 99;
          if (ao !== bo) return ao - bo;
          return (a.sort_order || 0) - (b.sort_order || 0);
        }),
    [groups],
  );
  const boardInfoMap = useMemo(() => {
    const m = new Map<string, { lianban_days: number; first_seal: string; open_times: number }>();
    for (const l of Object.values(liveLadder) as any[]) {
      m.set(l.ts_code, {
        lianban_days: Number(l.lianban_days || 0),
        first_seal: l.first_seal_hhmm || shortSealTime(l.first_seal_time),
        open_times: Number(l.open_times || 0),
      });
    }
    for (const [code, it] of groupItemMap) {
      if (!m.has(code) && it.limit_up_meta) {
        m.set(code, {
          lianban_days: Number(it.limit_up_meta.lianban_days || 0),
          first_seal: shortSealTime(it.limit_up_meta.first_seal_time),
          open_times: Number(it.limit_up_meta.open_times || 0),
        });
      }
    }
    return m;
  }, [liveLadder, groupItemMap]);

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

  const mergeAlerts = (incoming: Array<any>, replace = false) => {
    for (const item of incoming) {
      if (Number(item.id) > lastEventIdRef.current) lastEventIdRef.current = Number(item.id);
    }
    setAlerts((previous) => {
      const source = replace ? incoming : [...incoming, ...previous];
      const seen = new Set<string>();
      return source.filter((item) => {
        const key = item.id ? `id:${item.id}` : `event:${alertKey(item)}`;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      });
    });
  };

  const loadRulesAndEvents = async () => {
    await Promise.all([
      api.getAlertRules().then((r) => setRules(r.items || [])).catch(() => {}),
      api.getAlertEvents({ limit: 20000 }).then((r) => mergeAlerts(r.items || [], true)).catch(() => {}),
      api.getRadarPlans().then(setPlansBundle).catch(() => {}),
    ]);
  };

  const fetchSnapshot = async () => {
    setLoadingSnap(true);
    try {
      const codesOverride = activePool?.codes?.length ? activePool.codes : undefined;
      const snap = await api.getRadarSnapshot(codesOverride, codesOverride ? false : includeMovers);
      setIndices(snap.indices || []);
      setQuotes(snap.quotes || []);
      setDynamicMoverCnt(snap.dynamic_mover_count || 0);
      setLastUpdate(snap.timestamp || '');
      setLatencyMs(snap.latency_ms ?? null);
    } catch {
      // ignore transient errors
    } finally {
      setLoadingSnap(false);
    }
  };

  const loadLiveLadder = async () => {
    try {
      const res = await api.getLiveZtLadder({
        includeSt: true,
        boardFilter: 'all',
        excludeYizi: false,
        sortBy: 'first_seal_time',
      });
      const m: Record<string, any> = {};
      for (const arr of [res.items, res.broken_items, res.dt_items]) {
        for (const it of arr || []) m[it.ts_code] = it;
      }
      setLiveLadder(m);
    } catch {
      // ladder is enrichment only; the radar stays usable without it
    }
  };

  useEffect(() => {
    let alive = true;
    api.getWatchlistGroups(tradeDate)
      .then((res) => {
        if (!alive) return;
        const nextGroups = res.groups || [];
        setGroups(nextGroups);
        setSelectedGroupId((prev) =>
          prev !== null && nextGroups.some((g) => g.id === prev) ? prev : null,
        );
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [tradeDate]);

  const toggleDesktopNotify = async () => {
    if (!desktopNotify && 'Notification' in window && Notification.permission === 'default') {
      await Notification.requestPermission();
    }
    setDesktopNotify((v) => !v);
  };

  const stopLiveStream = () => {
    if (wsRef.current) {
      try {
        wsRef.current.send(JSON.stringify({ action: 'stop' }));
      } catch {}
      wsRef.current.close();
      wsRef.current = null;
    }
    setWsLive(false);
  };

  const startLiveStream = () => {
    if (wsRef.current) return;
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/feed`);
    wsRef.current = ws;

    ws.onopen = () => {
      ws.send(
        JSON.stringify({
          action: 'start_live',
          codes: activePool?.codes?.length ? activePool.codes : [],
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
          mergeAlerts(msg.items);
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

  const toggleLiveStream = () => {
    if (wsRef.current || wsLive) {
      stopLiveStream();
    } else {
      startLiveStream();
    }
  };

  useEffect(() => {
    let active = true;
    setPollingLive(true);
    const pollTimer = window.setInterval(async () => {
      try {
        const res = await api.getAlertEvents({ afterId: lastEventIdRef.current, limit: 500 });
        if (active && res.items?.length) {
          mergeAlerts(res.items);
          notifyNewAlerts(res.items);
        }
      } catch {
        // WS or HTTP polling can recover on the next interval.
      }
    }, 3000);
    loadRulesAndEvents().then(() => {
      if (active) startLiveStream();
    });
    fetchSnapshot();
    loadLiveLadder();
    return () => {
      active = false;
      setPollingLive(false);
      window.clearInterval(pollTimer);
      stopLiveStream();
    };
  }, [activePoolKey, tradeDate, isLiveSession]);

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

  const filteredQuotes = useMemo(() => {
    const list = quotes.filter((q) => {
      if (filterMode === 'zt') return q.is_limit_up;
      if (filterMode === 'broken') return q.is_broken;
      if (filterMode === 'dt') return q.is_limit_down;
      if (filterMode === 'movers') return Boolean(q.is_dynamic_mover);
      return true;
    });
    list.sort((a, b) => {
      if (sortBy === 'board') {
        const am = boardInfoMap.get(a.ts_code);
        const bm = boardInfoMap.get(b.ts_code);
        const ab = Number(am?.lianban_days || 0);
        const bb = Number(bm?.lianban_days || 0);
        if (bb !== ab) return bb - ab;
        const at = am?.first_seal || '';
        const bt = bm?.first_seal || '';
        if (at && bt && at !== bt) return at.localeCompare(bt);
        return (b.pct_chg ?? -999) - (a.pct_chg ?? -999);
      }
      return ((b as any)[sortBy] ?? -999) - ((a as any)[sortBy] ?? -999);
    });
    return list;
  }, [quotes, filterMode, sortBy, boardInfoMap]);

  const quoteQueue: QueueItem[] = filteredQuotes.map((q) => ({
    ts_code: q.ts_code,
    name: q.name || q.ts_code,
    badge: q.is_limit_up ? '涨停' : q.is_broken ? '炸板' : q.is_limit_down ? '跌停' : undefined,
    pct_chg: q.pct_chg,
  }));

  const alertRows = useMemo(() => {
    const seen = new Set<string>();
    const deduped: any[] = [];
    for (const a of alerts) {
      const k = alertKey(a);
      if (seen.has(k)) continue;
      seen.add(k);
      deduped.push(a);
    }
    const codeSet = selectedGroup ? new Set(selectedGroup.items.map((it) => it.ts_code)) : null;
    const filtered = codeSet ? deduped.filter((a) => codeSet.has(a.ts_code)) : deduped;
    return filtered.sort((a, b) => {
      const at = `${a.trade_date || ''} ${a.trigger_time || ''}`;
      const bt = `${b.trade_date || ''} ${b.trigger_time || ''}`;
      if (at === bt) return (b.id || 0) - (a.id || 0);
      return bt.localeCompare(at);
    });
  }, [alerts, selectedGroup]);

  const alertQueue: QueueItem[] = alertRows.slice(0, 80).map((a) => ({
    ts_code: a.ts_code,
    name: a.name || a.ts_code,
    badge: ALERT_TYPE_LABELS[a.rule_type] || a.rule_type,
    subtext: `${a.trade_date || ''} ${a.trigger_time || ''}`.trim(),
  }));

  const stopLiveAndClose = () => {
    if (wsRef.current) {
      try {
        wsRef.current.send(JSON.stringify({ action: 'stop' }));
      } catch {}
      wsRef.current.close();
      wsRef.current = null;
    }
    setWsLive(false);
  };

  const handleSelectGroup = (raw: string) => {
    if (!raw) {
      stopLiveAndClose();
      setSelectedGroupId(null);
      setSortBy('pct_chg');
      setFilterMode('all');
      if (customPool && onClearCustomPool) onClearCustomPool();
      return;
    }
    const gid = Number(raw);
    if (!Number.isFinite(gid)) return;
    stopLiveAndClose();
    setSelectedGroupId(gid);
    setSortBy('board');
    setFilterMode('all');
    if (customPool && onClearCustomPool) onClearCustomPool();
  };

  const hasPinnedPlans =
    (plansBundle?.plans && plansBundle.plans.length > 0) || Boolean(plansBundle?.latest_diary_plan?.tomorrow_plan);
  const listenerActive = wsLive || pollingLive;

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
            <Radio className={`w-5 h-5 ${listenerActive ? 'text-emerald-400 animate-pulse' : 'text-amber-400'}`} />
            盘中作战终端 & 09:25 竞价异动雷达
          </h1>
          <p className="text-xs text-slate-400 mt-0.5">
            实时情绪周期总控 + 持仓风控分情景计划 + 五角色锚定联防预警 + 腾讯极速直连
          </p>
        </div>

        <div className="flex items-center gap-1.5 flex-wrap">
          {lastUpdate && (
            <span className="text-[11px] font-mono text-slate-400 px-2 py-1 rounded bg-terminal-surface border border-terminal-border">
              {lastUpdate} {latencyMs !== null ? `· ${latencyMs}ms` : ''} {pollingLive ? '· 增量监听' : ''}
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
            onClick={() => {
              fetchSnapshot();
              loadLiveLadder();
            }}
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
            {wsLive ? '停止 WS 盯盘' : listenerActive ? '增量监听中' : '开启增量监听'}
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

      {/* V3 P1: Real-Time Market Regime & Sentiment Cycle Control Bar */}
      <MarketRegimeBar
        tradeDate={tradeDate}
        isLive={isLiveSession}
        onOpenStock={(code, nm) => onOpenStock(code, [{ ts_code: code, name: nm || code }], nm || code)}
      />

      {/* V3 P3: Active Holding Risk Cockpit & Structured Scenario Plans */}
      <HoldingRiskCockpit
        tradeDate={tradeDate}
        onOpenStock={(code, nm) => onOpenStock(code, [{ ts_code: code, name: nm || code }], nm || code)}
      />

      {/* Group Focus: watch one watchlist / concept / auto group in isolation */}
      {sortedGroups.length > 0 && (
        <div className="rounded-xl bg-terminal-surface border border-terminal-border px-3 py-2 flex flex-wrap items-center gap-2 text-xs">
          <span className="text-slate-400">盯盘分组</span>
          <select
            value={selectedGroupId === null ? '' : String(selectedGroupId)}
            onChange={(e) => handleSelectGroup(e.target.value)}
            className="bg-terminal-bg border border-terminal-border rounded-md px-2 py-1 text-slate-100 text-xs focus:outline-none focus:border-amber-500/60 max-w-full"
          >
            <option value="">默认核心池（全市场动态新星）</option>
            {sortedGroups.map((g) => (
              <option key={g.id} value={g.id}>
                [{GROUP_TYPE_LABELS[g.group_type || 'manual'] || g.group_type || '分组'}] {g.name} ({g.count})
              </option>
            ))}
          </select>
          {selectedGroup ? (
            <>
              <span className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-200 border border-amber-500/30 font-medium">
                仅看该组
              </span>
              {selectedGroup.meta?.concept_name && (
                <span className="text-slate-300">题材：{selectedGroup.meta.concept_name}</span>
              )}
              {typeof selectedGroup.meta?.today_zt === 'number' && (
                <span className="text-slate-400">当日涨停 {selectedGroup.meta.today_zt}</span>
              )}
              {typeof selectedGroup.meta?.max_board === 'number' && (
                <span className="text-rose-300">最高 {selectedGroup.meta.max_board} 板</span>
              )}
              {selectedGroup.meta?.desc && <span className="text-slate-400">{selectedGroup.meta.desc}</span>}
              <span className="font-mono text-[10px] text-slate-500">数据日 {selectedGroup.ref_date || tradeDate}</span>
              <button
                onClick={() => handleSelectGroup('')}
                className="ml-auto px-2 py-0.5 rounded border border-terminal-border text-slate-300 hover:text-amber-200"
              >
                返回默认池
              </button>
            </>
          ) : (
            <span className="text-[11px] text-slate-500">
              选一个题材/自选组，只看该组个股并按身位排序（最高板 → 首封时间）
            </span>
          )}
        </div>
      )}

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

      {/* Event Log (append-only): 异动时间 + 异动类型 + 异动个股 */}
      <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
        <div className="px-3.5 py-2.5 border-b border-terminal-border flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Zap className="w-4 h-4 text-amber-400" />
            <span className="font-semibold text-slate-100">异动日志 ({alertRows.length})</span>
            <span className="text-[11px] text-slate-500">异动时间 · 异动类型 · 异动个股 · 最新在顶部</span>
            {selectedGroup && <span className="text-[11px] text-amber-300">仅看：{selectedGroup.name}</span>}
          </div>
          <span className="text-[10px] text-slate-500">同类型同秒去重 · 触发记录落库</span>
        </div>
        <div className="overflow-x-auto max-h-[300px] overflow-y-auto">
          <table className="w-full text-xs">
            <thead className="bg-terminal-bg text-slate-400 sticky top-0 z-10 border-b border-terminal-border">
              <tr>
                <th className="text-left px-3 py-1.5 font-medium">异动时间</th>
                <th className="text-left px-2 py-1.5 font-medium">异动类型</th>
                <th className="text-left px-2 py-1.5 font-medium">异动个股</th>
                <th className="text-left px-3 py-1.5 font-medium">明细</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-terminal-border/40">
              {alertRows.length === 0 ? (
                <tr>
                  <td colSpan={4} className="py-6 text-center text-slate-500">
                    {selectedGroup
                      ? '该分组今天还没有触发异动；切回默认池或开启 WS 盯盘。'
                      : '暂无触发记录，开启 WS 盯盘后将按时间记录异动。'}
                  </td>
                </tr>
              ) : (
                alertRows.slice(0, 120).map((a, idx) => (
                  <tr
                    key={a.id || `${a.ts_code}-${a.trigger_time}-${a.rule_type}-${idx}`}
                    onClick={() => onOpenStock(a.ts_code, alertQueue, '异动日志')}
                    className="hover:bg-terminal-hover/60 cursor-pointer transition"
                  >
                    <td className="px-3 py-1.5 align-top font-mono text-[11px] text-amber-300 whitespace-nowrap">
                      <div>{a.trigger_time || '--:--:--'}</div>
                      <div className="text-[10px] text-slate-500">{a.trade_date || ''}</div>
                    </td>
                    <td className="px-2 py-1.5 align-top">
                      <span
                        className={`inline-block px-1.5 py-0.5 rounded border text-[10px] font-semibold whitespace-nowrap ${
                          ALERT_TYPE_STYLES[a.rule_type] || 'border-slate-600 bg-slate-700/40 text-slate-300'
                        }`}
                      >
                        {ALERT_TYPE_LABELS[a.rule_type] || a.rule_type}
                      </span>
                    </td>
                    <td className="px-2 py-1.5 align-top whitespace-nowrap">
                      <div className="font-semibold text-slate-100">{a.name || a.ts_code}</div>
                      <div className="font-mono text-[10px] text-slate-500">{a.ts_code}</div>
                    </td>
                    <td className="px-3 py-1.5 align-top text-slate-300">{a.message}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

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
                ...(selectedGroup ? [{ id: 'board', l: '身位' }] : []),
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
                  {selectedGroup && <th className="text-left px-2 py-2 font-medium">组内身位</th>}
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
                    <td colSpan={selectedGroup ? 8 : 7} className="py-10 text-center text-slate-500">
                      暂无匹配实时行情，点击右上角「刷新快照」或「开启 WS 盯盘」
                    </td>
                  </tr>
                ) : (
                  filteredQuotes.map((q) => {
                    const groupItem = groupItemMap.get(q.ts_code);
                    const bi = boardInfoMap.get(q.ts_code);
                    const boardLabel = bi && bi.lianban_days > 0 ? (bi.lianban_days > 1 ? `${bi.lianban_days}板` : '首板') : '—';
                    const sealAt = bi?.first_seal || '';
                    return (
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
                        {groupItem?.remark && (
                          <div
                            className="text-[10px] text-amber-300/70 truncate max-w-[260px]"
                            title={groupItem.remark}
                          >
                            {groupItem.remark}
                          </div>
                        )}
                      </td>
                      {selectedGroup && (
                        <td className="px-2 py-2 align-top whitespace-nowrap">
                          <div
                            className={`font-mono text-[11px] font-semibold ${
                              bi && bi.lianban_days > 0
                                ? bi.lianban_days >= 2
                                  ? 'text-rose-300'
                                  : 'text-amber-200'
                                : 'text-slate-600'
                            }`}
                          >
                            {boardLabel}
                          </div>
                          {bi && (
                            <div className="text-[10px] font-mono text-slate-500">
                              首封{sealAt || '--'} · 开{bi.open_times}次
                            </div>
                          )}
                        </td>
                      )}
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
                    );
                  })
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

          <div className="rounded-xl bg-terminal-bg/60 border border-terminal-border px-3.5 py-2.5 text-[11px] text-slate-500 flex items-center justify-between gap-2">
            <span>异动日志已移到页面上方，会跟随当前分组自动过滤。</span>
            <button
              onClick={loadRulesAndEvents}
              className="text-[11px] text-slate-400 hover:text-slate-200 shrink-0"
            >
              刷新日志
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
