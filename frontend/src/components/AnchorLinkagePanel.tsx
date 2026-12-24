import React, { useCallback, useEffect, useState } from 'react';
import {
  ArrowUpRight,
  GitCompare,
  Link2,
  Pin,
  PinOff,
  RefreshCw,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import type { AnchorStockItem, StockAnchorsResponse } from '../types/market';
import { fmtPct, fmtSealWan, pctColorClass } from '../utils/format';

interface AnchorLinkagePanelProps {
  tsCode: string;
  tradeDate: string;
  activeOverlayCode?: string | null;
  onToggleOverlay?: (anchor: AnchorStockItem | null) => void;
  onSelectStock?: (tsCode: string, name?: string) => void;
  compact?: boolean;
  onSummaryLoaded?: (anchors: AnchorStockItem[]) => void;
}

const ROLE_BADGE_CLS: Record<string, string> = {
  amber: 'bg-amber-500/15 text-amber-200 border-amber-500/40',
  red: 'bg-red-500/15 text-red-200 border-red-500/40',
  cyan: 'bg-cyan-500/15 text-cyan-200 border-cyan-500/40',
  purple: 'bg-purple-500/15 text-purple-200 border-purple-500/40',
  emerald: 'bg-emerald-500/15 text-emerald-200 border-emerald-500/40',
  blue: 'bg-blue-500/15 text-blue-200 border-blue-500/40',
  slate: 'bg-slate-700/50 text-slate-300 border-slate-600/60',
};

export const AnchorLinkagePanel: React.FC<AnchorLinkagePanelProps> = ({
  tsCode,
  tradeDate,
  activeOverlayCode,
  onToggleOverlay,
  onSelectStock,
  compact = false,
  onSummaryLoaded,
}) => {
  const [data, setData] = useState<StockAnchorsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [pinInput, setPinInput] = useState('');
  const [pinning, setPinning] = useState(false);

  const loadAnchors = useCallback(
    async (refresh = false) => {
      if (!tsCode) return;
      setLoading(true);
      try {
        const res = await api.getStockAnchors(tsCode, tradeDate || undefined, refresh);
        setData(res);
        onSummaryLoaded?.(res.anchors || []);
      } catch {
        // ignore transient error
      } finally {
        setLoading(false);
      }
    },
    [tsCode, tradeDate],
  );

  useEffect(() => {
    loadAnchors(false);
  }, [loadAnchors]);

  const handleOverride = async (anchorCode: string, action: 'pin' | 'mute' | 'clear') => {
    await api.setAnchorOverride({ ts_code: tsCode, anchor_code: anchorCode, action });
    await loadAnchors(false);
  };

  const handleManualPin = async (e: React.FormEvent) => {
    e.preventDefault();
    const kw = pinInput.trim();
    if (!kw) return;
    setPinning(true);
    try {
      const sr = await api.searchStocks(kw, 1);
      const hit = sr.items[0];
      if (hit && hit.ts_code !== tsCode) {
        await api.setAnchorOverride({ ts_code: tsCode, anchor_code: hit.ts_code, action: 'pin', remark: '手动钉选' });
        setPinInput('');
        await loadAnchors(false);
      }
    } finally {
      setPinning(false);
    }
  };

  return (
    <div className="rounded-xl bg-terminal-surface border border-terminal-border flex flex-col overflow-hidden h-full">
      <div className="px-3 py-2 border-b border-terminal-border bg-terminal-elevated/60 flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-1.5 min-w-0">
          <Link2 className="w-3.5 h-3.5 text-purple-400 shrink-0" />
          <span className="text-xs font-bold text-slate-100 truncate">五角色锚定联防</span>
          {data && (
            <span className="text-[10px] font-mono text-slate-400">
              {data.anchors.length}股
            </span>
          )}
        </div>
        <button
          onClick={() => loadAnchors(true)}
          disabled={loading}
          className="p-1 rounded text-slate-400 hover:text-white hover:bg-terminal-hover disabled:opacity-40"
          title="重算分钟级 Lead-Lag 先导滞后关系"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
        </button>
      </div>

      {/* Anchor List */}
      <div className="flex-1 overflow-y-auto divide-y divide-terminal-border/50">
        {loading && !data ? (
          <div className="py-8 text-center text-xs text-slate-500">计算四层联动图谱中...</div>
        ) : !data || data.anchors.length === 0 ? (
          <div className="py-8 text-center text-xs text-slate-500">暂无显著锚定股</div>
        ) : (
          data.anchors.map((a) => {
            const isOverlay = activeOverlayCode === a.ts_code;
            const badgeCls = ROLE_BADGE_CLS[a.role_color] || ROLE_BADGE_CLS.slate;
            return (
              <div
                key={a.ts_code}
                className={`p-2.5 transition ${
                  isOverlay ? 'bg-amber-500/12 border-l-2 border-l-amber-400' : 'hover:bg-terminal-hover/50'
                }`}
              >
                <div className="flex items-center justify-between gap-1.5">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border shrink-0 ${badgeCls}`}>
                      {a.role_icon} {compact ? a.role_short : a.role_label}
                    </span>
                    <button
                      onClick={() => onSelectStock?.(a.ts_code, a.name)}
                      className="text-xs font-bold text-slate-100 hover:text-amber-300 truncate transition inline-flex items-center gap-0.5"
                      title={`切换查看 ${a.name} (${a.ts_code})`}
                    >
                      {a.name}
                      <ArrowUpRight className="w-3 h-3 opacity-60 shrink-0" />
                    </button>
                  </div>
                  <div className={`font-mono text-xs font-bold shrink-0 ${pctColorClass(a.pct_chg)}`}>
                    {fmtPct(a.pct_chg)}
                  </div>
                </div>

                {/* Status / Lead-Lag / Seal strip */}
                <div className="mt-1 flex items-center justify-between gap-1 text-[10px] text-slate-400">
                  <div className="flex items-center gap-1 flex-wrap min-w-0">
                    <span className="font-mono text-slate-500">{a.ts_code.slice(0, 6)}</span>
                    {a.status_tag !== 'normal' && (
                      <span
                        className={`px-1 rounded font-semibold ${
                          a.is_dt
                            ? 'bg-emerald-500/20 text-emerald-300'
                            : a.is_zt
                            ? 'bg-red-500/20 text-red-300'
                            : a.is_zb
                            ? 'bg-amber-500/20 text-amber-300'
                            : 'bg-slate-800 text-slate-300'
                        }`}
                      >
                        {a.status_tag}
                      </span>
                    )}
                    {a.first_seal_time && <span className="font-mono text-amber-300/90">{a.first_seal_time.slice(0, 5)}封</span>}
                    {a.seal_amount_wan != null && a.seal_amount_wan > 0 && (
                      <span className="font-mono text-red-300/90">封{fmtSealWan(a.seal_amount_wan)}</span>
                    )}
                    {a.lead_mins > 0 && (
                      <span className="px-1 rounded bg-purple-500/20 text-purple-200 border border-purple-500/35">
                        领先+{a.lead_mins}分
                      </span>
                    )}
                  </div>
                  <span className="font-mono text-slate-500 shrink-0" title="四层融合联动分">
                    联{a.base_score.toFixed(0)}
                  </span>
                </div>

                {/* Shared tags + Action buttons */}
                <div className="mt-1.5 flex items-center justify-between gap-1.5">
                  <div className="flex items-center gap-1 flex-wrap min-w-0">
                    {(a.shared_tags || []).slice(0, compact ? 2 : 3).map((tg, idx) => (
                      <span
                        key={idx}
                        className="px-1 py-0.2 rounded bg-terminal-bg border border-terminal-border/70 text-[10px] text-slate-400 truncate max-w-[84px]"
                      >
                        {tg}
                      </span>
                    ))}
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    {onToggleOverlay && (
                      <button
                        onClick={() => onToggleOverlay(isOverlay ? null : a)}
                        className={`px-1.5 py-0.5 rounded text-[10px] font-medium border inline-flex items-center gap-0.5 transition ${
                          isOverlay
                            ? 'bg-amber-500/25 text-amber-100 border-amber-400/60'
                            : 'bg-terminal-bg text-slate-300 border-terminal-border hover:border-amber-500/50 hover:text-amber-200'
                        }`}
                        title="在分时图上同屏叠画该锚定股走势，直观对比谁带谁"
                      >
                        <GitCompare className="w-2.5 h-2.5" />
                        {isOverlay ? '取消叠画' : '叠分时'}
                      </button>
                    )}
                    <button
                      onClick={() => handleOverride(a.ts_code, a.is_pinned ? 'clear' : 'pin')}
                      className={`p-0.5 rounded border transition ${
                        a.is_pinned
                          ? 'bg-blue-500/20 text-blue-300 border-blue-500/40'
                          : 'text-slate-500 border-transparent hover:text-blue-300'
                      }`}
                      title={a.is_pinned ? '取消人工钉选' : '人工钉选为常驻锚定股'}
                    >
                      {a.is_pinned ? <PinOff className="w-3 h-3" /> : <Pin className="w-3 h-3" />}
                    </button>
                    {!a.is_pinned && (
                      <button
                        onClick={() => handleOverride(a.ts_code, 'mute')}
                        className="p-0.5 rounded text-slate-500 hover:text-rose-300 transition"
                        title="屏蔽该锚定股"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* Quick Manual Pin Footer */}
      <form
        onSubmit={handleManualPin}
        className="p-2 border-t border-terminal-border bg-terminal-bg/80 flex items-center gap-1.5 shrink-0"
      >
        <input
          type="text"
          value={pinInput}
          onChange={(e) => setPinInput(e.target.value)}
          placeholder="钉选自定义锚(代码/简称)..."
          className="flex-1 min-w-0 bg-terminal-surface border border-terminal-border rounded px-2 py-1 text-[11px] text-slate-200 placeholder:text-slate-500 focus:outline-none focus:border-purple-500/60"
        />
        <button
          type="submit"
          disabled={pinning || !pinInput.trim()}
          className="px-2 py-1 rounded bg-purple-500/20 hover:bg-purple-500/30 text-purple-200 border border-purple-500/40 text-[11px] font-semibold disabled:opacity-40 shrink-0"
        >
          钉选
        </button>
      </form>
    </div>
  );
};
