import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Flame,
  Link2,
  RefreshCw,
  Search,
  ShieldAlert,
  TrendingUp,
} from 'lucide-react';
import { api } from '../api/client';
import type { QueueItem } from '../types/market';
import { fmtPct, pctColorClass } from '../utils/format';

interface LhbRadarPageProps {
  tradeDate: string;
  onOpenStock: (tsCode: string, queue: QueueItem[], title: string) => void;
  onOpenConcept?: (conceptName: string) => void;
}

export const LhbRadarPage: React.FC<LhbRadarPageProps> = ({ tradeDate, onOpenStock, onOpenConcept }) => {
  const [tab, setTab] = useState<'hm' | 'lhb' | 'mf' | 'ann'>('hm');
  const [data, setData] = useState<any>(null);
  const [announcements, setAnnouncements] = useState<Array<any>>([]);
  const [annFilter, setAnnFilter] = useState<'all' | 'negative' | 'positive'>('all');
  const [lhbFilter, setLhbFilter] = useState<'all' | 'net_buy' | 'inst' | 'hm' | 'net_sell'>('all');
  const [lhbKeyword, setLhbKeyword] = useState('');
  const [expandedLhb, setExpandedLhb] = useState<Record<string, boolean>>({});
  const [selectedHm, setSelectedHm] = useState<any>(null);
  const [busy, setBusy] = useState(false);

  const filteredLhb = useMemo(() => {
    let list: Array<any> = [...(data?.dragon_tiger || [])];
    const kw = lhbKeyword.trim().toLowerCase();
    if (kw) {
      list = list.filter(
        (it) =>
          String(it.name || '').toLowerCase().includes(kw) ||
          String(it.ts_code || '').toLowerCase().includes(kw) ||
          String(it.reason || '').toLowerCase().includes(kw) ||
          (it.seats || []).some(
            (s: any) =>
              String(s.seat || '').toLowerCase().includes(kw) ||
              String(s.alias || '').toLowerCase().includes(kw),
          ),
      );
    }
    if (lhbFilter === 'net_buy') {
      list = list.filter((it) => Number(it.net_buy || 0) > 0).sort((a, b) => Number(b.net_buy || 0) - Number(a.net_buy || 0));
    } else if (lhbFilter === 'net_sell') {
      list = list.filter((it) => Number(it.net_buy || 0) < 0).sort((a, b) => Number(a.net_buy || 0) - Number(b.net_buy || 0));
    } else if (lhbFilter === 'inst') {
      list = list.filter((it) =>
        (it.seats || []).some((s: any) => String(s.seat || '').includes('机构专用') && Number(s.net_wan || 0) > 0),
      );
    } else if (lhbFilter === 'hm') {
      list = list.filter((it) => (it.seats || []).some((s: any) => Boolean(s.alias)));
    }
    return list;
  }, [data, lhbFilter, lhbKeyword]);

  const loadDaily = () => {
    if (!tradeDate) return;
    api.getLhbDaily(tradeDate).then(setData).catch(() => {});
  };

  const loadAnns = () => {
    api.getAnnouncements(annFilter).then((r) => setAnnouncements(r.items)).catch(() => {});
  };

  useEffect(() => {
    loadDaily();
  }, [tradeDate]);

  useEffect(() => {
    loadAnns();
  }, [annFilter]);

  const handleSyncDay = async () => {
    setBusy(true);
    try {
      await api.syncLhbDay(tradeDate);
      loadDaily();
    } finally {
      setBusy(false);
    }
  };

  const handleScanAnns = async () => {
    setBusy(true);
    try {
      await api.scanAnnouncements(tradeDate);
      loadAnns();
    } finally {
      setBusy(false);
    }
  };

  const openHmProfile = async (hmName: string) => {
    const prof = await api.getHotMoneyProfile(hmName);
    setSelectedHm(prof);
  };

  return (
    <div className="max-w-[1720px] mx-auto space-y-3">
      {/* Header & Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center bg-terminal-surface rounded-lg border border-terminal-border p-1 text-xs">
          {[
            { k: 'hm' as const, l: `🐉 官方121游资 (${data?.hot_money_trades?.length ?? 0})` },
            { k: 'lhb' as const, l: `📋 龙虎榜席位 (${data?.dragon_tiger?.length ?? 0})` },
            { k: 'mf' as const, l: `💰 板块资金流 (${data?.sector_moneyflow?.length ?? 0})` },
            { k: 'ann' as const, l: `🚨 公告扫雷 & 可转债 (${announcements.length})` },
          ].map((t) => (
            <button
              key={t.k}
              onClick={() => setTab(t.k)}
              className={`px-3 py-1.5 rounded-md font-medium transition ${
                tab === t.k ? 'bg-red-500/20 text-red-200 border border-red-500/40' : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              {t.l}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2 text-xs">
          <button
            onClick={handleSyncDay}
            disabled={busy}
            className="px-3 py-1.5 rounded-md bg-amber-500/15 hover:bg-amber-500/25 text-amber-200 border border-amber-500/40 flex items-center gap-1.5"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${busy ? 'animate-spin' : ''}`} />
            同步 {tradeDate} 游资/龙虎榜
          </button>
          <button
            onClick={handleScanAnns}
            disabled={busy}
            className="px-3 py-1.5 rounded-md bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 border border-emerald-500/40 flex items-center gap-1.5"
          >
            <ShieldAlert className="w-3.5 h-3.5" />
            免费扫描盘后公告雷
          </button>
        </div>
      </div>

      {/* Tab 1: Hot Money Ranking & Trades */}
      {tab === 'hm' && (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          <div className="xl:col-span-7 rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
            <div className="px-4 py-2.5 border-b border-terminal-border flex items-center justify-between text-xs">
              <span className="font-semibold text-slate-100 flex items-center gap-1.5">
                <Flame className="w-4 h-4 text-red-400" /> {tradeDate} 官方游资动向排行（点击游资名查次日溢价胜率）
              </span>
            </div>
            <div className="divide-y divide-terminal-border/50 max-h-[620px] overflow-y-auto">
              {(data?.hot_money_ranking || []).length === 0 ? (
                <div className="py-12 text-center text-xs text-slate-500">
                  {tradeDate} 暂无游资明细，点击右上角「同步游资/龙虎榜」一键拉取
                </div>
              ) : (
                data.hot_money_ranking.map((grp: any) => (
                  <div key={grp.hm_name} className="p-3 space-y-2 hover:bg-terminal-hover/40">
                    <div className="flex items-center justify-between">
                      <button
                        onClick={() => openHmProfile(grp.hm_name)}
                        className="text-sm font-bold text-amber-300 hover:text-amber-200 underline decoration-amber-500/40"
                      >
                        {grp.hm_name}
                      </button>
                      <span className={`font-mono text-xs font-bold ${pctColorClass(grp.total_net)}`}>
                        当日合计净额：{grp.total_net > 0 ? '+' : ''}
                        {grp.total_net.toFixed(0)}万
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {grp.stocks.map((st: any) => (
                        <button
                          key={`${grp.hm_name}-${st.ts_code}`}
                          onClick={() =>
                            onOpenStock(
                              st.ts_code,
                              grp.stocks.map((x: any) => ({
                                ts_code: x.ts_code,
                                name: x.ts_name,
                                badge: `${x.net_amount > 0 ? '+' : ''}${Math.round(x.net_amount)}万`,
                                pct_chg: x.pct_chg,
                              })),
                              `游资: ${grp.hm_name}`,
                            )
                          }
                          className={`px-2 py-1 rounded-md border text-xs font-mono transition ${
                            st.net_amount >= 0
                              ? 'bg-red-500/10 border-red-500/35 text-red-200 hover:bg-red-500/20'
                              : 'bg-emerald-500/10 border-emerald-500/35 text-emerald-200 hover:bg-emerald-500/20'
                          }`}
                        >
                          <span className="font-sans font-semibold mr-1">{st.ts_name}</span>
                          {st.net_amount > 0 ? '+' : ''}
                          {st.net_amount.toFixed(0)}万
                        </button>
                      ))}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Right: Clicked Hot Money Historical Profile */}
          <div className="xl:col-span-5 rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-3">
            <div className="text-xs font-semibold text-amber-300 flex items-center justify-between">
              <span>🔍 游资席位历史战绩透视</span>
              {selectedHm && <span className="font-mono text-slate-400">{selectedHm.hm_name}</span>}
            </div>
            {!selectedHm ? (
              <div className="py-20 text-center text-xs text-slate-500">
                点击左侧任意知名游资名称，自动统计其净买入标的次日溢价与红盘胜率
              </div>
            ) : (
              <>
                <div className="grid grid-cols-3 gap-2 font-mono text-center">
                  <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                    <div className="text-[10px] text-slate-500">近期出手</div>
                    <div className="text-base font-bold text-slate-100">{selectedHm.count}次</div>
                  </div>
                  <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                    <div className="text-[10px] text-slate-500">买后次日均涨</div>
                    <div className={`text-base font-bold ${pctColorClass(selectedHm.buy_next_day_avg_pct)}`}>
                      {fmtPct(selectedHm.buy_next_day_avg_pct)}
                    </div>
                  </div>
                  <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2">
                    <div className="text-[10px] text-slate-500">买后次日红盘率</div>
                    <div className="text-base font-bold text-amber-300">
                      {selectedHm.buy_next_day_red_rate != null ? `${selectedHm.buy_next_day_red_rate}%` : '--'}
                    </div>
                  </div>
                </div>

                <div className="divide-y divide-terminal-border/40 max-h-[460px] overflow-y-auto text-xs font-mono">
                  {selectedHm.items.map((it: any, idx: number) => (
                    <div
                      key={`${it.trade_date}-${it.ts_code}-${idx}`}
                      onClick={() => onOpenStock(it.ts_code, [{ ts_code: it.ts_code, name: it.ts_name }], selectedHm.hm_name)}
                      className="py-2 px-1.5 hover:bg-terminal-hover/60 cursor-pointer flex items-center justify-between"
                    >
                      <div>
                        <span className="text-slate-400 mr-2">{it.trade_date}</span>
                        <span className="font-sans font-semibold text-slate-100">{it.ts_name}</span>
                      </div>
                      <div className="flex items-center gap-3">
                        <span className={pctColorClass(it.net_amount)}>
                          净{it.net_amount > 0 ? '+' : ''}
                          {it.net_amount.toFixed(0)}万
                        </span>
                        <span className={`w-16 text-right ${pctColorClass(it.next_day_pct)}`}>
                          次日 {fmtPct(it.next_day_pct, 1)}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* Tab 2: Dragon Tiger Seats */}
      {tab === 'lhb' && (
        <div className="space-y-2.5">
          {/* Quick Filter Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-terminal-surface border border-terminal-border px-3.5 py-2 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              {[
                { k: 'all' as const, l: `全部 (${data?.dragon_tiger?.length ?? 0})` },
                { k: 'net_buy' as const, l: '净买入居前' },
                { k: 'inst' as const, l: '机构净买' },
                { k: 'hm' as const, l: '知名游资上榜' },
                { k: 'net_sell' as const, l: '净卖出居前' },
              ].map((f) => (
                <button
                  key={f.k}
                  onClick={() => setLhbFilter(f.k)}
                  className={`px-2.5 py-1 rounded-md border transition ${
                    lhbFilter === f.k
                      ? 'bg-amber-500/20 text-amber-200 border-amber-500/45 font-semibold'
                      : 'bg-terminal-bg text-slate-400 border-terminal-border hover:text-slate-200'
                  }`}
                >
                  {f.l}
                </button>
              ))}
            </div>
            <div className="flex items-center bg-terminal-bg border border-terminal-border rounded-md px-2 py-1">
              <Search className="w-3.5 h-3.5 text-slate-500 mr-1.5" />
              <input
                value={lhbKeyword}
                onChange={(e) => setLhbKeyword(e.target.value)}
                placeholder="搜股名/游资/营业部..."
                className="bg-transparent text-slate-200 placeholder-slate-500 focus:outline-none w-44 text-xs"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2.5">
            {filteredLhb.length === 0 ? (
              <div className="col-span-full py-12 text-center text-xs text-slate-500 rounded-xl bg-terminal-surface border border-terminal-border">
                当日暂无匹配龙虎榜数据，可调整筛选或点击右上角同步按钮
              </div>
            ) : (
              filteredLhb.map((item: any) => {
                const cardKey = `${item.ts_code}-${item.reason}`;
                const isExp = Boolean(expandedLhb[cardKey]);
                const seats = item.seats || [];
                const visibleSeats = isExp ? seats : seats.slice(0, 6);
                const lhbQueue: QueueItem[] = filteredLhb.map((x: any) => ({
                  ts_code: x.ts_code,
                  name: x.name,
                  badge: `净${Number(x.net_buy || 0) > 0 ? '+' : ''}${Math.round(Number(x.net_buy || 0))}万`,
                  pct_chg: x.pct_chg,
                  subtext: x.reason,
                }));
                return (
                  <div
                    key={cardKey}
                    onClick={() => onOpenStock(item.ts_code, lhbQueue, `${tradeDate} 龙虎榜`)}
                    className="rounded-xl bg-terminal-surface border border-terminal-border hover:border-slate-500 p-3 cursor-pointer space-y-2"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="font-bold text-sm text-slate-100 truncate">{item.name}</span>
                        <span className="font-mono text-[11px] text-slate-500">{item.ts_code.split('.')[0]}</span>
                        <span className={`font-mono text-xs font-semibold ${pctColorClass(item.pct_chg)}`}>
                          {fmtPct(item.pct_chg)}
                        </span>
                      </div>
                      <span className={`font-mono text-xs font-bold shrink-0 ${pctColorClass(item.net_buy)}`}>
                        净买 {item.net_buy > 0 ? '+' : ''}
                        {Number(item.net_buy || 0).toFixed(0)}万
                      </span>
                    </div>
                    <div className="text-[11px] text-amber-200/80 truncate" title={item.reason}>
                      {item.reason}
                    </div>
                    <div className="space-y-1 pt-1 border-t border-terminal-border/60 text-[11px]">
                      {visibleSeats.map((s: any, i: number) => (
                        <div key={i} className="flex items-center justify-between gap-2">
                          <span className="truncate text-slate-300" title={s.seat}>
                            <span className={s.side === 'buy' ? 'text-red-400 mr-1' : 'text-emerald-400 mr-1'}>
                              [{s.side === 'buy' ? '买' : '卖'}]
                            </span>
                            {s.alias && <b className="text-amber-300 mr-1">[{s.alias}]</b>}
                            {s.seat}
                          </span>
                          <span className={`font-mono shrink-0 ${pctColorClass(s.net_wan)}`}>
                            {s.net_wan > 0 ? '+' : ''}
                            {s.net_wan}万
                          </span>
                        </div>
                      ))}
                      {seats.length > 6 && (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setExpandedLhb((prev) => ({ ...prev, [cardKey]: !isExp }));
                          }}
                          className="text-[10px] text-amber-400 hover:text-amber-300 pt-0.5"
                        >
                          {isExp ? '收起席位' : `展开全部 ${seats.length} 个买/卖席位`}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      )}

      {/* Tab 3: Sector Moneyflow */}
      {tab === 'mf' && (
        <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
          <div className="px-4 py-2.5 border-b border-terminal-border text-xs font-semibold text-slate-200 flex items-center gap-1.5">
            <TrendingUp className="w-4 h-4 text-red-400" /> {tradeDate} 东财板块主力净流入排行
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs font-mono tabular-nums">
              <thead className="bg-terminal-bg/80 text-slate-400 border-b border-terminal-border text-left">
                <tr>
                  <th className="py-2 px-3">板块名称</th>
                  <th className="py-2 px-3">类别</th>
                  <th className="py-2 px-3 text-right">板块涨幅</th>
                  <th className="py-2 px-3 text-right">主力净额(亿)</th>
                  <th className="py-2 px-3 text-right">净占比%</th>
                  <th className="py-2 px-3">领涨核心股</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-terminal-border/40">
                {(data?.sector_moneyflow || []).length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-10 text-center text-slate-500 font-sans">
                      暂无板块资金流数据（可在「数据设置」运行 18:00 深度归档同步）
                    </td>
                  </tr>
                ) : (
                  data.sector_moneyflow.map((r: any) => (
                    <tr
                      key={`${r.ts_code}-${r.content_type}`}
                      onClick={() => onOpenConcept?.(r.name)}
                      className="hover:bg-terminal-hover/50 cursor-pointer"
                      title={`点击查看「${r.name}」全部成分股`}
                    >
                      <td className="py-2 px-3 font-sans font-semibold text-slate-100 hover:text-amber-300">{r.name}</td>
                      <td className="py-2 px-3 font-sans text-slate-400">{r.content_type}</td>
                      <td className={`py-2 px-3 text-right font-bold ${pctColorClass(r.pct_chg)}`}>{fmtPct(r.pct_chg)}</td>
                      <td className={`py-2 px-3 text-right font-bold ${pctColorClass(r.net_amount)}`}>
                        {r.net_amount != null ? `${(r.net_amount / 1e8).toFixed(2)}亿` : '--'}
                      </td>
                      <td className="py-2 px-3 text-right text-slate-300">
                        {r.net_amount_rate != null ? `${r.net_amount_rate.toFixed(1)}%` : '--'}
                      </td>
                      <td className="py-2 px-3 font-sans text-amber-300">{r.lead_stock || '--'}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Tab 4: Announcements Risk Radar & Convertible Bonds */}
      {tab === 'ann' && (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          <div className="xl:col-span-8 rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
            <div className="px-4 py-2.5 border-b border-terminal-border flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-100 flex items-center gap-1.5">
                <AlertTriangle className="w-4 h-4 text-red-400" /> 盘后公告自动扫雷雷达（免费东财源）
              </span>
              <div className="flex items-center gap-1 text-[11px]">
                {[
                  { k: 'all' as const, l: '全部' },
                  { k: 'negative' as const, l: '🔴 利空/雷' },
                  { k: 'positive' as const, l: '🟢 利好催化' },
                ].map((f) => (
                  <button
                    key={f.k}
                    onClick={() => setAnnFilter(f.k)}
                    className={`px-2 py-0.5 rounded border ${
                      annFilter === f.k ? 'bg-terminal-elevated text-amber-300 border-amber-500/40' : 'border-terminal-border text-slate-500'
                    }`}
                  >
                    {f.l}
                  </button>
                ))}
              </div>
            </div>
            <div className="divide-y divide-terminal-border/40 max-h-[580px] overflow-y-auto">
              {announcements.length === 0 ? (
                <div className="py-12 text-center text-xs text-slate-500">
                  点击右上角「免费扫描盘后公告雷」，自动检测自选/涨停/炸板股最新公告
                </div>
              ) : (
                announcements.map((a) => (
                  <div key={a.id} className="p-3 hover:bg-terminal-hover/50 flex items-start justify-between gap-3">
                    <div className="min-w-0 space-y-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-mono text-[11px] text-slate-500">{a.trade_date}</span>
                        <button
                          onClick={() => onOpenStock(a.ts_code, [{ ts_code: a.ts_code, name: a.name }], '公告扫描')}
                          className="text-xs font-bold text-slate-100 hover:text-amber-300"
                        >
                          {a.name} ({a.ts_code})
                        </button>
                        {(a.tags || []).map((t: string) => (
                          <span
                            key={t}
                            className={`text-[10px] px-1.5 py-0.5 rounded border ${
                              a.sentiment === 'negative'
                                ? 'bg-red-500/20 text-red-200 border-red-500/40'
                                : 'bg-emerald-500/20 text-emerald-200 border-emerald-500/40'
                            }`}
                          >
                            {t}
                          </span>
                        ))}
                      </div>
                      <a
                        href={a.url || '#'}
                        target="_blank"
                        rel="noreferrer"
                        className="block text-xs text-slate-300 hover:text-white leading-snug"
                      >
                        {a.title}
                      </a>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="xl:col-span-4 rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
            <div className="px-4 py-2.5 border-b border-terminal-border text-xs font-semibold text-purple-300 flex items-center gap-1.5">
              <Link2 className="w-4 h-4" /> 今日异动正股 ↔ 可转债联动（T+0）
            </div>
            <div className="divide-y divide-terminal-border/40 max-h-[580px] overflow-y-auto">
              {(data?.linked_bonds || []).length === 0 ? (
                <div className="py-12 text-center text-xs text-slate-500">
                  当日涨停/炸板股暂无关联可转债（请先同步每周可转债映射）
                </div>
              ) : (
                data.linked_bonds.map((cb: any) => (
                  <div
                    key={cb.bond_code}
                    onClick={() => onOpenStock(cb.stock_ts_code, [{ ts_code: cb.stock_ts_code, name: cb.stock_name }], '转债正股')}
                    className="p-3 hover:bg-terminal-hover/60 cursor-pointer flex items-center justify-between gap-2 text-xs"
                  >
                    <div>
                      <div className="font-semibold text-purple-200">
                        {cb.bond_name} <span className="font-mono text-[10px] text-slate-500">{cb.bond_code}</span>
                      </div>
                      <div className="text-[11px] text-slate-400 mt-0.5">
                        正股: <b className="text-slate-200">{cb.stock_name}</b>{' '}
                        {cb.lianban_days ? <span className="text-red-300">({cb.lianban_days}板)</span> : null}
                      </div>
                    </div>
                    <span className={`font-mono font-bold ${pctColorClass(cb.stock_pct_chg)}`}>
                      {fmtPct(cb.stock_pct_chg)}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
