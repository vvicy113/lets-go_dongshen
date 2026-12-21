import React, { useEffect, useMemo, useState } from 'react';
import {
  Flame,
  FolderPlus,
  Layers,
  Radio,
  RefreshCw,
  Search,
  Tag,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  ConceptMemberItem,
  ConceptMembersResponse,
  ConceptTagItem,
  QueueItem,
} from '../types/market';
import {
  boardBadgeMeta,
  fmtPct,
  fmtSealWan,
  pctColorClass,
} from '../utils/format';

interface ConceptMembersDrawerProps {
  conceptName: string | null;
  tradeDate: string;
  defaultLive?: boolean;
  onChangeConcept: (name: string) => void;
  onClose: () => void;
  onSelectStock: (tsCode: string, queue: QueueItem[], queueTitle: string) => void;
  onOpenPeriodImport?: (conceptName: string) => void;
}

type StatusFilter = 'all' | 'zt' | 'broken' | 'surge' | 'low';
type SortKey = 'default' | 'pct_chg' | 'amount' | 'circ_mv' | 'turnover';

function isTradingHoursNow(): boolean {
  const now = new Date();
  const day = now.getDay();
  if (day === 0 || day === 6) return false;
  const hhmm = now.getHours() * 100 + now.getMinutes();
  return hhmm >= 925 && hhmm <= 1505;
}

