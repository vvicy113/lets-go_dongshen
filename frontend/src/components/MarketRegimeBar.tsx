import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Flame,
  Radio,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  TrendingDown,
  TrendingUp,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import type { MarketRegimeResponse, RegimeBriefResponse } from '../types/market';
import { fmtPct, pctColorClass } from '../utils/format';

interface MarketRegimeBarProps {
  tradeDate: string;
  isLive?: boolean;
  compact?: boolean;
  onOpenStock?: (tsCode: string, name?: string) => void;
}

const PHASE_STYLES: Record<string, { border: string; bg: string; badge: string; bar: string }> = {
  ice: {
    border: 'border-cyan-500/45',
    bg: 'bg-cyan-500/8',
    badge: 'bg-cyan-500/20 text-cyan-200 border-cyan-500/50',
    bar: 'bg-cyan-400',
  },
  repair: {
    border: 'border-emerald-500/45',
    bg: 'bg-emerald-500/8',
    badge: 'bg-emerald-500/20 text-emerald-200 border-emerald-500/50',
    bar: 'bg-emerald-400',
  },
  ferment: {
    border: 'border-red-500/45',
    bg: 'bg-red-500/8',
    badge: 'bg-red-500/20 text-red-200 border-red-500/50',
    bar: 'bg-red-400',
  },
  climax: {
    border: 'border-amber-500/50',
    bg: 'bg-amber-500/10',
    badge: 'bg-amber-500/20 text-amber-200 border-amber-500/50',
    bar: 'bg-amber-400',
  },
  divergence: {
    border: 'border-orange-500/45',
    bg: 'bg-orange-500/8',
    badge: 'bg-orange-500/20 text-orange-200 border-orange-500/50',
    bar: 'bg-orange-400',
  },
  ebb: {
    border: 'border-rose-500/50',
    bg: 'bg-rose-500/10',
    badge: 'bg-rose-500/25 text-rose-200 border-rose-500/55',
    bar: 'bg-rose-500',
  },
};

const CHECKPOINTS = [
  { id: 'instant', label: '即时解读' },
  { id: 'auction', label: '09:26 竞价' },
  { id: 'morning', label: '10:00 早盘' },
  { id: 'noon', label: '11:30 午盘' },
  { id: 'tail', label: '14:00 尾盘' },
  { id: 'post_close', label: '18:00 盘后+龙虎榜' },
];

