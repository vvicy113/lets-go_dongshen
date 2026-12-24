import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpRight,
  ChevronDown,
  ChevronUp,
  Plus,
  RefreshCw,
  Shield,
  ShieldAlert,
  Sparkles,
  Target,
  Trash2,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import type { CombatCockpitResponse } from '../types/market';
import { fmtPct, pctColorClass } from '../utils/format';

interface HoldingRiskCockpitProps {
  tradeDate: string;
  onOpenStock?: (tsCode: string, name?: string) => void;
}

export const HoldingRiskCockpit: React.FC<HoldingRiskCockpitProps> = ({ tradeDate, onOpenStock }) => {
  const [data, setData] = useState<CombatCockpitResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [showAddForm, setShowAddForm] = useState(false);

  // Add holding form
  const [stockKw, setStockKw] = useState('');
  const [costPrice, setCostPrice] = useState('');
  const [posPct, setPosPct] = useState('30');
  const [thesis, setThesis] = useState('');
  const [saving, setSaving] = useState(false);
  const [genCode, setGenCode] = useState<string | null>(null);
  const [toast, setToast] = useState('');

  const flash = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(''), 4000);
  };

  const loadCockpit = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getCombatCockpit(tradeDate || undefined);
      setData(res);
    } catch {
      // ignore
    } finally {
      setLoading(false);
    }
  }, [tradeDate]);

  useEffect(() => {
    loadCockpit();
  }, [loadCockpit]);

  const handleSavePosition = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!stockKw.trim()) return;
    setSaving(true);
    try {
      const sr = await api.searchStocks(stockKw.trim(), 1);
      const hit = sr.items[0];
      if (!hit) {
        flash('未找到匹配股票，请输入准确代码或简称');
        return;
      }
      await api.upsertActivePosition({
        ts_code: hit.ts_code,
        cost_price: Number(costPrice) || 0,
        position_pct: Math.max(0, Math.min(100, Number(posPct) || 0)),
        thesis: thesis.trim(),
      });
      setStockKw('');
      setCostPrice('');
      setThesis('');
      setShowAddForm(false);
      flash(`已更新实盘持仓：${hit.name} (${posPct}%)`);
      await loadCockpit();
    } catch (err: any) {
      flash(`保存失败: ${err?.message || String(err)}`);
    } finally {
      setSaving(false);
    }
  };

  const handleClosePos = async (tsCode: string, name: string) => {
    await api.closeActivePosition(tsCode);
    flash(`已标记清仓：${name}`);
    await loadCockpit();
  };

  const handleGeneratePlan = async (tsCode: string, name: string, roleType: 'holding' | 'watch') => {
    setGenCode(tsCode);
    try {
      await api.generateScenarioPlan({
        ts_code: tsCode,
        trade_date: tradeDate || undefined,
        role_type: roleType,
        use_llm: true,
      });
      flash(`已为 ${name} 生成最新分情景交易计划卡（含防守线/压力区/锚定风向标）`);
      await loadCockpit();
    } catch (err: any) {
      flash(`生成计划失败: ${err?.message || String(err)}`);
    } finally {
      setGenCode(null);
    }
  };

  const handleArchivePlan = async (planId: number) => {
    await api.archiveCombatPlan(planId);
    await loadCockpit();
  };

  const risk = data?.risk;
  const riskBadgeCls =
    risk?.level === 'red'
      ? 'bg-rose-500/20 text-rose-200 border-rose-500/50'
      : risk?.level === 'amber'
      ? 'bg-amber-500/20 text-amber-200 border-amber-500/45'
      : 'bg-emerald-500/15 text-emerald-200 border-emerald-500/40';

  return (
    <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
      {/* Cockpit Header */}
      <div className="px-3.5 py-2.5 bg-terminal-elevated/60 border-b border-terminal-border flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5 flex-wrap">
          <span className="text-xs font-bold text-slate-100 inline-flex items-center gap-1.5">
            <Shield className="w-4 h-4 text-cyan-400" />
            持仓风控驾驶舱 &amp; 分情景计划卡
          </span>

          {risk && (
            <span className={`px-2 py-0.5 rounded-full text-[11px] font-mono font-semibold border inline-flex items-center gap-1 ${riskBadgeCls}`}>
              {risk.level === 'red' ? <ShieldAlert className="w-3 h-3" /> : null}
              总仓 {risk.total_position_pct}% / 上限 {risk.max_total_pct}%
              {risk.max_single_held > 0 && ` · 单票最高 ${risk.max_single_held}% (限${risk.max_single_pct}%)`}
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <button
            onClick={() => setShowAddForm((v) => !v)}
            className="px-2.5 py-1 rounded-lg bg-cyan-500/18 hover:bg-cyan-500/28 text-cyan-200 border border-cyan-500/45 text-xs font-semibold inline-flex items-center gap-1 transition"
          >
            <Plus className="w-3.5 h-3.5" />
            录入/更新持仓
          </button>
          <button
            onClick={loadCockpit}
            disabled={loading}
            className="p-1.5 rounded-lg bg-terminal-bg border border-terminal-border text-slate-400 hover:text-white"
            title="刷新持仓浮盈与计划触发状态"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
          <button
            onClick={() => setCollapsed((v) => !v)}
            className="p-1.5 rounded-lg bg-terminal-bg border border-terminal-border text-slate-400 hover:text-white"
          >
            {collapsed ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronUp className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>

      {/* Overweight / Regime Risk Alert Banner */}
      {!collapsed && risk && risk.alerts.length > 0 && (
        <div className="px-3.5 py-2 bg-rose-500/15 border-b border-rose-500/40 flex flex-col gap-1 text-xs text-rose-200">
          {risk.alerts.map((al, i) => (
            <div key={i} className="flex items-center gap-1.5 font-semibold">
              <AlertTriangle className="w-3.5 h-3.5 text-rose-400 shrink-0" />
              <span>{al}</span>
            </div>
          ))}
        </div>
      )}

      {toast && (
        <div className="px-3.5 py-1.5 bg-emerald-500/15 border-b border-emerald-500/30 text-xs text-emerald-200 flex items-center justify-between">
          <span>{toast}</span>
          <button onClick={() => setToast('')} className="text-slate-400 hover:text-white">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Quick Holding Entry Form */}
      {!collapsed && showAddForm && (
        <form
          onSubmit={handleSavePosition}
          className="p-3 bg-terminal-bg/90 border-b border-terminal-border grid grid-cols-1 sm:grid-cols-5 gap-2 text-xs"
        >
          <input
            type="text"
            value={stockKw}
            onChange={(e) => setStockKw(e.target.value)}
            placeholder="股票简称/代码 (如 东方通信)"
            required
            className="bg-terminal-surface border border-terminal-border rounded-lg px-2.5 py-1.5 text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-cyan-500"
          />
          <input
            type="number"
            step="0.01"
            value={costPrice}
            onChange={(e) => setCostPrice(e.target.value)}
            placeholder="成本价 (选填)"
            className="bg-terminal-surface border border-terminal-border rounded-lg px-2.5 py-1.5 text-slate-100 placeholder:text-slate-500 font-mono focus:outline-none focus:border-cyan-500"
          />
          <input
            type="number"
            step="5"
            min="0"
            max="100"
            value={posPct}
            onChange={(e) => setPosPct(e.target.value)}
            placeholder="仓位占比 %"
            required
            className="bg-terminal-surface border border-terminal-border rounded-lg px-2.5 py-1.5 text-slate-100 placeholder:text-slate-500 font-mono focus:outline-none focus:border-cyan-500"
          />
          <input
            type="text"
            value={thesis}
            onChange={(e) => setThesis(e.target.value)}
            placeholder="买入逻辑 (如 缩量星博反抽)"
            className="bg-terminal-surface border border-terminal-border rounded-lg px-2.5 py-1.5 text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-cyan-500"
          />
          <button
            type="submit"
            disabled={saving}
            className="px-3 py-1.5 rounded-lg bg-emerald-500/25 hover:bg-emerald-500/35 text-emerald-100 border border-emerald-500/50 font-semibold disabled:opacity-40"
          >
            {saving ? '保存中...' : '保存实盘持仓'}
          </button>
        </form>
      )}

      {!collapsed && (
        <div className="p-3 space-y-3">
          {/* Active Holdings Row */}
          {data && data.positions.length > 0 ? (
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2.5">
              {data.positions.map((pos) => (
                <div
                  key={pos.ts_code}
                  className={`rounded-lg p-2.5 border transition ${
                    pos.trigger_state === 'breach_defense'
                      ? 'bg-rose-500/12 border-rose-500/55'
                      : pos.trigger_state === 'in_reduce_zone'
                      ? 'bg-amber-500/12 border-amber-500/55'
                      : pos.overweight
                      ? 'bg-terminal-bg border-rose-500/35'
                      : 'bg-terminal-bg border-terminal-border'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <button
                        onClick={() => onOpenStock?.(pos.ts_code, pos.name)}
                        className="text-sm font-bold text-slate-100 hover:text-amber-300 inline-flex items-center gap-0.5 truncate"
                      >
                        {pos.name}
                        <ArrowUpRight className="w-3.5 h-3.5 opacity-60" />
                      </button>
                      <span className="font-mono text-[10px] text-slate-500">{pos.ts_code.slice(0, 6)}</span>
                      <span
                        className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-bold ${
                          pos.overweight ? 'bg-rose-500/25 text-rose-200' : 'bg-cyan-500/20 text-cyan-200'
                        }`}
                      >
                        仓位 {pos.position_pct}%
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="font-mono text-xs text-slate-200">{pos.current_price.toFixed(2)}</span>
                      <span className={`font-mono text-xs font-bold ${pctColorClass(pos.pct_chg)}`}>
                        {fmtPct(pos.pct_chg)}
                      </span>
                    </div>
                  </div>

                  <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-400">
                    <div className="flex items-center gap-2 font-mono">
                      {pos.cost_price > 0 && <span>成本 {pos.cost_price.toFixed(2)}</span>}
                      {pos.pnl_pct !== null && (
                        <span className={`font-bold ${pctColorClass(pos.pnl_pct)}`}>
                          浮盈 {fmtPct(pos.pnl_pct)}
                        </span>
                      )}
                      {pos.thesis && <span className="font-sans text-slate-400 truncate max-w-[140px]">· {pos.thesis}</span>}
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        onClick={() => handleGeneratePlan(pos.ts_code, pos.name, 'holding')}
                        disabled={genCode === pos.ts_code}
                        className="px-2 py-0.5 rounded bg-indigo-500/20 hover:bg-indigo-500/30 text-indigo-200 border border-indigo-500/45 text-[10px] font-semibold inline-flex items-center gap-1 disabled:opacity-40"
                      >
                        <Sparkles className={`w-3 h-3 text-amber-300 ${genCode === pos.ts_code ? 'animate-spin' : ''}`} />
                        {genCode === pos.ts_code ? '生成中...' : '生成计划卡'}
                      </button>
                      <button
                        onClick={() => handleClosePos(pos.ts_code, pos.name)}
                        className="p-1 rounded text-slate-500 hover:text-rose-300"
                        title="标记已清仓"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  </div>

                  {pos.trigger_msg && (
                    <div className="mt-1.5 px-2 py-1 rounded bg-terminal-surface/90 border border-amber-500/40 text-[11px] font-semibold text-amber-200">
                      {pos.trigger_msg}
                    </div>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div className="text-xs text-slate-500 flex items-center justify-between py-1">
              <span>尚未录入当前实盘持仓。点击右上角「录入/更新持仓」后，系统将自动接入周期仓位红灯、5 角色锚定联防告警与一键分情景交易计划卡。</span>
            </div>
          )}

          {/* Structured Scenario Combat Plan Cards */}
          {data && data.plans.length > 0 && (
            <div className="space-y-2 pt-1 border-t border-terminal-border/60">
              <div className="text-[11px] font-semibold text-slate-300 flex items-center gap-1.5">
                <Target className="w-3.5 h-3.5 text-amber-400" />
                置顶分情景作战计划卡 ({data.plans.length})
              </div>
              <div className="grid grid-cols-1 xl:grid-cols-2 gap-2.5">
                {data.plans.map((pl) => (
                  <div
                    key={pl.id}
                    className={`rounded-xl p-3 border space-y-2 ${
                      pl.trigger_state === 'breach_defense'
                        ? 'bg-rose-500/10 border-rose-500/55'
                        : pl.trigger_state === 'in_reduce_zone'
                        ? 'bg-amber-500/10 border-amber-500/55'
                        : 'bg-terminal-bg/90 border-terminal-border'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] font-bold border ${
                            pl.role_type === 'holding'
                              ? 'bg-cyan-500/20 text-cyan-200 border-cyan-500/45'
                              : 'bg-amber-500/15 text-amber-200 border-amber-500/40'
                          }`}
                        >
                          {pl.role_type === 'holding' ? '持仓应对' : pl.plan_type}
                        </span>
                        <button
                          onClick={() => onOpenStock?.(pl.ts_code, pl.name)}
                          className="text-sm font-bold text-slate-100 hover:text-amber-300"
                        >
                          {pl.name} <span className="font-mono text-[10px] text-slate-500">{pl.ts_code.slice(0, 6)}</span>
                        </button>
                        {pl.current_price > 0 && (
                          <span className={`font-mono text-xs font-bold ${pctColorClass(pl.pct_chg)}`}>
                            {pl.current_price.toFixed(2)} ({fmtPct(pl.pct_chg)})
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-1">
                        <span className="font-mono text-[10px] text-slate-500">{pl.trade_date}</span>
                        <button
                          onClick={() => handleArchivePlan(pl.id)}
                          className="p-0.5 text-slate-500 hover:text-slate-200"
                          title="归档移除计划卡"
                        >
                          <X className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>

                    {/* 4 Key Structural Price Anchors */}
                    {(pl.defense_price || pl.pivot_price || pl.reduce_zone_low) && (
                      <div className="grid grid-cols-4 gap-1.5 text-[11px] font-mono">
                        <div className="rounded bg-emerald-500/10 border border-emerald-500/30 px-2 py-1">
                          <div className="text-[10px] text-emerald-300/80 font-sans">生命防守线</div>
                          <div className="font-bold text-emerald-200">{pl.defense_price?.toFixed(2) ?? '--'}</div>
                        </div>
                        <div className="rounded bg-slate-800/80 border border-slate-700 px-2 py-1">
                          <div className="text-[10px] text-slate-400 font-sans">强弱分水岭</div>
                          <div className="font-bold text-slate-100">{pl.pivot_price?.toFixed(2) ?? '--'}</div>
                        </div>
                        <div className="rounded bg-amber-500/10 border border-amber-500/30 px-2 py-1">
                          <div className="text-[10px] text-amber-300/80 font-sans">压力减仓区</div>
                          <div className="font-bold text-amber-200">
                            {pl.reduce_zone_low?.toFixed(2) ?? '--'}~{pl.reduce_zone_high?.toFixed(2) ?? '--'}
                          </div>
                        </div>
                        <div className="rounded bg-red-500/10 border border-red-500/30 px-2 py-1">
                          <div className="text-[10px] text-red-300/80 font-sans">前高/目标</div>
                          <div className="font-bold text-red-200">{pl.target_price?.toFixed(2) ?? '--'}</div>
                        </div>
                      </div>
                    )}

                    {/* Embedded Live Anchor Wind-Vanes */}
                    {pl.anchors && pl.anchors.length > 0 && (
                      <div className="flex items-center gap-1.5 flex-wrap text-[10px]">
                        <span className="text-slate-500">盯盘锚:</span>
                        {pl.anchors.map((a, idx) => (
                          <button
                            key={idx}
                            onClick={() => onOpenStock?.(a.ts_code, a.name)}
                            className="px-1.5 py-0.5 rounded bg-terminal-surface border border-terminal-border hover:border-purple-500/50 inline-flex items-center gap-1 transition"
                          >
                            <span>
                              {a.role_icon} {a.name}
                            </span>
                            <span className={`font-mono font-bold ${pctColorClass(a.live_pct ?? a.pct_chg)}`}>
                              {fmtPct(a.live_pct ?? a.pct_chg)}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}

                    {/* AI Core Brief */}
                    {pl.ai_brief && (
                      <div className="rounded-lg bg-indigo-500/10 border border-indigo-500/25 px-2.5 py-1.5 text-[11px] text-indigo-100 leading-relaxed">
                        {pl.ai_brief}
                      </div>
                    )}

                    {/* Scenarios */}
                    {pl.scenarios && pl.scenarios.length > 0 && (
                      <div className="space-y-1">
                        {pl.scenarios.map((sc) => (
                          <div
                            key={sc.id}
                            className="rounded bg-terminal-surface/90 border border-terminal-border/70 px-2 py-1.5 text-[11px]"
                          >
                            <div className="font-semibold text-slate-200">{sc.title}</div>
                            <div className="text-slate-400 mt-0.5 leading-snug">{sc.action}</div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
