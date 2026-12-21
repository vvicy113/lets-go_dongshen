import React, { useEffect, useMemo, useState } from 'react';
import {
  ArrowRight,
  Calendar,
  Check,
  CheckSquare,
  FolderPlus,
  Layers,
  Loader2,
  Search,
  Square,
  Star,
  Tag,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  ConceptPeriodZtResponse,
  ConceptTagItem,
  QueueItem,
  WatchlistGroup,
} from '../types/market';
import { boardBadgeMeta, fmtPct, pctColorClass } from '../utils/format';

interface ConceptZtImportModalProps {
  open: boolean;
  initialConcept?: string;
  tradeDate: string;
  hotThemes?: string[];
  onClose: () => void;
  onImported?: (res: { group_id: number; group_name: string; imported: number }) => void;
  onJumpWatchlist?: (groupId: number) => void;
  onSelectStock?: (tsCode: string, queue: QueueItem[], title: string) => void;
}

const GROUP_COLORS = ['#F97316', '#EF4444', '#F59E0B', '#06B6D4', '#A855F7', '#10B981'];
const LOOKBACK_PRESETS = [
  { days: 1, label: '仅今日' },
  { days: 3, label: '近3日' },
  { days: 5, label: '近5日' },
  { days: 10, label: '近10日' },
  { days: 20, label: '近20日' },
  { days: 30, label: '近30日' },
];