export const MarketRegimeBar: React.FC<MarketRegimeBarProps> = ({
  tradeDate,
  isLive,
  compact = false,
  onOpenStock,
}) => {
  const [data, setData] = useState<MarketRegimeResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [expanded, setExpanded] = useState(!compact);
  const [briefOpen, setBriefOpen] = useState(false);
  const [briefLoading, setBriefLoading] = useState(false);
  const [checkpoint, setCheckpoint] = useState<string>('instant');
  const [brief, setBrief] = useState<RegimeBriefResponse | null>(null);
  const [briefErr, setBriefErr] = useState('');

  const loadRegime = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getRegimeLive(tradeDate || undefined, isLive);
      setData(res);
    } catch {
      // keep previous snapshot
    } finally {
      setLoading(false);
    }
  }, [tradeDate, isLive]);

  useEffect(() => {
    loadRegime();
  }, [loadRegime]);

  // Auto-refresh every 15s during live trading session
  useEffect(() => {
    if (!data?.is_live || data.session_phase !== 'trading') return;
    const t = setInterval(loadRegime, 15000);
    return () => clearInterval(t);
  }, [data?.is_live, data?.session_phase, loadRegime]);

  const handleGenerateBrief = async (cp = checkpoint) => {
    setCheckpoint(cp);
    setBriefOpen(true);
    setBriefLoading(true);
    setBriefErr('');
    try {
      const res = await api.generateRegimeBrief({
        trade_date: tradeDate || undefined,
        checkpoint: cp,
        use_llm: true,
      });
      setBrief(res);
    } catch (e: any) {
      setBriefErr(e?.message || '生成简报失败');
    } finally {
      setBriefLoading(false);
    }
  };

  if (!data) {
    return (
      <div className="rounded-xl bg-terminal-surface border border-terminal-border px-3.5 py-2.5 text-xs text-slate-400 flex items-center gap-2">
        <Activity className="w-4 h-4 text-cyan-400 animate-pulse" />
        正在加载实时盘面与短线情绪周期引擎...
      </div>
    );
  }

  const reg = data.regime;
  const m = data.metrics;
  const mf = data.moneyflow;
  const st = PHASE_STYLES[reg.phase] || PHASE_STYLES.divergence;

  return (
    <div className={`rounded-xl bg-terminal-surface border ${st.border} overflow-hidden`}>
      {/* Primary Regime Header Strip */}
      <div className={`px-3.5 py-2.5 ${st.bg} flex flex-wrap items-center justify-between gap-2.5`}>
        <div className="flex items-center gap-2.5 flex-wrap min-w-0">
          <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-bold border ${st.badge}`}>
            {data.is_live && <Radio className="w-3.5 h-3.5 animate-pulse" />}
            {reg.badge}
            <span className="font-mono text-[11px] opacity-90">{reg.score.toFixed(0)}分</span>
            {reg.score_delta !== null && (
              <span className={`font-mono text-[10px] ${reg.score_delta >= 0 ? 'text-red-300' : 'text-emerald-300'}`}>
                ({reg.score_delta >= 0 ? '+' : ''}
                {reg.score_delta.toFixed(0)})
              </span>
            )}
          </span>

          {/* Temperature Progress Bar */}
          <div className="hidden sm:flex items-center gap-1.5">
            <div className="w-20 h-2 rounded-full bg-terminal-bg border border-terminal-border overflow-hidden">
              <div className={`h-full ${st.bar} transition-all`} style={{ width: `${Math.min(100, Math.max(4, reg.score))}%` }} />
            </div>
          </div>

          {/* Position Cap Pill */}
          <span
            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-mono border ${
              reg.max_total_pct <= 30
                ? 'bg-rose-500/20 text-rose-200 border-rose-500/45 font-semibold'
                : 'bg-terminal-bg/90 text-slate-200 border-terminal-border'
            }`}
          >
            <ShieldAlert className="w-3 h-3 text-amber-400" />
            仓位上限 总≤{reg.max_total_pct}% · 单≤{reg.max_single_pct}%
          </span>

          {/* Style Diagnosis Pills */}
          <div className="flex items-center gap-1.5 flex-wrap">
            {reg.style_tags.map((tag, i) => (
              <span
                key={i}
                className="px-2 py-0.5 rounded bg-terminal-bg/85 border border-terminal-border/80 text-[11px] text-slate-200"
              >
                {tag}
              </span>
            ))}
          </div>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          <span className="text-[10px] font-mono text-slate-400 hidden xl:inline">
            {data.trade_date} {data.is_live ? `LIVE ${data.snap_time}` : '盘后归档'}
          </span>
          <button
            onClick={() => handleGenerateBrief(data.is_live ? 'instant' : 'post_close')}
            className="px-2.5 py-1 rounded-lg bg-indigo-500/20 hover:bg-indigo-500/30 text-indigo-200 border border-indigo-500/45 text-xs font-semibold inline-flex items-center gap-1 transition"
            title="调用 DeepSeek 基于当前真实量化快照生成零幻觉盘面简报"
          >
            <Sparkles className="w-3.5 h-3.5 text-amber-300" />
            AI 盘面简报
          </button>
          <button
            onClick={loadRegime}
            disabled={loading}
            className="p-1.5 rounded-lg bg-terminal-bg border border-terminal-border text-slate-300 hover:text-white disabled:opacity-40"
            title="刷新实时盘面与周期判定"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
          <button
            onClick={() => setExpanded((v) => !v)}
            className="p-1.5 rounded-lg bg-terminal-bg border border-terminal-border text-slate-300 hover:text-white"
            title={expanded ? '收起资金与接力细节' : '展开砸盘元凶、避险流向与昨涨停承接'}
          >
            {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>

      {/* Action Stance Strip */}
      <div className="px-3.5 py-1.5 bg-terminal-bg/70 border-t border-terminal-border/60 flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="text-slate-300">
          <b className="text-amber-300 mr-1.5">周期指令:</b>
          {reg.action_stance}
        </span>
        <div className="flex items-center gap-3 font-mono text-[11px] text-slate-400">
          <span>
            涨停 <b className="text-red-300">{m.zt_count}</b> / 炸 <b className="text-amber-300">{m.broken_count}</b>({m.broken_rate}%) / 跌停{' '}
            <b className="text-emerald-300">{m.dt_count}</b>
          </span>
          <span>
            2进3 <b className={m.p2to3_den > 0 && m.p2to3_num === 0 ? 'text-emerald-400' : 'text-amber-300'}>{m.p2to3_num}/{m.p2to3_den}</b>
          </span>
          <span>
            昨涨停均收{' '}
            <b className={pctColorClass(m.prev_zt_avg_pct ?? 0)}>
              {m.prev_zt_avg_pct !== null ? fmtPct(m.prev_zt_avg_pct) : '--'}
            </b>
            {m.prev_zt_scissors !== null && (
              <span className="text-slate-500 ml-1">
                (剪刀差 {m.prev_zt_scissors >= 0 ? '+' : ''}
                {m.prev_zt_scissors.toFixed(2)}%)
              </span>
            )}
          </span>
        </div>
      </div>

      {/* Expanded 3-Column Deep Market Structure: Outflow Culprits | Inflow Havens | Nuclear & Hot Money */}
      {expanded && (
        <div className="grid grid-cols-1 lg:grid-cols-3 divide-y lg:divide-y-0 lg:divide-x divide-terminal-border/70 border-t border-terminal-border/70 bg-terminal-surface/95 text-xs">
          {/* Col 1: Outflow Culprits */}
          <div className="p-3 space-y-2">
            <div className="flex items-center justify-between text-[11px] font-semibold text-emerald-300">
              <span className="inline-flex items-center gap-1">
                <TrendingDown className="w-3.5 h-3.5" />
                谁在砸盘（主力净流出元凶）
              </span>
              <span className="text-[10px] text-slate-500 font-normal">行业 & 权重</span>
            </div>
            <div className="flex flex-wrap gap-1">
              {(mf.ind_outflow || []).slice(0, 4).map((x, i) => (
                <span
                  key={i}
                  className="px-1.5 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-[11px] font-mono text-emerald-200"
                >
                  {x.name} <b>{x.net_yi.toFixed(1)}亿</b>
                </span>
              ))}
            </div>
            <div className="flex flex-wrap gap-1">
              {(mf.stock_outflow || []).slice(0, 5).map((x, i) => (
                <button
                  key={i}
                  onClick={() => x.ts_code && onOpenStock?.(x.ts_code, x.name)}
                  className="px-1.5 py-0.5 rounded bg-terminal-bg hover:bg-terminal-hover border border-terminal-border text-[11px] font-mono text-slate-300 transition"
                >
                  {x.name} <span className="text-emerald-400">{x.net_yi.toFixed(1)}亿</span>
                </button>
              ))}
            </div>
          </div>

          {/* Col 2: Inflow Leaders */}
          <div className="p-3 space-y-2">
            <div className="flex items-center justify-between text-[11px] font-semibold text-red-300">
              <span className="inline-flex items-center gap-1">
                <TrendingUp className="w-3.5 h-3.5" />
                钱去哪了（主攻 / 避险净流入）
              </span>
              <span className="text-[10px] text-slate-500 font-normal">
                成交 {m.projected_amount_yi ? `预估 ${m.projected_amount_yi.toFixed(0)}亿` : `${m.total_amount_yi.toFixed(0)}亿`}
              </span>
            </div>
            <div className="flex flex-wrap gap-1">
              {(mf.ind_inflow || []).slice(0, 4).map((x, i) => (
                <span
                  key={i}
                  className="px-1.5 py-0.5 rounded bg-red-500/12 border border-red-500/30 text-[11px] font-mono text-red-200"
                >
                  {x.name} <b>+{x.net_yi.toFixed(1)}亿</b>
                </span>
              ))}
            </div>
            <div className="flex flex-wrap gap-1">
              {(mf.stock_inflow || []).slice(0, 5).map((x, i) => (
                <button
                  key={i}
                  onClick={() => x.ts_code && onOpenStock?.(x.ts_code, x.name)}
                  className="px-1.5 py-0.5 rounded bg-terminal-bg hover:bg-terminal-hover border border-terminal-border text-[11px] font-mono text-slate-300 transition"
                >
                  {x.name} <span className="text-red-400">+{x.net_yi.toFixed(1)}亿</span>
                </button>
              ))}
            </div>
          </div>

          {/* Col 3: Nuclear Watch & Hot Money */}
          <div className="p-3 space-y-2">
            <div className="flex items-center justify-between text-[11px] font-semibold text-amber-300">
              <span className="inline-flex items-center gap-1">
                <AlertTriangle className="w-3.5 h-3.5" />
                核按钮警戒 &amp; 游资动向
              </span>
              <span className="text-[10px] text-slate-500 font-mono">
                昨涨停红率 {m.prev_zt_red_rate != null ? `${m.prev_zt_red_rate}%` : '--'}
              </span>
            </div>
            {m.nuclear_list && m.nuclear_list.length > 0 ? (
              <div className="flex flex-wrap gap-1">
                {m.nuclear_list.slice(0, 4).map((x, i) => (
                  <button
                    key={i}
                    onClick={() => onOpenStock?.(x.ts_code, x.name)}
                    className="px-1.5 py-0.5 rounded bg-rose-500/15 border border-rose-500/35 text-[11px] font-mono text-rose-200 hover:bg-rose-500/25 transition"
                  >
                    昨{x.prev_lb}板 {x.name} <b>{x.pct_chg.toFixed(1)}%</b>
                  </button>
                ))}
              </div>
            ) : (
              <div className="text-[11px] text-slate-500">昨日涨停股暂无批量核按钮（&lt;-6%）</div>
            )}
            {data.hot_money && data.hot_money.length > 0 && (
              <div className="flex flex-wrap gap-1 pt-0.5">
                {data.hot_money.slice(0, 4).map((h, i) => (
                  <button
                    key={i}
                    onClick={() => onOpenStock?.(h.ts_code, h.ts_name)}
                    className="px-1.5 py-0.5 rounded bg-amber-500/10 border border-amber-500/25 text-[10px] text-amber-200 hover:bg-amber-500/20 transition"
                  >
                    <Flame className="w-2.5 h-2.5 inline mr-0.5 text-amber-400" />
                    {h.hm_name}→{h.ts_name} ({h.net_wan >= 0 ? '+' : ''}
                    {(h.net_wan / 10000).toFixed(2)}亿)
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* AI Market Brief Panel (DeepSeek / Local Rule Engine) */}
      {briefOpen && (
        <div className="border-t border-indigo-500/40 bg-terminal-bg/95 p-3.5 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-xs font-bold text-indigo-200 inline-flex items-center gap-1.5">
                <Sparkles className="w-4 h-4 text-amber-300" />
                AI 盘面结构化简报
              </span>
              <div className="flex items-center gap-1 flex-wrap">
                {CHECKPOINTS.map((cp) => (
                  <button
                    key={cp.id}
                    onClick={() => handleGenerateBrief(cp.id)}
                    disabled={briefLoading}
                    className={`px-2 py-0.5 rounded text-[11px] border transition ${
                      checkpoint === cp.id
                        ? 'bg-indigo-500/25 text-indigo-100 border-indigo-400/60 font-semibold'
                        : 'bg-terminal-surface text-slate-400 border-terminal-border hover:text-slate-200'
                    }`}
                  >
                    {cp.label}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex items-center gap-2">
              {brief && (
                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-terminal-surface border border-terminal-border text-slate-400">
                  {brief.used_llm ? `LLM: ${brief.model}` : '本地确定性引擎'}
                </span>
              )}
              <button onClick={() => setBriefOpen(false)} className="text-slate-400 hover:text-white">
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          {briefLoading ? (
            <div className="py-6 text-center text-xs text-indigo-300 flex items-center justify-center gap-2">
              <RefreshCw className="w-4 h-4 animate-spin" />
              正在注入实时周期温度、资金元凶榜与龙虎榜数据，调用 DeepSeek 生成零幻觉盘面简报...
            </div>
          ) : briefErr ? (
            <div className="text-xs text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg p-2.5">{briefErr}</div>
          ) : brief ? (
            <div className="rounded-lg bg-terminal-surface border border-terminal-border p-3 text-xs text-slate-200 leading-relaxed whitespace-pre-wrap font-sans max-h-96 overflow-y-auto">
              {brief.content}
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
};
