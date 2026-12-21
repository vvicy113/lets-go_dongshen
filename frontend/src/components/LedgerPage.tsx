import React, { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import {
  Camera,
  Check,
  Copy,
  FileSpreadsheet,
  FolderInput,
  Plus,
  RefreshCw,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import type { QueueItem } from '../types/market';
import { fmtPct, pctColorClass } from '../utils/format';

const PATTERN_TAGS = ['打板', '弱转强', '半路', '分歧低吸', '竞价抢筹', '反核反包', '核按钮割肉', '未分类'];

interface LedgerPageProps {
  tradeDate: string;
  onOpenStock: (tsCode: string, queue: QueueItem[], title: string) => void;
}

export const LedgerPage: React.FC<LedgerPageProps> = ({ tradeDate, onOpenStock }) => {
  const [analytics, setAnalytics] = useState<any>(null);
  const [trades, setTrades] = useState<Array<any>>([]);
  const [templates, setTemplates] = useState<Array<{ id: number; name: string }>>([]);
  const [selectedTpl, setSelectedTpl] = useState<number | undefined>(undefined);
  const [msg, setMsg] = useState('');

  // Quick manual trade form
  const [mDate, setMDate] = useState(tradeDate || '2026-12-18');
  const [mCode, setMCode] = useState('');
  const [mSide, setMSide] = useState<'buy' | 'sell'>('buy');
  const [mPrice, setMPrice] = useState('');
  const [mQty, setMQty] = useState('1000');
  const [mTag, setMTag] = useState('打板');
  const [mPlanned, setMPlanned] = useState<number>(1);

  // Zero-manual Watch Folder Inbox + Screenshot OCR state
  const [inboxStatus, setInboxStatus] = useState<{
    inbox_dir: string;
    pending_count: number;
    pending_files: Array<{ name: string; size: number; modified: string }>;
    processed_recent: Array<{ name: string; size: number; modified: string }>;
  } | null>(null);
  const [scanningInbox, setScanningInbox] = useState(false);
  const [ocrLoading, setOcrLoading] = useState(false);
  const [ocrCandidates, setOcrCandidates] = useState<Array<any>>([]);
  const [ocrRawLines, setOcrRawLines] = useState<string[]>([]);
  const [copiedPath, setCopiedPath] = useState(false);

  const chartRef = useRef<HTMLDivElement>(null);
  const ecRef = useRef<echarts.ECharts | null>(null);

  const loadAll = () => {
    Promise.all([
      api.getLedgerAnalytics(),
      api.getLedgerTrades(),
      api.getLedgerTemplates(),
      api.getLedgerInboxStatus().catch(() => null),
    ])
      .then(([an, tr, tpl, ibx]) => {
        setAnalytics(an);
        setTrades(tr.items);
        setTemplates(tpl.items);
        if (tpl.items.length > 0 && !selectedTpl) setSelectedTpl(tpl.items[0].id);
        if (ibx) setInboxStatus(ibx);
      })
      .catch(() => {});
  };

  const runOcrFile = async (file: File | Blob) => {
    setOcrLoading(true);
    setMsg('正在通过 macOS 本地离线 Vision OCR 识别同花顺成交截图...');
    try {
      const res = await api.ocrTradeScreenshot(file, tradeDate || mDate);
      setOcrRawLines(res.raw_lines || []);
      if (res.candidates && res.candidates.length > 0) {
        setOcrCandidates(res.candidates);
        setMsg(`截图识别成功：解析出 ${res.candidates.length} 笔成交，核对后点击「确认批量入库」即可`);
      } else {
        setOcrCandidates([]);
        setMsg(res.message || '未识别到有效成交行，请尽量截取包含“股票名称/代码 + 买卖 + 价格 + 数量”的清晰区域');
      }
    } catch (err: any) {
      setMsg(`截图识别失败: ${err.message}`);
    } finally {
      setOcrLoading(false);
    }
  };

  // Global Cmd+V paste listener on LedgerPage for instant Tonghuashun screenshot OCR!
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const items = e.clipboardData?.items;
      if (!items) return;
      for (const it of Array.from(items)) {
        if (it.type.startsWith('image/')) {
          const blob = it.getAsFile();
          if (blob) {
            e.preventDefault();
            runOcrFile(blob);
          }
          break;
        }
      }
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [tradeDate, mDate]);

  const handleScanInbox = async () => {
    setScanningInbox(true);
    try {
      const res = await api.scanLedgerInbox();
      if (res.files_processed === 0) {
        setMsg(`收件箱暂无待导入文件（把同花顺/券商导出的 CSV/XLS 丢进 ${res.inbox_dir} 后系统也会每30秒自动导入）`);
      } else {
        setMsg(
          `收件箱处理完成：${res.files_processed} 个文件，新增 ${res.imported} 笔成交，自动跳过重复 ${res.skipped_duplicates} 笔`,
        );
      }
      loadAll();
    } catch (err: any) {
      setMsg(`扫描失败: ${err.message}`);
    } finally {
      setScanningInbox(false);
    }
  };

  const handleCommitOcr = async () => {
    if (ocrCandidates.length === 0) return;
    const res = await api.batchInsertTrades(ocrCandidates);
    setOcrCandidates([]);
    setOcrRawLines([]);
    setMsg(`批量入库完成：新增 ${res.imported} 笔成交（跳过重复 ${res.skipped_duplicates} 笔），K 线已自动叠加 B/S！`);
    loadAll();
  };

  useEffect(() => {
    loadAll();
  }, []);

  useEffect(() => {
    if (tradeDate) setMDate(tradeDate);
  }, [tradeDate]);

  useEffect(() => {
    if (!chartRef.current || !analytics?.equity_curve?.length) return;
    if (!ecRef.current) ecRef.current = echarts.init(chartRef.current);
    const curve = analytics.equity_curve;
    ecRef.current.setOption({
      backgroundColor: 'transparent',
      tooltip: { trigger: 'axis', backgroundColor: '#111622', borderColor: '#232C3F', textStyle: { color: '#E2E8F0', fontSize: 11 } },
      legend: { top: 2, textStyle: { color: '#94A3B8', fontSize: 11 } },
      grid: { left: 56, right: 48, top: 30, bottom: 24 },
      xAxis: { type: 'category', data: curve.map((c: any) => c.trade_date), axisLabel: { color: '#64748B', fontSize: 10 } },
      yAxis: [
        { type: 'value', name: '累计盈亏(元)', nameTextStyle: { color: '#64748B', fontSize: 10 }, splitLine: { lineStyle: { color: '#161E2E' } }, axisLabel: { color: '#94A3B8', fontSize: 10 } },
        { type: 'value', name: '上证%', nameTextStyle: { color: '#64748B', fontSize: 10 }, splitLine: { show: false }, axisLabel: { color: '#64748B', fontSize: 10 } },
      ],
      series: [
        { name: '累计已实现盈亏', type: 'line', smooth: 0.2, lineStyle: { color: '#EF4444', width: 2 }, areaStyle: { color: 'rgba(239,68,68,0.12)' }, data: curve.map((c: any) => c.cum_pnl) },
        { name: '上证指数%', type: 'line', yAxisIndex: 1, smooth: 0.2, lineStyle: { color: '#38BDF8', width: 1.5, type: 'dashed' }, data: curve.map((c: any) => c.sh_index_pct) },
      ],
    });
    const onResize = () => ecRef.current?.resize();
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [analytics]);

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (!f) return;
    try {
      const res = await api.importLedgerFile(f, selectedTpl);
      const skipTxt = res.skipped_duplicates ? `（自动跳过重复 ${res.skipped_duplicates} 笔）` : '';
      setMsg(`成功导入 ${res.imported} 笔交割记录${skipTxt}，K 线已自动叠加 B/S 买卖点！`);
      loadAll();
    } catch (err: any) {
      setMsg(`导入失败: ${err.message}`);
    }
    e.target.value = '';
  };

  const handleAddManual = async () => {
    if (!mCode.trim() || !mPrice || !mQty) return;
    await api.addManualTrade({
      trade_date: mDate,
      ts_code: mCode.trim(),
      side: mSide,
      price: Number(mPrice),
      qty: Number(mQty),
      pattern_tag: mTag,
      is_planned: mPlanned,
    });
    setMCode('');
    setMPrice('');
    setMsg('已录入成交并自动在 K 线打标 B/S');
    loadAll();
  };

  const s = analytics?.summary || {};

  return (
    <div className="max-w-[2460px] mx-auto space-y-3">
      {/* Top Import & Manual Entry Bar */}
      <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <FileSpreadsheet className="w-4 h-4 text-amber-400" />
            <h1 className="text-sm font-bold text-slate-100">券商交割单导入 & 交易行为归因（B/S 自动打标 K 线）</h1>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            <select
              value={selectedTpl || ''}
              onChange={(e) => setSelectedTpl(Number(e.target.value))}
              className="bg-terminal-bg border border-terminal-border rounded-md px-2 py-1 text-slate-300"
            >
              {templates.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
            <label className="px-3 py-1 rounded-md bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/40 cursor-pointer flex items-center gap-1.5 font-medium">
              <Upload className="w-3.5 h-3.5" />
              上传交割单 (CSV/Excel)
              <input type="file" accept=".csv,.xlsx,.xls" onChange={handleUpload} className="hidden" />
            </label>
          </div>
        </div>

        {/* Zero-Manual Auto-Import Strip: Screenshot OCR (Cmd+V) + Watch Folder Inbox */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-2.5 pt-2 border-t border-terminal-border/60 text-xs">
          {/* Card 1: Screenshot Paste OCR */}
          <div className="rounded-lg bg-terminal-bg/90 border border-amber-500/30 p-2.5 flex items-center justify-between gap-3">
            <div className="space-y-0.5 min-w-0">
              <div className="font-semibold text-amber-200 flex items-center gap-1.5">
                <Camera className="w-3.5 h-3.5 text-amber-400" />
                同花顺成交截图识别（支持直接 ⌘V 粘贴）
              </div>
              <div className="text-[11px] text-slate-400">
                截取手机/电脑同花顺「当日成交/历史成交」，本页直接按 <kbd className="px-1 rounded bg-terminal-elevated border border-terminal-border font-mono">⌘V</kbd> 离线识别入账
              </div>
            </div>
            <label className="shrink-0 px-2.5 py-1.5 rounded-md bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 border border-amber-500/40 cursor-pointer flex items-center gap-1.5 font-medium">
              <Camera className={`w-3.5 h-3.5 ${ocrLoading ? 'animate-pulse' : ''}`} />
              {ocrLoading ? '识别中...' : '选择截图'}
              <input
                type="file"
                accept="image/*"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) runOcrFile(f);
                  e.target.value = '';
                }}
                className="hidden"
              />
            </label>
          </div>

          {/* Card 2: Watch Folder Auto-Import Inbox */}
          <div className="rounded-lg bg-terminal-bg/90 border border-emerald-500/30 p-2.5 flex items-center justify-between gap-3">
            <div className="space-y-0.5 min-w-0">
              <div className="font-semibold text-emerald-200 flex items-center gap-1.5">
                <FolderInput className="w-3.5 h-3.5 text-emerald-400" />
                交割单自动监控收件箱（每 30 秒自动去重导入）
              </div>
              <div className="text-[11px] text-slate-400 font-mono truncate" title={inboxStatus?.inbox_dir}>
                {inboxStatus?.inbox_dir || 'storage/inbox_ledger'}
                {inboxStatus && inboxStatus.pending_count > 0 && (
                  <span className="ml-2 text-amber-300">待处理 {inboxStatus.pending_count} 个</span>
                )}
              </div>
            </div>
            <div className="flex items-center gap-1.5 shrink-0">
              {inboxStatus?.inbox_dir && (
                <button
                  onClick={() => {
                    navigator.clipboard?.writeText(inboxStatus.inbox_dir);
                    setCopiedPath(true);
                    setTimeout(() => setCopiedPath(false), 1800);
                  }}
                  className="p-1.5 rounded bg-terminal-surface border border-terminal-border text-slate-300 hover:text-white"
                  title="复制收件箱文件夹路径"
                >
                  {copiedPath ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
                </button>
              )}
              <button
                onClick={handleScanInbox}
                disabled={scanningInbox}
                className="px-2.5 py-1.5 rounded-md bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200 border border-emerald-500/40 flex items-center gap-1 font-medium"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${scanningInbox ? 'animate-spin' : ''}`} />
                立即扫描
              </button>
            </div>
          </div>
        </div>

        {/* Editable OCR Preview Table */}
        {ocrCandidates.length > 0 && (
          <div className="rounded-lg bg-amber-500/8 border border-amber-500/40 p-3 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-bold text-amber-200">
                📸 截图 OCR 识别预览（共 {ocrCandidates.length} 笔，可直接修改任意字段后一键入库）
              </span>
              <div className="flex items-center gap-2">
                <button
                  onClick={handleCommitOcr}
                  className="px-3 py-1 rounded bg-red-500/25 hover:bg-red-500/35 text-red-100 border border-red-500/50 font-semibold flex items-center gap-1"
                >
                  <Check className="w-3.5 h-3.5" /> 确认批量入库
                </button>
                <button
                  onClick={() => setOcrCandidates([])}
                  className="p-1 rounded text-slate-400 hover:text-white"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs font-mono">
                <thead className="text-[11px] text-slate-400 border-b border-terminal-border text-left">
                  <tr>
                    <th className="py-1 px-2">日期</th>
                    <th className="py-1 px-2">时间</th>
                    <th className="py-1 px-2">代码</th>
                    <th className="py-1 px-2">名称</th>
                    <th className="py-1 px-2">方向</th>
                    <th className="py-1 px-2">均价</th>
                    <th className="py-1 px-2">股数</th>
                    <th className="py-1 px-2">模式标签</th>
                    <th className="py-1 px-2 text-right">删</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-terminal-border/40">
                  {ocrCandidates.map((c, idx) => (
                    <tr key={idx}>
                      <td className="py-1 px-1">
                        <input
                          value={c.trade_date}
                          onChange={(e) =>
                            setOcrCandidates((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, trade_date: e.target.value } : x)),
                            )
                          }
                          className="w-24 bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5 text-slate-200"
                        />
                      </td>
                      <td className="py-1 px-1">
                        <input
                          value={c.trade_time}
                          onChange={(e) =>
                            setOcrCandidates((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, trade_time: e.target.value } : x)),
                            )
                          }
                          className="w-20 bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5 text-slate-300"
                        />
                      </td>
                      <td className="py-1 px-1">
                        <input
                          value={c.ts_code}
                          onChange={(e) =>
                            setOcrCandidates((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, ts_code: e.target.value } : x)),
                            )
                          }
                          className="w-24 bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5 text-slate-200"
                        />
                      </td>
                      <td className="py-1 px-2 font-sans text-slate-100">{c.name}</td>
                      <td className="py-1 px-1">
                        <select
                          value={c.side}
                          onChange={(e) =>
                            setOcrCandidates((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, side: e.target.value } : x)),
                            )
                          }
                          className="bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5"
                        >
                          <option value="buy">买入 B</option>
                          <option value="sell">卖出 S</option>
                        </select>
                      </td>
                      <td className="py-1 px-1">
                        <input
                          type="number"
                          step="0.01"
                          value={c.price}
                          onChange={(e) =>
                            setOcrCandidates((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, price: Number(e.target.value) } : x)),
                            )
                          }
                          className="w-20 bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5 text-slate-100"
                        />
                      </td>
                      <td className="py-1 px-1">
                        <input
                          type="number"
                          step="100"
                          value={c.qty}
                          onChange={(e) =>
                            setOcrCandidates((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, qty: Number(e.target.value) } : x)),
                            )
                          }
                          className="w-20 bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5 text-slate-100"
                        />
                      </td>
                      <td className="py-1 px-1 font-sans">
                        <select
                          value={c.pattern_tag || '未分类'}
                          onChange={(e) =>
                            setOcrCandidates((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, pattern_tag: e.target.value } : x)),
                            )
                          }
                          className="bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5"
                        >
                          {PATTERN_TAGS.map((t) => (
                            <option key={t} value={t}>
                              {t}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="py-1 px-1 text-right">
                        <button
                          onClick={() => setOcrCandidates((prev) => prev.filter((_, i) => i !== idx))}
                          className="text-slate-500 hover:text-red-400 p-1"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {ocrRawLines.length > 0 && (
              <details className="text-[10px] text-slate-500">
                <summary className="cursor-pointer hover:text-slate-300">查看 OCR 原始识别行 ({ocrRawLines.length})</summary>
                <div className="mt-1 font-mono bg-terminal-bg p-2 rounded border border-terminal-border/60 space-y-0.5">
                  {ocrRawLines.map((ln, i) => (
                    <div key={i}>{ln}</div>
                  ))}
                </div>
              </details>
            )}
          </div>
        )}

        {/* Manual single trade quick entry */}
        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-terminal-border/60 text-xs">
          <span className="text-slate-400">快捷手工记一笔：</span>
          <input type="date" value={mDate} onChange={(e) => setMDate(e.target.value)} className="bg-terminal-bg border border-terminal-border rounded px-2 py-1 font-mono [color-scheme:dark]" />
          <input value={mCode} onChange={(e) => setMCode(e.target.value)} placeholder="代码 如 000721" className="w-28 bg-terminal-bg border border-terminal-border rounded px-2 py-1 font-mono" />
          <select value={mSide} onChange={(e) => setMSide(e.target.value as 'buy' | 'sell')} className="bg-terminal-bg border border-terminal-border rounded px-2 py-1">
            <option value="buy">买入 B</option>
            <option value="sell">卖出 S</option>
          </select>
          <input value={mPrice} onChange={(e) => setMPrice(e.target.value)} placeholder="成交价" className="w-20 bg-terminal-bg border border-terminal-border rounded px-2 py-1 font-mono" />
          <input value={mQty} onChange={(e) => setMQty(e.target.value)} placeholder="股数" className="w-20 bg-terminal-bg border border-terminal-border rounded px-2 py-1 font-mono" />
          <select value={mTag} onChange={(e) => setMTag(e.target.value)} className="bg-terminal-bg border border-terminal-border rounded px-2 py-1">
            {PATTERN_TAGS.map((t) => (
              <option key={t} value={t}>{t}</option>
            ))}
          </select>
          <select value={mPlanned} onChange={(e) => setMPlanned(Number(e.target.value))} className="bg-terminal-bg border border-terminal-border rounded px-2 py-1">
            <option value={1}>计划内执行</option>
            <option value={0}>计划外上头</option>
          </select>
          <button onClick={handleAddManual} className="px-3 py-1 rounded bg-red-500/20 text-red-200 border border-red-500/40 flex items-center gap-1">
            <Plus className="w-3.5 h-3.5" /> 记账
          </button>
          {msg && <span className="text-emerald-400 text-xs">{msg}</span>}
        </div>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 md:grid-cols-6 gap-2.5 font-mono tabular-nums">
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
          <div className="text-[11px] text-slate-400 font-sans">已实现累计盈亏</div>
          <div className={`text-xl font-bold mt-1 ${pctColorClass(s.total_realized_pnl)}`}>
            {s.total_realized_pnl != null ? `${s.total_realized_pnl > 0 ? '+' : ''}¥${s.total_realized_pnl.toLocaleString()}` : '¥0'}
          </div>
        </div>
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
          <div className="text-[11px] text-slate-400 font-sans">完整回合胜率</div>
          <div className="text-xl font-bold text-amber-300 mt-1">{s.win_rate ?? 0}%</div>
        </div>
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
          <div className="text-[11px] text-slate-400 font-sans">盈亏比</div>
          <div className="text-xl font-bold text-slate-100 mt-1">{s.pl_ratio ?? 0}</div>
        </div>
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
          <div className="text-[11px] text-slate-400 font-sans">已平仓回合 / 总笔数</div>
          <div className="text-xl font-bold text-slate-100 mt-1">
            {s.round_trips ?? 0} <span className="text-xs text-slate-500">/ {s.total_trades ?? 0}</span>
          </div>
        </div>
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
          <div className="text-[11px] text-slate-400 font-sans">最大回撤</div>
          <div className="text-xl font-bold text-emerald-400 mt-1">¥{(s.max_drawdown_yuan ?? 0).toLocaleString()}</div>
        </div>
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3">
          <div className="text-[11px] text-slate-400 font-sans">累计佣金+印花税</div>
          <div className="text-xl font-bold text-slate-300 mt-1">¥{(s.total_fee_tax ?? 0).toLocaleString()}</div>
        </div>
      </div>

      {/* Equity Curve + 2D Attribution Matrices */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
        <div className="xl:col-span-6 rounded-xl bg-terminal-surface border border-terminal-border p-3">
          <div className="text-xs font-semibold text-slate-200 mb-2">账户累计收益曲线 vs 上证指数</div>
          {analytics?.equity_curve?.length > 0 ? (
            <div ref={chartRef} className="w-full h-56" />
          ) : (
            <div className="h-56 flex items-center justify-center text-xs text-slate-500">
              导入交割单或录入成对买卖后，自动绘制资金曲线与上证对比
            </div>
          )}
        </div>

        {/* Emotion Cycle x P&L Matrix */}
        <div className="xl:col-span-3 rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-2">
          <div className="text-xs font-semibold text-amber-300">🎯 情绪周期 × 个人盈亏归因</div>
          <div className="text-[10px] text-slate-500">揪出“退潮期/分歧期管不住手”的真实亏钱节点</div>
          {(analytics?.emotion_matrix || []).length === 0 ? (
            <div className="py-12 text-center text-xs text-slate-500">暂无平仓回合数据</div>
          ) : (
            <div className="space-y-1.5 text-xs font-mono">
              {analytics.emotion_matrix.map((row: any) => (
                <div key={row.emotion_phase} className="p-2 rounded-lg bg-terminal-bg border border-terminal-border flex items-center justify-between">
                  <div>
                    <span className="font-sans font-bold text-slate-100">{row.emotion_phase}</span>
                    <span className="text-[10px] text-slate-500 ml-2">{row.count}笔 · 胜{row.win_rate}%</span>
                  </div>
                  <div className="text-right">
                    <div className={`font-bold ${pctColorClass(row.total_pnl)}`}>
                      {row.total_pnl > 0 ? '+' : ''}¥{row.total_pnl}
                    </div>
                    <div className="text-[10px] text-slate-500">均 {fmtPct(row.avg_return_pct)}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Pattern Tag Attribution */}
        <div className="xl:col-span-3 rounded-xl bg-terminal-surface border border-terminal-border p-3 space-y-2">
          <div className="text-xs font-semibold text-cyan-300">🏷️ 短线交易模式胜率归因</div>
          <div className="text-[10px] text-slate-500">区分打板、弱转强、低吸哪种模式最适合你</div>
          {(analytics?.pattern_matrix || []).length === 0 ? (
            <div className="py-12 text-center text-xs text-slate-500">暂无模式统计数据</div>
          ) : (
            <div className="space-y-1.5 text-xs font-mono">
              {analytics.pattern_matrix.map((row: any) => (
                <div key={row.pattern_tag} className="p-2 rounded-lg bg-terminal-bg border border-terminal-border flex items-center justify-between">
                  <div>
                    <span className="font-sans font-bold text-slate-100">{row.pattern_tag}</span>
                    <span className="text-[10px] text-slate-500 ml-2">{row.count}笔 · 胜{row.win_rate}%</span>
                  </div>
                  <div className={`font-bold ${pctColorClass(row.total_pnl)}`}>
                    {row.total_pnl > 0 ? '+' : ''}¥{row.total_pnl}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Planned vs Impulse & Position Size Trap Audits (轻仓赚重仓亏 / 计划内vs计划外) */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-amber-300">🧭 计划内执行 vs 计划外临时上头审计</span>
            <span className="text-[10px] text-slate-500">验证知行合一带来的真实超额</span>
          </div>
          <div className="grid grid-cols-2 gap-2 font-mono text-xs">
            {(analytics?.planned_audit || [
              { is_planned: 1, label: '计划内执行', count: 0, win_rate: 0, total_pnl: 0, avg_return_pct: 0 },
              { is_planned: 0, label: '计划外临时上头', count: 0, win_rate: 0, total_pnl: 0, avg_return_pct: 0 },
            ]).map((row: any) => (
              <div
                key={row.is_planned}
                className={`p-2.5 rounded-lg border ${
                  row.is_planned
                    ? 'bg-emerald-500/8 border-emerald-500/30'
                    : 'bg-red-500/8 border-red-500/30'
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-sans font-bold text-slate-100">{row.label}</span>
                  <span className="text-[10px] text-slate-400">{row.count}笔 · 胜{row.win_rate}%</span>
                </div>
                <div className="mt-1.5 flex items-baseline justify-between">
                  <span className={`text-base font-bold ${pctColorClass(row.total_pnl)}`}>
                    {row.total_pnl > 0 ? '+' : ''}¥{row.total_pnl}
                  </span>
                  <span className={`text-[11px] ${pctColorClass(row.avg_return_pct)}`}>
                    均 {fmtPct(row.avg_return_pct)}
                  </span>
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="rounded-xl bg-terminal-surface border border-terminal-border p-3.5 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-cyan-300">⚖️ 仓位陷阱审计（轻仓赚 vs 重仓亏检测）</span>
            {analytics?.position_trap_warning ? (
              <span className="text-[10px] px-1.5 py-0.5 rounded bg-red-500/20 text-red-300 border border-red-500/45 font-semibold">
                ⚠ 检测到重仓回撤陷阱
              </span>
            ) : (
              <span className="text-[10px] text-slate-500">按单笔买入金额自动分档</span>
            )}
          </div>
          <div className="grid grid-cols-3 gap-2 font-mono text-xs">
            {(analytics?.position_size_audit || [
              { tier: '轻仓', range_label: '≤3万', count: 0, win_rate: 0, total_pnl: 0, avg_return_pct: 0 },
              { tier: '中仓', range_label: '3~10万', count: 0, win_rate: 0, total_pnl: 0, avg_return_pct: 0 },
              { tier: '重仓', range_label: '>10万', count: 0, win_rate: 0, total_pnl: 0, avg_return_pct: 0 },
            ]).map((row: any) => (
              <div key={row.tier} className="p-2.5 rounded-lg bg-terminal-bg border border-terminal-border">
                <div className="flex items-center justify-between text-[11px]">
                  <span className="font-sans font-bold text-slate-100">{row.tier}</span>
                  <span className="text-[10px] text-slate-500">{row.range_label}</span>
                </div>
                <div className={`text-sm font-bold mt-1 ${pctColorClass(row.total_pnl)}`}>
                  {row.total_pnl > 0 ? '+' : ''}¥{row.total_pnl}
                </div>
                <div className="text-[10px] text-slate-400 mt-0.5">
                  {row.count}笔 · 胜{row.win_rate}% · 均{fmtPct(row.avg_return_pct)}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Trade Executions Table (with inline pattern tagging) */}
      <div className="rounded-xl bg-terminal-surface border border-terminal-border overflow-hidden">
        <div className="px-4 py-2 border-b border-terminal-border text-xs font-semibold text-slate-200">
          逐笔交割明细 ({trades.length}) · 点击标的直接在 K 线查看 B/S 买卖点
        </div>
        <div className="overflow-x-auto max-h-80 overflow-y-auto">
          <table className="w-full text-xs font-mono tabular-nums">
            <thead className="bg-terminal-bg/80 text-slate-400 border-b border-terminal-border sticky top-0 text-left">
              <tr>
                <th className="py-2 px-3">日期</th>
                <th className="py-2 px-3">标的</th>
                <th className="py-2 px-3">方向</th>
                <th className="py-2 px-3 text-right">均价</th>
                <th className="py-2 px-3 text-right">股数</th>
                <th className="py-2 px-3 text-right">金额</th>
                <th className="py-2 px-3">模式标签</th>
                <th className="py-2 px-3">计划纪律</th>
                <th className="py-2 px-3 text-right">删</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-terminal-border/40">
              {trades.length === 0 ? (
                <tr>
                  <td colSpan={9} className="py-8 text-center text-slate-500 font-sans">
                    暂无交割记录，点击右上角上传券商 CSV/Excel 或手工记一笔
                  </td>
                </tr>
              ) : (
                trades.map((tr) => (
                  <tr key={tr.id} className="hover:bg-terminal-hover/50">
                    <td className="py-1.5 px-3 text-slate-400">{tr.trade_date}</td>
                    <td
                      onClick={() => onOpenStock(tr.ts_code, [{ ts_code: tr.ts_code, name: tr.name }], '交割单标的')}
                      className="py-1.5 px-3 font-sans cursor-pointer hover:text-amber-300"
                    >
                      <b>{tr.name}</b> <span className="font-mono text-[10px] text-slate-500">{tr.ts_code}</span>
                    </td>
                    <td className="py-1.5 px-3">
                      <span
                        className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                          tr.side === 'buy' ? 'bg-sky-500/20 text-sky-300' : 'bg-purple-500/20 text-purple-300'
                        }`}
                      >
                        {tr.side === 'buy' ? 'B 买' : 'S 卖'}
                      </span>
                    </td>
                    <td className="py-1.5 px-3">
                      <button
                        onClick={async () => {
                          const next = tr.is_planned === 0 ? 1 : 0;
                          await api.updateTrade(tr.id, { is_planned: next });
                          loadAll();
                        }}
                        className={`px-1.5 py-0.5 rounded text-[10px] font-sans border ${
                          tr.is_planned === 0
                            ? 'bg-red-500/15 text-red-300 border-red-500/40'
                            : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                        }`}
                      >
                        {tr.is_planned === 0 ? '计划外' : '计划内'}
                      </button>
                    </td>
                    <td className="py-1.5 px-3 text-right">{Number(tr.price).toFixed(2)}</td>
                    <td className="py-1.5 px-3">
                      <button
                        onClick={async () => {
                          const next = tr.is_planned === 0 ? 1 : 0;
                          await api.updateTrade(tr.id, { is_planned: next });
                          loadAll();
                        }}
                        className={`px-1.5 py-0.5 rounded text-[10px] font-sans border ${
                          tr.is_planned === 0
                            ? 'bg-red-500/15 text-red-300 border-red-500/40'
                            : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                        }`}
                      >
                        {tr.is_planned === 0 ? '计划外' : '计划内'}
                      </button>
                    </td>
                    <td className="py-1.5 px-3 text-right">{tr.qty}</td>
                    <td className="py-1.5 px-3">
                      <button
                        onClick={async () => {
                          const next = tr.is_planned === 0 ? 1 : 0;
                          await api.updateTrade(tr.id, { is_planned: next });
                          loadAll();
                        }}
                        className={`px-1.5 py-0.5 rounded text-[10px] font-sans border ${
                          tr.is_planned === 0
                            ? 'bg-red-500/15 text-red-300 border-red-500/40'
                            : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                        }`}
                      >
                        {tr.is_planned === 0 ? '计划外' : '计划内'}
                      </button>
                    </td>
                    <td className="py-1.5 px-3 text-right">¥{Number(tr.amount).toLocaleString()}</td>
                    <td className="py-1.5 px-3">
                      <select
                        value={tr.pattern_tag || '未分类'}
                        onChange={async (e) => {
                          await api.updateTrade(tr.id, { pattern_tag: e.target.value });
                          loadAll();
                        }}
                        className="bg-terminal-bg border border-terminal-border rounded px-1.5 py-0.5 text-[11px] font-sans"
                      >
                        {PATTERN_TAGS.map((t) => (
                          <option key={t} value={t}>{t}</option>
                        ))}
                      </select>
                    </td>
                    <td className="py-1.5 px-3">
                      <button
                        onClick={async () => {
                          const next = tr.is_planned === 0 ? 1 : 0;
                          await api.updateTrade(tr.id, { is_planned: next });
                          loadAll();
                        }}
                        className={`px-1.5 py-0.5 rounded text-[10px] font-sans border ${
                          tr.is_planned === 0
                            ? 'bg-red-500/15 text-red-300 border-red-500/40'
                            : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                        }`}
                      >
                        {tr.is_planned === 0 ? '计划外' : '计划内'}
                      </button>
                    </td>
                    <td className="py-1.5 px-3 text-right">
                      <button
                        onClick={async () => {
                          await api.deleteTrade(tr.id);
                          loadAll();
                        }}
                        className="text-slate-500 hover:text-red-400"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
