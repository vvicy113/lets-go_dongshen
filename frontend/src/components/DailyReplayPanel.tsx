import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Calendar,
  CandlestickChart,
  Eye,
  EyeOff,
  ExternalLink,
  Filter,
  Flame,
  Layers,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  TrendingUp,
} from 'lucide-react';
import { api } from '../api/client';
import type { QueueItem } from '../types/market';

interface DailyReplayPanelProps {
  onOpenDrawerAtDate: (
    tsCode: string,
    queue: QueueItem[],
    title: string,
    targetDate: string,
    forceSpoilerFree?: boolean,
  ) => void;
  onJumpDateTab: (targetDate: string, tab: 'overview' | 'special') => void;
}

interface BucketStats {
  count: number;
  valid: number;
  t1_open: number | null;
  t1_high: number | null;
  t1_low: number | null;
  t1_close: number | null;
  t2_close: number | null;
  t3_close: number | null;
  win_rate: number | null;
  surge5_rate: number | null;
  zt_rate: number | null;
  drop3_rate: number | null;
  red_cnt: number;
  surge5_cnt: number;
  zt_cnt: number;
  drop3_cnt: number;
}

interface ReplayItem {
  ts_code: string;
  name: string;
  kind: 'special' | 'normal';
  grade: string;
  score: number;
  subtype: string;
  doji_shape: string;
  pos_tag: string;
  shrink_pct: number;
  body_pct: number;
  pct_chg: number;
  close: number;
  amount_yi: number;
  last_zt_date: string;
  days_since_zt: number;
  zt_open_times: number;
  zt_quality_tag: string;
  zt_seal_retain_pct: number | null;
  industry: string;
  reason: string;
  in_top3_ind: boolean;
  hold_zt_open: boolean;
  board_type?: string;
  trigger_type?: string;
  trigger_label?: string;
  trigger_high_pct?: number | null;
  trigger_close_pct?: number | null;
  ref_only?: boolean;
  wave_num?: number;
  runup_60d?: number;
  wave_tag?: string;
  high_risk_pos?: boolean;
  micro_tag?: string;
  t1_open: number | null;
  t1_high: number | null;
  t1_low: number | null;
  t1_close: number | null;
  t1_intraday: number | null;
  t2_close: number | null;
  t3_close: number | null;
}

