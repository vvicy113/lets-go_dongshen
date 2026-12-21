import React from 'react';
import { Flame, Radio, TrendingDown, TrendingUp } from 'lucide-react';
import type { DailyOverview } from '../types/market';
import {
  EMOTION_PHASES,
  fmtAmountFromYuan,
  fmtDeltaYi,
  fmtPct,
  pctColorClass,
} from '../utils/format';

interface SentimentKpiStripProps {
  overview: DailyOverview;
  onSelectStock: (tsCode: string, name?: string) => void;
  onSetEmotionPhase: (phase: string) => void;
}

export const SentimentKpiStrip: React.FC<SentimentKpiStripProps> = ({
  overview,
  onSelectStock,
  onSetEmotionPhase,
}) => {
  const hasBars = overview.total_stocks > 0;
  const upRatio = hasBars ? (overview.up_count / Math.max(overview.total_stocks, 1)) * 100 : 50;

  const lossTemp = (() => {
    if (!hasBars) return { text: '无日K截面', cls: 'text-slate-400 bg-slate-800' };
    if (overview.dt_count >= 25 || overview.big_noodle_count >= 45) {
      return { text: '亏钱核按钮', cls: 'text-emerald-300 bg-emerald-500/20 border border-emerald-500/40' };
    }
    if (overview.dt_count >= 12 || overview.big_noodle_count >= 25) {
      return { text: '分歧加大', cls: 'text-amber-300 bg-amber-500/15 border border-amber-500/35' };
    }
    return { text: '亏钱效应温和', cls: 'text-red-300 bg-red-500/15 border border-red-500/30' };
  })();

  const brokenAlert = (() => {
    if (!hasBars) return { text: '--', cls: 'text-slate-400 bg-slate-800 border-slate-700' };
    if (overview.broken_rate >= 38) {
      return { text: '高炸板警报', cls: 'text-amber-200 bg-amber-500/25 border-amber-400/50' };
    }
    if (overview.broken_rate >= 25) {
      return { text: '分歧偏高', cls: 'text-amber-300 bg-amber-500/15 border-amber-500/35' };
    }
    return { text: '封板稳健', cls: 'text-red-300 bg-red-500/15 border-red-500/30' };
  })();

  return (
    <section className="space-y-2">
      {/* Compact Major Indices Bar */}
      {overview.indices && overview.indices.length > 0 && (
        <div className="rounded-lg bg-terminal-surface/90 border border-terminal-border px-3 py-1.5 flex items-center justify-between gap-3 text-xs font-mono tabular-nums">
          <div className="flex items-center gap-3 overflow-x-auto min-w-0">
            {overview.indices.map((idx) => (
              <div key={idx.ts_code} className="flex items-center gap-1 shrink-0 whitespace-nowrap">
                <span className="text-slate-400 font-sans text-[11px]">{idx.name}</span>
                <span className={`font-semibold ${pctColorClass(idx.pct_chg)}`}>{idx.close.toFixed(2)}</span>
                <span className={`text-[11px] font-semibold ${pctColorClass(idx.pct_chg)}`}>
                  {fmtPct(idx.pct_chg)}
                </span>
              </div>
            ))}
          </div>
          {overview.is_live && (
            <div className="flex items-center gap-1 shrink-0 whitespace-nowrap text-[11px] font-sans px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/40">
              <Radio className="w-3 h-3 animate-pulse text-emerald-400 shrink-0" />
              <span className="font-semibold">
                {overview.market_phase === 'trading' || overview.market_phase === 'auction'
                  ? '盘中实时'
                  : '实时快照'}
              </span>
              {overview.live_timestamp && <span className="font-mono text-[10px]">{overview.live_timestamp}</span>}
            </div>
          )}
        </div>
      )}

      {!hasBars && (
        <div className="px-3 py-2 rounded-lg bg-amber-500/10 border border-amber-500/30 text-xs text-amber-200 flex items-center justify-between">
          <span>
            当前日期 <b>{overview.trade_date}</b> 仅有本地涨停库数据，无日 K 截面。可正常复盘连板天梯与题材主线。
          </span>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-6 gap-2.5">
        {/* Card 1: Market Breadth & Turnover */}
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3 flex flex-col justify-between">
          <div className="flex items-center justify-between text-[11px] text-slate-400 gap-1">
            <span className="truncate">{overview.is_live ? '实时成交额 / 涨跌' : '全A成交额 / 涨跌比'}</span>
            {overview.projected_amount != null && overview.projected_amount > overview.total_amount ? (
              <span
                className="font-mono font-medium text-amber-300 whitespace-nowrap"
                title="基于A股盘中U型量能曲线推算的全天预测成交额"
              >
                预估{fmtAmountFromYuan(overview.projected_amount)}
              </span>
            ) : (
              overview.amount_delta != null && (
                <span className={`font-mono font-medium whitespace-nowrap ${pctColorClass(overview.amount_delta)}`}>
                  {fmtDeltaYi(overview.amount_delta)}
                </span>
              )
            )}
          </div>
          <div className="mt-1 flex items-baseline justify-between gap-2">
            <span className="text-xl font-bold font-mono tabular-nums text-slate-100 whitespace-nowrap">
              {hasBars ? fmtAmountFromYuan(overview.total_amount) : '--'}
            </span>
            {hasBars && (
              <span className="text-[10px] font-mono text-red-400/80 whitespace-nowrap">
                ≥5%:{overview.up_5_count}
              </span>
            )}
          </div>
          <div className="mt-2 space-y-1">
            <div className="h-1.5 w-full rounded-full bg-emerald-500/60 overflow-hidden flex">
              <div className="h-full bg-red-500 transition-all" style={{ width: `${upRatio}%` }} />
            </div>
            <div className="flex items-center justify-between text-[11px] font-mono tabular-nums whitespace-nowrap">
              <span className="text-red-400">涨 {overview.up_count}</span>
              <span className="text-emerald-400">跌 {overview.down_count}</span>
            </div>
          </div>
        </div>

        {/* Card 2: Limit-Up vs Broken Board Core Card */}
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3 flex flex-col justify-between">
          <div className="flex items-center justify-between gap-1 text-[11px] text-slate-400">
            <span className="whitespace-nowrap truncate">涨停 / 炸板</span>
            <span
              className={`text-[10px] px-1.5 py-0.5 rounded border font-medium whitespace-nowrap shrink-0 ${brokenAlert.cls}`}
              title={overview.broken_source === 'official' ? '东方财富官方炸板池' : '日K触板反算'}
            >
              炸率 {hasBars ? `${overview.broken_rate.toFixed(1)}%` : '--'}
            </span>
          </div>
          <div className="mt-1 flex items-baseline justify-between gap-2 font-mono tabular-nums">
            <div className="flex items-baseline gap-1">
              <span className="text-2xl font-bold text-red-400">{overview.zt_count}</span>
              <span className="text-[11px] text-slate-500">涨停</span>
            </div>
            <div className="flex items-baseline gap-1">
              <span className="text-xl font-bold text-amber-400">{hasBars ? overview.broken_count : '--'}</span>
              <span className="text-[11px] text-slate-500">炸板</span>
            </div>
          </div>
          <div className="mt-2 flex items-center justify-between gap-1 text-[10px] font-mono tabular-nums text-slate-400 whitespace-nowrap">
            <span>
              20cm:{overview.zt_20cm_count} 一字:{overview.yizi_count}
            </span>
            {overview.broken_avg_pct != null ? (
              <span className={`shrink-0 ${pctColorClass(overview.broken_avg_pct)}`}>
                炸均{fmtPct(overview.broken_avg_pct, 1)}
              </span>
            ) : (
              <span className="shrink-0">自然:{overview.nat_zt_count ?? overview.zt_count}</span>
            )}
          </div>
        </div>

        {/* Card 3: Loss Effect */}
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3 flex flex-col justify-between">
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span>亏钱效应 (跌停 / 大面)</span>
            <TrendingDown className="w-3.5 h-3.5 text-emerald-400" />
          </div>
          <div className="mt-1 flex items-baseline gap-3 font-mono tabular-nums">
            <div>
              <span className="text-2xl font-bold text-emerald-400">{hasBars ? overview.dt_count : '--'}</span>
              <span className="text-[11px] text-slate-500 ml-1">跌停</span>
            </div>
            <div>
              <span className="text-xl font-bold text-amber-300">{hasBars ? overview.big_noodle_count : '--'}</span>
              <span className="text-[11px] text-slate-500 ml-1">大面</span>
            </div>
          </div>
          <div className="mt-2 flex items-center justify-between">
            <span className={`text-[10px] px-1.5 py-0.5 rounded font-medium ${lossTemp.cls}`}>{lossTemp.text}</span>
            <span className="text-[11px] font-mono text-emerald-400/80">≤-5%: {overview.down_5_count}</span>
          </div>
        </div>

        {/* Card 4: Max Board Height & Space Leader */}
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3 flex flex-col justify-between">
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span>最高空间板</span>
            <Flame className="w-3.5 h-3.5 text-amber-400" />
          </div>
          <div className="mt-1 flex items-center gap-2 min-w-0">
            <span className="text-2xl font-bold font-mono tabular-nums text-amber-400 shrink-0">
              {overview.max_board}板
            </span>
            <div className="flex flex-wrap gap-1 min-w-0">
              {overview.max_board_stocks.slice(0, 2).map((s) => (
                <button
                  key={s.ts_code}
                  onClick={() => onSelectStock(s.ts_code, s.name)}
                  className="text-xs font-semibold px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-200 border border-amber-500/35 hover:bg-amber-500/25 truncate max-w-[92px] transition"
                  title={`${s.name} (${s.ts_code}): ${s.reason}`}
                >
                  {s.name}
                </button>
              ))}
            </div>
          </div>
          <div className="mt-2 text-[11px] text-slate-400 truncate">
            {overview.max_board_stocks[0]?.reason || `连板总数 ${overview.lianban_count} 家`}
          </div>
        </div>

        {/* Card 5: Promotion Rates (All vs Natural Turnover excluding yizi!) */}
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3 flex flex-col justify-between">
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span>连板晋级(换手)</span>
            <span className="font-mono text-amber-300">连板 {overview.lianban_count}家</span>
          </div>
          <div className="mt-1.5 space-y-1 text-xs font-mono tabular-nums">
            <div
              className="flex items-center justify-between"
              title={`全量 1→2: ${overview.p1to2_num}/${overview.p1to2_den} | 剔除一字自然换手: ${overview.nat_p1to2_num ?? '--'}/${overview.nat_p1to2_den ?? '--'}`}
            >
              <span className="text-slate-400">1→2</span>
              <span className="text-slate-100">
                <b>{overview.nat_promo_1to2_rate != null ? `${overview.nat_promo_1to2_rate}%` : overview.promo_1to2_rate != null ? `${overview.promo_1to2_rate}%` : '--'}</b>
                <span className="text-slate-500 text-[10px] ml-1">
                  ({overview.nat_p1to2_den ? `${overview.nat_p1to2_num}/${overview.nat_p1to2_den}` : `${overview.p1to2_num}/${overview.p1to2_den}`})
                </span>
              </span>
            </div>
            <div
              className="flex items-center justify-between"
              title={`全量 2→3: ${overview.p2to3_num}/${overview.p2to3_den} | 剔除一字自然换手: ${overview.nat_p2to3_num ?? '--'}/${overview.nat_p2to3_den ?? '--'}`}
            >
              <span className="text-slate-400">2→3</span>
              <span className="text-slate-100">
                <b>{overview.nat_promo_2to3_rate != null ? `${overview.nat_promo_2to3_rate}%` : overview.promo_2to3_rate != null ? `${overview.promo_2to3_rate}%` : '--'}</b>
                <span className="text-slate-500 text-[10px] ml-1">
                  ({overview.nat_p2to3_den ? `${overview.nat_p2to3_num}/${overview.nat_p2to3_den}` : `${overview.p2to3_num}/${overview.p2to3_den}`})
                </span>
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-slate-400">3+高标</span>
              <span className="text-slate-100">
                <b>{overview.promo_3plus_rate != null ? `${overview.promo_3plus_rate}%` : '--'}</b>
                <span className="text-slate-500 text-[10px] ml-1">
                  ({overview.p3plus_num}/{overview.p3plus_den})
                </span>
              </span>
            </div>
          </div>
        </div>

        {/* Card 6: Natural Next-Day Premium + Open->Close Scissors + Emotion Phase Tagging */}
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3 flex flex-col justify-between">
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span title="剔除一字板后的自然换手涨停次日溢价与开→收剪刀差">自然接力溢价</span>
            {overview.prev_zt_intraday_scissors != null ? (
              <span
                className={`text-[10px] font-mono px-1 rounded ${
                  overview.prev_zt_intraday_scissors >= 0
                    ? 'bg-red-500/15 text-red-300'
                    : 'bg-emerald-500/15 text-emerald-300'
                }`}
                title="昨自然涨停今日收盘溢价减去开盘溢价：正值=低开高走强承接，负值=高开低走兑现核按钮"
              >
                剪刀差 {fmtPct(overview.prev_zt_intraday_scissors, 1)}
              </span>
            ) : (
              <TrendingUp className="w-3.5 h-3.5 text-red-400" />
            )}
          </div>
          <div className="mt-1 grid grid-cols-2 gap-1 text-xs font-mono tabular-nums">
            <div title={`含一字全量: ${fmtPct(overview.prev_zt_avg_pct)} | 开盘溢价: ${fmtPct(overview.nat_prev_zt_open_avg_pct)}`}>
              <div className="text-[10px] text-slate-500">自然昨涨停</div>
              <div className={`text-sm font-bold ${pctColorClass(overview.nat_prev_zt_avg_pct ?? overview.prev_zt_avg_pct)}`}>
                {fmtPct(overview.nat_prev_zt_avg_pct ?? overview.prev_zt_avg_pct)}
              </div>
            </div>
            <div>
              <div className="text-[10px] text-slate-500">昨连板今均</div>
              <div className={`text-sm font-bold ${pctColorClass(overview.prev_lb_avg_pct)}`}>
                {fmtPct(overview.prev_lb_avg_pct)}
              </div>
            </div>
          </div>
          <div className="mt-1.5 grid grid-cols-5 gap-1">
            {EMOTION_PHASES.map((p) => {
              const active = overview.emotion_phase === p.key;
              return (
                <button
                  key={p.key}
                  onClick={() => onSetEmotionPhase(active ? '' : p.key)}
                  className={`text-[10px] py-0.5 rounded border text-center whitespace-nowrap transition ${
                    active
                      ? p.cls
                      : 'border-terminal-border text-slate-500 hover:text-slate-300 hover:border-slate-600'
                  }`}
                >
                  {p.key}
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </section>
  );
};
