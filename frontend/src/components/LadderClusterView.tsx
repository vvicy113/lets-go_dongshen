import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowRight,
  ArrowUpRight,
  Crown,
  Flame,
  GitBranch,
  Layers,
  Link2,
  RefreshCw,
  Search,
  Sparkles,
  Zap,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  LadderClusterMember,
  MultidimLadderClustersResponse,
  QueueItem,
} from '../types/market';
import { fmtSealWan } from '../utils/format';

interface LadderClusterViewProps {
  tradeDate: string;
  liveMode: boolean;
  includeSt: boolean;
  activeStockCode: string | null;
  onPickStock: (tsCode: string, queue: QueueItem[], queueTitle: string) => void;
  onOpenConcept?: (conceptName: string) => void;
}

type DimTab = 'all' | 'theme' | 'hot_money' | 'name_meme' | 'event' | 'bridge';

function lbBadgeClass(lb: number): string {
  if (lb >= 4) return 'bg-fuchsia-500/25 text-fuchsia-200 border-fuchsia-400/60';
  if (lb === 3) return 'bg-red-500/25 text-red-200 border-red-400/60';
  if (lb === 2) return 'bg-amber-500/22 text-amber-200 border-amber-400/55';
  return 'bg-slate-800/90 text-slate-300 border-slate-600/70';
}

function fmtWan(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '--';
  if (Math.abs(v) >= 10000) return `${(v / 10000).toFixed(2)}亿`;
  return `${Math.round(v)}万`;
}