export const ConceptMembersDrawer: React.FC<ConceptMembersDrawerProps> = ({
  conceptName,
  tradeDate,
  defaultLive,
  onChangeConcept,
  onClose,
  onSelectStock,
  onOpenPeriodImport,
}) => {
  const [data, setData] = useState<ConceptMembersResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [live, setLive] = useState<boolean>(() => (defaultLive !== undefined ? defaultLive : isTradingHoursNow()));
  const [source, setSource] = useState<'all' | 'kpl' | 'ths' | 'industry'>('all');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [sortBy, setSortBy] = useState<SortKey>('default');
  const [excludeSt, setExcludeSt] = useState(true);
  const [keyword, setKeyword] = useState('');

  // Concept quick search box in header
  const [conceptQuery, setConceptQuery] = useState('');
  const [conceptHits, setConceptHits] = useState<ConceptTagItem[]>([]);
  const [showDropdown, setShowDropdown] = useState(false);

  useEffect(() => {
    if (defaultLive !== undefined) setLive(defaultLive);
  }, [defaultLive]);

  useEffect(() => {
    if (!conceptName) return;
    setSource('all');
    setStatusFilter('all');
    setKeyword('');
    setConceptQuery('');
    setShowDropdown(false);
  }, [conceptName]);

  const fetchMembers = () => {
    if (!conceptName) return;
    setLoading(true);
    api
      .getConceptMembers(conceptName, {
        tradeDate: tradeDate || undefined,
        source,
        live,
        limit: 240,
      })
      .then((res) => setData(res))
      .catch(() => {})
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    if (!conceptName) return;
    fetchMembers();
  }, [conceptName, tradeDate, source, live]);

  // Auto-refresh every 10s when LIVE is toggled ON
  useEffect(() => {
    if (!conceptName || !live) return;
    const timer = setInterval(fetchMembers, 10000);
    return () => clearInterval(timer);
  }, [conceptName, tradeDate, source, live]);

  // Concept quick search dropdown
  useEffect(() => {
    if (!showDropdown) return;
    let alive = true;
    const timer = setTimeout(() => {
      api
        .searchConcepts(conceptQuery, tradeDate || undefined, 25)
        .then((r) => {
          if (alive) setConceptHits(r.items || []);
        })
        .catch(() => {});
    }, 150);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [conceptQuery, showDropdown, tradeDate]);

  // Esc key to close
  useEffect(() => {
    if (!conceptName) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [conceptName, onClose]);

  const filteredItems = useMemo(() => {
    let list = [...(data?.items || [])];
    if (excludeSt) list = list.filter((x) => !x.is_st);
    if (statusFilter === 'zt') list = list.filter((x) => x.is_zt);
    else if (statusFilter === 'broken') list = list.filter((x) => x.is_broken);
    else if (statusFilter === 'surge') list = list.filter((x) => !x.is_zt && (x.pct_chg ?? -99) >= 5);
    else if (statusFilter === 'low') list = list.filter((x) => !x.is_zt && (x.pct_chg ?? 99) < 5);

    const kw = keyword.trim().toLowerCase();
    if (kw) {
      list = list.filter(
        (x) =>
          x.name.toLowerCase().includes(kw) ||
          x.ts_code.toLowerCase().includes(kw) ||
          x.reason.toLowerCase().includes(kw) ||
          x.logic_desc.toLowerCase().includes(kw),
      );
    }

    if (sortBy === 'pct_chg') {
      list.sort((a, b) => (b.pct_chg ?? -999) - (a.pct_chg ?? -999));
    } else if (sortBy === 'amount') {
      list.sort((a, b) => (b.amount_yi ?? 0) - (a.amount_yi ?? 0));
    } else if (sortBy === 'circ_mv') {
      list.sort((a, b) => (a.circ_mv ?? 99999) - (b.circ_mv ?? 99999));
    } else if (sortBy === 'turnover') {
      list.sort((a, b) => (b.turnover_rate ?? 0) - (a.turnover_rate ?? 0));
    }
    return list;
  }, [data, excludeSt, statusFilter, keyword, sortBy]);

  if (!conceptName) return null;

  const summary = data?.summary;
  const upRatio =
    summary && summary.total_members > 0
      ? Math.round((summary.up_count / summary.total_members) * 100)
      : 0;

  const handleRowClick = (item: ConceptMemberItem) => {
    const queue: QueueItem[] = filteredItems.map((s) => ({
      ts_code: s.ts_code,
      name: s.name,
      badge: s.is_zt
        ? s.lianban_days > 1
          ? `${s.lianban_days}板`
          : '涨停'
        : s.is_broken
        ? '炸板'
        : undefined,
      pct_chg: s.pct_chg,
      subtext: s.reason || s.logic_desc || s.industry,
    }));
    onSelectStock(item.ts_code, queue, `概念: ${data?.matched_name || conceptName}`);
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/45 backdrop-blur-[1px]" onClick={onClose}>
      <div
        className="w-full max-w-[1020px] 2xl:max-w-[1300px] h-full bg-terminal-surface border-l border-terminal-border shadow-2xl flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-4 py-3 border-b border-terminal-border bg-terminal-elevated/70 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <Tag className="w-4 h-4 text-amber-400 shrink-0" />
            <h2 className="text-base font-bold text-slate-100 truncate">
              {data?.matched_name || conceptName}
            </h2>
            {data?.is_live ? (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-mono bg-emerald-500/20 text-emerald-300 border border-emerald-500/45">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                LIVE {data.quote_time}
              </span>
            ) : (
              <span className="text-[11px] font-mono text-slate-400 bg-terminal-bg px-2 py-0.5 rounded border border-terminal-border">
                {data?.trade_date || tradeDate} 收盘
              </span>
            )}
          </div>

          <div className="flex items-center gap-2">
            {/* Switch concept search box */}
            <div className="relative">
              <div className="flex items-center bg-terminal-bg border border-terminal-border rounded-md px-2 py-1 text-xs">
                <Search className="w-3.5 h-3.5 text-slate-500 mr-1.5" />
                <input
                  value={conceptQuery}
                  onFocus={() => setShowDropdown(true)}
                  onChange={(e) => {
                    setConceptQuery(e.target.value);
                    setShowDropdown(true);
                  }}
                  placeholder="切换其他概念..."
                  className="bg-transparent text-slate-200 placeholder-slate-500 focus:outline-none w-32 sm:w-44"
                />
              </div>
              {showDropdown && (
                <div className="absolute right-0 mt-1 w-72 max-h-72 overflow-y-auto rounded-lg bg-terminal-elevated border border-terminal-border shadow-xl z-20 divide-y divide-terminal-border/40">
                  {conceptHits.length === 0 ? (
                    <div className="p-3 text-xs text-slate-500 text-center">无匹配概念</div>
                  ) : (
                    conceptHits.map((c) => (
                      <button
                        key={`${c.concept_name}-${c.source}`}
                        onClick={() => {
                          onChangeConcept(c.concept_name);
                          setShowDropdown(false);
                        }}
                        className="w-full px-3 py-1.5 text-left hover:bg-terminal-hover flex items-center justify-between text-xs"
                      >
                        <span className="text-slate-100 truncate font-medium">{c.concept_name}</span>
                        <span className="font-mono text-[10px] flex items-center gap-1.5 shrink-0">
                          {c.zt_count > 0 && (
                            <span className="text-red-300 bg-red-500/15 px-1 rounded">{c.zt_count}板</span>
                          )}
                          <span className="text-slate-500">{c.member_count}股</span>
                        </span>
                      </button>
                    ))
                  )}
                </div>
              )}
            </div>

            {onOpenPeriodImport && (
              <button
                onClick={() => onOpenPeriodImport(data?.matched_name || conceptName)}
                className="px-2.5 py-1 rounded-md text-xs font-medium border bg-amber-500/18 hover:bg-amber-500/30 text-amber-200 border-amber-500/45 inline-flex items-center gap-1 transition"
                title="将该概念一段时间内的涨停股批量加入同一个自选分组"
              >
                <FolderPlus className="w-3.5 h-3.5" />
                周期涨停入自选
              </button>
            )}

            <button
              onClick={() => setLive((v) => !v)}
              className={`px-2.5 py-1 rounded-md text-xs font-medium border inline-flex items-center gap-1 transition ${
                live
                  ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/50'
                  : 'bg-terminal-bg text-slate-300 border-terminal-border hover:border-slate-500'
              }`}
              title="开启后使用腾讯实时行情批量刷新本概念全部成分股（每10秒自动更新）"
            >
              <Radio className={`w-3.5 h-3.5 ${live ? 'animate-pulse text-emerald-400' : ''}`} />
              {live ? '实时行情 ON' : '切实时行情'}
            </button>

            <button
              onClick={fetchMembers}
              disabled={loading}
              className="p-1.5 rounded-md bg-terminal-bg border border-terminal-border text-slate-300 hover:text-white"
              title="刷新成分股"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            </button>

            <button
              onClick={onClose}
              className="p-1.5 rounded-md text-slate-400 hover:text-white hover:bg-terminal-hover"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* KPI Summary Strip */}
        {summary && (
          <div className="px-4 py-2 border-b border-terminal-border/70 bg-terminal-bg/60 grid grid-cols-3 sm:grid-cols-6 gap-2 text-center font-mono">
            <div className="rounded-md bg-terminal-surface border border-terminal-border/60 py-1.5 px-2">
              <div className="text-[10px] text-slate-500">概念成分</div>
              <div className="text-sm font-bold text-slate-100">{summary.total_members} 家</div>
            </div>
            <div className="rounded-md bg-red-500/10 border border-red-500/30 py-1.5 px-2">
              <div className="text-[10px] text-red-300/80">今日涨停</div>
              <div className="text-sm font-bold text-red-400">{summary.zt_count} 家</div>
            </div>
            <div className="rounded-md bg-amber-500/10 border border-amber-500/30 py-1.5 px-2">
              <div className="text-[10px] text-amber-300/80">今日炸板</div>
              <div className="text-sm font-bold text-amber-300">{summary.broken_count} 家</div>
            </div>
            <div className="rounded-md bg-terminal-surface border border-terminal-border/60 py-1.5 px-2">
              <div className="text-[10px] text-slate-500">上涨 / 下跌</div>
              <div className="text-xs font-bold mt-0.5">
                <span className="text-red-400">{summary.up_count}</span>
                <span className="text-slate-600 mx-0.5">/</span>
                <span className="text-emerald-400">{summary.down_count}</span>
                <span className="text-[10px] text-slate-500 ml-1">({upRatio}%)</span>
              </div>
            </div>
            <div className="rounded-md bg-terminal-surface border border-terminal-border/60 py-1.5 px-2">
              <div className="text-[10px] text-slate-500">板块均涨</div>
              <div className={`text-sm font-bold ${pctColorClass(summary.avg_pct_chg)}`}>
                {fmtPct(summary.avg_pct_chg)}
              </div>
            </div>
            <div className="rounded-md bg-terminal-surface border border-terminal-border/60 py-1.5 px-2">
              <div className="text-[10px] text-slate-500">合计成交</div>
              <div className="text-sm font-bold text-slate-200">{summary.total_amount_yi.toFixed(0)}亿</div>
            </div>
          </div>
        )}

        {/* Filter & Sort Toolbar */}
        <div className="px-4 py-2 border-b border-terminal-border/70 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            {/* Source Toggle */}
            <div className="flex items-center bg-terminal-bg rounded-md border border-terminal-border p-0.5 text-[11px]">
              {[
                { k: 'all' as const, l: '全部来源' },
                ...(data?.available_sources?.includes('kpl') ? [{ k: 'kpl' as const, l: '开盘啦精选题材' }] : []),
                ...(data?.available_sources?.includes('ths') ? [{ k: 'ths' as const, l: '同花顺全量概念' }] : []),
                ...(data?.available_sources?.includes('industry') ? [{ k: 'industry' as const, l: '同行业' }] : []),
              ].map((s) => (
                <button
                  key={s.k}
                  onClick={() => setSource(s.k)}
                  className={`px-2 py-0.5 rounded transition ${
                    source === s.k ? 'bg-amber-500/20 text-amber-200 font-semibold' : 'text-slate-500 hover:text-slate-200'
                  }`}
                >
                  {s.l}
                </button>
              ))}
            </div>

            {/* Status filter */}
            <div className="flex items-center bg-terminal-bg rounded-md border border-terminal-border p-0.5 text-[11px]">
              {(
                [
                  ['all', '全部'],
                  ['zt', '已涨停'],
                  ['broken', '炸板'],
                  ['surge', '冲板≥5%'],
                  ['low', '补涨<5%'],
                ] as Array<[StatusFilter, string]>
              ).map(([k, lbl]) => (
                <button
                  key={k}
                  onClick={() => setStatusFilter(k)}
                  className={`px-2 py-0.5 rounded transition ${
                    statusFilter === k ? 'bg-red-500/20 text-red-200 font-semibold' : 'text-slate-500 hover:text-slate-200'
                  }`}
                >
                  {lbl}
                </button>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-2 text-[11px]">
            <input
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              placeholder="筛股名/逻辑..."
              className="bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-slate-200 placeholder-slate-500 focus:outline-none w-28"
            />
            <label className="flex items-center gap-1 text-slate-400 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={excludeSt}
                onChange={() => setExcludeSt((v) => !v)}
                className="rounded border-slate-600 bg-terminal-bg text-amber-500 focus:ring-0"
              />
              去ST
            </label>
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as SortKey)}
              className="bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-slate-300 focus:outline-none"
            >
              <option value="default">涨停/涨幅优先</option>
              <option value="pct_chg">按涨幅降序</option>
              <option value="amount">按成交额(中军)</option>
              <option value="circ_mv">按小市值(补涨)</option>
              <option value="turnover">按换手率</option>
            </select>
          </div>
        </div>

        {/* Member Stocks Table */}
        <div className="flex-1 overflow-y-auto" onClick={() => setShowDropdown(false)}>
          {loading && !data ? (
            <div className="py-20 text-center text-xs text-slate-500">正在加载概念成分股...</div>
          ) : filteredItems.length === 0 ? (
            <div className="py-16 text-center text-xs text-slate-500">当前筛选条件下无匹配成分股</div>
          ) : (
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-terminal-elevated/95 backdrop-blur border-b border-terminal-border text-slate-400 text-[11px]">
                <tr>
                  <th className="py-2 px-3 text-left font-medium">股票 / 板块</th>
                  <th className="py-2 px-2 text-left font-medium">涨停 / 状态</th>
                  <th className="py-2 px-2 text-right font-medium">现价</th>
                  <th className="py-2 px-2 text-right font-medium">涨幅</th>
                  <th className="py-2 px-2 text-right font-medium">成交额</th>
                  <th className="py-2 px-2 text-right font-medium">换手%</th>
                  <th className="py-2 px-2 text-right font-medium">流通市值</th>
                  <th className="py-2 px-3 text-left font-medium">涨停原因 / 开盘啦逻辑</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-terminal-border/40">
                {filteredItems.map((item) => {
                  const board = boardBadgeMeta(item.board, item.is_st);
                  return (
                    <tr
                      key={item.ts_code}
                      onClick={() => handleRowClick(item)}
                      className={`cursor-pointer transition ${
                        item.is_zt
                          ? 'bg-red-500/8 hover:bg-red-500/15'
                          : item.is_broken
                          ? 'bg-amber-500/6 hover:bg-amber-500/12'
                          : 'hover:bg-terminal-hover/60'
                      }`}
                    >
                      <td className="py-2 px-3 whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span className="font-semibold text-slate-100">{item.name}</span>
                          <span className="font-mono text-[10px] text-slate-500">{item.ts_code.split('.')[0]}</span>
                          {board && (
                            <span className={`text-[9px] px-1 rounded border ${board.cls}`}>{board.label}</span>
                          )}
                        </div>
                      </td>
                      <td className="py-2 px-2 whitespace-nowrap font-mono">
                        {item.is_zt ? (
                          <div className="flex items-center gap-1">
                            <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-red-500/25 text-red-200 border border-red-500/45 text-[10px] font-bold">
                              <Flame className="w-2.5 h-2.5" />
                              {item.lianban_days > 1 ? `${item.lianban_days}连板` : '首板'}
                            </span>
                            {item.first_seal_hhmm && (
                              <span className="text-[10px] text-slate-400">{item.first_seal_hhmm}</span>
                            )}
                            {item.seal_amount != null && item.seal_amount > 0 && (
                              <span className="text-[10px] text-amber-300/90">封{fmtSealWan(item.seal_amount)}</span>
                            )}
                          </div>
                        ) : item.is_broken ? (
                          <span className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40 text-[10px]">
                            炸板
                          </span>
                        ) : item.is_dt ? (
                          <span className="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 text-[10px]">
                            跌停
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-500">{item.industry || '—'}</span>
                        )}
                      </td>
                      <td className="py-2 px-2 text-right font-mono tabular-nums text-slate-200">
                        {item.price != null ? item.price.toFixed(2) : '--'}
                      </td>
                      <td
                        className={`py-2 px-2 text-right font-mono tabular-nums font-bold ${pctColorClass(
                          item.pct_chg,
                        )}`}
                      >
                        {fmtPct(item.pct_chg)}
                      </td>
                      <td className="py-2 px-2 text-right font-mono tabular-nums text-slate-300">
                        {item.amount_yi > 0 ? `${item.amount_yi.toFixed(1)}亿` : '--'}
                      </td>
                      <td className="py-2 px-2 text-right font-mono tabular-nums text-slate-400">
                        {item.turnover_rate != null ? `${item.turnover_rate.toFixed(1)}%` : '--'}
                      </td>
                      <td className="py-2 px-2 text-right font-mono tabular-nums text-slate-400">
                        {item.circ_mv != null ? `${item.circ_mv.toFixed(0)}亿` : '--'}
                      </td>
                      <td className="py-2 px-3 max-w-[280px]">
                        <div
                          className="text-[11px] text-slate-300 truncate"
                          title={item.logic_desc || item.reason || item.industry}
                        >
                          {item.reason ? (
                            <span className="text-amber-200/90">{item.reason}</span>
                          ) : item.logic_desc ? (
                            <span className="text-slate-300">{item.logic_desc}</span>
                          ) : (
                            <span className="text-slate-500">{item.industry || '—'}</span>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        {/* Footer tip */}
        <div className="px-4 py-1.5 border-t border-terminal-border bg-terminal-bg/80 text-[11px] text-slate-500 flex items-center justify-between">
          <span className="flex items-center gap-1.5">
            <Layers className="w-3.5 h-3.5 text-amber-400" />
            点击任意股票直达分时/日K，并自动将当前 {filteredItems.length} 只概念成分股装入 ↑/↓ 极速切换队列
          </span>
          <span className="font-mono">ESC 关闭</span>
        </div>
      </div>
    </div>
  );
};
