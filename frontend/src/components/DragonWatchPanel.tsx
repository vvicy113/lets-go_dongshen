import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpRight,
  Flame,
  Radio,
  RefreshCw,
  Search,
  ShieldAlert,
} from 'lucide-react';
import { api } from '../api/client';
import type { DragonWatchItem, DragonWatchResponse, QueueItem, StockChartBundle } from '../types/market';
import { fmtPct, pctColorClass } from '../utils/format';
import { KlineChartCanvas } from './KlineChartCanvas';

interface DragonWatchPanelProps {
  tradeDate: string;
  onOpenStock: (tsCode: string, queue: QueueItem[], title: string) => void;
  onOpenConcept?: (conceptName: string) => void;
  onSendToRadar?: (title: string, codes: string[]) => void;
  onCountUpdate?: (total: number, deepShrink: number) => void;
}

const STAGE_STYLE: Record<string, string> = {
  good: 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45',
  purple: 'bg-fuchsia-500/20 text-fuchsia-200 border-fuchsia-500/45',
  warn: 'bg-amber-500/18 text-amber-200 border-amber-500/40',
  danger: 'bg-red-500/18 text-red-200 border-red-500/40',
  neutral: 'bg-slate-800/80 text-slate-300 border-slate-600/70',
};

const SECTOR_STYLE: Record<string, string> = {
  good: 'bg-emerald-500/18 text-emerald-200 border-emerald-500/45',
  warn: 'bg-amber-500/15 text-amber-200 border-amber-500/40',
  danger: 'bg-red-500/18 text-red-300 border-red-500/45',
};

