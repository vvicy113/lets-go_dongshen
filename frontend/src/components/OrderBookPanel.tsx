import React from 'react';
import { Radio } from 'lucide-react';
import type { LiveQuote5Level } from '../types/market';
import { fmtPct, fmtSealWan, pctColorClass } from '../utils/format';

interface OrderBookPanelProps {
  quote: LiveQuote5Level | null;
  isLiveActive?: boolean;
  compact?: boolean;
}

export const OrderBookPanel: React.FC<OrderBookPanelProps> = ({
  quote,
  isLiveActive = false,
  compact = false,
}) => {
  if (!quote) {
    return (
      <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2.5 text-[11px] text-slate-500 text-center">
        加载五档盘口中...
      </div>
    );
  }

  const asks = [...(quote.asks || [])].reverse(); // 卖5 -> 卖1
  const bids = quote.bids || []; // 买1 -> 买5
  const maxVol = Math.max(
    1,
    ...asks.map((a) => a.vol || 0),
    ...bids.map((b) => b.vol || 0),
  );
  const preClose = quote.pre_close || 0;

  const priceCls = (p: number) => {
    if (!p || !preClose) return 'text-slate-400';
    if (p > preClose) return 'text-red-400';
    if (p < preClose) return 'text-emerald-400';
    return 'text-slate-300';
  };

  return (
    <div className="rounded-lg bg-terminal-bg border border-terminal-border overflow-hidden text-[11px] font-mono tabular-nums">
      {/* Header */}
      <div className="px-2.5 py-1.5 border-b border-terminal-border/70 bg-terminal-elevated/50 flex items-center justify-between">
        <span className="font-sans font-semibold text-slate-200 flex items-center gap-1.5">
          <Radio className={`w-3 h-3 ${isLiveActive ? 'text-emerald-400 animate-pulse' : 'text-slate-500'}`} />
          五档盘口
        </span>
        <div className="flex items-center gap-2 text-[10px]">
          {quote.weibi != null && (
            <span className={pctColorClass(quote.weibi)}>
              委比 {quote.weibi > 0 ? '+' : ''}
              {quote.weibi.toFixed(1)}%
            </span>
          )}
          <span className="text-slate-500">{quote.quote_time}</span>
        </div>
      </div>

      {/* Key Valuation & Tape Metrics */}
      {!compact && (
        <div className="grid grid-cols-3 gap-x-2 gap-y-1 px-2.5 py-1.5 border-b border-terminal-border/50 text-[10px] bg-terminal-surface/40">
          <div className="flex justify-between">
            <span className="text-slate-500 font-sans">今开</span>
            <span className={priceCls(quote.open)}>{quote.open ? quote.open.toFixed(2) : '--'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500 font-sans">最高</span>
            <span className={priceCls(quote.high)}>{quote.high ? quote.high.toFixed(2) : '--'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500 font-sans">最低</span>
            <span className={priceCls(quote.low)}>{quote.low ? quote.low.toFixed(2) : '--'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500 font-sans">换手</span>
            <span className="text-slate-200">{quote.turnover_rate ? `${quote.turnover_rate.toFixed(2)}%` : '--'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500 font-sans">量比</span>
            <span className="text-amber-300">{quote.volume_ratio != null ? quote.volume_ratio.toFixed(2) : '--'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500 font-sans">PE</span>
            <span className="text-slate-300">{quote.pe_ttm != null ? quote.pe_ttm.toFixed(1) : '--'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500 font-sans">涨停</span>
            <span className="text-red-400">{quote.up_limit ? quote.up_limit.toFixed(2) : '--'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500 font-sans">跌停</span>
            <span className="text-emerald-400">{quote.down_limit ? quote.down_limit.toFixed(2) : '--'}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500 font-sans">流通</span>
            <span className="text-slate-300">{quote.circ_mv ? `${quote.circ_mv.toFixed(0)}亿` : '--'}</span>
          </div>
        </div>
      )}

      {/* 5-Level Asks */}
      <div className="px-2.5 py-1 space-y-0.5">
        {asks.map((a) => {
          const pctW = Math.min(100, Math.round((a.vol / maxVol) * 100));
          return (
            <div key={`a-${a.level}`} className="relative flex items-center justify-between py-0.5 px-1 rounded-sm overflow-hidden">
              <div
                className="absolute inset-y-0 right-0 bg-emerald-500/12 pointer-events-none"
                style={{ width: `${pctW}%` }}
              />
              <span className="text-slate-500 font-sans relative z-10 w-8">卖{a.level}</span>
              <span className={`font-semibold relative z-10 ${priceCls(a.price)}`}>
                {a.price > 0 ? a.price.toFixed(2) : '—'}
              </span>
              <span className="text-emerald-300/90 relative z-10 w-16 text-right">
                {a.vol > 0 ? a.vol.toLocaleString() : '—'}
              </span>
            </div>
          );
        })}
      </div>

      {/* Mid Latest Price / Limit Seal Strip */}
      <div className="px-2.5 py-1 border-y border-terminal-border/60 bg-terminal-elevated/40 flex items-center justify-between text-[11px]">
        <div className="flex items-center gap-1.5">
          <span className={`font-bold text-xs ${pctColorClass(quote.pct_chg)}`}>
            {quote.price.toFixed(2)}
          </span>
          <span className={`font-semibold ${pctColorClass(quote.pct_chg)}`}>
            {fmtPct(quote.pct_chg)}
          </span>
        </div>
        {quote.is_limit_up && quote.bid1_amount_wan > 0 ? (
          <span className="text-[10px] px-1.5 py-0.5 rounded bg-red-500/20 text-red-200 border border-red-500/40">
            封单 {fmtSealWan(quote.bid1_amount_wan)}
          </span>
        ) : quote.avg_price ? (
          <span className="text-[10px] text-amber-300">均 {quote.avg_price.toFixed(2)}</span>
        ) : null}
      </div>

      {/* 5-Level Bids */}
      <div className="px-2.5 py-1 space-y-0.5">
        {bids.map((b) => {
          const pctW = Math.min(100, Math.round((b.vol / maxVol) * 100));
          return (
            <div key={`b-${b.level}`} className="relative flex items-center justify-between py-0.5 px-1 rounded-sm overflow-hidden">
              <div
                className="absolute inset-y-0 right-0 bg-red-500/15 pointer-events-none"
                style={{ width: `${pctW}%` }}
              />
              <span className="text-slate-500 font-sans relative z-10 w-8">买{b.level}</span>
              <span className={`font-semibold relative z-10 ${priceCls(b.price)}`}>
                {b.price > 0 ? b.price.toFixed(2) : '—'}
              </span>
              <span className="text-red-300/90 relative z-10 w-16 text-right">
                {b.vol > 0 ? b.vol.toLocaleString() : '—'}
              </span>
            </div>
          );
        })}
      </div>

      {/* Outer / Inner Vol */}
      {(quote.outer_vol || quote.inner_vol) ? (
        <div className="px-2.5 py-1 border-t border-terminal-border/50 flex items-center justify-between text-[10px] text-slate-400">
          <span>
            外盘 <b className="text-red-400">{Math.round((quote.outer_vol || 0) / 100) / 100}万</b>
          </span>
          <span>
            内盘 <b className="text-emerald-400">{Math.round((quote.inner_vol || 0) / 100) / 100}万</b>
          </span>
        </div>
      ) : null}
    </div>
  );
};
