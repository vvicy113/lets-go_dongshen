import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowRight,
  BookOpen,
  CandlestickChart,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Flame,
  GitCompare,
  RefreshCw,
  Sparkles,
  Target,
  TrendingUp,
  User,
  Bot,
  Users,
  XCircle,
  AlertTriangle,
} from 'lucide-react';
import { api } from '../api/client';
import type { QueueItem } from '../types/market';
import { DailyReplayPanel } from './DailyReplayPanel';

interface DecisionJournalPageProps {
  onOpenDrawer: (tsCode: string, queue: QueueItem[], title: string) => void;
  onOpenDrawerAtDate: (
    tsCode: string,
    queue: QueueItem[],
    title: string,
    targetDate: string,
    forceSpoilerFree?: boolean,
  ) => void;
  onOpenWorkbench: (tsCode: string, queue: QueueItem[], title: string) => void;
  onCompareCodes: (title: string, codes: string[], names?: Record<string, string>) => void;
  onJumpDateTab: (targetDate: string, tab: 'overview' | 'special') => void;
}

interface ItemPerf {
  base_close: number | null;
  ref_price: number | null;
  day0_from_ref_pct: number | null;
  t1_date: string | null;
  t2_date: string | null;
  t3_date: string | null;
  t1_open_pct: number | null;
  t1_high_pct: number | null;
  t1_low_pct: number | null;
  t1_close_pct: number | null;
  t1_day_pct: number | null;
  t1_is_live: boolean;
  t2_close_pct: number | null;
  t3_close_pct: number | null;
  max_3d_pct: number | null;
  min_3d_pct: number | null;
  latest_price: number | null;
  latest_cum_pct: number | null;
}

interface JournalItem {
  id: number;
  ts_code: string;
  name: string;
  role: string;
  source_pool: string;
  grade: string;
  sector_tag: string;
  zt_quality_tag: string;
  ref_price: number;
  close_price: number;
  stop_price: number | null;
  reason: string;
  snapshots: Array<{ time: string; price: number; pct: number; vs_vwap?: number }>;
  perf: ItemPerf;
}

interface Hypothesis {
  id: number;
  owner: 'user' | 'ai' | 'consensus';
  category: string;
  claim: string;
  direction: 'bullish' | 'bearish' | 'compare';
  watch_codes: any;
  expected_rule: string;
  status: 'pending' | 'hit' | 'miss' | 'partial';
  manual_override: number;
  auto_metrics: Record<string, any>;
  verdict_note: string;
}

const ROLE_META: Record<
  string,
  { label: string; desc: string; accent: string; badge: string }
> = {
  bought: {
    label: '实买标的',
    desc: '本轮实盘切换买入，按实际成本价核算 T+1~T+3',
    accent: 'border-red-500/45 bg-red-500/5',
    badge: 'bg-red-500/20 text-red-200 border-red-500/40',
  },
  sold: {
    label: '已卖旧仓',
    desc: '验证卖出点是否精准（后续下跌 = 成功逃顶）',
    accent: 'border-sky-500/35 bg-sky-500/5',
    badge: 'bg-sky-500/20 text-sky-200 border-sky-500/40',
  },
  candidate: {
    label: '放弃备选对照组',
    desc: '按决策时点价对照，检验选股 Alpha',
    accent: 'border-amber-500/35 bg-amber-500/5',
    badge: 'bg-amber-500/20 text-amber-200 border-amber-500/40',
  },
  avoided: {
    label: '高分排雷观察组',
    desc: '被四关排雷法剔除的“高分坑股”，检验避坑率',
    accent: 'border-slate-600/60 bg-slate-900/40',
    badge: 'bg-slate-700/60 text-slate-300 border-slate-500/50',
  },
  anchor: {
    label: '板块核心锚定',
    desc: '主线龙头/中军溢价跟踪',
    accent: 'border-purple-500/35 bg-purple-500/5',
    badge: 'bg-purple-500/20 text-purple-200 border-purple-500/40',
  },
  special_batch: {
    label: 'Special 批次全量复盘',
    desc: '按收盘涨幅与涨停基因横向对照',
    accent: 'border-emerald-500/35 bg-emerald-500/5',
    badge: 'bg-emerald-500/20 text-emerald-200 border-emerald-500/40',
  },
};