export const DragonWatchPanel: React.FC<DragonWatchPanelProps> = ({
  tradeDate,
  onOpenStock,
  onOpenConcept,
  onSendToRadar,
  onCountUpdate,
}) => {
  const [data, setData] = useState<DragonWatchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [stageFilter, setStageFilter] = useState<'all' | 'alive' | 'deep' | 'rezt' | 'hold'>('all');
  const [searchKw, setSearchKw] = useState('');
  const [previewCode, setPreviewCode] = useState('');
  const [previewBundle, setPreviewBundle] = useState<StockChartBundle | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getDragonWatch(tradeDate || undefined, true, 15);
      setData(res);
      onCountUpdate?.(res.summary.total || 0, res.summary.deep_shrink_cnt || 0);
      if (!previewCode && res.items.length > 0) {
        setPreviewCode(res.items[0].ts_code);
      }
    } catch (err) {
      console.error('Failed to load dragon watch', err);
    } finally {
      setLoading(false);
    }
  }, [tradeDate]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    if (!previewCode) {
      setPreviewBundle(null);
      return;
    }
    let alive = true;
    setPreviewLoading(true);
    api
      .getKline(previewCode, 'qfq', tradeDate || null, 90, 'daily')
      .then((res) => {
        if (alive) setPreviewBundle(res);
      })
      .catch(() => {})
      .finally(() => {
        if (alive) setPreviewLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [previewCode, tradeDate]);

  const filtered = useMemo(() => {
    let list = [...(data?.items || [])];
    if (stageFilter === 'alive') list = list.filter((x) => x.sector_life_5d >= 3);
    else if (stageFilter === 'deep') list = list.filter((x) => x.stage_tag === '地量深洗企稳' || x.shrink_pct <= 38);
    else if (stageFilter === 'rezt') list = list.filter((x) => x.stage_tag.includes('反包'));
    else if (stageFilter === 'hold') list = list.filter((x) => x.hold_first_open);

    const kw = searchKw.trim().toLowerCase();
    if (kw) {
      list = list.filter(
        (x) =>
          x.name.toLowerCase().includes(kw) ||
          x.ts_code.toLowerCase().includes(kw) ||
          (x.industry || '').toLowerCase().includes(kw) ||
          (x.reason || '').toLowerCase().includes(kw),
      );
    }
    return list;
  }, [data?.items, stageFilter, searchKw]);

  const queue: QueueItem[] = useMemo(
    () =>
      filtered.map((x) => ({
        ts_code: x.ts_code,
        name: x.name,
        badge: `${x.peak_lb}B龙`,
        pct_chg: x.pct_chg,
        subtext: `${x.sector_life_tag}(${x.sector_life_5d}板) · 缩${x.shrink_pct}%`,
      })),
    [filtered],
  );

  const activeItem: DragonWatchItem | undefined = useMemo(
    () => data?.items.find((x) => x.ts_code === previewCode),
    [data?.items, previewCode],
  );

  return (
    <div className="space-y-3">
      {/* Top Observational Radar Header */}
      <div className="rounded-xl bg-terminal-surface border border-fuchsia-500/35 p-3.5 flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="flex items-center gap-2 flex-wrap">
            <h2 className="text-base font-bold text-slate-100 flex items-center gap-2">
              <Flame className="w-5 h-5 text-fuchsia-400" />
              🐉 高标人气观察雷达 · 近 15 日 3~5 板主板龙头
            </h2>
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-amber-500/18 text-amber-200 border border-amber-500/45">
              <ShieldAlert className="w-3.5 h-3.5 text-amber-400" />
              仅人气与板块续命观察 · 不打自动买点分
            </span>
          </div>
          <p className="text-xs text-slate-400">
            {data?.disclaimer ||
              '经 296 日回测高标纯形态回调存在强幸存者偏差（4板断板次日大面率 32.4%），本栏只做人气老龙归集与板块续命度体检，待新题材催化出现时人工决策。'}
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {data && (
            <div className="hidden xl:flex items-center gap-2 text-xs font-mono bg-terminal-bg border border-terminal-border rounded-lg px-3 py-1.5">
              <span className="text-slate-400">
                在库 <b className="text-fuchsia-300">{data.summary.total}</b>
              </span>
              <span className="text-slate-600">|</span>
              <span className="text-slate-400">
                主线续命 <b className="text-emerald-300">{data.summary.hot_sector_cnt ?? 0}</b>
              </span>
              <span className="text-slate-600">|</span>
              <span className="text-slate-400">
                地量企稳 <b className="text-cyan-300">{data.summary.deep_shrink_cnt ?? 0}</b>
              </span>
            </div>
          )}

          <button
            onClick={loadData}
            disabled={loading}
            className="px-3 py-1.5 rounded-lg bg-fuchsia-500/18 hover:bg-fuchsia-500/28 text-fuchsia-200 border border-fuchsia-500/45 text-xs font-semibold inline-flex items-center gap-1.5 disabled:opacity-40 transition"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            刷新高标雷达
          </button>
        </div>
      </div>

      {/* Filter & Actions Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1 flex-wrap text-xs">
          {(
            [
              ['all', `全部 (${data?.items.length ?? 0})`],
              ['alive', '🟢 过滤板块死绝(5日≥3板)'],
              ['deep', '🧼 缩量深洗(≤38%)'],
              ['hold', '守首板起涨位'],
              ['rezt', '⚡ 反包异动'],
            ] as const
          ).map(([k, lbl]) => (
            <button
              key={k}
              onClick={() => setStageFilter(k)}
              className={`px-2.5 py-1 rounded-md border transition ${
                stageFilter === k
                  ? 'bg-fuchsia-500/20 text-fuchsia-200 border-fuchsia-500/45 font-semibold'
                  : 'bg-terminal-surface text-slate-400 border-terminal-border hover:text-slate-200'
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <div className="flex items-center gap-1.5 bg-terminal-surface border border-terminal-border rounded-lg px-2.5 py-1 text-xs">
            <Search className="w-3.5 h-3.5 text-slate-500" />
            <input
              value={searchKw}
              onChange={(e) => setSearchKw(e.target.value)}
              placeholder="搜龙头 / 题材 / 行业..."
              className="bg-transparent text-slate-100 placeholder-slate-500 focus:outline-none w-36 sm:w-44"
            />
          </div>
          {filtered.length > 0 && onSendToRadar && (
            <button
              onClick={() =>
                onSendToRadar(
                  `高标老龙观察 (${data?.trade_date || tradeDate})`,
                  filtered.slice(0, 15).map((x) => x.ts_code),
                )
              }
              className="px-2.5 py-1.5 rounded-lg bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 border border-emerald-500/40 text-xs inline-flex items-center gap-1"
            >
              <Radio className="w-3.5 h-3.5" /> 送入盘中雷达
            </button>
          )}
          {filtered.length > 0 && (
            <button
              onClick={() => onOpenStock(queue[0].ts_code, queue, `高标老龙观察 (${data?.trade_date || tradeDate})`)}
              className="px-2.5 py-1.5 rounded-lg bg-fuchsia-500/20 hover:bg-fuchsia-500/30 text-fuchsia-200 border border-fuchsia-500/45 text-xs font-semibold inline-flex items-center gap-1"
            >
              整组刷图 <ArrowUpRight className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Dual Pane: Left List | Right Live K-Line Inspector */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
        <div className="xl:col-span-7 rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
          <div className="divide-y divide-terminal-border/45 max-h-[calc(100vh-290px)] overflow-y-auto">
            {loading && !data ? (
              <div className="py-16 text-center text-sm text-slate-400">正在归集近 15 日 3~5 板主板高标...</div>
            ) : filtered.length === 0 ? (
              <div className="py-16 text-center text-sm text-slate-500">当前筛选条件下暂无高标标的</div>
            ) : (
              filtered.map((item) => {
                const isActive = previewCode === item.ts_code;
                return (
                  <div
                    key={item.ts_code}
                    onClick={() => setPreviewCode(item.ts_code)}
                    className={`px-3.5 py-2.5 cursor-pointer transition flex items-center justify-between gap-3 ${
                      isActive
                        ? 'bg-fuchsia-500/12 border-l-2 border-l-fuchsia-400'
                        : item.sector_life_level === 'danger'
                        ? 'opacity-70 hover:opacity-100 hover:bg-terminal-hover/60 border-l-2 border-l-transparent'
                        : 'hover:bg-terminal-hover/60 border-l-2 border-l-transparent'
                    }`}
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="px-1.5 py-0.5 rounded border font-mono text-[10px] font-bold bg-fuchsia-500/25 text-fuchsia-200 border-fuchsia-400/50">
                          {item.peak_lb}B
                        </span>
                        <span className="font-bold text-sm text-slate-100">{item.name}</span>
                        <span className="font-mono text-[11px] text-slate-400">{item.ts_code.split('.')[0]}</span>
                        <span
                          className={`text-[10px] px-1.5 py-0.5 rounded border font-medium ${
                            STAGE_STYLE[item.stage_level] || STAGE_STYLE.neutral
                          }`}
                        >
                          {item.stage_tag}
                        </span>
                        <span
                          title={`同行业（${item.industry || '未知'}）近5交易日涨停总数：${item.sector_life_5d}个；历史统计板块死绝(≤2板)高标A杀率达50%`}
                          className={`text-[10px] px-1.5 py-0.5 rounded border font-medium ${
                            SECTOR_STYLE[item.sector_life_level] || SECTOR_STYLE.warn
                          }`}
                        >
                          {item.sector_life_tag} ({item.sector_life_5d}板)
                        </span>
                        {item.multi_concept_cnt >= 2 && (
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-cyan-500/15 text-cyan-200 border border-cyan-500/35">
                            双+概念({item.multi_concept_cnt})
                          </span>
                        )}
                      </div>

                      <div className="flex items-center gap-2 text-[11px] text-slate-400 flex-wrap font-mono">
                        <span>
                          峰日 {item.peak_date.slice(5)} (断板+{item.days_since_peak}d)
                        </span>
                        <span>·</span>
                        <span>
                          缩量 <b className={item.shrink_pct <= 38 ? 'text-emerald-300' : 'text-slate-200'}>{item.shrink_pct}%</b>
                        </span>
                        <span>·</span>
                        <span>
                          距首板起涨{' '}
                          <b className={(item.dist_first_open_pct ?? 0) >= 0 ? 'text-amber-300' : 'text-emerald-400'}>
                            {item.dist_first_open_pct != null ? `${item.dist_first_open_pct >= 0 ? '+' : ''}${item.dist_first_open_pct}%` : '--'}
                          </b>
                        </span>
                        <span>·</span>
                        <span>
                          回撤 <b className="text-slate-300">{item.drawdown_from_peak_pct ?? '--'}%</b>
                        </span>
                        {item.circ_mv != null && (
                          <>
                            <span>·</span>
                            <span>{item.circ_mv}亿</span>
                          </>
                        )}
                      </div>

                      {item.concepts && item.concepts.length > 0 && (
                        <div className="flex items-center gap-1 flex-wrap">
                          <span className="text-[10px] text-slate-500">{item.industry}</span>
                          {item.concepts.slice(0, 3).map((cn) => (
                            <button
                              key={cn}
                              onClick={(e) => {
                                e.stopPropagation();
                                onOpenConcept?.(cn);
                              }}
                              className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-200/90 border border-amber-500/30 hover:bg-amber-500/20"
                            >
                              {cn}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>

                    <div className="text-right shrink-0 space-y-1">
                      <div className="font-mono text-sm font-bold text-slate-100">{item.close.toFixed(2)}</div>
                      <div className={`font-mono text-xs font-semibold ${pctColorClass(item.pct_chg)}`}>
                        {fmtPct(item.pct_chg)}
                      </div>
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          onOpenStock(item.ts_code, queue, `高标老龙观察 (${data?.trade_date || tradeDate})`);
                        }}
                        className="text-[10px] px-2 py-0.5 rounded bg-terminal-bg hover:bg-fuchsia-500/20 text-slate-300 hover:text-fuchsia-200 border border-terminal-border inline-flex items-center gap-0.5"
                      >
                        看分时 <ArrowUpRight className="w-3 h-3" />
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>

        {/* Right 5 Cols: K-Line Preview */}
        <div className="xl:col-span-5 rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-2.5 sticky top-3">
          {activeItem ? (
            <>
              <div className="flex items-center justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-bold text-slate-100">{activeItem.name}</span>
                    <span className="font-mono text-xs text-slate-400">{activeItem.ts_code}</span>
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-fuchsia-500/20 text-fuchsia-200 border border-fuchsia-500/40 font-mono">
                      {activeItem.peak_lb}B · {activeItem.stage_tag}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400 mt-0.5 flex items-center gap-2 flex-wrap">
                    <span>首板起涨位 {activeItem.first_open}</span>
                    <span>·</span>
                    <span>高点收盘 {activeItem.peak_close}</span>
                    <span>·</span>
                    <span>起板前60日涨幅 {activeItem.pre_runup_60d}%</span>
                  </div>
                </div>
                <button
                  onClick={() => onOpenStock(activeItem.ts_code, queue, `高标老龙观察 (${data?.trade_date || tradeDate})`)}
                  className="px-2.5 py-1 rounded-lg bg-fuchsia-500/20 hover:bg-fuchsia-500/30 text-fuchsia-200 border border-fuchsia-500/45 text-xs font-semibold inline-flex items-center gap-1"
                >
                  极速看图 <ArrowUpRight className="w-3.5 h-3.5" />
                </button>
              </div>

              {activeItem.sector_life_level === 'danger' && (
                <div className="px-2.5 py-1.5 rounded-lg bg-red-500/12 border border-red-500/35 text-[11px] text-red-200 flex items-center gap-1.5">
                  <AlertTriangle className="w-3.5 h-3.5 shrink-0 text-red-400" />
                  <span>
                    板块死绝警报（{activeItem.industry} 近5日仅 {activeItem.sector_life_5d} 板）：296日回测板块死绝高标 A 杀率达 50%，无新题材催化切勿抄底！
                  </span>
                </div>
              )}

              <div className="h-[360px] rounded-lg overflow-hidden bg-terminal-bg border border-terminal-border/70">
                {previewLoading ? (
                  <div className="h-full flex items-center justify-center text-xs text-slate-500">加载 K 线中...</div>
                ) : previewBundle?.bars && previewBundle.bars.length > 0 ? (
                  <KlineChartCanvas
                    bars={previewBundle.bars}
                    ztMarkers={previewBundle.zt_markers}
                    brokenMarkers={previewBundle.broken_markers}
                    dtMarkers={previewBundle.dt_markers}
                    lhbMarkers={previewBundle.lhb_markers}
                    tradeMarkers={previewBundle.trade_markers}
                    showMA={true}
                    showBoll={false}
                    showZtMarkers={true}
                    showExtraMarkers={true}
                    subMode="vol"
                    height={360}
                  />
                ) : (
                  <div className="h-full flex items-center justify-center text-xs text-slate-500">暂无 K 线数据</div>
                )}
              </div>
            </>
          ) : (
            <div className="py-24 text-center text-xs text-slate-500">点击左侧高标查看 K 线与首板支撑位</div>
          )}
        </div>
      </div>
    </div>
  );
};
