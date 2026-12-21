import React from 'react';
import { Layers } from 'lucide-react';
import type { NavTab } from './Sidebar';

const META: Record<string, { title: string; stage: string; desc: string; readyItems: string[] }> = {
  diary: {
    title: '开盘啦晚间录入 & 复盘日记',
    stage: '阶段 2 · V1-M2',
    desc: '直接粘贴手机“开盘啦”文字要点，本地自动识别股票代码与简称转为可点击胶囊，支持明日盘前预案与昨日预案闭环核对。',
    readyItems: ['SQLite daily_reviews 表已建好', '首页已支持情绪周期标签实时写入', '即将上线：文本自动识股 + 全文检索'],
  },
  watchlist: {
    title: '短线自选分组 & 条件选股器',
    stage: '阶段 2~3 · V1-M2/M3',
    desc: '围绕涨停基因、竞价强度、首阴回调与换手市值筛选标的，结果直接送入极速看图队列按键盘 ↑/↓ 连刷。',
    readyItems: ['默认 4 大短线分组（明日核心锚定/龙头观察/分歧低吸/核按钮警示）已初始化', '即将上线：一键加自选 + 短线多因子筛票'],
  },
  ledger: {
    title: '券商交割单导入 & 行为归因',
    stage: '阶段 4 · V1.5',
    desc: '导入交割单后自动在 K 线图上标注 B/S 买卖点，并生成“情绪周期 × 个人盈亏归因矩阵”和账户净值曲线。',
    readyItems: ['trade_executions / positions_daily 表已建好', 'K 线图引擎已预埋 B/S 买卖点 Marker 渲染能力'],
  },
  lhb: {
    title: '游资龙虎榜图谱 & 盘后公告扫雷',
    stage: '阶段 4 · V1.5',
    desc: '内置可维护知名游资/量化/机构营业部映射库，盘后自动扫描自选/涨停/高标公告打利空/利好标签，并联动可转债。',
    readyItems: ['dragon_tiger_records / hot_money_seats / stock_announcements / convertible_bonds 表已建好'],
  },
  radar: {
    title: '盘中集合竞价 & 异动监控雷达',
    stage: '阶段 5 · V2',
    desc: '09:15–09:25 竞价爆量/弱转强监控 + 盘中急拉/封板/炸板/板块共振 WebSocket 实时推送（基于 pytdx/AkShare 免费源）。',
    readyItems: ['alert_rules / alert_events 表已建好', 'Vite & FastAPI WebSocket 代理通道已预留'],
  },
  ai: {
    title: 'AI 智能复盘助手 & 自然语言选股',
    stage: '阶段 5 · V2',
    desc: '自由接入 DeepSeek / 通义 / Gemini / 本地 Ollama，结合本地真实数据提炼开盘啦长文剧本，并通过只读 SQL 沙盒实现零幻觉自然语言查库选股。',
    readyItems: ['ai_reports 表与配置项已建好'],
  },
  backtest: {
    title: '短线量化回测 & 历史分钟级演练',
    stage: '阶段 6 · V2.5',
    desc: '基于您本地 5 年 1min/日 K + 7 年涨停库，内置 T+1、涨跌停撮合、滑点税费的严谨回测引擎，并支持历史任意日 1min 倍速模拟盘演练。',
    readyItems: ['backtest_runs / backtest_trades 与 PaperBrokerAdapter 已预留'],
  },
};

export const RoadmapPlaceholder: React.FC<{ tab: NavTab; onBackOverview: () => void }> = ({
  tab,
  onBackOverview,
}) => {
  const info = META[tab] || META.diary;
  return (
    <div className="max-w-2xl mx-auto mt-10 rounded-xl bg-terminal-surface border border-terminal-border p-6 space-y-4">
      <div className="flex items-center justify-between">
        <span className="inline-flex items-center gap-1.5 text-xs font-mono px-2.5 py-1 rounded bg-amber-500/15 text-amber-300 border border-amber-500/35">
          <Layers className="w-3.5 h-3.5" />
          {info.stage}
        </span>
      </div>
      <h2 className="text-xl font-bold text-slate-100">{info.title}</h2>
      <p className="text-sm text-slate-400 leading-relaxed">{info.desc}</p>
      <div className="rounded-lg bg-terminal-bg border border-terminal-border p-3.5 space-y-1.5">
        <div className="text-xs font-semibold text-slate-300">底层架构已提前落位：</div>
        {info.readyItems.map((item) => (
          <div key={item} className="text-xs text-slate-400">
            • {item}
          </div>
        ))}
      </div>
      <button
        onClick={onBackOverview}
        className="px-4 py-2 rounded-lg bg-red-500/20 hover:bg-red-500/30 text-red-200 border border-red-500/40 text-xs font-medium transition"
      >
        返回每日复盘总览
      </button>
    </div>
  );
};