export const LadderClusterView: React.FC<LadderClusterViewProps> = ({
  tradeDate,
  liveMode,
  includeSt,
  activeStockCode,
  onPickStock,
  onOpenConcept,
}) => {
  const [data, setData] = useState<MultidimLadderClustersResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [dimTab, setDimTab] = useState<DimTab>('all');
  const [searchKw, setSearchKw] = useState('');

  const loadClusters = useCallback(async () => {
    if (!tradeDate && !liveMode) return;
    setLoading(true);
    try {
      const res = await api.getLadderClusters({
        tradeDate: tradeDate || undefined,
        live: liveMode,
        includeSt,
        lookbackLhbDays: 3,
      });
      setData(res);
    } catch (err) {
      console.error('Failed to load multidim ladder clusters', err);
    } finally {
      setLoading(false);
    }
  }, [tradeDate, liveMode, includeSt]);

  useEffect(() => {
    loadClusters();
  }, [loadClusters]);

  const kw = searchKw.trim().toLowerCase();

  const matchesSearch = (name: string, members: LadderClusterMember[]): boolean => {
    if (!kw) return true;
    if (name.toLowerCase().includes(kw)) return true;
    return members.some(
      (m) =>
        m.name.toLowerCase().includes(kw) ||
        m.ts_code.toLowerCase().includes(kw) ||
        (m.industry || '').toLowerCase().includes(kw) ||
        (m.reason || '').toLowerCase().includes(kw),
    );
  };

  const themeList = useMemo(
    () => (data?.theme_clusters || []).filter((c) => matchesSearch(c.name, c.members)),
    [data?.theme_clusters, kw],
  );
  const hmList = useMemo(
    () => (data?.hot_money_clusters || []).filter((c) => matchesSearch(c.name, c.members)),
    [data?.hot_money_clusters, kw],
  );
  const memeList = useMemo(
    () => (data?.name_meme_clusters || []).filter((c) => matchesSearch(c.name, c.members)),
    [data?.name_meme_clusters, kw],
  );
  const eventList = useMemo(
    () => (data?.event_clusters || []).filter((c) => matchesSearch(c.name, c.members)),
    [data?.event_clusters, kw],
  );
  const bridgeList = useMemo(
    () =>
      (data?.bridge_stocks || []).filter(
        (b) =>
          !kw ||
          b.name.toLowerCase().includes(kw) ||
          b.ts_code.toLowerCase().includes(kw) ||
          (b.memberships || []).some((m) => m.toLowerCase().includes(kw)),
      ),
    [data?.bridge_stocks, kw],
  );
  const lonerList = useMemo(
    () =>
      (data?.loner_stocks || []).filter(
        (b) =>
          !kw ||
          b.name.toLowerCase().includes(kw) ||
          b.ts_code.toLowerCase().includes(kw) ||
          (b.solo_hint || '').toLowerCase().includes(kw),
      ),
    [data?.loner_stocks, kw],
  );

  const openClusterMember = (member: LadderClusterMember, allMembers: LadderClusterMember[], title: string) => {
    const q: QueueItem[] = allMembers.map((m) => ({
      ts_code: m.ts_code,
      name: m.name,
      badge: `${m.lianban_days}B`,
    }));
    onPickStock(member.ts_code, q, title);
  };

  const renderMemberChip = (
    m: LadderClusterMember,
    allMembers: LadderClusterMember[],
    groupTitle: string,
    extraRight?: React.ReactNode,
  ) => {
    const isActive = activeStockCode === m.ts_code;
    const prof = data?.stock_profiles?.[m.ts_code];
    const tipParts = [
      `${m.name} (${m.ts_code}) · ${m.lianban_days}板 · ${m.industry || '--'}`,
      m.first_seal_hhmm ? `首封 ${m.first_seal_hhmm}` : '',
      m.seal_amount_wan ? `封单 ${fmtSealWan(m.seal_amount_wan)}` : '',
      m.reason ? `原因: ${m.reason}` : '',
      m.evidence ? `命中: ${m.evidence}` : '',
      prof?.memberships?.length ? `归属维度: ${prof.memberships.join(' | ')}` : '',
    ].filter(Boolean);

    return (
      <button
        key={`${groupTitle}-${m.ts_code}`}
        onClick={() => openClusterMember(m, allMembers, groupTitle)}
        title={tipParts.join('\n')}
        className={`inline-flex items-center gap-1.5 px-2 py-1 rounded-lg border text-xs transition ${
          isActive
            ? 'bg-cyan-500/20 border-cyan-400/70 text-cyan-100'
            : 'bg-terminal-bg/90 border-terminal-border/80 hover:border-amber-500/50 text-slate-200'
        }`}
      >
        <span className={`px-1 py-0.2 rounded border font-mono text-[10px] font-bold ${lbBadgeClass(m.lianban_days)}`}>
          {m.lianban_days}B
        </span>
        <span className="font-semibold">{m.name}</span>
        {m.is_20cm && (
          <span className="text-[9px] px-1 rounded bg-purple-500/20 text-purple-200 border border-purple-500/40 font-mono">
            20cm
          </span>
        )}
        {m.first_seal_hhmm && <span className="text-[10px] font-mono text-slate-500">{m.first_seal_hhmm}</span>}
        {extraRight}
      </button>
    );
  };

  if (loading && !data) {
    return (
      <div className="py-16 text-center text-xs text-slate-400 flex items-center justify-center gap-2">
        <RefreshCw className="w-4 h-4 animate-spin text-cyan-400" />
        正在从题材 / 游资席位 / 玄学字辈 / 公告事件 / 盘口联动五个维度聚类当日涨停梯队...
      </div>
    );
  }

  if (!data || data.total_zt === 0) {
    return <div className="py-12 text-center text-xs text-slate-500">当前交易日暂无可聚类的涨停数据</div>;
  }

  const sm = data.summary;
  const showAll = dimTab === 'all';

  return (
    <div className="space-y-3">
      {/* Top Dimension Switcher & Coverage Bar */}
      <div className="rounded-lg bg-terminal-bg/90 border border-terminal-border p-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-1.5">
          {(
            [
              ['all', `🌐 五维全景 (${data.total_zt}只)`],
              ['theme', `🎯 主线题材 (${sm.theme_cluster_count ?? 0})`],
              ['hot_money', `🐉 游资暗线 (${sm.hot_money_cluster_count ?? 0})`],
              ['name_meme', `🔮 玄学字辈 (${sm.name_meme_count ?? 0})`],
              ['event', `⚡ 事件/巨链 (${sm.event_cluster_count ?? 0})`],
              ['bridge', `🌉 桥梁/孤狼 (${sm.bridge_count ?? 0}/${sm.loner_count ?? 0})`],
            ] as const
          ).map(([k, lbl]) => (
            <button
              key={k}
              onClick={() => setDimTab(k)}
              className={`px-2.5 py-1 rounded-md border text-[11px] transition ${
                dimTab === k
                  ? 'bg-cyan-500/20 text-cyan-100 border-cyan-400/60 font-semibold'
                  : 'bg-terminal-surface text-slate-400 border-terminal-border hover:text-slate-200'
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2 top-1/2 -translate-y-1/2" />
            <input
              value={searchKw}
              onChange={(e) => setSearchKw(e.target.value)}
              placeholder="搜票名/游资/关键词"
              className="pl-7 pr-2 py-1 rounded-md bg-terminal-surface border border-terminal-border text-[11px] text-slate-200 w-36 focus:outline-none focus:border-cyan-500/60"
            />
          </div>
          <span className="text-[10px] font-mono text-slate-400 px-2 py-1 rounded bg-terminal-surface border border-terminal-border/70">
            归因覆盖 <b className="text-emerald-300">{sm.covered_rate_pct ?? 0}%</b> · {data.elapsed_ms}ms
          </span>
          <button
            onClick={loadClusters}
            disabled={loading}
            className="p-1.5 rounded bg-terminal-surface border border-terminal-border text-slate-400 hover:text-white"
            title="刷新五维聚类"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {/* 1. Cross-Dimension Bridge Stocks (Core Resonance Hubs) */}
      {(showAll || dimTab === 'bridge') && bridgeList.length > 0 && (
        <div className="rounded-xl bg-terminal-bg/60 border border-cyan-500/30 p-3 space-y-2">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <span className="text-xs font-bold text-cyan-200 flex items-center gap-1.5">
              <GitBranch className="w-4 h-4 text-cyan-400" />
              🌉 跨维共振桥梁股（同时命中多条主线 / 游资 / 玄学 / 事件的核心中枢，共 {bridgeList.length} 只）
            </span>
            <span className="text-[10px] text-slate-500">点击直达 K 线 · 梯队高低切的核心锚点</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2">
            {(showAll ? bridgeList.slice(0, 9) : bridgeList).map((b) => (
              <button
                key={`br-${b.ts_code}`}
                onClick={() => openClusterMember(b, bridgeList, `跨维桥梁股 · ${data.trade_date}`)}
                className={`text-left rounded-lg p-2 border transition space-y-1.5 ${
                  activeStockCode === b.ts_code
                    ? 'bg-cyan-500/18 border-cyan-400/70'
                    : 'bg-terminal-surface/90 border-terminal-border/80 hover:border-cyan-500/50'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className={`px-1.5 py-0.2 rounded border font-mono text-[10px] font-bold ${lbBadgeClass(b.lianban_days)}`}>
                      {b.lianban_days}B
                    </span>
                    <span className="font-bold text-xs text-slate-100 truncate">{b.name}</span>
                    <span className="font-mono text-[10px] text-slate-500">{b.ts_code.slice(0, 6)}</span>
                  </div>
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-cyan-500/20 text-cyan-200 border border-cyan-500/40 font-mono shrink-0">
                    {b.dim_count}维共振
                  </span>
                </div>
                <div className="flex flex-wrap gap-1">
                  {(b.memberships || []).map((tag, i) => (
                    <span
                      key={i}
                      className={`text-[10px] px-1.5 py-0.5 rounded border ${
                        tag.startsWith('🐉')
                          ? 'bg-rose-500/18 text-rose-200 border-rose-500/40'
                          : tag.startsWith('🔮')
                          ? 'bg-fuchsia-500/18 text-fuchsia-200 border-fuchsia-500/40'
                          : tag.startsWith('⚡')
                          ? 'bg-amber-500/15 text-amber-200 border-amber-500/35'
                          : 'bg-slate-800/80 text-slate-300 border-slate-700'
                      }`}
                    >
                      {tag}
                    </span>
                  ))}
                </div>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* 2. Dimension 1: Main Theme Echelons */}
      {(showAll || dimTab === 'theme') && themeList.length > 0 && (
        <div className="space-y-2">
          <div className="text-xs font-bold text-amber-200 flex items-center gap-1.5">
            <Layers className="w-4 h-4 text-amber-400" />
            🎯 维度一 · 主线题材 / 概念大梯队 ({themeList.length} 组)
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-2.5">
            {(showAll ? themeList.slice(0, 8) : themeList).map((cl) => (
              <div
                key={cl.id}
                className="rounded-xl bg-terminal-bg/70 border border-terminal-border p-3 space-y-2"
              >
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <div className="flex items-center gap-2 min-w-0">
                    <button
                      onClick={() => onOpenConcept?.(cl.name)}
                      className="font-bold text-sm text-amber-200 hover:text-amber-100 inline-flex items-center gap-1 truncate"
                      title="点击展开该概念全部成分股与历史表现"
                    >
                      {cl.name}
                      <ArrowUpRight className="w-3.5 h-3.5 text-amber-400/80" />
                    </button>
                    <span className="text-[11px] font-mono px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-200 border border-amber-500/35">
                      {cl.count}只
                    </span>
                    <span className="text-[10px] font-mono text-slate-400">{cl.tier_summary}</span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-red-500/15 text-red-200 border border-red-500/35 inline-flex items-center gap-0.5">
                      <Crown className="w-2.5 h-2.5 text-amber-300" />
                      {cl.dragon.name}({cl.dragon.lb}B)
                    </span>
                    {cl.echelon_gaps.map((g, i) => (
                      <span
                        key={i}
                        className="text-[10px] px-1.5 py-0.5 rounded bg-orange-500/15 text-orange-300 border border-orange-500/40"
                      >
                        ⚠️ {g}
                      </span>
                    ))}
                  </div>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {cl.members.map((m) => renderMemberChip(m, cl.members, `题材梯队 · ${cl.name}`))}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 3. Dimension 2: Hot-Money Seat Resonance & Seat Rotations */}
      {(showAll || dimTab === 'hot_money') && (hmList.length > 0 || (data.seat_rotations || []).length > 0) && (
        <div className="space-y-2">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <span className="text-xs font-bold text-rose-200 flex items-center gap-1.5">
              <Flame className="w-4 h-4 text-rose-400" />
              🐉 维度二 · 游资席位暗线共振（近 {data.lhb_window_dates?.length ?? 3} 日龙虎榜，已剔除 T王/拉萨/陆股通杂音）
            </span>
          </div>

          {/* Seat Rotations Banner ("腾笼换鸟") */}
          {(data.seat_rotations || []).length > 0 && (
            <div className="rounded-lg bg-rose-500/10 border border-rose-500/35 p-2.5 space-y-1.5">
              <div className="text-[11px] font-bold text-rose-200">🔄 当日游资「腾笼换鸟」调仓轨迹（砸旧买新涨停）</div>
              <div className="space-y-1">
                {data.seat_rotations.map((rot) => (
                  <div key={rot.hm_name} className="flex flex-wrap items-center gap-1.5 text-[11px]">
                    <span className="px-1.5 py-0.5 rounded bg-rose-500/25 text-rose-100 font-semibold border border-rose-400/50">
                      🐉 {rot.hm_name}
                    </span>
                    <span className="text-emerald-300 font-mono">
                      卖出: {rot.sold.map((s) => `${s.name}(${fmtWan(s.sell_wan)})`).join('、')}
                    </span>
                    <ArrowRight className="w-3.5 h-3.5 text-slate-400" />
                    <span className="text-red-300 font-mono">
                      打板买入:{' '}
                      {rot.bought_zt.map((b, i) => (
                        <button
                          key={b.ts_code}
                          onClick={() =>
                            onPickStock(
                              b.ts_code,
                              rot.bought_zt.map((x) => ({ ts_code: x.ts_code, name: x.name, badge: rot.hm_name })),
                              `游资调仓 · ${rot.hm_name}`,
                            )
                          }
                          className="underline hover:text-amber-200 mr-1.5"
                        >
                          {b.name}({fmtWan(b.buy_wan)}){i < rot.bought_zt.length - 1 ? '、' : ''}
                        </button>
                      ))}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-2.5">
            {hmList.map((cl) => {
              const isNamed = cl.seat_kind === '知名游资';
              return (
                <div
                  key={cl.id}
                  className={`rounded-xl border p-3 space-y-2 ${
                    isNamed
                      ? 'bg-rose-500/8 border-rose-500/35'
                      : 'bg-terminal-bg/70 border-terminal-border'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div className="flex items-center gap-1.5">
                      <span className={`font-bold text-xs ${isNamed ? 'text-rose-200' : 'text-slate-200'}`}>
                        {isNamed ? '🐉' : cl.seat_kind === '机构净买' ? '🏛️' : '🤖'} {cl.name}
                      </span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-terminal-bg border border-terminal-border text-slate-400">
                        {cl.seat_kind}
                      </span>
                      {cl.cross_industry && (
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/18 text-amber-200 border border-amber-500/40">
                          跨行业暗线
                        </span>
                      )}
                    </div>
                    <span className="text-[11px] font-mono text-rose-300">
                      {cl.count}只 · 合买 {fmtWan(cl.total_buy_wan)}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {cl.members.map((m) =>
                      renderMemberChip(
                        m,
                        cl.members,
                        `游资同席 · ${cl.name}`,
                        <span className="text-[10px] font-mono text-rose-300">
                          {fmtWan(m.hm_buy_wan)}
                          {!m.hm_is_today && m.hm_date ? `(${m.hm_date.slice(5)})` : ''}
                        </span>,
                      ),
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 4. Dimension 3 (Name/玄学 Memes) & Dimension 4 (Catalyst/Giant Events) */}
      {(showAll || dimTab === 'name_meme' || dimTab === 'event') && (memeList.length > 0 || eventList.length > 0) && (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          {/* Name / 玄学 Memes */}
          {(showAll || dimTab === 'name_meme') && (
            <div className={`${dimTab === 'name_meme' ? 'xl:col-span-12' : 'xl:col-span-5'} space-y-2`}>
              <div className="text-xs font-bold text-fuchsia-200 flex items-center gap-1.5">
                <Sparkles className="w-4 h-4 text-fuchsia-400" />
                🔮 维度三 · 玄学 / 名称关键字共现 ({memeList.length} 组)
              </div>
              {memeList.length === 0 ? (
                <div className="rounded-xl bg-terminal-bg/60 border border-terminal-border p-4 text-xs text-slate-500">
                  当日无明显双字/生肖/数字玄学共现集群
                </div>
              ) : (
                <div className="space-y-2">
                  {memeList.map((cl) => (
                    <div
                      key={cl.id}
                      className="rounded-xl bg-fuchsia-500/8 border border-fuchsia-500/35 p-3 space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <span className="font-bold text-xs text-fuchsia-200">🔮 {cl.name}</span>
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-terminal-bg text-fuchsia-300 border border-fuchsia-500/30">
                            {cl.meme_kind}
                          </span>
                        </div>
                        <span className="text-[10px] font-mono text-slate-400">
                          {cl.count}只 · 最高 {cl.max_lb}B
                        </span>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {cl.members.map((m) => renderMemberChip(m, cl.members, `玄学字辈 · ${cl.name}`))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Event / Giant Ecosystems */}
          {(showAll || dimTab === 'event') && (
            <div className={`${dimTab === 'event' ? 'xl:col-span-12' : 'xl:col-span-7'} space-y-2`}>
              <div className="text-xs font-bold text-emerald-200 flex items-center gap-1.5">
                <Zap className="w-4 h-4 text-emerald-400" />
                ⚡ 维度四 · 重大事件 / 巨链生态催化 ({eventList.length} 组 · 悬浮看公告/主因实证)
              </div>
              {eventList.length === 0 ? (
                <div className="rounded-xl bg-terminal-bg/60 border border-terminal-border p-4 text-xs text-slate-500">
                  当日无集中事件或巨链生态聚类
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                  {(showAll ? eventList.slice(0, 8) : eventList).map((cl) => (
                    <div
                      key={cl.id}
                      className="rounded-xl bg-terminal-bg/70 border border-emerald-500/30 p-2.5 space-y-1.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className="font-bold text-xs text-emerald-200 truncate">{cl.name}</span>
                          <span className="text-[10px] px-1.5 py-0.2 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/35 shrink-0">
                            {cl.event_category}
                          </span>
                        </div>
                        <span className="text-[10px] font-mono text-slate-400 shrink-0">{cl.count}只</span>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {cl.members.map((m) => renderMemberChip(m, cl.members, `事件催化 · ${cl.name}`))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* 5. Intraday Co-Moves & Solo Loner Boards */}
      {(showAll || dimTab === 'bridge') && ((data.intraday_co_moves || []).length > 0 || lonerList.length > 0) && (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          {(data.intraday_co_moves || []).length > 0 && (
            <div className="xl:col-span-7 rounded-xl bg-terminal-bg/65 border border-terminal-border p-3 space-y-2">
              <div className="text-xs font-bold text-sky-200 flex items-center gap-1.5">
                <Link2 className="w-4 h-4 text-sky-400" />
                🔗 盘口隐性联动（历史分时高相关 / 领涨滞后对，共 {data.intraday_co_moves.length} 对）
              </div>
              <div className="flex flex-wrap gap-1.5">
                {data.intraday_co_moves.slice(0, 12).map((p, idx) => (
                  <div
                    key={idx}
                    className={`inline-flex items-center gap-1.5 px-2 py-1 rounded-lg border text-[11px] ${
                      p.cross_industry
                        ? 'bg-sky-500/12 border-sky-500/40 text-sky-100'
                        : 'bg-terminal-surface border-terminal-border text-slate-300'
                    }`}
                  >
                    <button
                      onClick={() =>
                        onPickStock(
                          p.stock_a.ts_code,
                          [
                            { ts_code: p.stock_a.ts_code, name: p.stock_a.name, badge: `${p.stock_a.lb}B` },
                            { ts_code: p.stock_b.ts_code, name: p.stock_b.name, badge: `${p.stock_b.lb}B` },
                          ],
                          `盘口联动 · ${p.stock_a.name}↔${p.stock_b.name}`,
                        )
                      }
                      className="font-semibold hover:text-cyan-300"
                    >
                      {p.stock_a.name}({p.stock_a.lb}B)
                    </button>
                    <span className="text-slate-500">↔</span>
                    <button
                      onClick={() =>
                        onPickStock(
                          p.stock_b.ts_code,
                          [
                            { ts_code: p.stock_b.ts_code, name: p.stock_b.name, badge: `${p.stock_b.lb}B` },
                            { ts_code: p.stock_a.ts_code, name: p.stock_a.name, badge: `${p.stock_a.lb}B` },
                          ],
                          `盘口联动 · ${p.stock_a.name}↔${p.stock_b.name}`,
                        )
                      }
                      className="font-semibold hover:text-cyan-300"
                    >
                      {p.stock_b.name}({p.stock_b.lb}B)
                    </button>
                    <span className="text-[10px] font-mono text-sky-300">r={p.daily_corr}</span>
                    {p.cross_industry && <span className="text-[9px] text-amber-300">跨业</span>}
                  </div>
                ))}
              </div>
            </div>
          )}

          <div
            className={`${
              (data.intraday_co_moves || []).length > 0 ? 'xl:col-span-5' : 'xl:col-span-12'
            } rounded-xl bg-terminal-bg/65 border border-terminal-border p-3 space-y-2`}
          >
            <div className="text-xs font-bold text-slate-300">
              🐺 独立孤狼板 ({lonerList.length} 只 · 无多股共振，勿盲找跟风)
            </div>
            {lonerList.length === 0 ? (
              <div className="text-xs text-slate-500">当日所有涨停股均已归入至少一个多维集群！</div>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {lonerList.map((m) =>
                  renderMemberChip(
                    m,
                    lonerList,
                    `独立孤狼板 · ${data.trade_date}`,
                    <span className="text-[10px] text-slate-500 truncate max-w-[90px]">{m.solo_hint}</span>,
                  ),
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
