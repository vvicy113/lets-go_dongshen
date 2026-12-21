import React from 'react';
import { Compass, Crown, FolderPlus, Layers, LayoutGrid } from 'lucide-react';
import type { ThemeStrengthItem, ThemeStrengthResponse } from '../types/market';
import { fmtSealWan } from '../utils/format';

interface ThemeStrengthPanelProps {
  data: ThemeStrengthResponse | null;
  level: 'reason' | 'industry' | 'concept';
  onChangeLevel: (lvl: 'reason' | 'industry' | 'concept') => void;
  cluster: boolean;
  onToggleCluster: () => void;
  sortBy: 'count' | 'amount';
  onChangeSortBy: (s: 'count' | 'amount') => void;
  selectedThemeName: string | null;
  onToggleTheme: (theme: ThemeStrengthItem) => void;
  onSelectLeader: (tsCode: string, name: string) => void;
  onCompareThemeIntraday?: (theme: ThemeStrengthItem) => void;
  onOpenConcept?: (conceptName: string) => void;
  onOpenPeriodImport?: (conceptName: string) => void;
}

function heatCellClass(count: number): string {
  if (count === 0) return 'bg-slate-800/80 text-slate-600';
  if (count === 1) return 'bg-red-500/20 text-red-300';
  if (count <= 3) return 'bg-red-500/45 text-red-100';
  if (count <= 6) return 'bg-red-500/75 text-white';
  return 'bg-amber-500 text-slate-950 font-bold';
}

function healthBadgeClass(tag?: string): string {
  if (tag === '主线吸金') return 'bg-red-500/20 text-red-300 border-red-500/40';
  if (tag === '强一致') return 'bg-amber-500/20 text-amber-300 border-amber-500/40';
  if (tag === '高炸分歧') return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40';
  return 'bg-slate-800 text-slate-400 border-slate-700';
}

