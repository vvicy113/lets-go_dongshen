import React from 'react';
import {
  Activity,
  Bot,
  CandlestickChart,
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

const GROUPS: Array<{
  title: string;
  items: Array<{ id: NavTab; label: string; icon: React.ComponentType<{ className?: string }>; badge?: string }>;
}> = [
  {
    title: '盘后复盘 · V1',
    items: [
      { id: 'overview', label: '每日复盘', icon: Activity },
      { id: 'chart', label: '极速看图', icon: CandlestickChart },
      { id: 'diary', label: '催化日记', icon: NotebookPen },
      { id: 'watchlist', label: '自选/选股', icon: Star },
    ],
  },
  {
    title: '归因与资金 · V1.5',
    items: [
      { id: 'ledger', label: '交割归因', icon: FileSpreadsheet },
      { id: 'lhb', label: '游资扫雷', icon: Flame },
    ],
  },
  {
    title: '作战与回测 · V2+',
    items: [
      { id: 'special', label: '形态猎手', icon: Sparkles },
      { id: 'journal', label: '验证账本', icon: ClipboardCheck, badge: 'NEW' },
      { id: 'radar', label: '盘中雷达', icon: Radio, badge: 'LIVE' },
      { id: 'ai', label: 'AI 助手', icon: Bot },
      { id: 'backtest', label: '回测演练', icon: FlaskConical },
      { id: 'data', label: '数据设置', icon: Database },
    ],
  },
];

export const Sidebar: React.FC<SidebarProps> = ({ activeTab, onChangeTab, specialBadge }) => {
  return (
    <aside className="w-16 lg:w-44 2xl:w-52 shrink-0 border-r border-terminal-border bg-terminal-surface flex flex-col justify-between py-2.5 px-2 select-none overflow-y-auto">
      <div className="space-y-3">
        {GROUPS.map((grp, gi) => (
          <div key={grp.title} className={gi > 0 ? 'border-t border-terminal-border/70 pt-2.5 space-y-0.5' : 'space-y-0.5'}>
            <div className="hidden lg:block px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
              {grp.title}
            </div>
            {grp.items.map((item) => {
              const Icon = item.icon;
              const active = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => onChangeTab(item.id)}
                  className={`w-full flex items-center justify-center lg:justify-between gap-2 px-2.5 py-1.5 rounded-lg text-xs font-medium transition ${
                    active
                      ? 'bg-red-500/15 text-red-300 border border-red-500/35 shadow-sm shadow-red-500/10'
                      : 'text-slate-400 hover:text-slate-100 hover:bg-terminal-hover border border-transparent'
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
            })}
          </div>
        ))}
      </div>

      <div className="hidden lg:block px-2.5 pt-2.5 border-t border-terminal-border/60 text-[10px] text-slate-500 leading-relaxed">
        <div className="flex items-center gap-1.5 text-slate-300 font-medium mb-0.5">
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
          V1→V2.5 全链路就绪
        </div>
        <div>V3 实盘接口安全隔离</div>
      </div>
    </aside>
  );
};
