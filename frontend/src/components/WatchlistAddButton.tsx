import React, { useEffect, useRef, useState } from 'react';
import { Check, Star } from 'lucide-react';
import { api } from '../api/client';
import type { WatchlistGroup } from '../types/market';

interface WatchlistAddButtonProps {
  tsCode: string;
  tradeDate?: string;
  memberGroupIds?: number[];
  compact?: boolean;
  onChanged?: () => void;
}

export const WatchlistAddButton: React.FC<WatchlistAddButtonProps> = ({
  tsCode,
  tradeDate = '',
  memberGroupIds = [],
  compact = false,
  onChanged,
}) => {
  const [open, setOpen] = useState(false);
  const [groups, setGroups] = useState<WatchlistGroup[]>([]);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set(memberGroupIds));
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setSelectedIds(new Set(memberGroupIds));
  }, [memberGroupIds, tsCode]);

  useEffect(() => {
    if (!open) return;
    api
      .getWatchlistGroups(tradeDate)
      .then((r) => setGroups(r.groups.filter((g) => !g.group_type || g.group_type === 'manual')))
      .catch(() => {});
  }, [open, tradeDate]);

  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, []);

  const toggleGroup = async (gid: number) => {
    const next = new Set(selectedIds);
    if (next.has(gid)) {
      await api.removeWatchlistItem(gid, tsCode);
      next.delete(gid);
    } else {
      await api.addWatchlistItem({ group_id: gid, ts_code: tsCode, added_date: tradeDate });
      next.add(gid);
    }
    setSelectedIds(next);
    onChanged?.();
  };

  const inAny = selectedIds.size > 0;

  return (
    <div ref={boxRef} className="relative inline-block">
      <button
        onClick={(e) => {
          e.stopPropagation();
          setOpen((v) => !v);
        }}
        className={`inline-flex items-center gap-1 rounded-md border transition ${
          compact ? 'px-1.5 py-0.5 text-[10px]' : 'px-2 py-1 text-xs'
        } ${
          inAny
            ? 'bg-amber-500/20 text-amber-300 border-amber-500/45'
            : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-amber-300 hover:border-amber-500/40'
        }`}
        title="加入/管理自选分组"
      >
        <Star className={`w-3.5 h-3.5 ${inAny ? 'fill-amber-400 text-amber-400' : ''}`} />
        {!compact && <span>{inAny ? '已加自选' : '加自选'}</span>}
      </button>

      {open && (
        <div
          onClick={(e) => e.stopPropagation()}
          className="absolute right-0 mt-1 w-48 rounded-lg bg-terminal-surface border border-terminal-border shadow-2xl p-1.5 z-50 space-y-0.5"
        >
          <div className="px-2 py-1 text-[10px] text-slate-500 border-b border-terminal-border/70">
            选择短线自选分组
          </div>
          {groups.map((g) => {
            const active = selectedIds.has(g.id);
            return (
              <button
                key={g.id}
                onClick={() => toggleGroup(g.id)}
                className="w-full px-2 py-1.5 rounded text-left text-xs flex items-center justify-between hover:bg-terminal-hover transition"
              >
                <span className="flex items-center gap-1.5 text-slate-200 truncate">
                  <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: g.color }} />
                  <span className="truncate">{g.name}</span>
                </span>
                {active && <Check className="w-3.5 h-3.5 text-amber-400 shrink-0" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};
