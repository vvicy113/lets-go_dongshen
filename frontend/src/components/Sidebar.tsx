import React, { useEffect, useState } from 'react';
import {
  Activity,
  Bot,
  CandlestickChart,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Database,
  FileSpreadsheet,
  Flame,
  FlaskConical,
  NotebookPen,
  Radio,
  Sparkles,
  Star,
} from 'lucide-react';

export type NavTab =
  | 'overview'
  | 'chart'
  | 'diary'
  | 'watchlist'
  | 'ledger'
  | 'lhb'
  | 'special'
  | 'journal'
  | 'radar'
  | 'ai'
  | 'backtest'
  | 'data';

interface SidebarProps {
  activeTab: NavTab;
  onChangeTab: (tab: NavTab) => void;
  specialBadge?: { text: string; open: boolean } | null;
}

type NavItemDef = {
  id: NavTab;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  badge?: string;
};

const CORE_ITEMS: NavItemDef[] = [
  { id: 'overview', label: '每日复盘', icon: Activity },
  { id: 'special', label: '形态猎手', icon: Sparkles },
  { id: 'chart', label: '极速看图', icon: CandlestickChart },
  { id: 'watchlist', label: '自选/选股', icon: Star },
  { id: 'journal', label: '验证账本', icon: ClipboardCheck },
  { id: 'data', label: '数据设置', icon: Database },
];

const EXTRA_TOOLS: NavItemDef[] = [
  { id: 'diary', label: '催化日记', icon: NotebookPen },
  { id: 'lhb', label: '游资扫雷', icon: Flame },
  { id: 'radar', label: '盘中雷达', icon: Radio, badge: 'LIVE' },
  { id: 'ledger', label: '交割归因', icon: FileSpreadsheet },
  { id: 'ai', label: 'AI 助手', icon: Bot },
  { id: 'backtest', label: '回测演练', icon: FlaskConical },
];

const EXTRA_IDS = new Set<NavTab>(EXTRA_TOOLS.map((x) => x.id));

export const Sidebar: React.FC<SidebarProps> = ({ activeTab, onChangeTab, specialBadge }) => {
  const [toolsOpen, setToolsOpen] = useState<boolean>(() => EXTRA_IDS.has(activeTab));

  useEffect(() => {
    if (EXTRA_IDS.has(activeTab)) {
      setToolsOpen(true);
    }
  }, [activeTab]);

  const renderItem = (item: NavItemDef, subtle = false) => {
    const Icon = item.icon;
    const active = activeTab === item.id;
    return (
      <button
        key={item.id}
        onClick={() => onChangeTab(item.id)}
        className={`w-full flex items-center justify-center lg:justify-between gap-2 px-2.5 py-1.5 rounded-lg text-xs font-medium transition ${
          active
            ? 'bg-red-500/15 text-red-300 border border-red-500/35 shadow-sm shadow-red-500/10'
            : subtle
            ? 'text-slate-500 hover:text-slate-200 hover:bg-terminal-hover/70 border border-transparent'
            : 'text-slate-300 hover:text-slate-100 hover:bg-terminal-hover border border-transparent'
        }`}
        title={item.label}
      >
        <span className="flex items-center gap-2 min-w-0">
          <Icon className={`w-4 h-4 shrink-0 ${active ? 'text-red-400' : ''}`} />
          <span className="hidden lg:inline truncate">{item.label}</span>
        </span>
        {item.id === 'special' && specialBadge ? (
          <span
            className={`hidden lg:inline text-[9px] px-1 py-0.5 rounded border font-mono shrink-0 ${
              specialBadge.open
                ? 'bg-amber-500/20 text-amber-200 border-amber-500/45'
                : 'bg-slate-800 text-slate-400 border-slate-600'
            }`}
          >
            {specialBadge.text}
          </span>
        ) : item.badge ? (
          <span className="hidden lg:inline text-[9px] px-1 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/35 font-mono">
            {item.badge}
          </span>
        ) : null}
      </button>
    );
  };

  return (
    <aside className="w-16 lg:w-44 2xl:w-52 shrink-0 border-r border-terminal-border bg-terminal-surface flex flex-col justify-between py-2.5 px-2 select-none overflow-y-auto">
      <div className="space-y-3">
        <div className="space-y-0.5">
          <div className="hidden lg:block px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
            核心工作台
          </div>
          {CORE_ITEMS.map((item) => renderItem(item, false))}
        </div>

        <div className="border-t border-terminal-border/70 pt-2 space-y-0.5">
          <button
            onClick={() => setToolsOpen((v) => !v)}
            className="w-full flex items-center justify-center lg:justify-between px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wider text-slate-500 hover:text-slate-300 transition rounded"
            title="展开/折叠更多工具页"
          >
            <span className="hidden lg:inline">更多工具 ({EXTRA_TOOLS.length})</span>
            {toolsOpen ? (
              <ChevronDown className="w-3.5 h-3.5 shrink-0" />
            ) : (
              <ChevronRight className="w-3.5 h-3.5 shrink-0" />
            )}
          </button>
          {toolsOpen && <div className="space-y-0.5 pt-0.5">{EXTRA_TOOLS.map((item) => renderItem(item, true))}</div>}
        </div>
      </div>

      <div className="hidden lg:block px-2.5 pt-2.5 border-t border-terminal-border/60 text-[10px] text-slate-500 leading-relaxed">
        <div className="flex items-center gap-1.5 text-slate-300 font-medium mb-0.5">
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
          AI-First · V3.4.2
        </div>
        <div>看图 · 实时底座 · 验证留档</div>
      </div>
    </aside>
  );
};