export const ThemeStrengthPanel: React.FC<ThemeStrengthPanelProps> = ({
  data,
  level,
  onChangeLevel,
  cluster,
  onToggleCluster,
  sortBy,
  onChangeSortBy,
  selectedThemeName,
  onToggleTheme,
  onSelectLeader,
  onCompareThemeIntraday,
  onOpenConcept,
  onOpenPeriodImport,
}) => {
  return (
    <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden flex flex-col">
      <div className="px-3.5 py-2.5 border-b border-terminal-border space-y-2">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Compass className="w-4 h-4 text-amber-400" />
            <h2 className="text-sm font-semibold text-slate-100">主线题材吸金强度</h2>
          </div>

          <div className="flex items-center bg-terminal-bg rounded-md border border-terminal-border p-0.5 text-[11px]">
            {[
              { k: 'reason' as const, l: '主因' },
              { k: 'industry' as const, l: '行业' },
              { k: 'concept' as const, l: '概念' },
            ].map((t) => (
              <button
                key={t.k}
                onClick={() => onChangeLevel(t.k)}
                className={`px-2 py-0.5 rounded transition ${
                  level === t.k ? 'bg-terminal-elevated text-amber-300' : 'text-slate-500 hover:text-slate-300'
                }`}
              >
                {t.l}
              </button>
            ))}
          </div>
        </div>

        <div className="flex items-center justify-between gap-2 text-[10px]">
          <div className="flex items-center gap-1.5">
            {level === 'reason' && (
              <button
                onClick={onToggleCluster}
                className={`px-2 py-0.5 rounded border transition ${
                  cluster
                    ? 'bg-cyan-500/15 text-cyan-300 border-cyan-500/40'
                    : 'bg-terminal-bg text-slate-400 border-terminal-border'
                }`}
                title="自动合并同义碎片题材（如人形机器人+减速器→机器人产业链）"
              >
                {cluster ? '智能聚类: 开' : '智能聚类: 关'}
              </button>
            )}
            <div className="flex items-center bg-terminal-bg rounded border border-terminal-border p-0.5">
              <button
                onClick={() => onChangeSortBy('count')}
                className={`px-1.5 py-0.5 rounded ${sortBy === 'count' ? 'bg-terminal-elevated text-slate-100' : 'text-slate-500'}`}
              >
                按家数
              </button>
              <button
                onClick={() => onChangeSortBy('amount')}
                className={`px-1.5 py-0.5 rounded ${sortBy === 'amount' ? 'bg-terminal-elevated text-amber-300' : 'text-slate-500'}`}
              >
                按吸金
              </button>
            </div>
          </div>

          {data && data.recent_dates.length > 0 && (
            <span className="font-mono text-slate-500">
              近{data.recent_dates.length}日 ({data.recent_dates[0].slice(5)}~
              {data.recent_dates[data.recent_dates.length - 1].slice(5)})
            </span>
          )}
        </div>
      </div>

      <div className="divide-y divide-terminal-border/50 max-h-[calc(100vh-220px)] overflow-y-auto">
        {!data || data.themes.length === 0 ? (
          <div className="py-12 text-center text-xs text-slate-500">当日暂无题材数据</div>
        ) : (
          data.themes.map((item, idx) => {
            const active = selectedThemeName === item.theme_name;
            return (
              <div
                key={item.theme_name}
                onClick={() => onToggleTheme(item)}
                className={`px-3.5 py-2.5 cursor-pointer transition ${
                  active
                    ? 'bg-amber-500/12 border-l-2 border-l-amber-400'
                    : 'hover:bg-terminal-hover/70 border-l-2 border-l-transparent'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span
                      className={`w-5 h-5 rounded text-[11px] font-mono font-bold flex items-center justify-center shrink-0 ${
                        idx < 3
                          ? 'bg-red-500/20 text-red-300 border border-red-500/35'
                          : 'bg-terminal-bg text-slate-500 border border-terminal-border'
                      }`}
                    >
                      {idx + 1}
                    </span>
                    <span className="font-semibold text-xs text-slate-100 truncate" title={item.theme_name}>
                      {item.theme_name}
                    </span>
                    {item.health_tag && (
                      <span className={`text-[10px] px-1 rounded border shrink-0 ${healthBadgeClass(item.health_tag)}`}>
                        {item.health_tag}
                      </span>
                    )}
                    {item.active_days >= 3 && (
                      <span className="text-[10px] px-1 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30 shrink-0">
                        {item.active_days}日
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-1.5 font-mono tabular-nums shrink-0">
                    <span className="text-xs font-bold text-red-400">{item.count}板</span>
                    <span className="text-[11px] text-amber-300">高{item.max_board}</span>
                  </div>
                </div>

                {/* Amount absorption + Broken/DT divergence strip */}
                <div className="mt-1 flex items-center justify-between gap-2 text-[10px] font-mono">
                  <div className="flex items-center gap-2 text-slate-400">
                    {item.total_amount_yi != null && (
                      <span className="text-cyan-300">
                        吸金 {item.total_amount_yi.toFixed(1)}亿
                        {item.market_share_pct ? `(${item.market_share_pct}%)` : ''}
                      </span>
                    )}
                    {(item.broken_count ?? 0) > 0 && (
                      <span className="text-amber-400">炸{item.broken_count}</span>
                    )}
                    {(item.dt_count ?? 0) > 0 && (
                      <span className="text-emerald-400">跌{item.dt_count}</span>
                    )}
                  </div>
                  <div className="flex items-center gap-1">
                    {onOpenPeriodImport && (
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          onOpenPeriodImport(item.theme_name);
                        }}
                        className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-red-500/15 hover:bg-red-500/25 text-red-200 border border-red-500/40 transition"
                        title="梳理该题材近N日涨停梯队并一键加入自选分组"
                      >
                        <FolderPlus className="w-2.5 h-2.5" />
                        入自选
                      </button>
                    )}
                    {onOpenConcept && (
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          onOpenConcept(item.theme_name);
                        }}
                        className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-amber-500/12 hover:bg-amber-500/25 text-amber-200 border border-amber-500/35 transition"
                        title="查看该概念/题材下全部A股成分（含未涨停补涨与助攻股）"
                      >
                        <Layers className="w-2.5 h-2.5" />
                        全成分
                      </button>
                    )}
                    {onCompareThemeIntraday && item.ts_codes.length >= 2 && (
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          onCompareThemeIntraday(item);
                        }}
                        className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-terminal-bg hover:bg-cyan-500/20 text-slate-400 hover:text-cyan-200 border border-terminal-border transition"
                        title="在看图页 6 宫格同屏对比该题材核心股分时强弱"
                      >
                        <LayoutGrid className="w-2.5 h-2.5" />
                        分时对比
                      </button>
                    )}
                  </div>
                </div>

                <div className="mt-1.5 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-[11px] text-slate-400 min-w-0">
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectLeader(item.leader.ts_code, item.leader.name);
                      }}
                      className="inline-flex items-center gap-1 text-slate-200 hover:text-amber-300 transition truncate"
                      title="点击查看龙头K线"
                    >
                      <Crown className="w-3 h-3 text-amber-400 shrink-0" />
                      <span className="truncate">{item.leader.name}</span>
                      <span className="text-[10px] text-amber-400 font-mono">
                        ({item.leader.lianban_days}板)
                      </span>
                    </button>
                    <span className="text-slate-600">·</span>
                    <span className="font-mono text-[10px] text-slate-500 shrink-0">
                      封 {fmtSealWan(item.total_seal_wan)}
                    </span>
                  </div>

                  {/* 5-day mini heatmap */}
                  <div className="flex items-center gap-1 shrink-0">
                    {(item.history || []).map((pt) => (
                      <span
                        key={pt.date}
                        title={`${pt.date}: ${pt.count} 家涨停 (最高 ${pt.max_board} 板)`}
                        className={`w-5 h-4 rounded text-[10px] font-mono flex items-center justify-center ${heatCellClass(
                          pt.count,
                        )}`}
                      >
                        {pt.count > 0 ? pt.count : '·'}
                      </span>
                    ))}
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
