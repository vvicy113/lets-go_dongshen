import React, { useEffect, useState } from 'react';
import {
  ArrowUpRight,
  Bot,
  Database,
  History,
  Play,
  Send,
  Sparkles,
} from 'lucide-react';
import { api } from '../api/client';
import type { QueueItem } from '../types/market';

interface AiAssistantPageProps {
  tradeDate: string;
  onOpenStock: (tsCode: string, queue: QueueItem[], title: string) => void;
}

const QUICK_PROMPTS = [
  '查询今日连板高标股',
  '查询今日官方炸板大面',
  '查询今日竞价抢筹榜',
  '查询今日游资净买入前排',
  '查询今日成交额前30名',
  '查询今日跌停池',
];

function renderInlineBold(text: string): React.ReactNode {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, idx) => {
    if (part.startsWith('**') && part.endsWith('**')) {
      return (
        <strong key={idx} className="text-amber-200 font-semibold">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith('`') && part.endsWith('`')) {
      return (
        <code key={idx} className="px-1 py-0.5 rounded bg-slate-800 text-cyan-300 font-mono text-[11px]">
          {part.slice(1, -1)}
        </code>
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

function SimpleMarkdownBlock({ content }: { content: string }) {
  const lines = content.split('\n');
  return (
    <div className="space-y-1.5 text-xs text-slate-200 leading-relaxed">
      {lines.map((raw, idx) => {
        const line = raw.trim();
        if (!line) return <div key={idx} className="h-1" />;
        if (line.startsWith('### ')) {
          return (
            <h3 key={idx} className="text-sm font-bold text-slate-100 pt-1">
              {renderInlineBold(line.slice(4))}
            </h3>
          );
        }
        if (line.startsWith('#### ')) {
          return (
            <h4 key={idx} className="text-xs font-bold text-amber-300 pt-1.5">
              {renderInlineBold(line.slice(5))}
            </h4>
          );
        }
        if (line.startsWith('> ')) {
          return (
            <div
              key={idx}
              className="border-l-2 border-amber-500/60 bg-amber-500/5 px-2.5 py-1.5 rounded-r text-[11px] text-slate-300"
            >
              {renderInlineBold(line.slice(2))}
            </div>
          );
        }
        if (line.startsWith('- ')) {
          return (
            <div key={idx} className="flex gap-1.5 pl-1">
              <span className="text-amber-400 shrink-0">•</span>
              <span>{renderInlineBold(line.slice(2))}</span>
            </div>
          );
        }
        return <p key={idx}>{renderInlineBold(line)}</p>;
      })}
    </div>
  );
}

export const AiAssistantPage: React.FC<AiAssistantPageProps> = ({
  tradeDate,
  onOpenStock,
}) => {
  // Playbook state
  const [playbook, setPlaybook] = useState<any>(null);
  const [genLoading, setGenLoading] = useState(false);
  const [history, setHistory] = useState<Array<any>>([]);

  // NL-to-SQL state
  const [question, setQuestion] = useState('查询今日连板高标股');
  const [nlLoading, setNlLoading] = useState(false);
  const [nlResult, setNlResult] = useState<any>(null);
  const [sqlText, setSqlText] = useState('');
  const [sqlError, setSqlError] = useState('');

  const loadHistory = () => {
    api.getAiHistory().then((r) => setHistory(r.items || [])).catch(() => {});
  };

  useEffect(() => {
    loadHistory();
  }, []);

  const handleGeneratePlaybook = async () => {
    if (!tradeDate) return;
    setGenLoading(true);
    try {
      const res = await api.generateAiPlaybook(tradeDate);
      setPlaybook(res);
      loadHistory();
    } catch (e) {
      setPlaybook({ ok: false, content: String(e), used_llm: false });
    } finally {
      setGenLoading(false);
    }
  };

  const handleAskNl = async (qOverride?: string) => {
    const q = (qOverride ?? question).trim();
    if (!q || !tradeDate) return;
    if (qOverride) setQuestion(qOverride);
    setNlLoading(true);
    setSqlError('');
    try {
      const res = await api.nlQueryStocks(q, tradeDate);
      setNlResult(res);
      setSqlText(res.sql || '');
      loadHistory();
    } catch (e) {
      setSqlError(String(e));
    } finally {
      setNlLoading(false);
    }
  };

  const handleRunRawSql = async () => {
    if (!sqlText.trim()) return;
    setNlLoading(true);
    setSqlError('');
    try {
      const res = await api.runReadonlySql(sqlText);
      setNlResult((prev: any) => ({
        ...(prev || {}),
        ok: true,
        explanation: '手动只读 SQL 执行结果',
        ...res,
      }));
    } catch (e) {
      setSqlError(String(e));
    } finally {
      setNlLoading(false);
    }
  };

  const handleSendResultsToChart = () => {
    if (!nlResult?.rows?.length) return;
    const queue: QueueItem[] = nlResult.rows
      .filter((r: any) => r.ts_code)
      .map((r: any) => ({
        ts_code: String(r.ts_code),
        name: String(r.name || r.ts_name || r.ts_code),
        pct_chg: typeof r.pct_chg === 'number' ? r.pct_chg : null,
        badge: r.lianban_days ? `${r.lianban_days}板` : undefined,
      }));
    if (queue.length > 0) {
      onOpenStock(queue[0].ts_code, queue, `AI查股结果 (${queue.length})`);
    }
  };

  const hasTsCodeCol = Boolean(nlResult?.columns?.includes('ts_code'));

  return (
    <div className="max-w-[2460px] mx-auto space-y-3">
      <div>
        <h1 className="text-lg font-bold text-slate-100 flex items-center gap-2">
          <Bot className="w-5 h-5 text-amber-400" />
          AI 短线复盘军师 & 零幻觉只读 SQL 选股沙盒
        </h1>
        <p className="text-xs text-slate-400 mt-0.5">
          所有结论严格绑定本地真实数据库（未填外部 Key 时自动启用本地量化规则引擎；在「数据设置」可接入 DeepSeek / 通义 / Gemini / Ollama）
        </p>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
        {/* Left: Nightly Playbook Generator & History */}
        <div className="xl:col-span-5 space-y-3">
          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
                <Sparkles className="w-4 h-4 text-amber-400" />
                盘后量化战报与明日剧本
              </div>
              <button
                onClick={handleGeneratePlaybook}
                disabled={genLoading || !tradeDate}
                className="px-3.5 py-1.5 rounded-lg bg-gradient-to-r from-red-500/80 to-amber-500/80 hover:from-red-500 hover:to-amber-500 text-white text-xs font-semibold flex items-center gap-1.5 disabled:opacity-40 transition"
              >
                <Sparkles className="w-3.5 h-3.5" />
                {genLoading ? '生成中...' : `生成 ${tradeDate} 复盘战报`}
              </button>
            </div>

            {playbook ? (
              <div className="rounded-lg bg-terminal-bg border border-terminal-border p-3.5 space-y-2">
                <div className="flex items-center justify-between text-[11px] font-mono text-slate-400 border-b border-terminal-border pb-1.5">
                  <span>日期: {playbook.trade_date || tradeDate}</span>
                  <span className={playbook.used_llm ? 'text-emerald-300' : 'text-amber-300'}>
                    引擎: {playbook.model || 'local_rule_engine'}
                  </span>
                </div>
                <div className="max-h-[430px] overflow-y-auto pr-1">
                  <SimpleMarkdownBlock content={playbook.content || ''} />
                </div>
              </div>
            ) : (
              <div className="rounded-lg bg-terminal-bg border border-dashed border-terminal-border p-8 text-center text-xs text-slate-500">
                点击右上角按钮，基于当日真实指数、涨跌停、炸板率、晋级率、主线题材与游资数据，一键生成明日三大博弈剧本。
              </div>
            )}
          </div>

          {/* History */}
          <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-2">
            <div className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
              <History className="w-3.5 h-3.5 text-slate-400" />
              历史 AI 报告与查股记录 ({history.length})
            </div>
            <div className="space-y-1.5 max-h-56 overflow-y-auto pr-1">
              {history.length === 0 ? (
                <div className="text-xs text-slate-500 py-4 text-center">暂无历史记录</div>
              ) : (
                history.map((h) => (
                  <button
                    key={h.id}
                    onClick={() => {
                      if (h.report_type === 'daily_playbook') {
                        setPlaybook({
                          trade_date: h.trade_date,
                          model: h.model_name,
                          used_llm: h.model_name !== 'local_rule_engine',
                          content: h.content,
                        });
                      } else if (h.sql_used) {
                        setSqlText(h.sql_used);
                      }
                    }}
                    className="w-full text-left px-2.5 py-2 rounded-lg bg-terminal-bg border border-terminal-border hover:border-amber-500/40 transition"
                  >
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="font-medium text-slate-200 truncate">{h.prompt_summary}</span>
                      <span className="font-mono text-slate-500 shrink-0 ml-2">{h.trade_date}</span>
                    </div>
                    <div className="flex items-center justify-between text-[10px] text-slate-500 mt-0.5">
                      <span>{h.report_type === 'daily_playbook' ? '盘后战报' : 'NL-SQL 查股'}</span>
                      <span className="font-mono">{h.model_name}</span>
                    </div>
                  </button>
                ))
              )}
            </div>
          </div>
        </div>

        {/* Right: NL-to-SQL Sandbox */}
        <div className="xl:col-span-7 rounded-xl bg-terminal-surface border border-terminal-border p-4 space-y-3">
          <div className="flex items-center justify-between">
            <div className="text-sm font-semibold text-slate-100 flex items-center gap-1.5">
              <Database className="w-4 h-4 text-cyan-400" />
              自然语言查股 & 只读 SQLite 沙盒 (`mode=ro`)
            </div>
            <span className="text-[11px] font-mono text-emerald-400">严禁写操作 · 单条 SELECT 校验</span>
          </div>

          {/* Input + quick chips */}
          <div className="flex gap-2">
            <input
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleAskNl()}
              placeholder="例如：查询今日机器人概念涨停股 / 查询今日炸板大面 / 查询今日竞价抢筹榜..."
              className="flex-1 bg-terminal-bg border border-terminal-border rounded-lg px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-cyan-500/60"
            />
            <button
              onClick={() => handleAskNl()}
              disabled={nlLoading}
              className="px-4 py-2 rounded-lg bg-cyan-500/20 hover:bg-cyan-500/30 text-cyan-200 border border-cyan-500/40 text-xs font-semibold flex items-center gap-1.5 disabled:opacity-40 transition"
            >
              <Send className="w-3.5 h-3.5" />
              {nlLoading ? '查询中...' : '智能查股'}
            </button>
          </div>

          <div className="flex items-center gap-1.5 flex-wrap">
            {QUICK_PROMPTS.map((qp) => (
              <button
                key={qp}
                onClick={() => handleAskNl(qp)}
                className="px-2.5 py-1 rounded-md bg-terminal-bg hover:bg-terminal-hover border border-terminal-border text-[11px] text-slate-300 transition"
              >
                {qp}
              </button>
            ))}
          </div>

          {/* Editable Read-Only SQL Box */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-[11px] text-slate-400">
              <span>透明执行的 SQL（可直接微调后点运行）</span>
              <button
                onClick={handleRunRawSql}
                disabled={nlLoading || !sqlText.trim()}
                className="px-2.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-600 flex items-center gap-1 disabled:opacity-40"
              >
                <Play className="w-3 h-3" />
                执行只读 SQL
              </button>
            </div>
            <textarea
              value={sqlText}
              onChange={(e) => setSqlText(e.target.value)}
              rows={4}
              placeholder="SELECT ts_code, name, ... FROM limit_up_records WHERE trade_date = '...' LIMIT 40"
              className="w-full bg-terminal-bg border border-terminal-border rounded-lg p-2.5 text-[11px] font-mono text-cyan-200 focus:outline-none focus:border-cyan-500/60"
            />
          </div>

          {sqlError && (
            <div className="rounded-lg bg-red-500/10 border border-red-500/40 px-3 py-2 text-xs text-red-300">
              {sqlError}
            </div>
          )}

          {/* Dynamic Result Table */}
          {nlResult && (
            <div className="space-y-2">
              <div className="flex items-center justify-between flex-wrap gap-2">
                <div className="text-xs text-slate-300">
                  <span className="text-emerald-300 font-medium">{nlResult.explanation}</span>
                  <span className="text-slate-500 ml-2 font-mono">共 {nlResult.row_count} 条结果</span>
                </div>
                {hasTsCodeCol && nlResult.rows?.length > 0 && (
                  <button
                    onClick={handleSendResultsToChart}
                    className="px-3 py-1 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/40 text-xs font-medium flex items-center gap-1 transition"
                  >
                    <ArrowUpRight className="w-3.5 h-3.5" />
                    一键送入极速看图队列（↑↓翻图）
                  </button>
                )}
              </div>

              <div className="overflow-x-auto max-h-[360px] overflow-y-auto rounded-lg border border-terminal-border">
                <table className="w-full text-xs">
                  <thead className="bg-terminal-bg text-slate-400 sticky top-0 border-b border-terminal-border">
                    <tr>
                      {(nlResult.columns || []).map((col: string) => (
                        <th key={col} className="text-left px-2.5 py-2 font-mono font-medium whitespace-nowrap">
                          {col}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-terminal-border/40">
                    {nlResult.rows?.length === 0 ? (
                      <tr>
                        <td
                          colSpan={Math.max(1, (nlResult.columns || []).length)}
                          className="py-8 text-center text-slate-500"
                        >
                          查询成功，但该日期下无匹配数据
                        </td>
                      </tr>
                    ) : (
                      (nlResult.rows || []).map((row: any, rIdx: number) => (
                        <tr
                          key={rIdx}
                          onClick={() => {
                            if (row.ts_code) {
                              const queue: QueueItem[] = nlResult.rows
                                .filter((x: any) => x.ts_code)
                                .map((x: any) => ({
                                  ts_code: String(x.ts_code),
                                  name: String(x.name || x.ts_name || x.ts_code),
                                }));
                              onOpenStock(String(row.ts_code), queue, 'AI只读查股结果');
                            }
                          }}
                          className={row.ts_code ? 'hover:bg-terminal-hover/60 cursor-pointer' : ''}
                        >
                          {(nlResult.columns || []).map((col: string) => (
                            <td key={col} className="px-2.5 py-1.5 font-mono text-[11px] text-slate-200 whitespace-nowrap max-w-[260px] truncate">
                              {row[col] === null || row[col] === undefined ? '--' : String(row[col])}
                            </td>
                          ))}
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
