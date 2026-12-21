export function fmtAmountFromYuan(yuan: number | null | undefined): string {
  if (yuan == null || yuan === 0) return '--';
  const abs = Math.abs(yuan);
  const sign = yuan < 0 ? '-' : '';
  if (abs >= 1e12) return `${sign}${(abs / 1e12).toFixed(2)}万亿`;
  if (abs >= 1e8) return `${sign}${(abs / 1e8).toFixed(1)}亿`;
  if (abs >= 1e4) return `${sign}${(abs / 1e4).toFixed(0)}万`;
  return `${sign}${abs.toFixed(0)}`;
}

export function fmtDeltaYi(yuan: number | null | undefined): string {
  if (yuan == null) return '';
  const yi = yuan / 1e8;
  const sign = yi > 0 ? '+' : '';
  return `${sign}${yi.toFixed(0)}亿`;
}

export function fmtSealWan(wan: number | null | undefined): string {
  if (wan == null || wan === 0) return '--';
  if (Math.abs(wan) >= 10000) return `${(wan / 10000).toFixed(2)}亿`;
  return `${wan.toFixed(0)}万`;
}

export function fmtPct(val: number | null | undefined, digits = 2): string {
  if (val == null || Number.isNaN(val)) return '--';
  const sign = val > 0 ? '+' : '';
  return `${sign}${val.toFixed(digits)}%`;
}

export function pctColorClass(val: number | null | undefined): string {
  if (val == null || Math.abs(val) < 0.005) return 'text-slate-400';
  return val > 0 ? 'text-red-400' : 'text-emerald-400';
}

export function sealStyleMeta(style: string): { label: string; cls: string } {
  switch (style) {
    case 'yizi':
      return { label: '一字', cls: 'bg-amber-500/20 text-amber-300 border-amber-500/40' };
    case 't_board':
      return { label: 'T字', cls: 'bg-purple-500/20 text-purple-300 border-purple-500/40' };
    case 'miao':
      return { label: '秒板', cls: 'bg-rose-500/20 text-rose-300 border-rose-500/40' };
    case 'lan':
      return { label: '烂板', cls: 'bg-cyan-500/20 text-cyan-300 border-cyan-500/40' };
    default:
      return { label: '换手', cls: 'bg-slate-700/60 text-slate-300 border-slate-600/60' };
  }
}

export function boardBadgeMeta(board: string, isSt?: boolean | number): { label: string; cls: string } | null {
  if (isSt) return { label: 'ST', cls: 'bg-yellow-500/20 text-yellow-300 border-yellow-500/40' };
  if (board === 'chinext' || board === 'star') {
    return { label: '20cm', cls: 'bg-cyan-500/15 text-cyan-300 border-cyan-500/35' };
  }
  if (board === 'bse') {
    return { label: '30cm', cls: 'bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-500/35' };
  }
  return null;
}

export const EMOTION_PHASES = [
  { key: '冰点', cls: 'bg-sky-500/20 text-sky-300 border-sky-500/40' },
  { key: '混沌', cls: 'bg-slate-600/30 text-slate-300 border-slate-500/40' },
  { key: '启动', cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40' },
  { key: '发酵', cls: 'bg-amber-500/20 text-amber-300 border-amber-500/40' },
  { key: '高潮', cls: 'bg-red-500/20 text-red-300 border-red-500/40' },
  { key: '分歧', cls: 'bg-purple-500/20 text-purple-300 border-purple-500/40' },
  { key: '退潮', cls: 'bg-teal-500/20 text-teal-300 border-teal-500/40' },
];

export function weekdayLabel(dateStr: string): string {
  if (!dateStr) return '';
  const dt = new Date(`${dateStr}T00:00:00`);
  if (Number.isNaN(dt.getTime())) return '';
  const days = ['日', '一', '二', '三', '四', '五', '六'];
  return `周${days[dt.getDay()]}`;
}