function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '—';
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`;
}

function heatCellClass(v: number | null | undefined): string {
  if (v === null || v === undefined) return 'text-slate-500 bg-slate-900/30';
  if (v >= 8) return 'text-white bg-red-600/80 font-bold';
  if (v >= 3) return 'text-red-100 bg-red-500/35 font-semibold';
  if (v > 0) return 'text-red-300 bg-red-500/15';
  if (v === 0) return 'text-slate-300 bg-slate-800/40';
  if (v <= -5) return 'text-white bg-emerald-600/75 font-bold';
  if (v <= -2) return 'text-emerald-100 bg-emerald-500/30 font-semibold';
  return 'text-emerald-300 bg-emerald-500/15';
}

function ztQualityBadge(tag: string): string {
  if (!tag) return 'bg-slate-800 text-slate-400 border-slate-700';
  if (tag.includes('健康换手') || tag.includes('巨单强封')) {
    return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40';
  }
  if (tag.includes('撤单') || tag.includes('漏单') || tag.includes('弱封') || tag.includes('爆量')) {
    return 'bg-amber-500/15 text-amber-300 border-amber-500/40';
  }
  return 'bg-slate-800 text-slate-300 border-slate-600';
}

function ownerChip(owner: string) {
  if (owner === 'user') {
    return { label: '我的判断', icon: User, cls: 'bg-amber-500/20 text-amber-200 border-amber-500/45' };
  }
  if (owner === 'ai') {
    return { label: 'AI 判断', icon: Bot, cls: 'bg-sky-500/20 text-sky-200 border-sky-500/45' };
  }
  return { label: '双方共识', icon: Users, cls: 'bg-purple-500/20 text-purple-200 border-purple-500/45' };
}

function statusChip(st: string) {
  if (st === 'hit') return { label: '命中', icon: CheckCircle2, cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/45' };
  if (st === 'miss') return { label: '证伪', icon: XCircle, cls: 'bg-red-500/20 text-red-300 border-red-500/45' };
  if (st === 'partial') return { label: '部分命中', icon: AlertTriangle, cls: 'bg-amber-500/20 text-amber-200 border-amber-500/45' };
  return { label: '待 T+1 验证', icon: Clock, cls: 'bg-slate-800 text-slate-300 border-slate-600' };
}

export const DecisionJournalPage: React.FC<DecisionJournalPageProps> = ({
  onOpenDrawer,
  onOpenDrawerAtDate,
  onOpenWorkbench,
  onCompareCodes,
  onJumpDateTab,
}) => {
  const [subView, setSubView] = useState<'journal' | 'replay'>('journal');
  const [overview, setOverview] = useState<any>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<any>(null);
  const [liveMode, setLiveMode] = useState<boolean>(true);
  const [loading, setLoading] = useState<boolean>(true);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);
  const [showMarkdown, setShowMarkdown] = useState<boolean>(true);
  const [editingHypId, setEditingHypId] = useState<number | null>(null);
  const [noteDraft, setNoteDraft] = useState<string>('');
  const [savingHyp, setSavingHyp] = useState<boolean>(false);

  const loadOverview = useCallback(
    async (keepId?: number | null) => {
      setLoading(true);
      try {
        const res = await api.listJournalSessions(liveMode);
        setOverview(res);
        const list = res?.sessions || [];
        if (list.length > 0) {
          const target = keepId && list.some((x: any) => x.id === keepId) ? keepId : list[0].id;
          setSelectedId(target);
        } else {
          setSelectedId(null);
          setDetail(null);
        }
      } catch (e) {
        console.error('Failed to load journal overview', e);
      } finally {
        setLoading(false);
      }
    },
    [liveMode],
  );

  const loadDetail = useCallback(
    async (id: number) => {
      setDetailLoading(true);
      try {
        const res = await api.getJournalSession(id, liveMode);
        setDetail(res);
      } catch (e) {
        console.error('Failed to load journal detail', e);
      } finally {
        setDetailLoading(false);
      }
    },
    [liveMode],
  );

  useEffect(() => {
    loadOverview(selectedId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveMode]);

  useEffect(() => {
    if (selectedId) {
      loadDetail(selectedId);
    }
  }, [selectedId, loadDetail]);

  const queueItems: QueueItem[] = useMemo(() => {
    if (!detail?.items) return [];
    return detail.items.map((it: JournalItem) => ({
      ts_code: it.ts_code,
      name: it.name,
      badge: ROLE_META[it.role]?.label || it.role,
    }));
  }, [detail]);

  const groupedItems = useMemo(() => {
    const map: Record<string, JournalItem[]> = {};
    const order = ['bought', 'sold', 'candidate', 'avoided', 'anchor', 'special_batch'];
    for (const r of order) map[r] = [];
    for (const it of (detail?.items || []) as JournalItem[]) {
      if (!map[it.role]) map[it.role] = [];
      map[it.role].push(it);
    }
    return order.filter((r) => map[r] && map[r].length > 0).map((r) => ({ role: r, items: map[r] }));
  }, [detail]);

  const boughtCode = detail?.bought?.ts_code || (detail?.items || []).find((x: JournalItem) => x.role === 'bought')?.ts_code;
  const boughtName = detail?.bought?.name || (detail?.items || []).find((x: JournalItem) => x.role === 'bought')?.name || '';

  const handleVerdictUpdate = async (
    hyp: Hypothesis,
    newStatus: 'pending' | 'hit' | 'miss' | 'partial',
    note?: string,
  ) => {
    setSavingHyp(true);
    try {
      await api.updateJournalHypothesis(hyp.id, {
        status: newStatus,
        verdict_note: note !== undefined ? note : hyp.verdict_note,
        manual_override: newStatus !== 'pending',
      });
      setEditingHypId(null);
      if (selectedId) {
        await Promise.all([loadDetail(selectedId), loadOverview(selectedId)]);
      }
    } finally {
      setSavingHyp(false);
    }
  };

  const sc = overview?.scorecard || {};

  return (
    <div className="max-w-[2460px] mx-auto space-y-3">
      {/* Mode Switcher: Live Decision Archives vs Zero-Look-Ahead Aug+ Daily Replay */}
      <div className="flex flex-wrap items-center justify-between gap-2 bg-terminal-surface border border-terminal-border rounded-xl px-3 py-2">
        <div className="flex items-center gap-1.5">
          <button
            onClick={() => setSubView('journal')}
            className={`px-3 py-1.5 rounded-lg text-xs font-bold border transition ${
              subView === 'journal'
                ? 'bg-red-500/20 text-red-200 border-red-500/45'
                : 'bg-slate-900 text-slate-400 border-slate-700 hover:text-slate-200'
            }`}
          >
            实战档案 &amp; 人机验证
          </button>
          <button
            onClick={() => setSubView('replay')}
            className={`px-3 py-1.5 rounded-lg text-xs font-bold border transition flex items-center gap-1.5 ${
              subView === 'replay'
                ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45'
                : 'bg-slate-900 text-slate-400 border-slate-700 hover:text-slate-200'
            }`}
          >
            <span>历史逐日回测（无未来函数 · 25-10起）</span>
            <span className="text-[9px] px-1 py-0.2 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 font-mono">
              296日
            </span>
          </button>
        </div>
        <span className="text-[11px] text-slate-400">
          {subView === 'replay'
            ? '严格按 T 日收盘扫描 Special / Normal，支持防剧透盲测与一键查看 T+1 次日分时/K线'
            : '会话推演主控 · 系统图感验真'}
        </span>
      </div>

      {subView === 'replay' ? (
        <DailyReplayPanel onOpenDrawerAtDate={onOpenDrawerAtDate} onJumpDateTab={onJumpDateTab} />
      ) : (
        <>
      {/* Top Bar: Hybrid Title + User-vs-AI Scorecard */}
      <div className="bg-terminal-surface border border-terminal-border rounded-xl p-3">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-red-500/15 border border-red-500/35 flex items-center justify-center text-red-400">
              <Target className="w-4 h-4" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-sm font-bold text-slate-100">实战验证账本 · 会话归档 & T+1~T+3 图感对账</h1>
                <span className="text-[10px] px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/35">
                  会话推演主控 · 系统图感验真
                </span>
              </div>
              <p className="text-[11px] text-slate-400">
                点击任意标的直接弹出 K 线/分时抽屉，或一键双股叠加对比实买 vs 放弃备选；每日自动回填 T+1/T+2/T+3 真实涨跌。
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={() => setLiveMode((v) => !v)}
              className={`px-2.5 py-1.5 rounded-lg text-xs border transition flex items-center gap-1.5 ${
                liveMode
                  ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                  : 'bg-slate-800/80 text-slate-400 border-slate-700'
              }`}
              title="盘中开启可实时计算 T+1 收益"
            >
              <span className={`w-1.5 h-1.5 rounded-full ${liveMode ? 'bg-emerald-400 animate-pulse' : 'bg-slate-500'}`} />
              {liveMode ? '含盘中实时价' : '仅盘后收盘价'}
            </button>
            <button
              onClick={() => {
                loadOverview(selectedId);
                if (selectedId) loadDetail(selectedId);
              }}
              className="px-2.5 py-1.5 rounded-lg text-xs bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-600 flex items-center gap-1.5"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading || detailLoading ? 'animate-spin' : ''}`} />
              刷新对账
            </button>
          </div>
        </div>

        {/* 4 Scorecard KPI Pills */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
          {[
            { key: 'user', title: '我的判断胜率', icon: User, accent: 'text-amber-300', bar: 'bg-amber-400' },
            { key: 'ai', title: 'AI 判断胜率', icon: Bot, accent: 'text-sky-300', bar: 'bg-sky-400' },
            { key: 'consensus', title: '双方共识胜率', icon: Users, accent: 'text-purple-300', bar: 'bg-purple-400' },
          ].map(({ key, title, icon: Icon, accent, bar }) => {
            const b = sc[key] || { hit: 0, partial: 0, miss: 0, pending: 0, hit_rate_pct: null };
            return (
              <div key={key} className="rounded-lg border border-terminal-border/80 bg-terminal-bg/60 px-3 py-2">
                <div className="flex items-center justify-between text-[11px] text-slate-400">
                  <span className="flex items-center gap-1.5">
                    <Icon className={`w-3.5 h-3.5 ${accent}`} />
                    {title}
                  </span>
                  <span className={`font-mono font-bold text-sm ${accent}`}>
                    {b.hit_rate_pct !== null && b.hit_rate_pct !== undefined ? `${b.hit_rate_pct}%` : '待验'}
                  </span>
                </div>
                <div className="mt-1.5 h-1.5 rounded-full bg-slate-800 overflow-hidden">
                  <div className={`h-full ${bar} transition-all`} style={{ width: `${b.hit_rate_pct ?? 0}%` }} />
                </div>
                <div className="mt-1.5 flex items-center gap-2 text-[10px] font-mono text-slate-400">
                  <span className="text-emerald-400">中 {b.hit}</span>
                  <span className="text-amber-300">半 {b.partial}</span>
                  <span className="text-red-400">错 {b.miss}</span>
                  <span className="text-slate-500">待 {b.pending}</span>
                </div>
              </div>
            );
          })}

          <div className="rounded-lg border border-terminal-border/80 bg-terminal-bg/60 px-3 py-2">
            <div className="flex items-center justify-between text-[11px] text-slate-400">
              <span className="flex items-center gap-1.5">
                <TrendingUp className="w-3.5 h-3.5 text-red-400" />
                实买 vs 排雷 (T+1均收)
              </span>
              <span className="text-[10px] text-slate-500 font-mono">{overview?.total_sessions || 0} 期档案</span>
            </div>
            <div className="mt-1.5 flex items-baseline gap-3 font-mono">
              <div>
                <span className="text-[10px] text-slate-500 mr-1">实买</span>
                <span className={`text-sm font-bold ${(overview?.avg_bought_t1_pct ?? 0) >= 0 ? 'text-red-400' : 'text-emerald-400'}`}>
                  {fmtPct(overview?.avg_bought_t1_pct)}
                </span>
              </div>
              <span className="text-slate-600">vs</span>
              <div>
                <span className="text-[10px] text-slate-500 mr-1">排雷</span>
                <span className={`text-sm font-bold ${(overview?.avg_avoided_t1_pct ?? 0) >= 0 ? 'text-red-300' : 'text-emerald-300'}`}>
                  {fmtPct(overview?.avg_avoided_t1_pct)}
                </span>
              </div>
            </div>
            <div className="mt-1 text-[10px] text-slate-500">
              在会话中说“把今天判断存入系统”即可自动新增档案
            </div>
          </div>
        </div>
      </div>

      {/* Main Split: Left Session Timeline Rail + Right Rich Visual Canvas */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
        {/* Left Rail */}
        <div className="xl:col-span-3 space-y-2">
          <div className="bg-terminal-surface border border-terminal-border rounded-xl p-2.5">
            <div className="text-xs font-semibold text-slate-300 px-1.5 pb-2 border-b border-terminal-border/60 flex items-center justify-between">
              <span>归档记录 ({overview?.sessions?.length || 0})</span>
              <span className="text-[10px] text-slate-500">按日期倒序</span>
            </div>
            <div className="mt-2 space-y-1.5 max-h-[75vh] overflow-y-auto pr-0.5">
              {(overview?.sessions || []).length === 0 && !loading && (
                <div className="text-xs text-slate-500 text-center py-8">
                  暂无决策档案。在会话中完成分析后让我写入即可。
                </div>
              )}
              {(overview?.sessions || []).map((s: any) => {
                const active = s.id === selectedId;
                return (
                  <button
                    key={s.id}
                    onClick={() => setSelectedId(s.id)}
                    className={`w-full text-left p-2.5 rounded-lg border transition ${
                      active
                        ? 'bg-red-500/12 border-red-500/45 shadow-sm shadow-red-500/10'
                        : 'bg-terminal-bg/50 border-terminal-border/60 hover:bg-terminal-hover'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1.5 mb-1">
                      <span className="font-mono text-xs font-bold text-slate-200">{s.trade_date}</span>
                      <span
                        className={`text-[10px] px-1.5 py-0.5 rounded border ${
                          s.session_type === 'special_audit'
                            ? 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                            : 'bg-red-500/15 text-red-300 border-red-500/35'
                        }`}
                      >
                        {s.session_type === 'special_audit' ? 'Special复盘' : '换仓实战'}
                      </span>
                    </div>
                    <div className="text-xs font-medium text-slate-100 line-clamp-2 leading-snug">{s.title}</div>
                    {s.bought?.name && (
                      <div className="mt-1.5 flex items-center gap-1 text-[11px] font-mono text-slate-300">
                        {s.sold?.name && (
                          <>
                            <span className="text-sky-300">{s.sold.name}</span>
                            <ArrowRight className="w-3 h-3 text-slate-500" />
                          </>
                        )}
                        <span className="text-red-300 font-semibold">{s.bought.name}</span>
                        {s.bought.cost_price ? (
                          <span className="text-slate-500">@{s.bought.cost_price}</span>
                        ) : null}
                      </div>
                    )}
                    <div className="mt-1.5 flex items-center justify-between text-[10px] text-slate-400 font-mono">
                      <span>
                        {s.item_count} 票 · {s.hypothesis_count} 命题
                      </span>
                      <span
                        className={
                          s.status === 'verified'
                            ? 'text-emerald-400'
                            : s.status === 'partial'
                              ? 'text-amber-300'
                              : 'text-slate-400'
                        }
                      >
                        {s.status === 'verified' ? 'T+3已完结' : s.status === 'partial' ? 'T+1已验' : '待T+1验证'}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {/* Right Detail Canvas */}
        <div className="xl:col-span-9 space-y-3">
          {!detail ? (
            <div className="bg-terminal-surface border border-terminal-border rounded-xl p-10 text-center text-sm text-slate-400">
              {loading || detailLoading ? '正在加载验证账本...' : '请选择左侧归档记录查看图感对账'}
            </div>
          ) : (
            <>
              {/* Block A: Session Header + Switch Execution + Alpha Strip */}
              <div className="bg-terminal-surface border border-terminal-border rounded-xl p-3.5 space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="font-mono text-xs px-2 py-0.5 rounded bg-slate-800 text-slate-200 border border-slate-600">
                        {detail.trade_date}
                      </span>
                      <h2 className="text-base font-bold text-slate-100">{detail.title}</h2>
                      {detail.has_live && (
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 font-mono">
                          LIVE 盘中实时验证中
                        </span>
                      )}
                    </div>
                    {detail.regime_summary && (
                      <p className="text-xs text-slate-300 mt-1.5 leading-relaxed">{detail.regime_summary}</p>
                    )}
                  </div>

                  {/* Quick Compare Button: Bought vs Top Candidates */}
                  {boughtCode && (detail.items || []).some((x: JournalItem) => x.role === 'candidate') && (
                    <button
                      onClick={() => {
                        const cands = (detail.items as JournalItem[]).filter((x) => x.role === 'candidate').slice(0, 4);
                        const codes = [boughtCode, ...cands.map((c) => c.ts_code)];
                        const names: Record<string, string> = { [boughtCode]: boughtName };
                        cands.forEach((c) => (names[c.ts_code] = c.name));
                        onCompareCodes(`${detail.trade_date} 实买vs备选`, codes, names);
                      }}
                      className="px-2.5 py-1.5 rounded-lg text-xs bg-red-500/15 hover:bg-red-500/25 text-red-200 border border-red-500/40 flex items-center gap-1.5 shrink-0"
                    >
                      <GitCompare className="w-3.5 h-3.5" />
                      一键叠加：实买 vs 放弃备选
                    </button>
                  )}
                </div>

                {/* Trade Switch Banner */}
                {(detail.sold?.name || detail.bought?.name) && (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                    {detail.sold?.name && (
                      <div className="rounded-lg border border-sky-500/35 bg-sky-500/8 px-3 py-2 flex items-center justify-between">
                        <div>
                          <div className="text-[10px] text-sky-300 font-semibold">卖出旧仓</div>
                          <div className="text-sm font-bold text-slate-100 mt-0.5">
                            {detail.sold.name} <span className="text-xs font-mono text-slate-400">{detail.sold.ts_code}</span>
                          </div>
                          <div className="text-[11px] font-mono text-slate-300 mt-0.5">
                            买 {detail.sold.buy_price} → 均卖 {detail.sold.sell_price} · {detail.sold.shares}股
                          </div>
                        </div>
                        <div className="text-right font-mono">
                          <div className={`text-base font-bold ${(detail.sold.pnl_pct ?? 0) >= 0 ? 'text-red-400' : 'text-emerald-400'}`}>
                            {fmtPct(detail.sold.pnl_pct)}
                          </div>
                          {detail.sold.pnl_yuan !== undefined && (
                            <div className="text-[11px] text-slate-400">
                              {detail.sold.pnl_yuan >= 0 ? '+' : ''}
                              {detail.sold.pnl_yuan} 元
                            </div>
                          )}
                        </div>
                      </div>
                    )}

                    {detail.bought?.name && (
                      <div className="rounded-lg border border-red-500/40 bg-red-500/8 px-3 py-2 flex items-center justify-between">
                        <div>
                          <div className="text-[10px] text-red-300 font-semibold">全仓切入新标的</div>
                          <div className="text-sm font-bold text-slate-100 mt-0.5">
                            {detail.bought.name} <span className="text-xs font-mono text-slate-400">{detail.bought.ts_code}</span>
                          </div>
                          <div className="text-[11px] font-mono text-slate-300 mt-0.5">
                            成本 {detail.bought.cost_price} · {detail.bought.shares}股 · 止损 {detail.bought.stop_price || '—'} · 压力{' '}
                            {detail.bought.target_price || '—'}
                          </div>
                        </div>
                        <div className="text-right font-mono">
                          {detail.bought.close_price && detail.bought.cost_price ? (
                            <>
                              <div className="text-[10px] text-slate-400">当日收盘 {detail.bought.close_price}</div>
                              <div
                                className={`text-base font-bold ${
                                  detail.bought.close_price >= detail.bought.cost_price ? 'text-red-400' : 'text-emerald-400'
                                }`}
                              >
                                {fmtPct((detail.bought.close_price / detail.bought.cost_price - 1) * 100)}
                              </div>
                            </>
                          ) : null}
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {/* T+1 Alpha Comparison Pills */}
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                  <div className="rounded-lg bg-terminal-bg/70 border border-terminal-border/70 px-2.5 py-1.5">
                    <div className="text-[10px] text-slate-400">
                      验证窗口 {detail.future_dates?.length ? `(${detail.future_dates.map((d: string) => d.slice(5)).join(' / ')})` : '(尚未开盘)'}
                    </div>
                    <div className="font-mono font-bold text-slate-100 mt-0.5">
                      {detail.future_dates?.length ? `已推进至 T+${detail.future_dates.length}` : '等待下个交易日'}
                    </div>
                  </div>
                  <div className="rounded-lg bg-terminal-bg/70 border border-terminal-border/70 px-2.5 py-1.5">
                    <div className="text-[10px] text-slate-400">实买 vs 放弃备选 (T+1 Alpha)</div>
                    <div
                      className={`font-mono font-bold mt-0.5 ${
                        (detail.alpha?.bought_vs_candidates_t1 ?? 0) >= 0 ? 'text-red-400' : 'text-emerald-400'
                      }`}
                    >
                      {fmtPct(detail.alpha?.bought_vs_candidates_t1)}
                    </div>
                  </div>
                  <div className="rounded-lg bg-terminal-bg/70 border border-terminal-border/70 px-2.5 py-1.5">
                    <div className="text-[10px] text-slate-400">放弃备选组 T+1 均收</div>
                    <div
                      className={`font-mono font-bold mt-0.5 ${
                        (detail.alpha?.candidate_avg_t1_pct ?? 0) >= 0 ? 'text-red-300' : 'text-emerald-300'
                      }`}
                    >
                      {fmtPct(detail.alpha?.candidate_avg_t1_pct)}
                    </div>
                  </div>
                  <div className="rounded-lg bg-terminal-bg/70 border border-terminal-border/70 px-2.5 py-1.5">
                    <div className="text-[10px] text-slate-400">高分排雷组 T+1 均收</div>
                    <div
                      className={`font-mono font-bold mt-0.5 ${
                        (detail.alpha?.avoided_avg_t1_pct ?? 0) >= 0 ? 'text-red-300' : 'text-emerald-300'
                      }`}
                    >
                      {fmtPct(detail.alpha?.avoided_avg_t1_pct)}
                    </div>
                  </div>
                </div>
              </div>

              {/* Block B: Color-Coded Multi-Group Performance Comparison Table */}
              <div className="bg-terminal-surface border border-terminal-border rounded-xl p-3.5 space-y-3">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <CandlestickChart className="w-4 h-4 text-red-400" />
                    <h3 className="text-sm font-bold text-slate-100">分组对照收益热力表（点击股票直接弹出 K 线/分时抽屉）</h3>
                  </div>
                  <span className="text-[11px] text-slate-400">收益率按「决策基准价」计算，反映真实换仓体感</span>
                </div>

                {groupedItems.map(({ role, items }) => {
                  const meta = ROLE_META[role] || {
                    label: role,
                    desc: '',
                    accent: 'border-slate-700 bg-slate-900/30',
                    badge: 'bg-slate-800 text-slate-300 border-slate-600',
                  };
                  const gstat = detail.group_summary?.[role];
                  return (
                    <div key={role} className={`rounded-lg border p-2.5 ${meta.accent}`}>
                      <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                        <div className="flex items-center gap-2">
                          <span className={`text-[11px] font-bold px-2 py-0.5 rounded border ${meta.badge}`}>{meta.label}</span>
                          <span className="text-[11px] text-slate-400">{meta.desc}</span>
                        </div>
                        {gstat && gstat.valid_cnt > 0 && (
                          <div className="flex items-center gap-3 text-[11px] font-mono">
                            <span className="text-slate-400">
                              T+1 红盘 <strong className="text-slate-200">{gstat.red_cnt}/{gstat.valid_cnt}</strong>
                            </span>
                            <span className="text-slate-400">
                              均高 <strong className="text-red-300">{fmtPct(gstat.avg_t1_high_pct)}</strong>
                            </span>
                            <span className="text-slate-400">
                              均收{' '}
                              <strong className={(gstat.avg_t1_pct ?? 0) >= 0 ? 'text-red-400' : 'text-emerald-400'}>
                                {fmtPct(gstat.avg_t1_pct)}
                              </strong>
                            </span>
                          </div>
                        )}
                      </div>

                      <div className="overflow-x-auto">
                        <table className="w-full text-xs border-collapse">
                          <thead>
                            <tr className="text-[10px] text-slate-400 border-b border-terminal-border/60">
                              <th className="text-left py-1.5 px-2">标的 / 板块</th>
                              <th className="text-left py-1.5 px-1.5">来源 / 基因</th>
                              <th className="text-right py-1.5 px-1.5">基准价</th>
                              <th className="text-right py-1.5 px-1.5">T+1开</th>
                              <th className="text-right py-1.5 px-1.5">T+1高</th>
                              <th className="text-right py-1.5 px-1.5">T+1收</th>
                              <th className="text-right py-1.5 px-1.5">T+2</th>
                              <th className="text-right py-1.5 px-1.5">T+3</th>
                              <th className="text-left py-1.5 px-2">核心逻辑 / 尾盘轨迹</th>
                              <th className="text-right py-1.5 px-2">看图</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-terminal-border/40">
                            {items.map((it) => {
                              const p = it.perf;
                              return (
                                <tr key={`${it.role}-${it.ts_code}`} className="hover:bg-white/[0.03] transition">
                                  <td className="py-2 px-2 whitespace-nowrap">
                                    <button
                                      onClick={() => onOpenDrawer(it.ts_code, queueItems, `${detail.trade_date} 验证账本`)}
                                      className="text-left group"
                                    >
                                      <div className="font-bold text-slate-100 group-hover:text-red-300 transition flex items-center gap-1.5">
                                        {it.name}
                                        {it.grade && (
                                          <span className="text-[9px] px-1 rounded bg-slate-800 text-amber-300 border border-slate-600 font-mono">
                                            {it.grade}
                                          </span>
                                        )}
                                      </div>
                                      <div className="text-[10px] font-mono text-slate-500">
                                        {it.ts_code} {it.sector_tag ? `· ${it.sector_tag}` : ''}
                                      </div>
                                    </button>
                                  </td>
                                  <td className="py-2 px-1.5 whitespace-nowrap">
                                    <div className="flex flex-col gap-0.5 items-start">
                                      {it.source_pool && (
                                        <span className="text-[10px] text-slate-300 font-mono">{it.source_pool}</span>
                                      )}
                                      {it.zt_quality_tag && (
                                        <span className={`text-[9px] px-1.5 py-0.2 rounded border ${ztQualityBadge(it.zt_quality_tag)}`}>
                                          {it.zt_quality_tag}
                                        </span>
                                      )}
                                    </div>
                                  </td>
                                  <td className="py-2 px-1.5 text-right font-mono whitespace-nowrap">
                                    <div className="text-slate-200">{it.ref_price ? it.ref_price.toFixed(2) : '—'}</div>
                                    {it.stop_price && (
                                      <div className="text-[10px] text-slate-500">止 {it.stop_price.toFixed(2)}</div>
                                    )}
                                  </td>
                                  <td className={`py-2 px-1.5 text-right font-mono whitespace-nowrap rounded-sm ${heatCellClass(p.t1_open_pct)}`}>
                                    {fmtPct(p.t1_open_pct)}
                                  </td>
                                  <td className={`py-2 px-1.5 text-right font-mono whitespace-nowrap ${heatCellClass(p.t1_high_pct)}`}>
                                    {fmtPct(p.t1_high_pct)}
                                  </td>
                                  <td className={`py-2 px-1.5 text-right font-mono whitespace-nowrap ${heatCellClass(p.t1_close_pct)}`}>
                                    {fmtPct(p.t1_close_pct)}
                                    {p.t1_is_live && <span className="ml-0.5 text-[9px]">*</span>}
                                  </td>
                                  <td className={`py-2 px-1.5 text-right font-mono whitespace-nowrap ${heatCellClass(p.t2_close_pct)}`}>
                                    {fmtPct(p.t2_close_pct)}
                                  </td>
                                  <td className={`py-2 px-1.5 text-right font-mono whitespace-nowrap ${heatCellClass(p.t3_close_pct)}`}>
                                    {fmtPct(p.t3_close_pct)}
                                  </td>
                                  <td className="py-2 px-2 max-w-[340px]">
                                    <div className="text-[11px] text-slate-300 leading-snug">{it.reason}</div>
                                    {it.snapshots && it.snapshots.length > 0 && (
                                      <div className="mt-1 flex flex-wrap gap-1">
                                        {it.snapshots.map((sn, i) => (
                                          <span
                                            key={i}
                                            className="text-[9px] font-mono px-1.5 py-0.5 rounded bg-slate-900/90 border border-slate-700 text-slate-300"
                                          >
                                            {sn.time} {sn.price} ({sn.pct >= 0 ? '+' : ''}
                                            {sn.pct}%)
                                          </span>
                                        ))}
                                      </div>
                                    )}
                                  </td>
                                  <td className="py-2 px-2 text-right whitespace-nowrap">
                                    <div className="flex items-center justify-end gap-1">
                                      <button
                                        onClick={() => onOpenDrawer(it.ts_code, queueItems, `${detail.trade_date} 验证账本`)}
                                        className="px-1.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-600 text-[10px]"
                                        title="极速看图抽屉（不离开本页）"
                                      >
                                        K线
                                      </button>
                                      {boughtCode && boughtCode !== it.ts_code && (
                                        <button
                                          onClick={() =>
                                            onCompareCodes(
                                              `${boughtName} vs ${it.name}`,
                                              [boughtCode, it.ts_code],
                                              { [boughtCode]: boughtName, [it.ts_code]: it.name },
                                            )
                                          }
                                          className="px-1.5 py-1 rounded bg-red-500/15 hover:bg-red-500/25 text-red-200 border border-red-500/35 text-[10px]"
                                          title={`与实买标的 ${boughtName} 双股叠加对比`}
                                        >
                                          叠加
                                        </button>
                                      )}
                                      <button
                                        onClick={() => onOpenWorkbench(it.ts_code, queueItems, `${detail.trade_date} 验证账本`)}
                                        className="px-1.5 py-1 rounded bg-slate-900 hover:bg-slate-800 text-slate-400 border border-slate-700 text-[10px]"
                                        title="跳至极速看图全屏工作台"
                                      >
                                        全屏
                                      </button>
                                    </div>
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Block C: User vs AI Hypotheses Verification Cards */}
              <div className="bg-terminal-surface border border-terminal-border rounded-xl p-3.5 space-y-2.5">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Sparkles className="w-4 h-4 text-amber-400" />
                    <h3 className="text-sm font-bold text-slate-100">「我的判断 vs AI 判断」命题验真卡</h3>
                  </div>
                  <span className="text-[11px] text-slate-400">自动按 T+1 数据打标，也可点击手动确认/补评语</span>
                </div>

                <div className="grid grid-cols-1 lg:grid-cols-2 gap-2.5">
                  {(detail.hypotheses || []).map((h: Hypothesis) => {
                    const ow = ownerChip(h.owner);
                    const st = statusChip(h.status);
                    const OwIcon = ow.icon;
                    const StIcon = st.icon;
                    const m = h.auto_metrics || {};
                    const isEditing = editingHypId === h.id;

                    return (
                      <div key={h.id} className="rounded-lg border border-terminal-border/80 bg-terminal-bg/60 p-3 flex flex-col justify-between gap-2">
                        <div>
                          <div className="flex items-center justify-between gap-2 mb-1.5">
                            <span className={`inline-flex items-center gap-1 text-[10px] font-semibold px-2 py-0.5 rounded border ${ow.cls}`}>
                              <OwIcon className="w-3 h-3" />
                              {ow.label}
                            </span>
                            <span className={`inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded border ${st.cls}`}>
                              <StIcon className="w-3 h-3" />
                              {st.label}
                            </span>
                          </div>
                          <div className="text-xs font-semibold text-slate-100 leading-relaxed">{h.claim}</div>
                          {h.expected_rule && (
                            <div className="text-[11px] text-slate-400 mt-1">验真标准：{h.expected_rule}</div>
                          )}

                          {/* Auto computed metrics */}
                          {m.t1_ready && (
                            <div className="mt-2 rounded bg-slate-900/80 border border-slate-700/70 px-2.5 py-1.5 text-[11px] font-mono">
                              {h.direction === 'compare' ? (
                                <div className="flex items-center justify-between">
                                  <span>
                                    {m.a_label}: <strong className="text-red-300">{fmtPct(m.a_t1_pct)}</strong> vs {m.b_label}:{' '}
                                    <strong className="text-sky-300">{fmtPct(m.b_t1_pct)}</strong>
                                  </span>
                                  <span className={(m.delta_t1_pct ?? 0) >= 0 ? 'text-amber-300' : 'text-emerald-300'}>
                                    差值 {fmtPct(m.delta_t1_pct)}
                                  </span>
                                </div>
                              ) : (
                                <div className="space-y-1">
                                  <div className="flex items-center gap-3">
                                    <span>
                                      T+1均收 <strong className={(m.avg_t1_pct ?? 0) >= 0 ? 'text-red-400' : 'text-emerald-400'}>{fmtPct(m.avg_t1_pct)}</strong>
                                    </span>
                                    <span>
                                      均高 <strong className="text-red-300">{fmtPct(m.avg_t1_high_pct)}</strong>
                                    </span>
                                    <span className="text-slate-400">
                                      红盘 {m.red_cnt}/{m.valid_cnt}
                                    </span>
                                  </div>
                                  {Array.isArray(m.details) && m.details.length > 0 && (
                                    <div className="flex flex-wrap gap-1.5 text-[10px]">
                                      {m.details.map((d: any) => (
                                        <span key={d.ts_code} className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                                          {d.name} {fmtPct(d.t1_pct)}
                                        </span>
                                      ))}
                                    </div>
                                  )}
                                </div>
                              )}
                            </div>
                          )}

                          {h.verdict_note && !isEditing && (
                            <div className="mt-1.5 text-[11px] text-amber-200/90 bg-amber-500/8 border border-amber-500/25 rounded px-2 py-1">
                              复盘评语：{h.verdict_note}
                            </div>
                          )}
                        </div>

                        {/* Quick manual verdict strip */}
                        <div className="pt-2 border-t border-terminal-border/50 flex flex-wrap items-center justify-between gap-1.5">
                          <div className="flex items-center gap-1">
                            {(['hit', 'partial', 'miss', 'pending'] as const).map((code) => (
                              <button
                                key={code}
                                disabled={savingHyp}
                                onClick={() => handleVerdictUpdate(h, code)}
                                className={`px-1.5 py-0.5 rounded text-[10px] border transition ${
                                  h.status === code
                                    ? 'bg-slate-200 text-slate-900 border-slate-200 font-bold'
                                    : 'bg-slate-900 text-slate-400 border-slate-700 hover:text-slate-200'
                                }`}
                              >
                                {code === 'hit' ? '标命中' : code === 'partial' ? '标部分' : code === 'miss' ? '标证伪' : '重置'}
                              </button>
                            ))}
                          </div>
                          <button
                            onClick={() => {
                              if (isEditing) {
                                setEditingHypId(null);
                              } else {
                                setEditingHypId(h.id);
                                setNoteDraft(h.verdict_note || '');
                              }
                            }}
                            className="text-[10px] text-slate-400 hover:text-slate-200 underline"
                          >
                            {isEditing ? '取消' : '写评语'}
                          </button>
                        </div>

                        {isEditing && (
                          <div className="flex items-center gap-1.5 mt-1">
                            <input
                              value={noteDraft}
                              onChange={(e) => setNoteDraft(e.target.value)}
                              placeholder="记录这条判断的事后复盘经验..."
                              className="flex-1 bg-slate-900 border border-slate-600 rounded px-2 py-1 text-xs text-slate-100 focus:outline-none focus:border-red-400"
                            />
                            <button
                              disabled={savingHyp}
                              onClick={() => handleVerdictUpdate(h, h.status, noteDraft)}
                              className="px-2.5 py-1 rounded bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/40 text-xs"
                            >
                              保存
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Block D: Relevant LHB 4-Card Penetration */}
              {detail.lhb_summary && Object.keys(detail.lhb_summary).length > 0 && (
                <div className="bg-terminal-surface border border-terminal-border rounded-xl p-3.5 space-y-2.5">
                  <div className="flex items-center gap-2">
                    <Flame className="w-4 h-4 text-orange-400" />
                    <h3 className="text-sm font-bold text-slate-100">盘后龙虎榜「与我相关」定向穿透</h3>
                    {detail.lhb_summary.headline && (
                      <span className="text-xs text-orange-300">— {detail.lhb_summary.headline}</span>
                    )}
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                    {[
                      { key: 'anchors_lhb', title: '🔥 持仓/龙头锚定榜', cls: 'border-red-500/35 bg-red-500/5' },
                      { key: 'sector_warnings', title: '⚠️ 同板块暗雷榜', cls: 'border-amber-500/35 bg-amber-500/5' },
                      { key: 'avoided_themes', title: '🛡️ 规避方向实锤榜', cls: 'border-emerald-500/35 bg-emerald-500/5' },
                      { key: 'seat_linkages', title: '🔗 跨股席位联动穿透', cls: 'border-sky-500/35 bg-sky-500/5' },
                    ]
                      .filter((b) => Array.isArray(detail.lhb_summary[b.key]) && detail.lhb_summary[b.key].length > 0)
                      .map((b) => (
                        <div key={b.key} className={`rounded-lg border p-2.5 ${b.cls}`}>
                          <div className="text-xs font-bold text-slate-100 mb-1.5">{b.title}</div>
                          <ul className="space-y-1 text-[11px] text-slate-300 leading-relaxed">
                            {(detail.lhb_summary[b.key] as string[]).map((line, idx) => (
                              <li key={idx} className="flex items-start gap-1.5">
                                <span className="text-slate-500 mt-0.5">•</span>
                                <span>{line}</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      ))}
                  </div>
                </div>
              )}

              {/* Block E: Archived High-Density Chat Reasoning Markdown */}
              {detail.discussion_md && (
                <div className="bg-terminal-surface border border-terminal-border rounded-xl p-3.5">
                  <button
                    onClick={() => setShowMarkdown((v) => !v)}
                    className="w-full flex items-center justify-between text-left"
                  >
                    <div className="flex items-center gap-2">
                      <BookOpen className="w-4 h-4 text-sky-400" />
                      <h3 className="text-sm font-bold text-slate-100">会话精华原话归档（随时对照当时推理）</h3>
                    </div>
                    {showMarkdown ? (
                      <ChevronUp className="w-4 h-4 text-slate-400" />
                    ) : (
                      <ChevronDown className="w-4 h-4 text-slate-400" />
                    )}
                  </button>
                  {showMarkdown && (
                    <div className="mt-3 pt-3 border-t border-terminal-border/60 text-xs text-slate-200 leading-relaxed whitespace-pre-wrap font-sans bg-terminal-bg/50 rounded-lg p-3.5 border border-terminal-border/50">
                      {detail.discussion_md}
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </div>
        </>
      )}
    </div>
  );
};
