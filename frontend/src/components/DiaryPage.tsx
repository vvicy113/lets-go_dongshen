import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  NotebookPen,
  Plus,
  Save,
  Search,
  Sparkles,
  Star,
  Trash2,
} from 'lucide-react';
import { api } from '../api/client';
import type { DailyReviewData, ExtractedStock, QueueItem, TradePlanItem, WatchlistGroup } from '../types/market';
import { EMOTION_PHASES, fmtPct, pctColorClass } from '../utils/format';

interface DiaryPageProps {
  tradeDate: string;
  onSelectDate: (d: string) => void;
  onOpenStock: (tsCode: string, queue: QueueItem[], title: string) => void;
  onEmotionUpdated: (phase: string) => void;
}

export const DiaryPage: React.FC<DiaryPageProps> = ({
  tradeDate,
  onSelectDate,
  onOpenStock,
  onEmotionUpdated,
}) => {
  const [review, setReview] = useState<DailyReviewData | null>(null);
  const [history, setHistory] = useState<
    Array<{
      trade_date: string;
      emotion_phase: string;
      kaipanla_text: string;
      tomorrow_plan: string;
      score: number | null;
      kpl_market_score: number | null;
    }>
  >([]);
  const [searchQ, setSearchQ] = useState('');
  const [filterPhase, setFilterPhase] = useState('');

  // Editable fields
  const [emotionPhase, setEmotionPhase] = useState('');
  const [kaipanlaText, setKaipanlaText] = useState('');
  const [mainThemesNote, setMainThemesNote] = useState('');
  const [tomorrowPlan, setTomorrowPlan] = useState('');
  const [selfReview, setSelfReview] = useState('');
  const [score, setScore] = useState<number | null>(null);
  const [kplScore, setKplScore] = useState<string>('');
  const [kplHotSector, setKplHotSector] = useState('');
  const [kplHotStocks, setKplHotStocks] = useState('');
  const [showKplRef, setShowKplRef] = useState(false);

  const [extracted, setExtracted] = useState<ExtractedStock[]>([]);
  const [groups, setGroups] = useState<WatchlistGroup[]>([]);
  const [targetGroupId, setTargetGroupId] = useState<number>(1);
  const [saveMsg, setSaveMsg] = useState('');
  const [saving, setSaving] = useState(false);
  const [plans, setPlans] = useState<TradePlanItem[]>([]);
  const [planCode, setPlanCode] = useState('');
  const [planType, setPlanType] = useState('强转强');
  const [planBuy, setPlanBuy] = useState('');
  const [planAbort, setPlanAbort] = useState('');
  const [planPos, setPlanPos] = useState('20');

  const loadHistory = () => {
    api.getReviewHistory(searchQ, filterPhase).then((r) => setHistory(r.items)).catch(() => {});
  };

  useEffect(() => {
    loadHistory();
  }, [searchQ, filterPhase]);

  useEffect(() => {
    api.getWatchlistGroups(tradeDate).then((r) => {
      setGroups(r.groups);
      if (r.groups.length > 0) setTargetGroupId(r.groups[0].id);
    });
  }, [tradeDate]);

  useEffect(() => {
    if (!tradeDate) return;
    api.getReview(tradeDate).then((r) => {
      setReview(r);
      setEmotionPhase(r.emotion_phase || '');
      setKaipanlaText(r.kaipanla_text || '');
      setMainThemesNote(r.main_themes_note || '');
      setTomorrowPlan(r.tomorrow_plan || '');
      setSelfReview(r.self_review || '');
      setScore(r.score ?? null);
      setKplScore(r.kpl_market_score != null ? String(r.kpl_market_score) : '');
      setKplHotSector(r.kpl_hot_sector_note || '');
      setKplHotStocks(r.kpl_hot_stocks_note || '');
      setExtracted(r.extracted_stocks || []);
      setPlans(r.plans || []);
    });
  }, [tradeDate]);

  // Live stock entity extraction as user pastes text
  useEffect(() => {
    const combined = `${kaipanlaText}\n${mainThemesNote}\n${tomorrowPlan}`;
    if (!combined.trim()) {
      setExtracted([]);
      return;
    }
    const timer = setTimeout(() => {
      api
        .extractStocks(combined, tradeDate)
        .then((res) => setExtracted(res.items))
        .catch(() => {});
    }, 350);
    return () => clearTimeout(timer);
  }, [kaipanlaText, mainThemesNote, tomorrowPlan, tradeDate]);

  const handleSave = async () => {
    if (!tradeDate) return;
    setSaving(true);
    try {
      const res = await api.saveReview(tradeDate, {
        emotion_phase: emotionPhase,
        kaipanla_text: kaipanlaText,
        main_themes_note: mainThemesNote,
        tomorrow_plan: tomorrowPlan,
        self_review: selfReview,
        score,
        kpl_market_score: kplScore.trim() ? Number(kplScore) : null,
        kpl_hot_sector_note: kplHotSector,
        kpl_hot_stocks_note: kplHotStocks,
      });
      setExtracted(res.extracted_stocks || []);
      onEmotionUpdated(emotionPhase);
      loadHistory();
      setSaveMsg('复盘已保存并完成自动识股归档');
      setTimeout(() => setSaveMsg(''), 3000);
    } finally {
      setSaving(false);
    }
  };

  const handleBatchAdd = async () => {
    if (extracted.length === 0) return;
    const res = await api.batchAddWatchlist(
      targetGroupId,
      extracted.map((x) => x.ts_code),
      tradeDate,
      '日记提取',
    );
    setSaveMsg(`已将 ${res.added} 只标的批量加入自选分组`);
    setTimeout(() => setSaveMsg(''), 3000);
  };

  const extractedQueue: QueueItem[] = extracted.map((x) => ({
    ts_code: x.ts_code,
    name: x.name,
    badge: x.status_badge || '催化',
    pct_chg: x.pct_chg,
    subtext: x.reason || x.industry,
  }));

  return (
    <div className="max-w-[1720px] mx-auto grid grid-cols-1 lg:grid-cols-12 gap-3 min-h-[680px]">
      {/* Left: Searchable History */}
      <div className="lg:col-span-3 rounded-xl bg-terminal-surface border border-terminal-border flex flex-col overflow-hidden max-h-[calc(100vh-88px)]">
        <div className="p-3 border-b border-terminal-border space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
              <NotebookPen className="w-4 h-4 text-amber-400" /> 历史催化复盘库
            </span>
            <span className="text-[11px] font-mono text-slate-500">{history.length} 篇</span>
          </div>
          <div className="flex items-center gap-1.5 px-2 py-1.5 rounded-lg bg-terminal-bg border border-terminal-border">
            <Search className="w-3.5 h-3.5 text-slate-500" />
            <input
              value={searchQ}
              onChange={(e) => setSearchQ(e.target.value)}
              placeholder="全文检索催化/题材/标的..."
              className="w-full bg-transparent text-xs text-slate-200 placeholder-slate-500 focus:outline-none"
            />
          </div>
          <div className="flex flex-wrap gap-1">
            <button
              onClick={() => setFilterPhase('')}
              className={`text-[10px] px-1.5 py-0.5 rounded border ${
                !filterPhase ? 'bg-terminal-elevated text-amber-300 border-amber-500/40' : 'border-terminal-border text-slate-500'
              }`}
            >
              全部
            </button>
            {EMOTION_PHASES.map((p) => (
              <button
                key={p.key}
                onClick={() => setFilterPhase(filterPhase === p.key ? '' : p.key)}
                className={`text-[10px] px-1.5 py-0.5 rounded border ${
                  filterPhase === p.key ? p.cls : 'border-terminal-border text-slate-500 hover:text-slate-300'
                }`}
              >
                {p.key}
              </button>
            ))}
          </div>
        </div>

        <div className="flex-1 overflow-y-auto divide-y divide-terminal-border/40">
          {history.length === 0 ? (
            <div className="p-6 text-center text-xs text-slate-500">
              暂无历史复盘记录，写下今天第一篇吧
            </div>
          ) : (
            history.map((h) => (
              <button
                key={h.trade_date}
                onClick={() => onSelectDate(h.trade_date)}
                className={`w-full p-2.5 text-left transition ${
                  h.trade_date === tradeDate
                    ? 'bg-red-500/12 border-l-2 border-l-red-400'
                    : 'hover:bg-terminal-hover/60 border-l-2 border-l-transparent'
                }`}
              >
                <div className="flex items-center justify-between text-xs font-mono">
                  <span className="font-semibold text-slate-200">{h.trade_date}</span>
                  <div className="flex items-center gap-1.5">
                    {h.kpl_market_score != null && (
                      <span className="text-[10px] text-amber-300">强{h.kpl_market_score}</span>
                    )}
                    {h.emotion_phase && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-terminal-bg border border-terminal-border text-amber-200">
                        {h.emotion_phase}
                      </span>
                    )}
                  </div>
                </div>
                <div className="mt-1 text-[11px] text-slate-400 line-clamp-2">
                  {h.tomorrow_plan || h.kaipanla_text || '仅标记情绪阶段'}
                </div>
              </button>
            ))
          )}
        </div>
      </div>

      {/* Center: 2-Minute Lightweight Catalyst & Plan Editor */}
      <div className="lg:col-span-6 rounded-xl bg-terminal-surface border border-terminal-border p-4 space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-terminal-border">
          <div>
            <h1 className="text-base font-bold text-slate-100 font-mono">
              {tradeDate} · 晚间 2 分钟轻量复盘台
            </h1>
            <p className="text-[11px] text-slate-500 mt-0.5">
              涨停/炸板/竞价/题材逻辑已全自动入库，这里只需贴突发催化与写明日预案
            </p>
          </div>
          <div className="flex items-center gap-2">
            {saveMsg && (
              <span className="text-xs text-emerald-400 flex items-center gap-1">
                <CheckCircle2 className="w-3.5 h-3.5" /> {saveMsg}
              </span>
            )}
            <button
              onClick={handleSave}
              disabled={saving}
              className="px-3.5 py-1.5 rounded-lg bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/40 text-xs font-semibold flex items-center gap-1.5 transition"
            >
              <Save className="w-3.5 h-3.5" />
              {saving ? '保存中...' : '保存复盘'}
            </button>
          </div>
        </div>

        {/* Emotion Phase Picker */}
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-slate-400">今日情绪周期：</span>
          {EMOTION_PHASES.map((p) => {
            const active = emotionPhase === p.key;
            return (
              <button
                key={p.key}
                onClick={() => setEmotionPhase(active ? '' : p.key)}
                className={`text-xs px-2.5 py-1 rounded-md border transition ${
                  active ? p.cls : 'border-terminal-border text-slate-400 hover:text-slate-200'
                }`}
              >
                {p.key}
              </button>
            );
          })}
        </div>

        {/* Catalyst Paste Area */}
        <div className="space-y-1.5">
          <label className="text-xs font-semibold text-amber-300 flex items-center justify-between">
            <span>📋 盘中突发异动 / 晚间催化快讯（粘贴即自动识别股票）</span>
            <span className="text-[11px] font-normal text-slate-500">支持任意文字与 6 位代码</span>
          </label>
          <textarea
            value={kaipanlaText}
            onChange={(e) => setKaipanlaText(e.target.value)}
            rows={5}
            placeholder="例如：10:15 宇树发布新款人形机器人催化板块脉冲，大业股份3板领涨；盘后工信部印发低空安全文件，关注吉大正元(003029)次日承接..."
            className="w-full rounded-lg bg-terminal-bg border border-terminal-border p-3 text-xs text-slate-100 placeholder-slate-600 focus:outline-none focus:border-amber-500/60 leading-relaxed"
          />
        </div>

        {/* Collapsible Optional Kaipanla Proprietary Reference */}
        <div className="rounded-lg bg-terminal-bg/70 border border-terminal-border overflow-hidden">
          <button
            onClick={() => setShowKplRef((v) => !v)}
            className="w-full px-3 py-2 flex items-center justify-between text-xs text-slate-400 hover:text-slate-200"
          >
            <span>开盘啦闭源独家指标参考（可选填：综合强度分 / 最强板块强度 / 人气热股）</span>
            {showKplRef ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
          </button>
          {showKplRef && (
            <div className="px-3 pb-3 grid grid-cols-1 md:grid-cols-3 gap-2">
              <input
                type="number"
                value={kplScore}
                onChange={(e) => setKplScore(e.target.value)}
                placeholder="市场强度分 (0-100)"
                className="bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5 text-xs font-mono text-slate-200 focus:outline-none"
              />
              <input
                value={kplHotSector}
                onChange={(e) => setKplHotSector(e.target.value)}
                placeholder="最强板块及强度 (如 机器人 5400)"
                className="bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none"
              />
              <input
                value={kplHotStocks}
                onChange={(e) => setKplHotStocks(e.target.value)}
                placeholder="开盘啦实时人气前排备注"
                className="bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none"
              />
            </div>
          )}
        </div>

        {/* Main Themes Note */}
        <div className="space-y-1.5">
          <label className="text-xs font-semibold text-slate-200">🧭 今日主线逻辑与核心锚定（总龙头 / 中军 / 补涨）</label>
          <textarea
            value={mainThemesNote}
            onChange={(e) => setMainThemesNote(e.target.value)}
            rows={3}
            placeholder="记录今天真正有持续性的核心主线与梯队身位..."
            className="w-full rounded-lg bg-terminal-bg border border-terminal-border p-2.5 text-xs text-slate-100 placeholder-slate-600 focus:outline-none focus:border-amber-500/60"
          />
        </div>

        {/* Tomorrow Plan */}
        <div className="space-y-1.5">
          <label className="text-xs font-semibold text-red-300">📌 明日盘前交易预案（竞价 / 强转强 / 低吸 / 止损纪律）</label>
          <textarea
            value={tomorrowPlan}
            onChange={(e) => setTomorrowPlan(e.target.value)}
            rows={4}
            placeholder="写清明日早盘 09:15-09:25 重点观察哪几个锚定标的、什么竞价条件做弱转强、什么情况空仓防守..."
            className="w-full rounded-lg bg-terminal-bg border border-terminal-border p-2.5 text-xs text-slate-100 placeholder-slate-600 focus:outline-none focus:border-red-500/50"
          />
        </div>

        {/* Structured Tomorrow Condition Cards -> Pinned Directly onto Live Radar! */}
        <div className="rounded-lg bg-terminal-bg/80 border border-red-500/30 p-3 space-y-2.5">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold text-amber-300">
              🎯 明日结构化条件单（自动置顶至次日「盘中雷达」顶部对照执行）
            </span>
            <span className="text-[10px] font-mono text-slate-500">{plans.length} 只计划标的</span>
          </div>
          <div className="space-y-1.5 text-xs">
            <div className="grid grid-cols-12 gap-1.5">
              <input
                value={planCode}
                onChange={(e) => setPlanCode(e.target.value)}
                placeholder="股票代码 (如 000721)"
                className="col-span-4 bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5 font-mono text-slate-100"
              />
              <select
                value={planType}
                onChange={(e) => setPlanType(e.target.value)}
                className="col-span-3 bg-terminal-surface border border-terminal-border rounded px-2 py-1.5 text-slate-200"
              >
                <option value="强转强">强转强</option>
                <option value="分歧低吸">分歧低吸</option>
                <option value="反包打板">反包打板</option>
                <option value="龙头接力">龙头接力</option>
                <option value="核按钮观察">核按钮观察</option>
              </select>
              <div className="col-span-3 flex items-center bg-terminal-surface border border-terminal-border rounded px-2">
                <span className="text-[10px] text-slate-400 shrink-0 mr-1">仓位≤</span>
                <input
                  type="number"
                  value={planPos}
                  onChange={(e) => setPlanPos(e.target.value)}
                  className="w-full bg-transparent py-1.5 font-mono text-slate-100 focus:outline-none"
                />
                <span className="text-[10px] text-slate-400 shrink-0">%</span>
              </div>
              <button
                onClick={async () => {
                  if (!planCode.trim() || !tradeDate) return;
                  await api.upsertTradePlan({
                    trade_date: tradeDate,
                    ts_code: planCode.trim(),
                    plan_type: planType,
                    buy_condition: planBuy,
                    abort_condition: planAbort,
                    target_position_pct: planPos ? Number(planPos) : null,
                  });
                  const updated = await api.getTradePlans(tradeDate);
                  setPlans(updated.items || []);
                  setPlanCode('');
                  setPlanBuy('');
                  setPlanAbort('');
                }}
                className="col-span-2 px-2 py-1.5 rounded bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/40 flex items-center justify-center gap-1 font-semibold"
              >
                <Plus className="w-3.5 h-3.5" /> 添加
              </button>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-1.5">
              <input
                value={planBuy}
                onChange={(e) => setPlanBuy(e.target.value)}
                placeholder="买点条件 (如: 高开2~5%放量承接买)"
                className="bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5 text-slate-100"
              />
              <input
                value={planAbort}
                onChange={(e) => setPlanAbort(e.target.value)}
                placeholder="放弃/止损条件 (如: 竞价核按钮<-4%放弃)"
                className="bg-terminal-surface border border-terminal-border rounded px-2.5 py-1.5 text-slate-100"
              />
            </div>
          </div>
          {plans.length > 0 && (
            <div className="space-y-1">
              {plans.map((p) => (
                <div
                  key={p.id}
                  className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded bg-terminal-surface border border-terminal-border text-xs"
                >
                  <div className="flex items-center gap-2 flex-wrap min-w-0">
                    <span className="font-semibold text-slate-100">{p.name}</span>
                    <span className="font-mono text-[10px] text-slate-500">{p.ts_code}</span>
                    <span className="text-[10px] px-1 rounded bg-amber-500/20 text-amber-200">{p.plan_type}</span>
                    {p.buy_condition && <span className="text-[11px] text-emerald-300">买: {p.buy_condition}</span>}
                    {p.abort_condition && <span className="text-[11px] text-red-300">弃: {p.abort_condition}</span>}
                    {p.target_position_pct != null && (
                      <span className="text-[10px] font-mono text-slate-400">仓≤{p.target_position_pct}%</span>
                    )}
                  </div>
                  <button
                    onClick={async () => {
                      await api.deleteTradePlan(p.id);
                      setPlans((prev) => prev.filter((x) => x.id !== p.id));
                    }}
                    className="text-slate-500 hover:text-red-400 shrink-0"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Self Review & Score */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between">
            <label className="text-xs font-semibold text-slate-300">🔁 今日盘后自检（对照昨日预案是否知行合一）</label>
            <div className="flex items-center gap-1">
              <span className="text-[11px] text-slate-500 mr-1">执行自评:</span>
              {[1, 2, 3, 4, 5].map((n) => (
                <button
                  key={n}
                  onClick={() => setScore(n)}
                  className={`text-sm transition ${score && n <= score ? 'text-amber-400' : 'text-slate-600 hover:text-amber-300'}`}
                >
                  ★
                </button>
              ))}
            </div>
          </div>
          <textarea
            value={selfReview}
            onChange={(e) => setSelfReview(e.target.value)}
            rows={2}
            placeholder="今天有没有追高杂毛、有没有遵守预案纪律..."
            className="w-full rounded-lg bg-terminal-bg border border-terminal-border p-2.5 text-xs text-slate-100 placeholder-slate-600 focus:outline-none"
          />
        </div>
      </div>

      {/* Right: Auto-Extracted Stocks + Yesterday's Plan Comparison */}
      <div className="lg:col-span-3 space-y-3">
        <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
          <div className="px-3 py-2.5 border-b border-terminal-border flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-100 flex items-center gap-1.5">
              <Sparkles className="w-3.5 h-3.5 text-amber-400" />
              自动识别提及标的 ({extracted.length})
            </span>
          </div>

          <div className="p-2.5 space-y-2">
            {extracted.length === 0 ? (
              <div className="py-6 text-center text-xs text-slate-500">
                在左侧粘贴含股票简称或代码的文字，系统将实时提取并展示当日表现
              </div>
            ) : (
              <>
                <div className="space-y-1.5 max-h-72 overflow-y-auto">
                  {extracted.map((st) => (
                    <button
                      key={st.ts_code}
                      onClick={() => onOpenStock(st.ts_code, extractedQueue, `${tradeDate} 复盘提及标的`)}
                      className="w-full p-2 rounded-lg bg-terminal-bg border border-terminal-border hover:border-amber-500/50 text-left flex items-center justify-between gap-2 transition"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="text-xs font-semibold text-slate-100 truncate">{st.name}</span>
                          <span className="font-mono text-[10px] text-slate-500">{st.symbol}</span>
                          {st.status_badge && (
                            <span className="text-[10px] px-1 rounded bg-red-500/20 text-red-300 font-mono">
                              {st.status_badge}
                            </span>
                          )}
                        </div>
                        <div className="text-[10px] text-slate-500 truncate">{st.reason || st.industry}</div>
                      </div>
                      <span className={`font-mono text-xs font-bold shrink-0 ${pctColorClass(st.pct_chg)}`}>
                        {fmtPct(st.pct_chg)}
                      </span>
                    </button>
                  ))}
                </div>

                {groups.length > 0 && (
                  <div className="pt-2 border-t border-terminal-border/70 flex items-center gap-1.5">
                    <select
                      value={targetGroupId}
                      onChange={(e) => setTargetGroupId(Number(e.target.value))}
                      className="flex-1 bg-terminal-bg border border-terminal-border rounded px-2 py-1 text-[11px] text-slate-300"
                    >
                      {groups.map((g) => (
                        <option key={g.id} value={g.id}>
                          {g.name}
                        </option>
                      ))}
                    </select>
                    <button
                      onClick={handleBatchAdd}
                      className="px-2.5 py-1 rounded bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/40 text-[11px] flex items-center gap-1 shrink-0"
                    >
                      <Star className="w-3 h-3" /> 批量加自选
                    </button>
                  </div>
                )}
              </>
            )}
          </div>
        </div>

        {/* Yesterday's Plan Closed-Loop Comparison Card */}
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold text-amber-300">🔁 上一交易日预案对照</span>
            {review?.prev_review && (
              <span className="font-mono text-[11px] text-slate-400">{review.prev_review.trade_date}</span>
            )}
          </div>
          {review?.prev_review ? (
            <div className="space-y-2 text-xs">
              {review.prev_review.emotion_phase && (
                <div className="text-[11px] text-slate-400">
                  当时定性：<span className="text-amber-300 font-semibold">{review.prev_review.emotion_phase}</span>
                </div>
              )}
              <div className="rounded-lg bg-terminal-bg border border-terminal-border p-2.5 text-slate-300 whitespace-pre-wrap leading-relaxed text-[11px]">
                {review.prev_review.tomorrow_plan || review.prev_review.main_themes_note}
              </div>
            </div>
          ) : (
            <div className="text-xs text-slate-500 py-4 text-center">
              暂无上一交易日留存的盘前预案
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