export const ConceptZtImportModal: React.FC<ConceptZtImportModalProps> = ({
  open,
  initialConcept = '',
  tradeDate,
  hotThemes = [],
  onClose,
  onImported,
  onJumpWatchlist,
  onSelectStock,
}) => {
  const [conceptInput, setConceptInput] = useState(initialConcept);
  const [activeConcept, setActiveConcept] = useState(initialConcept);
  const [conceptHits, setConceptHits] = useState<ConceptTagItem[]>([]);
  const [showDropdown, setShowDropdown] = useState(false);

  // Date window state
  const [rangeMode, setRangeMode] = useState<'preset' | 'custom'>('preset');
  const [lookbackDays, setLookbackDays] = useState<number>(10);
  const [startDate, setStartDate] = useState<string>('');
  const [endDate, setEndDate] = useState<string>(tradeDate);

  // Filters
  const [includeBroken, setIncludeBroken] = useState(false);
  const [includeSt, setIncludeSt] = useState(false);
  const [minLianban, setMinLianban] = useState<number>(1);
  const [matchMode, setMatchMode] = useState<'focused' | 'broad'>('focused');

  // Result & selection
  const [data, setData] = useState<ConceptPeriodZtResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [selectedCodes, setSelectedCodes] = useState<Set<string>>(new Set());

  // Target Watchlist Group
  const [targetMode, setTargetMode] = useState<'new' | 'existing'>('new');
  const [newGroupName, setNewGroupName] = useState('');
  const [groupColor, setGroupColor] = useState('#F97316');
  const [existingGroups, setExistingGroups] = useState<WatchlistGroup[]>([]);
  const [selectedGroupId, setSelectedGroupId] = useState<number | null>(null);
  const [importing, setImporting] = useState(false);
  const [importResult, setImportResult] = useState<{
    group_id: number;
    group_name: string;
    imported: number;
  } | null>(null);
  const [errorMsg, setErrorMsg] = useState('');

  // Reset state cleanly when modal opens
  useEffect(() => {
    if (!open) return;
    setImportResult(null);
    setErrorMsg('');
    setEndDate(tradeDate);
    const seed = initialConcept.trim() || hotThemes[0] || '';
    setConceptInput(seed);
    setActiveConcept(seed);
    setShowDropdown(false);
    // Load existing manual watchlist groups
    api
      .getWatchlistGroups(tradeDate)
      .then((r) => {
        const manual = (r.groups || []).filter((g) => !g.group_type || g.group_type === 'manual');
        setExistingGroups(manual);
        if (manual.length > 0 && !selectedGroupId) {
          setSelectedGroupId(manual[0].id);
        }
      })
      .catch(() => {});
  }, [open, initialConcept, tradeDate]);

  // Concept autocomplete search
  useEffect(() => {
    if (!open || !showDropdown) return;
    let alive = true;
    const timer = setTimeout(() => {
      api
        .searchConcepts(conceptInput, tradeDate || undefined, 25)
        .then((r) => {
          if (alive) setConceptHits(r.items || []);
        })
        .catch(() => {});
    }, 120);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [open, showDropdown, conceptInput, tradeDate]);

  // Query period limit-up stocks whenever activeConcept / range / filters change
  useEffect(() => {
    if (!open || !activeConcept.trim()) {
      setData(null);
      setSelectedCodes(new Set());
      return;
    }
    let alive = true;
    setLoading(true);
    setErrorMsg('');
    api
      .getConceptPeriodZt(activeConcept.trim(), {
        endDate: endDate || tradeDate || undefined,
        startDate: rangeMode === 'custom' && startDate ? startDate : undefined,
        lookbackDays,
        includeBroken,
        includeSt,
        minLianban,
        matchMode,
      })
      .then((res) => {
        if (!alive) return;
        setData(res);
        setSelectedCodes(new Set(res.items.map((x) => x.ts_code)));
        const rangeLbl =
          rangeMode === 'custom' && res.start_date !== res.end_date
            ? `${res.start_date.slice(5)}~${res.end_date.slice(5)}`
            : lookbackDays === 1
            ? `${res.end_date.slice(5)}`
            : `近${lookbackDays}日`;
        setNewGroupName(`${res.matched_name}·${rangeLbl}涨停`);
      })
      .catch((err) => {
        if (alive) setErrorMsg(String(err));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [open, activeConcept, rangeMode, lookbackDays, startDate, endDate, tradeDate, includeBroken, includeSt, minLianban, matchMode]);

  // Esc key to close
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const allItems = data?.items || [];
  const selectedCount = selectedCodes.size;

  const toggleCode = (code: string) => {
    setSelectedCodes((prev) => {
      const next = new Set(prev);
      if (next.has(code)) next.delete(code);
      else next.add(code);
      return next;
    });
  };

  const toggleAll = () => {
    if (selectedCount === allItems.length) {
      setSelectedCodes(new Set());
    } else {
      setSelectedCodes(new Set(allItems.map((x) => x.ts_code)));
    }
  };

  const toggleTier = (codes: string[]) => {
    setSelectedCodes((prev) => {
      const next = new Set(prev);
      const allIn = codes.every((c) => next.has(c));
      if (allIn) codes.forEach((c) => next.delete(c));
      else codes.forEach((c) => next.add(c));
      return next;
    });
  };

  const handleImport = async () => {
    if (!activeConcept.trim() || selectedCount === 0) return;
    setImporting(true);
    setErrorMsg('');
    try {
      const res = await api.importConceptZtToWatchlist({
        concept_name: activeConcept.trim(),
        end_date: endDate || tradeDate || undefined,
        start_date: rangeMode === 'custom' && startDate ? startDate : undefined,
        lookback_days: lookbackDays,
        include_broken: includeBroken,
        include_st: includeSt,
        min_lianban: minLianban,
        match_mode: matchMode,
        ts_codes: Array.from(selectedCodes),
        group_id: targetMode === 'existing' ? selectedGroupId || undefined : undefined,
        new_group_name: targetMode === 'new' ? newGroupName.trim() || undefined : undefined,
        color: groupColor,
      });
      setImportResult(res);
      onImported?.(res);
    } catch (err: any) {
      setErrorMsg(err?.message || String(err));
    } finally {
      setImporting(false);
    }
  };

  const queueForPreview: QueueItem[] = useMemo(
    () =>
      allItems.map((x) => ({
        ts_code: x.ts_code,
        name: x.name,
        badge: x.echelon_tag,
        pct_chg: x.latest_pct_chg,
        subtext: x.latest_reason,
      })),
    [allItems],
  );

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 backdrop-blur-xs p-3 sm:p-5"
      onClick={onClose}
    >
      <div
        className="w-full max-w-[1060px] max-h-[90vh] bg-terminal-surface border border-terminal-border rounded-2xl shadow-2xl flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-5 py-3.5 border-b border-terminal-border bg-terminal-elevated/70 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-lg bg-amber-500/20 border border-amber-500/40 flex items-center justify-center shrink-0">
              <FolderPlus className="w-4 h-4 text-amber-300" />
            </div>
            <div className="min-w-0">
              <h2 className="text-base font-bold text-slate-100 truncate">
                周期概念 / 板块涨停股梳理 · 一键收入自选分组
              </h2>
              <p className="text-xs text-slate-400">
                自动梳理指定时间段内同一概念或板块的全部涨停梯队，并批量归入同一个自选分组跟踪
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-terminal-hover transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Filter Controls */}
        <div className="px-5 py-3 border-b border-terminal-border/80 bg-terminal-bg/60 space-y-2.5">
          {/* Row 1: Concept/Sector picker + hot concept chips */}
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 min-w-[240px] max-w-md">
              <div className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-terminal-surface border border-terminal-border focus-within:border-amber-500/70">
                <Search className="w-4 h-4 text-amber-400 shrink-0" />
                <input
                  value={conceptInput}
                  onFocus={() => setShowDropdown(true)}
                  onChange={(e) => {
                    setConceptInput(e.target.value);
                    setShowDropdown(true);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && conceptInput.trim()) {
                      setActiveConcept(conceptInput.trim());
                      setShowDropdown(false);
                    }
                  }}
                  placeholder="输入概念 / 主线聚类 / 行业（如 AI与算力、机器人、数据安全）..."
                  className="w-full bg-transparent text-xs text-slate-100 placeholder-slate-500 focus:outline-none"
                />
                <button
                  onClick={() => {
                    if (conceptInput.trim()) {
                      setActiveConcept(conceptInput.trim());
                      setShowDropdown(false);
                    }
                  }}
                  className="px-2 py-0.5 rounded bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 text-xs font-medium shrink-0"
                >
                  查询
                </button>
              </div>

              {showDropdown && conceptHits.length > 0 && (
                <div className="absolute left-0 right-0 mt-1 max-h-64 overflow-y-auto rounded-lg bg-terminal-elevated border border-terminal-border shadow-2xl z-30 divide-y divide-terminal-border/40">
                  {conceptHits.map((c) => (
                    <button
                      key={`${c.concept_name}-${c.source}`}
                      onClick={() => {
                        setConceptInput(c.concept_name);
                        setActiveConcept(c.concept_name);
                        setShowDropdown(false);
                      }}
                      className="w-full px-3 py-2 text-left hover:bg-terminal-hover flex items-center justify-between text-xs"
                    >
                      <span className="flex items-center gap-1.5 text-slate-100 font-medium truncate">
                        <Tag className="w-3 h-3 text-amber-400 shrink-0" />
                        {c.concept_name}
                        <span className="text-[10px] px-1 rounded bg-terminal-bg text-slate-400 border border-terminal-border">
                          {c.source === 'cluster'
                            ? '主线聚类'
                            : c.source === 'kpl'
                            ? '开盘啦'
                            : c.source === 'industry'
                            ? '行业'
                            : '同花顺'}
                        </span>
                      </span>
                      <span className="font-mono text-[11px] flex items-center gap-1.5 shrink-0">
                        {c.zt_count > 0 && (
                          <span className="text-red-300 bg-red-500/15 px-1.5 rounded">今{c.zt_count}板</span>
                        )}
                        <span className="text-slate-400">{c.member_count}股</span>
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            {hotThemes.length > 0 && (
              <div className="flex items-center gap-1.5 flex-wrap">
                <span className="text-[11px] text-slate-400 shrink-0">热门题材:</span>
                {hotThemes.slice(0, 7).map((th) => (
                  <button
                    key={th}
                    onClick={() => {
                      setConceptInput(th);
                      setActiveConcept(th);
                      setShowDropdown(false);
                    }}
                    className={`px-2 py-0.5 rounded-md text-xs border transition ${
                      activeConcept === th
                        ? 'bg-amber-500/20 text-amber-200 border-amber-500/50 font-semibold'
                        : 'bg-terminal-surface text-slate-300 border-terminal-border hover:border-amber-500/40'
                    }`}
                  >
                    {th}
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Row 2: Time window + Filters */}
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <Calendar className="w-3.5 h-3.5 text-cyan-400 shrink-0" />
              <div className="flex items-center bg-terminal-surface rounded-md border border-terminal-border p-0.5">
                {LOOKBACK_PRESETS.map((p) => (
                  <button
                    key={p.days}
                    onClick={() => {
                      setRangeMode('preset');
                      setLookbackDays(p.days);
                    }}
                    className={`px-2 py-0.5 rounded text-xs transition ${
                      rangeMode === 'preset' && lookbackDays === p.days
                        ? 'bg-cyan-500/20 text-cyan-200 font-semibold'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {p.label}
                  </button>
                ))}
                <button
                  onClick={() => {
                    setRangeMode('custom');
                    if (!startDate && data?.start_date) setStartDate(data.start_date);
                  }}
                  className={`px-2 py-0.5 rounded text-xs transition ${
                    rangeMode === 'custom'
                      ? 'bg-amber-500/20 text-amber-200 font-semibold'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  自定义区间
                </button>
              </div>

              {rangeMode === 'custom' && (
                <div className="flex items-center gap-1.5 font-mono">
                  <input
                    type="date"
                    value={startDate}
                    onChange={(e) => setStartDate(e.target.value)}
                    className="bg-terminal-surface border border-terminal-border rounded px-2 py-0.5 text-xs text-slate-100 [color-scheme:dark]"
                  />
                  <span className="text-slate-500">~</span>
                  <input
                    type="date"
                    value={endDate}
                    onChange={(e) => setEndDate(e.target.value)}
                    className="bg-terminal-surface border border-terminal-border rounded px-2 py-0.5 text-xs text-slate-100 [color-scheme:dark]"
                  />
                </div>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-3 text-xs">
              <div className="flex bg-terminal-surface rounded-md border border-terminal-border p-0.5 text-[11px]">
                <button
                  onClick={() => setMatchMode('focused')}
                  className={`px-2 py-0.5 rounded transition ${
                    matchMode === 'focused' ? 'bg-amber-500/20 text-amber-200 font-semibold' : 'text-slate-400'
                  }`}
                  title="优先按真实涨停主因、开盘啦核心题材与行业精准筛选，剔除松散大概念噪音"
                >
                  精准主因
                </button>
                <button
                  onClick={() => setMatchMode('broad')}
                  className={`px-2 py-0.5 rounded transition ${
                    matchMode === 'broad' ? 'bg-cyan-500/20 text-cyan-200 font-semibold' : 'text-slate-400'
                  }`}
                  title="放宽至同花顺全部概念成分股关联匹配"
                >
                  宽口径关联
                </button>
              </div>
              <label className="flex items-center gap-1.5 text-slate-300 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={includeBroken}
                  onChange={(e) => setIncludeBroken(e.target.checked)}
                />
                含周期炸板
              </label>
              <label className="flex items-center gap-1.5 text-slate-300 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={includeSt}
                  onChange={(e) => setIncludeSt(e.target.checked)}
                />
                含ST
              </label>
              <select
                value={minLianban}
                onChange={(e) => setMinLianban(Number(e.target.value))}
                className="bg-terminal-surface border border-terminal-border rounded px-2 py-0.5 text-xs text-slate-200 focus:outline-none"
              >
                <option value={1}>全部涨停 (≥1板)</option>
                <option value={2}>仅连板股 (≥2连板)</option>
                <option value={3}>仅高标股 (≥3连板)</option>
              </select>
            </div>
          </div>
        </div>

        {/* Summary & Select All Bar */}
        <div className="px-5 py-2 border-b border-terminal-border/70 flex flex-wrap items-center justify-between gap-2 text-xs bg-terminal-surface">
          <div className="flex items-center gap-3 flex-wrap">
            {data ? (
              <>
                <span className="font-semibold text-amber-200">
                  「{data.matched_name}」
                </span>
                <span className="font-mono text-slate-400">
                  {data.start_date} ~ {data.end_date} ({data.trading_days}交易日)
                </span>
                <span className="font-mono text-slate-200">
                  命中 <b className="text-red-400">{data.zt_only_total}</b> 只涨停股
                  {data.broken_only_total > 0 && (
                    <>
                      {' · '}
                      <b className="text-amber-300">{data.broken_only_total}</b> 只炸板
                    </>
                  )}
                  {data.max_board ? ` · 最高 ${data.max_board} 连板` : ''}
                </span>
              </>
            ) : (
              <span className="text-slate-400">请输入或点击上方概念/板块名称开始梳理</span>
            )}
          </div>

          {allItems.length > 0 && (
            <button
              onClick={toggleAll}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-terminal-bg border border-terminal-border text-slate-200 hover:border-amber-500/50 text-xs transition"
            >
              {selectedCount === allItems.length ? (
                <CheckSquare className="w-3.5 h-3.5 text-amber-400" />
              ) : (
                <Square className="w-3.5 h-3.5 text-slate-500" />
              )}
              {selectedCount === allItems.length ? '取消全选' : '全选全部'} ({selectedCount}/{allItems.length})
            </button>
          )}
        </div>

        {/* Body: Tiered Period Limit-Up Preview */}
        <div className="flex-1 overflow-y-auto px-5 py-3 space-y-3 min-h-[260px]">
          {loading ? (
            <div className="py-16 flex items-center justify-center gap-2 text-sm text-slate-400">
              <Loader2 className="w-4 h-4 animate-spin text-amber-400" />
              正在梳理「{activeConcept}」周期涨停梯队...
            </div>
          ) : !data || data.tiers.length === 0 ? (
            <div className="py-16 text-center text-sm text-slate-500">
              {activeConcept
                ? `「${activeConcept}」在所选时间段内暂无涨停记录，可尝试拉长周期（如近20日/30日）或更换概念关键词`
                : '请选择一个概念或板块'}
            </div>
          ) : (
            data.tiers.map((tier) => {
              const tierCodes = tier.stocks.map((s) => s.ts_code);
              const tierSelectedCnt = tierCodes.filter((c) => selectedCodes.has(c)).length;
              return (
                <div key={tier.key} className="rounded-xl border border-terminal-border bg-terminal-bg/60 overflow-hidden">
                  <div className="px-3.5 py-2 border-b border-terminal-border/70 bg-terminal-elevated/40 flex items-center justify-between text-xs">
                    <div className="flex items-center gap-2">
                      <Layers className="w-3.5 h-3.5 text-amber-400" />
                      <span className="font-semibold text-slate-100">{tier.label}</span>
                      <span className="font-mono text-slate-400">({tier.count} 只)</span>
                    </div>
                    <button
                      onClick={() => toggleTier(tierCodes)}
                      className="text-xs text-amber-300 hover:text-amber-200 transition"
                    >
                      {tierSelectedCnt === tierCodes.length ? '取消本梯队' : `全选本梯队 (${tierSelectedCnt}/${tierCodes.length})`}
                    </button>
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2 p-2.5">
                    {tier.stocks.map((st) => {
                      const checked = selectedCodes.has(st.ts_code);
                      const board = boardBadgeMeta(st.board_type, false);
                      return (
                        <div
                          key={st.ts_code}
                          onClick={() => toggleCode(st.ts_code)}
                          className={`rounded-lg p-2.5 border cursor-pointer transition select-none ${
                            checked
                              ? st.is_today_zt
                                ? 'bg-red-500/12 border-red-500/50'
                                : 'bg-amber-500/10 border-amber-500/45'
                              : 'bg-terminal-surface/60 border-terminal-border/70 opacity-55 hover:opacity-85'
                          }`}
                        >
                          <div className="flex items-center justify-between gap-1.5">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span
                                className={`w-4 h-4 rounded flex items-center justify-center border shrink-0 ${
                                  checked
                                    ? 'bg-amber-500 border-amber-400 text-slate-950'
                                    : 'border-slate-600 bg-terminal-bg'
                                }`}
                              >
                                {checked && <Check className="w-3 h-3 stroke-[3]" />}
                              </span>
                              <button
                                type="button"
                                onClick={(e) => {
                                  if (!onSelectStock) return;
                                  e.stopPropagation();
                                  onSelectStock(st.ts_code, queueForPreview, `周期涨停: ${data.matched_name}`);
                                  onClose();
                                }}
                                className="font-semibold text-sm text-slate-100 hover:text-amber-300 truncate"
                                title="点击直接看K线"
                              >
                                {st.name}
                              </button>
                              <span className="font-mono text-[10px] text-slate-500 shrink-0">
                                {st.ts_code.split('.')[0]}
                              </span>
                              {board && (
                                <span className={`text-[10px] px-1 rounded border shrink-0 ${board.cls}`}>
                                  {board.label}
                                </span>
                              )}
                            </div>

                            <span
                              className={`text-[11px] font-mono font-bold px-1.5 py-0.5 rounded shrink-0 ${
                                st.is_today_zt
                                  ? 'bg-red-500/25 text-red-200 border border-red-500/40'
                                  : 'bg-slate-800 text-amber-300 border border-slate-700'
                              }`}
                            >
                              {st.echelon_tag}
                            </span>
                          </div>

                          <div className="mt-1.5 flex items-center justify-between text-[11px] font-mono tabular-nums text-slate-400">
                            <span>
                              周期 <b className="text-red-300">{st.zt_count}</b>板
                              {st.max_lianban >= 2 && ` · 高${st.max_lianban}`}
                              {st.zb_count > 0 && ` · 炸${st.zb_count}`}
                            </span>
                            <span className={pctColorClass(st.latest_pct_chg)}>
                              {st.latest_close != null ? `${st.latest_close.toFixed(2)} ` : ''}
                              {fmtPct(st.latest_pct_chg, 1)}
                            </span>
                          </div>

                          <div className="mt-1 flex items-center justify-between gap-2 text-[10px] text-slate-400">
                            <span className="truncate text-amber-200/80" title={st.latest_reason}>
                              {st.latest_reason || st.industry || '—'}
                            </span>
                            <span className="font-mono shrink-0 text-slate-500">
                              {(st.zt_dates || []).slice(0, 2).map((d) => d.slice(5)).join(',')}
                            </span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Footer: Choose Target Watchlist Group & Execute Import */}
        <div className="px-5 py-3.5 border-t border-terminal-border bg-terminal-elevated/70 space-y-2.5">
          {errorMsg && (
            <div className="px-3 py-1.5 rounded-lg bg-red-500/15 border border-red-500/40 text-xs text-red-200">
              {errorMsg}
            </div>
          )}

          {importResult && (
            <div className="px-3.5 py-2 rounded-lg bg-emerald-500/15 border border-emerald-500/45 text-xs text-emerald-200 flex items-center justify-between gap-2">
              <span>
                ✓ 已成功将 <b>{importResult.imported}</b> 只涨停股加入自选分组「<b>{importResult.group_name}</b>」！
              </span>
              {onJumpWatchlist && (
                <button
                  onClick={() => {
                    onJumpWatchlist(importResult.group_id);
                    onClose();
                  }}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-emerald-500/25 hover:bg-emerald-500/35 text-emerald-100 font-semibold shrink-0 transition"
                >
                  前往自选分组查看
                  <ArrowRight className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2 text-xs flex-1 min-w-[280px]">
              <div className="flex bg-terminal-bg rounded-md border border-terminal-border p-0.5 shrink-0">
                <button
                  onClick={() => setTargetMode('new')}
                  className={`px-2.5 py-1 rounded text-xs transition ${
                    targetMode === 'new' ? 'bg-amber-500/20 text-amber-200 font-semibold' : 'text-slate-400'
                  }`}
                >
                  新建自选分组
                </button>
                <button
                  onClick={() => setTargetMode('existing')}
                  disabled={existingGroups.length === 0}
                  className={`px-2.5 py-1 rounded text-xs transition disabled:opacity-40 ${
                    targetMode === 'existing' ? 'bg-amber-500/20 text-amber-200 font-semibold' : 'text-slate-400'
                  }`}
                >
                  并入已有分组
                </button>
              </div>

              {targetMode === 'new' ? (
                <>
                  <input
                    value={newGroupName}
                    onChange={(e) => setNewGroupName(e.target.value)}
                    placeholder="输入新建自选分组名称..."
                    className="flex-1 min-w-[180px] bg-terminal-bg border border-terminal-border rounded-lg px-3 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-amber-500/60"
                  />
                  <div className="flex items-center gap-1">
                    {GROUP_COLORS.map((col) => (
                      <button
                        key={col}
                        type="button"
                        onClick={() => setGroupColor(col)}
                        className={`w-4 h-4 rounded-full transition ${
                          groupColor === col ? 'ring-2 ring-white ring-offset-1 ring-offset-terminal-surface scale-110' : 'opacity-70 hover:opacity-100'
                        }`}
                        style={{ backgroundColor: col }}
                      />
                    ))}
                  </div>
                </>
              ) : (
                <select
                  value={selectedGroupId ?? ''}
                  onChange={(e) => setSelectedGroupId(Number(e.target.value))}
                  className="flex-1 min-w-[200px] bg-terminal-bg border border-terminal-border rounded-lg px-3 py-1.5 text-xs text-slate-100 focus:outline-none"
                >
                  {existingGroups.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.name} ({g.count} 只)
                    </option>
                  ))}
                </select>
              )}
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <button
                onClick={onClose}
                className="px-3.5 py-2 rounded-lg bg-terminal-bg border border-terminal-border text-xs text-slate-300 hover:text-white transition"
              >
                关闭
              </button>
              <button
                onClick={handleImport}
                disabled={importing || selectedCount === 0 || !activeConcept.trim()}
                className="px-4 py-2 rounded-lg bg-gradient-to-r from-red-500 to-amber-500 hover:from-red-400 hover:to-amber-400 text-white text-xs font-bold inline-flex items-center gap-1.5 shadow-lg shadow-red-500/20 disabled:opacity-40 transition"
              >
                {importing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Star className="w-3.5 h-3.5 fill-current" />}
                确认加入自选分组 ({selectedCount} 只)
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