function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '—';
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`;
}

function heatCell(v: number | null | undefined): string {
  if (v === null || v === undefined) return 'text-slate-500';
  if (v >= 8) return 'text-white bg-red-600/80 font-bold';
  if (v >= 3) return 'text-red-100 bg-red-500/35 font-semibold';
  if (v > 0) return 'text-red-300 bg-red-500/15';
  if (v === 0) return 'text-slate-300';
  if (v <= -5) return 'text-white bg-emerald-600/75 font-bold';
  if (v <= -2) return 'text-emerald-100 bg-emerald-500/30 font-semibold';
  return 'text-emerald-300 bg-emerald-500/15';
}

function regimePill(reg: string): string {
  if (reg === '震荡') return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40';
  if (reg === '冰点') return 'bg-sky-500/15 text-sky-300 border-sky-500/40';
  return 'bg-red-500/15 text-red-300 border-red-500/40';
}

function ztBadge(tag: string): string {
  if (!tag || tag === '无数据/普通') return 'bg-slate-800/80 text-slate-400 border-slate-700';
  if (tag.includes('放量烂板')) return 'bg-red-500/20 text-red-300 border-red-500/45';
  if (tag.includes('健康换手') || tag.includes('巨单强封')) return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40';
  if (tag.includes('撤单') || tag.includes('弱封')) return 'bg-amber-500/15 text-amber-300 border-amber-500/40';
  return 'bg-slate-800 text-slate-300 border-slate-600';
}

const MiniStatsRow: React.FC<{ label: string; tag?: string; s: BucketStats }> = ({ label, tag, s }) => (
  <tr className="hover:bg-white/[0.03] border-b border-terminal-border/40 text-xs font-mono">
    <td className="py-1.5 px-2 font-sans text-slate-200 whitespace-nowrap">
      <span>{label}</span>
      {tag && <span className="ml-1.5 text-[10px] px-1 py-0.2 rounded bg-slate-800 text-slate-400">{tag}</span>}
    </td>
    <td className="py-1.5 px-2 text-right text-slate-400">{s.valid}</td>
    <td className={`py-1.5 px-2 text-right ${(s.t1_close ?? 0) >= 0 ? 'text-red-400 font-bold' : 'text-emerald-400 font-semibold'}`}>
      {fmtPct(s.t1_close)}
    </td>
    <td className="py-1.5 px-2 text-right text-red-300">{fmtPct(s.t1_high)}</td>
    <td className="py-1.5 px-2 text-right text-slate-200">{s.win_rate !== null ? `${s.win_rate}%` : '—'}</td>
    <td className="py-1.5 px-2 text-right text-amber-300">{s.surge5_rate !== null ? `${s.surge5_rate}%` : '—'}</td>
    <td className="py-1.5 px-2 text-right text-red-300">{s.zt_rate !== null ? `${s.zt_rate}%` : '—'}</td>
    <td className="py-1.5 px-2 text-right text-emerald-300">{s.drop3_rate !== null ? `${s.drop3_rate}%` : '—'}</td>
    <td className={`py-1.5 px-2 text-right ${(s.t2_close ?? 0) >= 0 ? 'text-red-300' : 'text-emerald-300'}`}>
      {fmtPct(s.t2_close)}
    </td>
  </tr>
);

export const DailyReplayPanel: React.FC<DailyReplayPanelProps> = ({ onOpenDrawerAtDate, onJumpDateTab }) => {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [selectedDate, setSelectedDate] = useState<string>('');
  const [dayDetail, setDayDetail] = useState<any>(null);
  const [dayLoading, setDayLoading] = useState<boolean>(false);

  // Controls
  const [startDate, setStartDate] = useState<'2025-10-01' | '2026-01-01' | '2026-08-01'>('2025-10-01');
  const [statTab, setStatTab] = useState<'grade' | 'source' | 'wave' | 'regime' | 'month' | 'pattern' | 'mainstream'>('grade');
  const [monthFilter, setMonthFilter] = useState<string>('all');
  const [regimeFilter, setRegimeFilter] = useState<string>('all');
  const [poolTab, setPoolTab] = useState<'special' | 'normal'>('special');
  const [blindMode, setBlindMode] = useState<boolean>(false);
  const [onlyTop3, setOnlyTop3] = useState<boolean>(false);
  const [excludeLan, setExcludeLan] = useState<boolean>(false);
  const [patternFilter, setPatternFilter] = useState<string>('all');
  const [sortKey, setSortKey] = useState<'t1_close' | 't1_high' | 'score' | 'shrink_pct'>('t1_close');

  const loadOverview = useCallback(
    async (refresh = false, sd = startDate) => {
      setLoading(true);
      try {
        const res = await api.getDailyReplayOverview(sd, refresh);
        setData(res);
        setMonthFilter('all');
        const list = res?.days || [];
        if (list.length > 0) {
          const firstWithT1 = list.find((d: any) => d.next_date) || list[0];
          setSelectedDate((prev) =>
            prev && list.some((x: any) => x.trade_date === prev) ? prev : firstWithT1.trade_date,
          );
        }
      } catch (e) {
        console.error('Failed to load daily replay overview', e);
      } finally {
        setLoading(false);
      }
    },
    [startDate],
  );

  useEffect(() => {
    loadOverview(false, startDate);
  }, [loadOverview, startDate]);

  useEffect(() => {
    if (!selectedDate) return;
    let alive = true;
    setDayLoading(true);
    api
      .getDailyReplayDay(selectedDate)
      .then((res) => {
        if (alive) setDayDetail(res);
      })
      .catch((e) => console.error('Failed to load day detail', e))
      .finally(() => {
        if (alive) setDayLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [selectedDate]);

  // Reset pattern sub-filter when switching Special <-> Normal
  useEffect(() => {
    setPatternFilter('all');
  }, [poolTab]);

  // If blind mode turned ON, avoid sorting by hidden T+1 outcome!
  useEffect(() => {
    if (blindMode && (sortKey === 't1_close' || sortKey === 't1_high')) {
      setSortKey('score');
    }
  }, [blindMode, sortKey]);

  const filteredDays = useMemo(() => {
    const all = data?.days || [];
    return all.filter((d: any) => {
      if (monthFilter !== 'all' && !d.trade_date.startsWith(monthFilter)) return false;
      if (regimeFilter !== 'all' && d.regime !== regimeFilter) return false;
      return true;
    });
  }, [data, monthFilter, regimeFilter]);

  const displayedItems: ReplayItem[] = useMemo(() => {
    if (!dayDetail) return [];
    const raw: ReplayItem[] = poolTab === 'special' ? dayDetail.special || [] : dayDetail.normal || [];
    const filtered = raw.filter((it) => {
      if (onlyTop3 && !it.in_top3_ind) return false;
      if (excludeLan && it.zt_quality_tag.includes('放量烂板')) return false;
      if (patternFilter !== 'all') {
        if (poolTab === 'normal' && it.subtype !== patternFilter) return false;
        if (poolTab === 'special' && it.doji_shape !== patternFilter) return false;
      }
      return true;
    });
    return [...filtered].sort((a, b) => {
      if (sortKey === 't1_close') return (b.t1_close ?? -999) - (a.t1_close ?? -999);
      if (sortKey === 't1_high') return (b.t1_high ?? -999) - (a.t1_high ?? -999);
      if (sortKey === 'shrink_pct') return a.shrink_pct - b.shrink_pct;
      return b.score - a.score;
    });
  }, [dayDetail, poolTab, onlyTop3, excludeLan, patternFilter, sortKey]);

  const activeQueue: QueueItem[] = useMemo(
    () =>
      displayedItems.map((it) => ({
        ts_code: it.ts_code,
        name: it.name,
        badge: it.kind === 'normal' ? `${it.grade}/${it.subtype}` : `${it.grade}级`,
      })),
    [displayedItems],
  );

  const months = useMemo(() => (data?.by_month || []).map((m: any) => m.month).reverse(), [data]);
  const daySummary = dayDetail?.summary;

  return (
    <div className="space-y-3">
      {/* Top Banner + Empirical Factor Matrix */}
      <div className="bg-terminal-surface border border-terminal-border rounded-xl p-3.5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-emerald-500/15 border border-emerald-500/40 flex items-center justify-center text-emerald-300">
              <ShieldCheck className="w-4 h-4" />
            </div>
            <div>
              <div className="flex items-center gap-2 flex-wrap">
                <h2 className="text-sm font-bold text-slate-100">
                  {startDate.slice(0, 7)} 起逐日无未来函数回测（{data?.evaluated_days ?? '—'} 个完整 T+1 交易日）
                </h2>
                <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/40 font-mono">
                  V3.2 实证评分 · ZERO LOOK-AHEAD
                </span>
              </div>
              <p className="text-[11px] text-slate-400">
                每日仅用截至 T 日收盘的历史 K 线与涨停数据扫描 Special / Normal，完全不引用后续数据；点击任意交易日即可跳转当日池子并检验次日（T+1）走势。
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1.5 flex-wrap">
            {([
              { id: '2025-10-01', lbl: '全量14月(25-10起)' },
              { id: '2026-01-01', lbl: '今年以来(26-01起)' },
              { id: '2026-08-01', lbl: '近5月(26-08起)' },
            ] as const).map((rng) => (
              <button
                key={rng.id}
                onClick={() => setStartDate(rng.id)}
                disabled={loading}
                className={`px-2 py-1.5 rounded-lg text-xs border transition ${
                  startDate === rng.id
                    ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45 font-bold'
                    : 'bg-slate-900 text-slate-400 border-slate-700 hover:text-slate-200'
                }`}
              >
                {rng.lbl}
              </button>
            ))}
            <button
              onClick={() => loadOverview(true, startDate)}
              disabled={loading}
              className="px-2.5 py-1.5 rounded-lg text-xs bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-600 flex items-center gap-1.5"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
              重算缓存
            </button>
          </div>
        </div>

        {/* Overall KPI Pair + Breakdown Switcher */}
        {data && (
          <>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              {[
                { key: 'special', title: 'Special 缩量十字星（全样本）', icon: Sparkles, cls: 'border-amber-500/35 bg-amber-500/5', s: data.overall.special },
                { key: 'normal', title: 'Normal 缩量回调（全样本）', icon: TrendingUp, cls: 'border-sky-500/35 bg-sky-500/5', s: data.overall.normal },
              ].map(({ key, title, icon: Icon, cls, s }) => (
                <div key={key} className={`rounded-lg border px-3 py-2 flex flex-wrap items-center justify-between gap-2 ${cls}`}>
                  <div className="flex items-center gap-2">
                    <Icon className="w-4 h-4 text-slate-200" />
                    <div>
                      <div className="text-xs font-bold text-slate-100">{title}</div>
                      <div className="text-[10px] text-slate-400 font-mono">{s.valid} 次信号 · 震荡市(40-75板)均收显著为正</div>
                    </div>
                  </div>
                  <div className="flex items-center gap-3 font-mono text-xs">
                    <div className="text-right">
                      <div className="text-[10px] text-slate-500">T+1均收</div>
                      <div className={`font-bold ${(s.t1_close ?? 0) >= 0 ? 'text-red-400' : 'text-emerald-400'}`}>{fmtPct(s.t1_close)}</div>
                    </div>
                    <div className="text-right">
                      <div className="text-[10px] text-slate-500">T+1均高</div>
                      <div className="font-bold text-red-300">{fmtPct(s.t1_high)}</div>
                    </div>
                    <div className="text-right">
                      <div className="text-[10px] text-slate-500">胜率</div>
                      <div className="text-slate-100">{s.win_rate}%</div>
                    </div>
                    <div className="text-right">
                      <div className="text-[10px] text-slate-500">冲≥5%</div>
                      <div className="text-amber-300">{s.surge5_rate}%</div>
                    </div>
                    <div className="text-right">
                      <div className="text-[10px] text-slate-500">涨停率</div>
                      <div className="text-red-300">{s.zt_rate}%</div>
                    </div>
                  </div>
                </div>
              ))}
            </div>

            {/* 4-Tab Breakdown Table */}
            <div className="rounded-lg border border-terminal-border/80 bg-terminal-bg/50 p-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                <div className="flex items-center gap-1.5 flex-wrap">
                  {[
                    { id: 'grade', label: '按 V3.3 分级 (S/A/B)' },
                    { id: 'source', label: '按触发源 (涨停/冲高9%+/炸板/20cm)' },
                    { id: 'wave', label: '按波段位置 (1/2/3波)' },
                    { id: 'regime', label: '按市场水位（核心）' },
                    { id: 'month', label: '按月份明细' },
                    { id: 'pattern', label: '按形态 / 缩量' },
                    { id: 'mainstream', label: '按主线Top3 / 封板基因' },
                  ].map((t) => (
                    <button
                      key={t.id}
                      onClick={() => setStatTab(t.id as any)}
                      className={`px-2.5 py-1 rounded-md text-xs border transition ${
                        statTab === t.id
                          ? 'bg-red-500/15 text-red-200 border-red-500/40 font-semibold'
                          : 'bg-slate-900/70 text-slate-400 border-slate-700 hover:text-slate-200'
                      }`}
                    >
                      {t.label}
                    </button>
                  ))}
                </div>
                <span className="text-[10px] text-slate-500">
                  全部统计均严格按 T 日收盘买入 → T+1 次日开/高/低/收测算
                </span>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full border-collapse">
                  <thead>
                    <tr className="text-[10px] text-slate-400 border-b border-terminal-border/70">
                      <th className="text-left py-1 px-2">分组维度</th>
                      <th className="text-right py-1 px-2">样本数</th>
                      <th className="text-right py-1 px-2">T+1均收</th>
                      <th className="text-right py-1 px-2">T+1均高</th>
                      <th className="text-right py-1 px-2">收红率</th>
                      <th className="text-right py-1 px-2">冲高≥5%</th>
                      <th className="text-right py-1 px-2">涨停率</th>
                      <th className="text-right py-1 px-2">大面≤-3%</th>
                      <th className="text-right py-1 px-2">T+2均收</th>
                    </tr>
                  </thead>
                  <tbody>
                    {statTab === 'grade' && (
                      <>
                        {(['S', 'A', 'B'] as const).map((g) => (
                          <MiniStatsRow
                            key={`sp-g-${g}`}
                            label={`Special · ${g} 级`}
                            tag={g === 'S' ? 'V3.2 精选' : ''}
                            s={data.by_grade.special[g]}
                          />
                        ))}
                        {(['S', 'A', 'B'] as const).map((g) => (
                          <MiniStatsRow
                            key={`nm-g-${g}`}
                            label={`Normal  · ${g} 级`}
                            tag={g === 'S' ? 'V3.2 精选' : ''}
                            s={data.by_grade.normal[g]}
                          />
                        ))}
                      </>
                    )}
                    {statTab === 'source' &&
                      (data.by_trigger_source || []).flatMap((src: any) => [
                        <MiniStatsRow
                          key={`sp-src-${src.key}`}
                          label={`Special · ${src.label}`}
                          tag={src.key === 'surge_main' ? '先手金矿' : src.key === 'ref_20cm' ? '仅参考' : ''}
                          s={src.special}
                        />,
                        <MiniStatsRow
                          key={`nm-src-${src.key}`}
                          label={`Normal  · ${src.label}`}
                          tag={src.key === 'surge_main' ? '趋势延续' : src.key === 'ref_20cm' ? '仅参考' : ''}
                          s={src.normal}
                        />,
                      ])}
                    {statTab === 'wave' && data.by_wave && (
                      <>
                        {(['首波低位', '二波突破', '二波箱体', '中高位', '三波频冲', '三波高位', '翻倍高位'] as const).map((wt) => (
                          <MiniStatsRow
                            key={`sp-w-${wt}`}
                            label={`Special · ${wt}`}
                            tag={wt === '首波低位' ? '加分' : wt === '翻倍高位' || wt === '三波高位' || wt === '三波频冲' ? '锁S' : ''}
                            s={data.by_wave.special[wt]}
                          />
                        ))}
                        {(['首波低位', '二波突破', '二波箱体', '中高位', '三波频冲', '三波高位', '翻倍高位'] as const).map((wt) => (
                          <MiniStatsRow
                            key={`nm-w-${wt}`}
                            label={`Normal  · ${wt}`}
                            tag={wt === '首波低位' ? '加分' : wt === '翻倍高位' || wt === '三波高位' || wt === '三波频冲' ? '锁S' : ''}
                            s={data.by_wave.normal[wt]}
                          />
                        ))}
                      </>
                    )}

                    {statTab === 'regime' &&
                      (data.by_regime || []).flatMap((r: any) => [
                        <MiniStatsRow key={`sp-${r.regime}`} label={`Special · ${r.label}`} tag={`${r.days}天`} s={r.special} />,
                        <MiniStatsRow key={`nm-${r.regime}`} label={`Normal  · ${r.label}`} tag={`${r.days}天`} s={r.normal} />,
                      ])}

                    {statTab === 'month' &&
                      (data.by_month || []).flatMap((m: any) => [
                        <MiniStatsRow key={`sp-${m.month}`} label={`Special · ${m.month}`} tag={`${m.days}天`} s={m.special} />,
                        <MiniStatsRow key={`nm-${m.month}`} label={`Normal  · ${m.month}`} tag={`${m.days}天`} s={m.normal} />,
                      ])}

                    {statTab === 'pattern' && (
                      <>
                        {(['N1', 'N2', 'N3', 'N4'] as const).map((st) => (
                          <MiniStatsRow
                            key={st}
                            label={`Normal ${st}`}
                            tag={st === 'N1' ? '唯一正收益' : st === 'N2' ? '涨停率最高' : ''}
                            s={data.by_subtype[st]}
                          />
                        ))}
                        {(['长上影试盘星', '长下影探底星', '标准小星线', '极致十字星'] as const).map((sh) => (
                          <MiniStatsRow
                            key={sh}
                            label={`Special · ${sh}`}
                            tag={sh === '长上影试盘星' ? '胜率最高' : ''}
                            s={data.by_doji[sh]}
                          />
                        ))}
                        {(data.by_shrink || []).map((b: any) => (
                          <MiniStatsRow key={b.label} label={`Special 缩量 ${b.label}`} s={b.stats} />
                        ))}
                      </>
                    )}

                    {statTab === 'mainstream' && (
                      <>
                        <MiniStatsRow label="Normal · 近3日主线 Top3 行业" tag="显著正Alpha" s={data.by_mainstream.normal_top3} />
                        <MiniStatsRow label="Normal · 非主线行业" s={data.by_mainstream.normal_non_top3} />
                        <MiniStatsRow label="Special · 近3日主线 Top3 行业" s={data.by_mainstream.special_top3} />
                        <MiniStatsRow label="Special · 非主线行业" s={data.by_mainstream.special_non_top3} />
                        {(['健康换手', '撤单漏单', '弱封', '放量烂板'] as const).map((q) => (
                          <MiniStatsRow
                            key={`sq-${q}`}
                            label={`Special [${q}] (11/15起)`}
                            tag={q === '放量烂板' ? '绝对毒药' : ''}
                            s={data.by_quality.special[q]}
                          />
                        ))}
                        {(['健康换手', '撤单漏单', '弱封', '放量烂板'] as const).map((q) => (
                          <MiniStatsRow
                            key={`nq-${q}`}
                            label={`Normal  [${q}] (11/15起)`}
                            tag={q === '放量烂板' ? '绝对毒药' : ''}
                            s={data.by_quality.normal[q]}
                          />
                        ))}
                      </>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </>
        )}
      </div>

      {/* Master-Detail: Daily Calendar List (Left) + Selected Day Special & Normal Drilldown (Right) */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
        {/* Left: 98-Day Clickable Calendar Table */}
        <div className="xl:col-span-5 bg-terminal-surface border border-terminal-border rounded-xl p-2.5 flex flex-col">
          <div className="flex flex-wrap items-center justify-between gap-1.5 pb-2 border-b border-terminal-border/60">
            <div className="flex items-center gap-1.5 text-xs font-bold text-slate-200">
              <Calendar className="w-3.5 h-3.5 text-red-400" />
              每日列表（点击任意日期跳转）
            </div>
            <div className="flex items-center gap-1 flex-wrap">
              <button
                onClick={() => setMonthFilter('all')}
                className={`px-1.5 py-0.5 rounded text-[10px] border ${
                  monthFilter === 'all' ? 'bg-slate-200 text-slate-900 border-slate-200 font-bold' : 'bg-slate-900 text-slate-400 border-slate-700'
                }`}
              >
                全部
              </button>
              {months.map((m: string) => (
                <button
                  key={m}
                  onClick={() => setMonthFilter(m)}
                  className={`px-1.5 py-0.5 rounded text-[10px] font-mono border ${
                    monthFilter === m ? 'bg-slate-200 text-slate-900 border-slate-200 font-bold' : 'bg-slate-900 text-slate-400 border-slate-700'
                  }`}
                >
                  {m.slice(2)}
                </button>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-1.5 py-1.5 border-b border-terminal-border/50 text-[10px]">
            <Filter className="w-3 h-3 text-slate-500" />
            <span className="text-slate-500">水位:</span>
            {[
              { id: 'all', lbl: '全部' },
              { id: '震荡', lbl: '震荡甜点(40-75)' },
              { id: '冰点', lbl: '冰点(<40)' },
              { id: '高潮', lbl: '高潮(>75)' },
            ].map((rf) => (
              <button
                key={rf.id}
                onClick={() => setRegimeFilter(rf.id)}
                className={`px-1.5 py-0.5 rounded border ${
                  regimeFilter === rf.id ? 'bg-red-500/20 text-red-200 border-red-500/40' : 'bg-slate-900 text-slate-400 border-slate-700'
                }`}
              >
                {rf.lbl}
              </button>
            ))}
          </div>

          <div className="mt-1.5 overflow-y-auto max-h-[72vh]">
            <table className="w-full text-[11px] border-collapse">
              <thead className="sticky top-0 bg-terminal-surface z-10">
                <tr className="text-[10px] text-slate-400 border-b border-terminal-border/70">
                  <th className="text-left py-1.5 px-1.5">T日 (水位)</th>
                  <th className="text-right py-1.5 px-1.5">Special (T+1均收)</th>
                  <th className="text-right py-1.5 px-1.5">Normal (T+1均收)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-terminal-border/35">
                {filteredDays.map((d: any) => {
                  const active = d.trade_date === selectedDate;
                  return (
                    <tr
                      key={d.trade_date}
                      onClick={() => setSelectedDate(d.trade_date)}
                      className={`cursor-pointer transition ${
                        active ? 'bg-red-500/15 ring-1 ring-inset ring-red-500/40' : 'hover:bg-white/[0.03]'
                      }`}
                    >
                      <td className="py-1.5 px-1.5 whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span className={`font-mono font-bold ${active ? 'text-red-200' : 'text-slate-100'}`}>
                            {d.trade_date.slice(2)}
                          </span>
                          <span className={`text-[9px] px-1 rounded border ${regimePill(d.regime)}`}>
                            {d.regime}·{d.zt_cnt}板
                          </span>
                        </div>
                        <div className="text-[9px] text-slate-500 truncate max-w-[140px]">
                          {(d.top3_industries || []).slice(0, 2).join(' / ') || `高${d.max_lb}B`}
                        </div>
                      </td>
                      <td className="py-1.5 px-1.5 text-right font-mono whitespace-nowrap">
                        <div className="flex items-center justify-end gap-1.5">
                          <span className="text-[10px] text-slate-400">{d.special.count}只</span>
                          <span className={`px-1 rounded ${heatCell(d.special.t1_close)}`}>
                            {d.next_date ? fmtPct(d.special.t1_close) : '待T+1'}
                          </span>
                        </div>
                        {d.special.best && (
                          <div className="text-[9px] text-slate-500">
                            {d.special.best.name} {fmtPct(d.special.best.t1_close, 1)}
                          </div>
                        )}
                      </td>
                      <td className="py-1.5 px-1.5 text-right font-mono whitespace-nowrap">
                        <div className="flex items-center justify-end gap-1.5">
                          <span className="text-[10px] text-slate-400">{d.normal.count}只</span>
                          <span className={`px-1 rounded ${heatCell(d.normal.t1_close)}`}>
                            {d.next_date ? fmtPct(d.normal.t1_close) : '待T+1'}
                          </span>
                        </div>
                        {d.normal.best && (
                          <div className="text-[9px] text-slate-500">
                            {d.normal.best.name} {fmtPct(d.normal.best.t1_close, 1)}
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        {/* Right: Selected Day Special & Normal Point-in-Time Viewer + T+1 Reveal */}
        <div className="xl:col-span-7 bg-terminal-surface border border-terminal-border rounded-xl p-3 space-y-2.5 flex flex-col">
          {!daySummary || dayLoading ? (
            <div className="py-16 text-center text-xs text-slate-400">
              {dayLoading ? `正在加载 ${selectedDate} 当日点时数据...` : '请从左侧选择任意交易日'}
            </div>
          ) : (
            <>
              {/* Day Header + Direct Page Jump + Blind-Test Toggle */}
              <div className="flex flex-wrap items-start justify-between gap-2 pb-2 border-b border-terminal-border/60">
                <div>
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-mono text-sm font-bold text-slate-100">{daySummary.trade_date}</span>
                    {daySummary.next_date ? (
                      <span className="font-mono text-xs text-slate-400">→ 次日 {daySummary.next_date}</span>
                    ) : (
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-200 border border-amber-500/40">
                        最新交易日 · 等待 T+1 开盘
                      </span>
                    )}
                    <span className={`text-[10px] px-1.5 py-0.5 rounded border ${regimePill(daySummary.regime)}`}>
                      {daySummary.regime} · 涨停 {daySummary.zt_cnt} / 炸板 {daySummary.bk_cnt} / 跌停 {daySummary.dt_cnt} · 最高 {daySummary.max_lb}B
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400 mt-1 flex items-center gap-1.5 flex-wrap">
                    <Flame className="w-3 h-3 text-orange-400" />
                    <span>截至当日近 3 日主线 Top3：</span>
                    {(daySummary.top3_industries || []).map((ind: string) => (
                      <span key={ind} className="px-1.5 py-0.2 rounded bg-orange-500/15 text-orange-200 border border-orange-500/35 text-[10px]">
                        {ind}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="flex items-center gap-1.5 flex-wrap">
                  <button
                    onClick={() => setBlindMode((v) => !v)}
                    className={`px-2 py-1 rounded-lg text-xs border flex items-center gap-1 transition ${
                      blindMode
                        ? 'bg-amber-500/20 text-amber-200 border-amber-500/45 font-bold'
                        : 'bg-slate-800 text-slate-300 border-slate-600 hover:bg-slate-700'
                    }`}
                    title="开启后隐藏 T+1 次日涨跌，只看 T 日数据做盲测选股，选完再一键揭晓！"
                  >
                    {blindMode ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                    {blindMode ? '盲测中（点此揭晓T+1）' : '防剧透盲测'}
                  </button>
                  <button
                    onClick={() => onJumpDateTab(daySummary.trade_date, 'overview')}
                    className="px-2 py-1 rounded-lg text-xs bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-600 flex items-center gap-1"
                    title="切换到该日的每日复盘全景"
                  >
                    <ExternalLink className="w-3 h-3" />
                    当日复盘
                  </button>
                  <button
                    onClick={() => onJumpDateTab(daySummary.trade_date, 'special')}
                    className="px-2 py-1 rounded-lg text-xs bg-red-500/15 hover:bg-red-500/25 text-red-200 border border-red-500/40 flex items-center gap-1"
                    title="切换到该日的形态猎手页面"
                  >
                    <Layers className="w-3 h-3" />
                    形态猎手
                  </button>
                </div>
              </div>

              {/* Pool Tabs (Special vs Normal) + Quick Filters */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <button
                    onClick={() => setPoolTab('special')}
                    className={`px-3 py-1.5 rounded-lg text-xs font-bold border transition flex items-center gap-1.5 ${
                      poolTab === 'special'
                        ? 'bg-amber-500/20 text-amber-200 border-amber-500/45'
                        : 'bg-slate-900 text-slate-400 border-slate-700 hover:text-slate-200'
                    }`}
                  >
                    <Sparkles className="w-3.5 h-3.5" />
                    Special ({daySummary.special.count})
                    {!blindMode && daySummary.next_date && (
                      <span className="font-mono text-[11px]">{fmtPct(daySummary.special.t1_close)}</span>
                    )}
                  </button>
                  <button
                    onClick={() => setPoolTab('normal')}
                    className={`px-3 py-1.5 rounded-lg text-xs font-bold border transition flex items-center gap-1.5 ${
                      poolTab === 'normal'
                        ? 'bg-sky-500/20 text-sky-200 border-sky-500/45'
                        : 'bg-slate-900 text-slate-400 border-slate-700 hover:text-slate-200'
                    }`}
                  >
                    <TrendingUp className="w-3.5 h-3.5" />
                    Normal ({daySummary.normal.count})
                    {!blindMode && daySummary.next_date && (
                      <span className="font-mono text-[11px]">{fmtPct(daySummary.normal.t1_close)}</span>
                    )}
                  </button>
                </div>

                <div className="flex items-center gap-1.5 flex-wrap text-[11px]">
                  <button
                    onClick={() => setOnlyTop3((v) => !v)}
                    className={`px-2 py-1 rounded border ${
                      onlyTop3 ? 'bg-orange-500/20 text-orange-200 border-orange-500/40' : 'bg-slate-900 text-slate-400 border-slate-700'
                    }`}
                  >
                    仅主线Top3
                  </button>
                  <button
                    onClick={() => setExcludeLan((v) => !v)}
                    className={`px-2 py-1 rounded border ${
                      excludeLan ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/40' : 'bg-slate-900 text-slate-400 border-slate-700'
                    }`}
                  >
                    排放量烂板
                  </button>
                  {poolTab === 'normal' ? (
                    <button
                      onClick={() => setPatternFilter((p) => (p === 'N1' ? 'all' : 'N1'))}
                      className={`px-2 py-1 rounded border ${
                        patternFilter === 'N1' ? 'bg-sky-500/20 text-sky-200 border-sky-500/40' : 'bg-slate-900 text-slate-400 border-slate-700'
                      }`}
                    >
                      仅N1首阴
                    </button>
                  ) : (
                    <button
                      onClick={() => setPatternFilter((p) => (p === '长上影试盘星' ? 'all' : '长上影试盘星'))}
                      className={`px-2 py-1 rounded border ${
                        patternFilter === '长上影试盘星' ? 'bg-amber-500/20 text-amber-200 border-amber-500/40' : 'bg-slate-900 text-slate-400 border-slate-700'
                      }`}
                    >
                      仅长上影试盘星
                    </button>
                  )}

                  <select
                    value={sortKey}
                    onChange={(e) => setSortKey(e.target.value as any)}
                    className="bg-slate-900 border border-slate-700 rounded px-1.5 py-1 text-[11px] text-slate-200"
                  >
                    {!blindMode && <option value="t1_close">按 T+1收盘</option>}
                    {!blindMode && <option value="t1_high">按 T+1最高</option>}
                    <option value="score">按 T日系统分</option>
                    <option value="shrink_pct">按 缩量%低→高</option>
                  </select>
                </div>
              </div>

              {/* Candidate Table */}
              <div className="overflow-x-auto overflow-y-auto max-h-[62vh]">
                <table className="w-full text-xs border-collapse">
                  <thead className="sticky top-0 bg-terminal-surface z-10">
                    <tr className="text-[10px] text-slate-400 border-b border-terminal-border/70">
                      <th className="text-left py-1.5 px-2">标的 / 行业</th>
                      <th className="text-left py-1.5 px-1.5">T日形态 & 缩量</th>
                      <th className="text-left py-1.5 px-1.5">前涨停基因</th>
                      <th className="text-right py-1.5 px-1.5">T日收</th>
                      <th className="text-right py-1.5 px-1.5">T+1开</th>
                      <th className="text-right py-1.5 px-1.5">T+1高</th>
                      <th className="text-right py-1.5 px-1.5">T+1收</th>
                      <th className="text-right py-1.5 px-1.5">T+2</th>
                      <th className="text-right py-1.5 px-2">看图验证</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-terminal-border/35">
                    {displayedItems.length === 0 && (
                      <tr>
                        <td colSpan={9} className="py-10 text-center text-slate-500">
                          当前筛选条件下无匹配标的
                        </td>
                      </tr>
                    )}
                    {displayedItems.map((it) => (
                      <tr key={`${it.kind}-${it.ts_code}`} className="hover:bg-white/[0.03] transition">
                        <td className="py-1.5 px-2 whitespace-nowrap">
                          <button
                            onClick={() =>
                              onOpenDrawerAtDate(
                                it.ts_code,
                                activeQueue,
                                `${daySummary.trade_date} ${poolTab.toUpperCase()}`,
                                daySummary.trade_date,
                                blindMode,
                              )
                            }
                            className="text-left group"
                          >
                            <div className="font-bold text-slate-100 group-hover:text-red-300 flex items-center gap-1">
                              {it.name}
                              <span className="text-[9px] px-1 rounded bg-slate-800 text-amber-300 border border-slate-600 font-mono">
                                {it.grade}
                                {it.subtype ? `/${it.subtype}` : ''}
                              </span>
                              {it.in_top3_ind && (
                                <span className="text-[9px] px-1 rounded bg-orange-500/20 text-orange-300 border border-orange-500/40">
                                  主线
                                </span>
                              )}
                              {it.trigger_type === 'surge' && (
                                <span className="text-[9px] px-1 rounded bg-cyan-500/20 text-cyan-200 border border-cyan-500/45">
                                  {it.ref_only ? '20cm冲17%+' : '冲高9%+'}
                                </span>
                              )}
                              {it.trigger_type === 'broken' && (
                                <span className="text-[9px] px-1 rounded bg-purple-500/20 text-purple-200 border border-purple-500/45">
                                  {it.ref_only ? '20cm炸板' : '炸板'}
                                </span>
                              )}
                              {it.ref_only && (!it.trigger_type || it.trigger_type === 'zt') && (
                                <span className="text-[9px] px-1 rounded bg-slate-800 text-sky-300 border border-sky-500/40">
                                  20cm参考
                                </span>
                              )}
                              {it.wave_tag && (
                                <span
                                  className={`text-[9px] px-1 rounded border ${
                                    it.high_risk_pos
                                      ? 'bg-red-500/20 text-red-200 border-red-500/45'
                                      : it.wave_tag === '首波低位'
                                      ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                                      : 'bg-slate-800 text-slate-300 border-slate-600'
                                  }`}
                                >
                                  {it.wave_tag}
                                </span>
                              )}
                              {it.micro_tag && it.micro_tag !== '均衡换手' && (
                                <span
                                  className={`text-[9px] px-1 rounded border ${
                                    it.micro_tag === '早盘洗筹'
                                      ? 'bg-teal-500/18 text-teal-200 border-teal-500/40'
                                      : it.micro_tag === '钓鱼线警报'
                                      ? 'bg-rose-500/20 text-rose-200 border-rose-500/45'
                                      : 'bg-orange-500/15 text-orange-200 border-orange-500/40'
                                  }`}
                                >
                                  {it.micro_tag}
                                </span>
                              )}
                            </div>
                            <div className="text-[10px] text-slate-500 font-mono truncate max-w-[170px]" title={it.reason}>
                              {it.ts_code.slice(0, 6)} · {it.industry} {it.reason ? `· ${it.reason}` : ''}
                            </div>
                          </button>
                        </td>
                        <td className="py-1.5 px-1.5 whitespace-nowrap">
                          <div className="text-[11px] text-slate-200">
                            {it.kind === 'special' ? it.doji_shape : it.pos_tag}
                          </div>
                          <div className="text-[10px] font-mono text-slate-400">
                            缩{it.shrink_pct}% · 分{it.score} · {it.days_since_zt}d前板
                          </div>
                        </td>
                        <td className="py-1.5 px-1.5 whitespace-nowrap">
                          <span className={`text-[10px] px-1.5 py-0.5 rounded border ${ztBadge(it.zt_quality_tag)}`}>
                            {it.zt_quality_tag}
                          </span>
                          <div className="text-[10px] font-mono text-slate-500 mt-0.5">
                            炸{it.zt_open_times}次{it.zt_seal_retain_pct !== null ? ` · 留${it.zt_seal_retain_pct}%` : ''}
                          </div>
                        </td>
                        <td className="py-1.5 px-1.5 text-right font-mono whitespace-nowrap">
                          <div className="text-slate-200">{it.close.toFixed(2)}</div>
                          <div className={`text-[10px] ${it.pct_chg >= 0 ? 'text-red-300' : 'text-emerald-300'}`}>
                            {fmtPct(it.pct_chg)}
                          </div>
                        </td>
                        <td className={`py-1.5 px-1.5 text-right font-mono whitespace-nowrap ${blindMode ? 'text-slate-600' : heatCell(it.t1_open)}`}>
                          {blindMode ? '•••' : fmtPct(it.t1_open)}
                        </td>
                        <td className={`py-1.5 px-1.5 text-right font-mono whitespace-nowrap ${blindMode ? 'text-slate-600' : heatCell(it.t1_high)}`}>
                          {blindMode ? '•••' : fmtPct(it.t1_high)}
                        </td>
                        <td className={`py-1.5 px-1.5 text-right font-mono whitespace-nowrap ${blindMode ? 'text-slate-600' : heatCell(it.t1_close)}`}>
                          {blindMode ? '•••' : fmtPct(it.t1_close)}
                        </td>
                        <td className={`py-1.5 px-1.5 text-right font-mono whitespace-nowrap ${blindMode ? 'text-slate-600' : heatCell(it.t2_close)}`}>
                          {blindMode ? '•••' : fmtPct(it.t2_close)}
                        </td>
                        <td className="py-1.5 px-2 text-right whitespace-nowrap">
                          <div className="flex items-center justify-end gap-1">
                            <button
                              onClick={() =>
                                onOpenDrawerAtDate(
                                  it.ts_code,
                                  activeQueue,
                                  `${daySummary.trade_date} ${poolTab.toUpperCase()}`,
                                  daySummary.trade_date,
                                  blindMode,
                                )
                              }
                              className="px-1.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-600 text-[10px] inline-flex items-center gap-0.5"
                              title={blindMode ? '以 T 日防剧透视角查看 K 线与分时' : '查看 T 日 K 线与分时'}
                            >
                              <CandlestickChart className="w-3 h-3" />
                              T日
                            </button>
                            {!blindMode && daySummary.next_date && (
                              <button
                                onClick={() =>
                                  onOpenDrawerAtDate(
                                    it.ts_code,
                                    activeQueue,
                                    `${daySummary.next_date} 次日(T+1)走势验证`,
                                    daySummary.next_date,
                                    false,
                                  )
                                }
                                className="px-1.5 py-1 rounded bg-red-500/15 hover:bg-red-500/25 text-red-200 border border-red-500/40 text-[10px]"
                                title={`直接打开次日 ${daySummary.next_date} 分时与 K 线`}
                              >
                                T+1图
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
