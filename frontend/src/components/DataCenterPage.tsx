import React, { useEffect, useState } from 'react';
import {
  Bot,
  CheckCircle2,
  Clock,
  CloudDownload,
  Database,
  FolderOpen,
  KeyRound,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Wifi,
  Zap,
} from 'lucide-react';
import { api } from '../api/client';
import type { DataCoverage } from '../types/market';

interface DataCenterPageProps {
  onDataRefreshed: () => void;
}

const AI_PRESETS = [
  { label: 'DeepSeek', url: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
  { label: '通义千问', url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus' },
  { label: '本地 Ollama', url: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:14b' },
];

export const DataCenterPage: React.FC<DataCenterPageProps> = ({ onDataRefreshed }) => {
  const [coverage, setCoverage] = useState<DataCoverage | null>(null);
  const [datasDir, setDatasDir] = useState('');
  const [tushareUrl, setTushareUrl] = useState('https://t.xiaodefa.top/');
  const [tushareToken, setTushareToken] = useState('');

  // AI settings
  const [aiBaseUrl, setAiBaseUrl] = useState('https://api.deepseek.com/v1');
  const [aiModel, setAiModel] = useState('deepseek-chat');
  const [aiApiKey, setAiApiKey] = useState('');

  // V3 RiskGuard settings
  const [emergencyHalt, setEmergencyHalt] = useState(false);
  const [maxSinglePct, setMaxSinglePct] = useState('0.25');
  const [maxTotalPct, setMaxTotalPct] = useState('0.80');
  const [maxDailyLossPct, setMaxDailyLossPct] = useState('0.04');
  const [allowSt, setAllowSt] = useState(false);
  const [autoSched, setAutoSched] = useState(true);
  const [weeklyZtUrl, setWeeklyZtUrl] = useState('http://39.98.238.239:8080/share/xEvUltk-');
  const [schedStatus, setSchedStatus] = useState<{ enabled: boolean; running: boolean; slots: Array<any> } | null>(null);

  const [savingMsg, setSavingMsg] = useState('');
  const [fastSyncing, setFastSyncing] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string; latency_ms: number } | null>(null);
  const [testing, setTesting] = useState(false);
  const [activeJob, setActiveJob] = useState<{
    id: number;
    status: string;
    progress: number;
    message: string;
  } | null>(null);

  const loadCoverage = () => {
    api.getCoverage().then((res) => {
      setCoverage(res);
      setDatasDir((prev) => prev || res.settings.datas_dir);
      if (res.settings.tushare_http_url) setTushareUrl(res.settings.tushare_http_url);
      if (res.settings.ai_provider_base_url) setAiBaseUrl(res.settings.ai_provider_base_url);
      if (res.settings.ai_model) setAiModel(res.settings.ai_model);
      setEmergencyHalt(Boolean(res.settings.emergency_halt));
      if (res.settings.risk_max_single_pct !== undefined) setMaxSinglePct(String(res.settings.risk_max_single_pct));
      if (res.settings.risk_max_total_pct !== undefined) setMaxTotalPct(String(res.settings.risk_max_total_pct));
      if (res.settings.risk_max_daily_loss_pct !== undefined)
        setMaxDailyLossPct(String(res.settings.risk_max_daily_loss_pct));
      setAllowSt(Boolean(res.settings.risk_allow_st));
      setAutoSched(res.settings.auto_schedule_enabled !== false);
      if (res.settings.weekly_zt_share_url) setWeeklyZtUrl(res.settings.weekly_zt_share_url);
    });
    api.getSchedulerStatus().then(setSchedStatus).catch(() => {});
  };

  useEffect(() => {
    loadCoverage();
  }, []);

  useEffect(() => {
    if (!activeJob || activeJob.status === 'completed' || activeJob.status === 'failed') return;
    const timer = setInterval(() => {
      api.getJobStatus(activeJob.id).then((st) => {
        setActiveJob(st);
        if (st.status === 'completed') {
          loadCoverage();
          onDataRefreshed();
        }
      });
    }, 1000);
    return () => clearInterval(timer);
  }, [activeJob, onDataRefreshed]);

  const startJob = async (fn: () => Promise<{ job_id: number; status: string }>, initMsg: string) => {
    const res = await fn();
    setActiveJob({ id: res.job_id, status: 'queued', progress: 0, message: initMsg });
  };

  const handleSaveTushare = async () => {
    await api.updateSettings({
      tushare_token: tushareToken || undefined,
      tushare_http_url: tushareUrl,
      datas_dir: datasDir,
    });
    setSavingMsg('Tushare 与本地数据目录配置已保存');
    loadCoverage();
    setTimeout(() => setSavingMsg(''), 3500);
  };

  const handleSaveAi = async () => {
    await api.updateSettings({
      ai_provider_base_url: aiBaseUrl,
      ai_model: aiModel,
      ai_api_key: aiApiKey || undefined,
    });
    setSavingMsg('AI 大模型接入配置已保存');
    loadCoverage();
    setTimeout(() => setSavingMsg(''), 3500);
  };

  const handleSaveRisk = async (haltOverride?: boolean) => {
    const nextHalt = haltOverride !== undefined ? haltOverride : emergencyHalt;
    setEmergencyHalt(nextHalt);
    await api.updateSettings({
      emergency_halt: nextHalt,
      risk_max_single_pct: Number(maxSinglePct),
      risk_max_total_pct: Number(maxTotalPct),
      risk_max_daily_loss_pct: Number(maxDailyLossPct),
      risk_allow_st: allowSt,
    });
    setSavingMsg(nextHalt ? '已触发全局风控急停开关！' : 'V3 RiskGuard 风控护栏参数已保存');
    loadCoverage();
    setTimeout(() => setSavingMsg(''), 3500);
  };

  const handleTestTushare = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await api.testTushare({
        tushare_token: tushareToken || undefined,
        tushare_http_url: tushareUrl,
      });
      setTestResult(res);
    } catch (e) {
      setTestResult({ ok: false, message: String(e), latency_ms: 0 });
    } finally {
      setTesting(false);
    }
  };

  const handleFastTodaySync = async () => {
    setFastSyncing(true);
    setSavingMsg('');
    try {
      const res = await api.triggerFastToday();
      setSavingMsg(
        `今日(${res.trade_date})秒级补齐完成：指数 ${res.indices ?? 0} · 官方炸板 ${res.zb_rows ?? 0} · 跌停 ${res.dt_rows ?? 0} · 龙虎榜 ${res.lhb_rows ?? 0} (${res.elapsed_seconds}s)`,
      );
      loadCoverage();
      onDataRefreshed();
      setTimeout(() => setSavingMsg(''), 6000);
    } catch (e) {
      setSavingMsg(`今日秒级补齐失败: ${String(e)}`);
    } finally {
      setFastSyncing(false);
    }
  };

  const isRunning = activeJob?.status === 'running' || activeJob?.status === 'queued';

  return (
    <div className="max-w-[2280px] mx-auto space-y-4">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h1 className="text-lg font-bold text-slate-100 flex items-center gap-2">
            <Database className="w-5 h-5 text-amber-400" />
            数据中心、自动化流水线与系统设置
          </h1>
          <p className="text-xs text-slate-400 mt-0.5">
            本地 SQLite 全量覆盖监控 · 四阶段数据分工流水线 · AI 大模型与 V3 风控护栏参数配置
          </p>
        </div>
        {savingMsg && (
          <span className="px-3 py-1 rounded-lg bg-emerald-500/15 border border-emerald-500/40 text-xs text-emerald-300">
            {savingMsg}
          </span>
        )}
      </div>

      {/* Coverage Grid (8 rich cards) */}
      {coverage && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
            <div className="text-[11px] text-slate-400">全市场历史日K</div>
            <div className="text-xl font-bold font-mono text-slate-100 mt-0.5">
              {(coverage.daily_bars.count / 10000).toFixed(1)}万行
            </div>
            <div className="text-[10px] font-mono text-slate-500 mt-0.5">
              {coverage.daily_bars.min_date} ~ {coverage.daily_bars.max_date}
            </div>
          </div>

          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
            <div className="text-[11px] text-slate-400">七年涨停基因库</div>
            <div className="text-xl font-bold font-mono text-red-400 mt-0.5">
              {coverage.limit_up_records.count.toLocaleString()}条
            </div>
            <div className="text-[10px] font-mono text-slate-500 mt-0.5">
              {coverage.limit_up_records.min_date} ~ {coverage.limit_up_records.max_date}
            </div>
          </div>

          <div className="rounded-xl bg-terminal-surface border border-amber-500/35 p-3">
            <div className="text-[11px] text-amber-300">官方炸板 / 跌停池</div>
            <div className="text-xl font-bold font-mono text-amber-400 mt-0.5">
              {(coverage.broken_board_records?.count ?? 0).toLocaleString()} /{' '}
              {(coverage.limit_down_records?.count ?? 0).toLocaleString()}
            </div>
            <div className="text-[10px] font-mono text-slate-500 mt-0.5">
              {coverage.broken_board_records?.min_date || '--'} ~ {coverage.broken_board_records?.max_date || '--'}
            </div>
          </div>

          <div className="rounded-xl bg-terminal-surface border border-cyan-500/35 p-3">
            <div className="text-[11px] text-cyan-300">开盘啦竞价 / 逻辑小作文</div>
            <div className="text-xl font-bold font-mono text-cyan-400 mt-0.5">
              {(coverage.kpl_auction_records?.count ?? 0).toLocaleString()} /{' '}
              {(coverage.kpl_stock_logic?.count ?? 0).toLocaleString()}
            </div>
            <div className="text-[10px] font-mono text-slate-500 mt-0.5">
              最新 {coverage.kpl_stock_logic?.max_date || coverage.kpl_auction_records?.max_date || '--'}
            </div>
          </div>

          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
            <div className="text-[11px] text-slate-400">官方游资库 / 游资成交</div>
            <div className="text-xl font-bold font-mono text-amber-300 mt-0.5">
              {(coverage.hot_money_seats?.count ?? 0).toLocaleString()}席 /{' '}
              {(coverage.hot_money_trades?.count ?? 0).toLocaleString()}笔
            </div>
            <div className="text-[10px] font-mono text-slate-500 mt-0.5">
              龙虎榜 {(coverage.dragon_tiger_records?.count ?? 0).toLocaleString()} 条
            </div>
          </div>

          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
            <div className="text-[11px] text-slate-400">公告扫雷 / 可转债映射</div>
            <div className="text-xl font-bold font-mono text-emerald-400 mt-0.5">
              {(coverage.stock_announcements?.count ?? 0).toLocaleString()} /{' '}
              {(coverage.convertible_bonds?.count ?? 0).toLocaleString()}
            </div>
            <div className="text-[10px] font-mono text-slate-500 mt-0.5">
              东财免费公告源 + cb_basic
            </div>
          </div>

          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
            <div className="text-[11px] text-slate-400">六大指数 / 情绪预计算</div>
            <div className="text-xl font-bold font-mono text-slate-100 mt-0.5">
              {(coverage.index_daily?.count ?? 0).toLocaleString()} / {coverage.market_daily_stats.count}天
            </div>
            <div className="text-[10px] font-mono text-slate-500 mt-0.5">
              至 {coverage.market_daily_stats.max_date}
            </div>
          </div>

          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
            <div className="text-[11px] text-slate-400">股票简称 / 官方复权校准</div>
            <div className="text-xl font-bold font-mono text-slate-100 mt-0.5">
              {coverage.stocks.named.toLocaleString()}只
            </div>
            <div className="text-[10px] font-mono text-slate-500 mt-0.5">
              复权因子已补齐 {(coverage.adj_factor_filled ?? 0).toLocaleString()} 行
            </div>
          </div>
        </div>
      )}

      {/* One-Click Multi-Tier Pipelines */}
      <div className="rounded-xl bg-terminal-surface border border-terminal-border p-4 space-y-3">
        <div className="flex items-center justify-between">
          <div className="text-sm font-semibold text-slate-100 flex items-center gap-2">
            <Zap className="w-4 h-4 text-amber-400" />
            一键数据归档与校准流水线
          </div>
          <span className="text-[11px] text-slate-400">所有任务均后台异步执行，支持实时进度查看</span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
          <button
            onClick={handleFastTodaySync}
            disabled={isRunning || fastSyncing}
            className="text-left p-3 rounded-lg bg-emerald-500/15 hover:bg-emerald-500/25 border border-emerald-500/50 disabled:opacity-40 transition"
          >
            <div className="text-xs font-semibold text-emerald-200 flex items-center gap-1.5">
              <Zap className={`w-3.5 h-3.5 ${fastSyncing ? 'animate-spin' : ''}`} />
              {fastSyncing ? '秒级拉取中...' : '15:05 今日秒级补齐（免Token）'}
            </div>
            <div className="text-[11px] text-slate-300 mt-0.5">
              3秒免费落库今日东财官方涨停/炸板/跌停三池、六大指数与龙虎榜，盘后立即复盘
            </div>
          </button>

          <button
            onClick={() => startJob(() => api.triggerMainPipeline1535(), '15:35 盘后主归档已启动...')}
            disabled={isRunning || !coverage?.settings.has_tushare_token}
            className="text-left p-3 rounded-lg bg-red-500/10 hover:bg-red-500/20 border border-red-500/35 disabled:opacity-40 transition"
          >
            <div className="text-xs font-semibold text-red-200 flex items-center gap-1.5">
              <CloudDownload className="w-3.5 h-3.5" />
              15:35 盘后主归档（最新日K + 5榜）
            </div>
            <div className="text-[11px] text-slate-400 mt-0.5">
              拉取最新日K、复权因子、指数、开盘啦涨停/炸板/跌停/竞价与情绪重算
            </div>
          </button>

          <button
            onClick={() => startJob(() => api.triggerDeepPipeline1800(), '18:00 盘后深度归档已启动...')}
            disabled={isRunning || !coverage?.settings.has_tushare_token}
            className="text-left p-3 rounded-lg bg-amber-500/10 hover:bg-amber-500/20 border border-amber-500/35 disabled:opacity-40 transition"
          >
            <div className="text-xs font-semibold text-amber-200 flex items-center gap-1.5">
              <CloudDownload className="w-3.5 h-3.5" />
              18:00 深度归档（逻辑/资金/游资/公告）
            </div>
            <div className="text-[11px] text-slate-400 mt-0.5">
              拉取3000+个股逻辑小作文、板块主力资金流、龙虎榜游资与免费公告扫雷
            </div>
          </button>

          <button
            onClick={() => startJob(() => api.triggerKplSync(20), '开盘啦近20日回补已启动...')}
            disabled={isRunning || !coverage?.settings.has_tushare_token}
            className="text-left p-3 rounded-lg bg-cyan-500/10 hover:bg-cyan-500/20 border border-cyan-500/35 disabled:opacity-40 transition"
          >
            <div className="text-xs font-semibold text-cyan-200 flex items-center gap-1.5">
              <CloudDownload className="w-3.5 h-3.5" />
              开盘啦近 20 日 5 榜回补
            </div>
            <div className="text-[11px] text-slate-400 mt-0.5">
              补齐最近 20 个交易日开盘啦竞价、自然涨停、炸板时间与逻辑题材
            </div>
          </button>

          <button
            onClick={() => startJob(() => api.triggerWeeklyMeta(), '每周元数据同步已启动...')}
            disabled={isRunning || !coverage?.settings.has_tushare_token}
            className="text-left p-3 rounded-lg bg-slate-800/80 hover:bg-slate-800 border border-terminal-border disabled:opacity-40 transition"
          >
            <div className="text-xs font-semibold text-slate-200">每周元数据同步（121游资 / 转债 / 简称）</div>
            <div className="text-[11px] text-slate-400 mt-0.5">更新全A股票简称、官方游资席位库与正股可转债映射</div>
          </button>

          <button
            onClick={() => startJob(() => api.triggerCalibration('2026-10-21', '2026-12-11'), '官方日K与复权校准已启动...')}
            disabled={isRunning || !coverage?.settings.has_tushare_token}
            className="text-left p-3 rounded-lg bg-slate-800/80 hover:bg-slate-800 border border-terminal-border disabled:opacity-40 transition"
          >
            <div className="text-xs font-semibold text-slate-200">官方 38 天日K与复权因子校准</div>
            <div className="text-[11px] text-slate-400 mt-0.5">用 Tushare 官方日线覆盖 10/21~12/11 合成日K并补全 adj_factor</div>
          </button>

          <button
            onClick={() => startJob(() => api.triggerWeeklyZtShare(true, weeklyZtUrl), '正在从分享库拉取周度权威涨停数据...')}
            disabled={isRunning}
            className="text-left p-3 rounded-lg bg-purple-500/10 hover:bg-purple-500/20 border border-purple-500/35 disabled:opacity-40 transition"
          >
            <div className="text-xs font-semibold text-purple-200 flex items-center gap-1.5">
              <CloudDownload className="w-3.5 h-3.5" />
              拉取周度权威涨停库（每周日 20:00 自动跑）
            </div>
            <div className="text-[11px] text-slate-400 mt-0.5">
              从 FileBrowser 分享源下载最新全量涨停 .xls，回填人气排名/股性评分/主力净流入并保留开盘啦字段
            </div>
          </button>

          <button
            onClick={() => startJob(() => api.triggerArchiveMinutes(), '免费采集落盘核心股池 1min 分时已启动...')}
            disabled={isRunning}
            className="text-left p-3 rounded-lg bg-emerald-500/10 hover:bg-emerald-500/20 border border-emerald-500/35 disabled:opacity-40 transition"
          >
            <div className="text-xs font-semibold text-emerald-200 flex items-center gap-1.5">
              <CloudDownload className="w-3.5 h-3.5" />
              免费 1min 核心分时永久落盘（免 Token）
            </div>
            <div className="text-[11px] text-slate-400 mt-0.5">
              自动将自选/预案/涨停/炸板/高成交 100 股的 1min 分时缓存到本地湖，永不断档
            </div>
          </button>
        </div>

        {/* Built-in Daily Auto-Scheduler Strip */}
        <div className="rounded-lg bg-terminal-bg/80 border border-terminal-border p-3 space-y-2">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <div className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
              <Clock className="w-3.5 h-3.5 text-cyan-400" />
              状态驱动自动补齐调度器（启动自动检测当日缺口 · 永不漏跑）
            </div>
            <button
              onClick={async () => {
                const next = !autoSched;
                setAutoSched(next);
                await api.updateSettings({ auto_schedule_enabled: next });
                setSavingMsg(next ? '已开启交易日自动定时归档' : '已暂停交易日自动定时归档');
                api.getSchedulerStatus().then(setSchedStatus).catch(() => {});
                setTimeout(() => setSavingMsg(''), 3000);
              }}
              className={`px-2.5 py-0.5 rounded text-[11px] font-semibold border transition ${
                autoSched
                  ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40'
                  : 'bg-slate-800 text-slate-400 border-slate-600'
              }`}
            >
              {autoSched ? '定时归档：已开启' : '定时归档：已暂停'}
            </button>
          </div>
          {schedStatus?.slots && (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2 text-[11px]">
              {schedStatus.slots.map((s) => (
                <div key={s.id} className="rounded bg-terminal-surface border border-terminal-border px-2.5 py-1.5">
                  <div className="flex items-center justify-between font-mono">
                    <span className="text-cyan-300 font-bold">
                      {s.schedule ? `${s.schedule} ` : ''}
                      {s.time}
                    </span>
                    <span className="text-[10px] text-slate-500">{s.last_run_date || '待执行'}</span>
                  </div>
                  <div className="text-slate-200 truncate mt-0.5" title={s.label}>
                    {s.label}
                  </div>
                  <div className="text-[10px] text-slate-500 truncate" title={s.last_result}>
                    {s.last_result}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Local Datas Importer Row */}
        <div className="pt-2 border-t border-terminal-border flex flex-col sm:flex-row gap-2 items-center">
          <div className="flex items-center gap-1.5 text-xs text-slate-300 shrink-0">
            <FolderOpen className="w-3.5 h-3.5 text-amber-400" />
            <span>本地只读 datas 目录:</span>
          </div>
          <input
            value={datasDir}
            onChange={(e) => setDatasDir(e.target.value)}
            className="flex-1 w-full bg-terminal-bg border border-terminal-border rounded-lg px-3 py-1.5 text-xs font-mono text-slate-200 focus:outline-none focus:border-amber-500/60"
            placeholder="/Users/hahaha/Desktop/datas"
          />
          <button
            onClick={() => startJob(() => api.triggerLocalImport(datasDir), '本地只读 datas 增量扫描已启动...')}
            disabled={isRunning}
            className="px-3.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-600 text-xs font-medium flex items-center gap-1.5 disabled:opacity-40 shrink-0 transition"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isRunning ? 'animate-spin' : ''}`} />
            扫描本地 datas
          </button>
          <span className="text-[11px] text-emerald-400 flex items-center gap-1 shrink-0">
            <CheckCircle2 className="w-3.5 h-3.5" />
            原始目录只读
          </span>
        </div>

        {activeJob && (
          <div className="rounded-lg bg-terminal-bg border border-terminal-border p-3 space-y-1.5">
            <div className="flex items-center justify-between text-xs">
              <span className="text-slate-200">{activeJob.message}</span>
              <span className="font-mono text-amber-300">{activeJob.progress}%</span>
            </div>
            <div className="h-1.5 w-full bg-slate-800 rounded-full overflow-hidden">
              <div
                className="h-full bg-gradient-to-r from-red-500 to-amber-400 transition-all duration-300"
                style={{ width: `${activeJob.progress}%` }}
              />
            </div>
          </div>
        )}
      </div>

      {/* Config Cards Row: Tushare + AI Provider + V3 RiskGuard */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
        {/* Tushare */}
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
              <KeyRound className="w-4 h-4 text-cyan-400" />
              Tushare 代理配置
            </span>
            <span className="text-[11px] font-mono text-emerald-400">
              {coverage?.settings.has_tushare_token ? '已保存 Token' : '未配置'}
            </span>
          </div>
          <input
            value={tushareUrl}
            onChange={(e) => setTushareUrl(e.target.value)}
            placeholder="https://t.xiaodefa.top/"
            className="w-full bg-terminal-bg border border-terminal-border rounded-lg px-2.5 py-1.5 text-xs font-mono text-slate-200"
          />
          <input
            type="password"
            value={tushareToken}
            onChange={(e) => setTushareToken(e.target.value)}
            placeholder="留空保持已保存 Token，或填入新 Token..."
            className="w-full bg-terminal-bg border border-terminal-border rounded-lg px-2.5 py-1.5 text-xs font-mono text-slate-200"
          />
          <div className="flex gap-2">
            <button
              onClick={handleSaveTushare}
              className="flex-1 py-1.5 rounded-lg bg-cyan-500/20 hover:bg-cyan-500/30 text-cyan-200 border border-cyan-500/40 text-xs font-medium"
            >
              保存配置
            </button>
            <button
              onClick={handleTestTushare}
              disabled={testing}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-600 text-xs flex items-center gap-1 disabled:opacity-40"
            >
              <Wifi className="w-3.5 h-3.5" />
              {testing ? '检测中' : '测速'}
            </button>
          </div>
          {testResult && (
            <div
              className={`text-[11px] rounded p-2 border font-mono ${
                testResult.ok
                  ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/35'
                  : 'bg-red-500/10 text-red-300 border-red-500/35'
              }`}
            >
              {testResult.ok ? `✓ ${testResult.message} (${testResult.latency_ms}ms)` : `✗ ${testResult.message}`}
            </div>
          )}
        </div>

        {/* AI LLM Provider */}
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
              <Bot className="w-4 h-4 text-amber-400" />
              AI 复盘大模型配置
            </span>
            <span className="text-[11px] font-mono text-slate-400">
              {coverage?.settings.has_ai_api_key ? '已配置 Key' : '本地规则兜底'}
            </span>
          </div>
          <div className="flex items-center gap-1 flex-wrap">
            {AI_PRESETS.map((p) => (
              <button
                key={p.label}
                onClick={() => {
                  setAiBaseUrl(p.url);
                  setAiModel(p.model);
                }}
                className="px-2 py-0.5 rounded bg-terminal-bg hover:bg-terminal-hover border border-terminal-border text-[10px] text-slate-300"
              >
                {p.label}
              </button>
            ))}
          </div>
          <input
            value={aiBaseUrl}
            onChange={(e) => setAiBaseUrl(e.target.value)}
            placeholder="OpenAI 兼容 Base URL"
            className="w-full bg-terminal-bg border border-terminal-border rounded-lg px-2.5 py-1.5 text-xs font-mono text-slate-200"
          />
          <div className="grid grid-cols-2 gap-1.5">
            <input
              value={aiModel}
              onChange={(e) => setAiModel(e.target.value)}
              placeholder="模型名 (deepseek-chat)"
              className="bg-terminal-bg border border-terminal-border rounded-lg px-2.5 py-1.5 text-xs font-mono text-slate-200"
            />
            <input
              type="password"
              value={aiApiKey}
              onChange={(e) => setAiApiKey(e.target.value)}
              placeholder="API Key (Ollama可留空)"
              className="bg-terminal-bg border border-terminal-border rounded-lg px-2.5 py-1.5 text-xs font-mono text-slate-200"
            />
          </div>
          <button
            onClick={handleSaveAi}
            className="w-full py-1.5 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/40 text-xs font-medium"
          >
            保存 AI 接入配置
          </button>
        </div>

        {/* V3 Execution & RiskGuard */}
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
              <ShieldCheck className="w-4 h-4 text-emerald-400" />
              V3 执行接口 & RiskGuard
            </span>
            <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/35 font-mono">
              Paper激活 / 实盘隔离
            </span>
          </div>

          <div className="grid grid-cols-3 gap-1.5 text-[11px]">
            <label className="space-y-0.5">
              <span className="text-slate-400">单票上限</span>
              <input
                type="number"
                step="0.05"
                value={maxSinglePct}
                onChange={(e) => setMaxSinglePct(e.target.value)}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2 py-1 font-mono text-slate-200"
              />
            </label>
            <label className="space-y-0.5">
              <span className="text-slate-400">总仓上限</span>
              <input
                type="number"
                step="0.05"
                value={maxTotalPct}
                onChange={(e) => setMaxTotalPct(e.target.value)}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2 py-1 font-mono text-slate-200"
              />
            </label>
            <label className="space-y-0.5">
              <span className="text-slate-400">日亏熔断</span>
              <input
                type="number"
                step="0.01"
                value={maxDailyLossPct}
                onChange={(e) => setMaxDailyLossPct(e.target.value)}
                className="w-full bg-terminal-bg border border-terminal-border rounded px-2 py-1 font-mono text-slate-200"
              />
            </label>
          </div>

          <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={allowSt}
              onChange={(e) => setAllowSt(e.target.checked)}
            />
            <span>允许买入 ST/*ST 标的（默认禁用保护）</span>
          </label>

          <div className="flex gap-2">
            <button
              onClick={() => handleSaveRisk()}
              className="flex-1 py-1.5 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-200 border border-emerald-500/40 text-xs font-medium"
            >
              保存风控阈值
            </button>
            <button
              onClick={() => handleSaveRisk(!emergencyHalt)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold border flex items-center gap-1 transition ${
                emergencyHalt
                  ? 'bg-red-500 text-white border-red-400'
                  : 'bg-red-500/15 hover:bg-red-500/25 text-red-300 border-red-500/40'
              }`}
            >
              <ShieldAlert className="w-3.5 h-3.5" />
              {emergencyHalt ? '解除急停' : '全局急停'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
