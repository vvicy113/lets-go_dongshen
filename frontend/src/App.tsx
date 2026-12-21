import React, { useCallback, useEffect, useState } from 'react';
import { api } from './api/client';
import { AiAssistantPage } from './components/AiAssistantPage';
import { BacktestReplayPage } from './components/BacktestReplayPage';
import { ChartWorkbench } from './components/ChartWorkbench';
import { ConceptMembersDrawer } from './components/ConceptMembersDrawer';
import { DataCenterPage } from './components/DataCenterPage';
import { DiaryPage } from './components/DiaryPage';
import { IntradayRadarPage } from './components/IntradayRadarPage';
import { LedgerPage } from './components/LedgerPage';
import { LhbRadarPage } from './components/LhbRadarPage';
import { LimitUpLadder } from './components/LimitUpLadder';
import { QuickChartDrawer } from './components/QuickChartDrawer';
import { SentimentCycleChart } from './components/SentimentCycleChart';
import { SentimentKpiStrip } from './components/SentimentKpiStrip';
import { Sidebar, type NavTab } from './components/Sidebar';
import { ThemeStrengthPanel } from './components/ThemeStrengthPanel';
import { TopBar } from './components/TopBar';
import { WatchlistScreenerPage } from './components/WatchlistScreenerPage';
import { useNavHistory } from './hooks/useNavHistory';
import type {
  BrokenTrackerResponse,
  DailyOverview,
  DatesResponse,
  KplAuctionResponse,
  LadderResponse,
  QueueItem,
  SentimentPoint,
  ThemeStrengthItem,
  ThemeStrengthResponse,
} from './types/market';

export default function App() {
  const [activeTab, setActiveTab] = useState<NavTab>('overview');
  const [datesMeta, setDatesMeta] = useState<DatesResponse | null>(null);
  const [tradeDate, setTradeDate] = useState<string>('');
  const [spoilerFree, setSpoilerFree] = useState<boolean>(false);

  // Overview data states
  const [overview, setOverview] = useState<DailyOverview | null>(null);
  const [curveDays, setCurveDays] = useState<number>(60);
  const [curvePoints, setCurvePoints] = useState<SentimentPoint[]>([]);
  const [ladder, setLadder] = useState<LadderResponse | null>(null);
  const [broken, setBroken] = useState<BrokenTrackerResponse | null>(null);
  const [kplAuction, setKplAuction] = useState<KplAuctionResponse | null>(null);
  const [themes, setThemes] = useState<ThemeStrengthResponse | null>(null);

  // Filters
  const [includeSt, setIncludeSt] = useState(false);
  const [boardFilter, setBoardFilter] = useState('all');
  const [excludeYizi, setExcludeYizi] = useState(false);
  const [sortBy, setSortBy] = useState('first_seal_time');
  const [themeLevel, setThemeLevel] = useState<'reason' | 'industry' | 'concept'>('reason');
  const [themeCluster, setThemeCluster] = useState<boolean>(true);
  const [themeSortBy, setThemeSortBy] = useState<'count' | 'amount'>('count');
  const [selectedTheme, setSelectedTheme] = useState<{ name: string; tsCodes: Set<string> } | null>(null);
  const [chartInitialMode, setChartInitialMode] = useState<'split' | 'compare' | undefined>(undefined);
  const [compareCodes, setCompareCodes] = useState<string[] | undefined>(undefined);

  // Active stock & keyboard walk queue
  const [drawerStock, setDrawerStock] = useState<string | null>(null);
  const [workbenchStock, setWorkbenchStock] = useState<string>('');
  const [stockQueue, setStockQueue] = useState<QueueItem[]>([]);
  const [queueTitle, setQueueTitle] = useState<string>('当日涨停梯队');
  const [activeConcept, setActiveConcept] = useState<string | null>(null);
  const [radarCustomPool, setRadarCustomPool] = useState<{ title: string; codes: string[] } | null>(null);

  const TAB_LABELS: Record<NavTab, string> = {
    overview: '每日复盘',
    chart: '极速看图',
    diary: '催化日记',
    watchlist: '自选/选股',
    ledger: '交割归因',
    lhb: '游资龙虎榜',
    radar: '盘中雷达',
    ai: 'AI 助手',
    backtest: '回测演练',
    data: '数据设置',
  };

  const navHistory = useNavHistory((snap) => {
    setActiveTab(snap.activeTab);
    if (snap.tradeDate) setTradeDate(snap.tradeDate);
    if (snap.workbenchStock) setWorkbenchStock(snap.workbenchStock);
    setDrawerStock(snap.drawerStock);
    setActiveConcept(snap.activeConcept);
  });

  // Record initial landing snapshot once tradeDate resolves
  useEffect(() => {
    if (!tradeDate || navHistory.entries.length > 0) return;
    navHistory.pushEntry(`${TAB_LABELS[activeTab]} · ${tradeDate.slice(5)}`, 'tab', {
      activeTab,
      tradeDate,
      workbenchStock,
      drawerStock,
      activeConcept,
    });
  }, [tradeDate]);

  const recordJump = (
    label: string,
    kind: 'tab' | 'stock' | 'drawer' | 'concept' | 'date',
    patch: Partial<{
      activeTab: NavTab;
      tradeDate: string;
      workbenchStock: string;
      drawerStock: string | null;
      activeConcept: string | null;
    }>,
  ) => {
    const next = {
      activeTab: patch.activeTab ?? activeTab,
      tradeDate: patch.tradeDate ?? tradeDate,
      workbenchStock: patch.workbenchStock ?? workbenchStock,
      drawerStock: patch.drawerStock !== undefined ? patch.drawerStock : drawerStock,
      activeConcept: patch.activeConcept !== undefined ? patch.activeConcept : activeConcept,
    };
    navHistory.pushEntry(label, kind, next);
  };

  const loadDates = useCallback(() => {
    api.getDates().then((meta) => {
      setDatesMeta(meta);
      setTradeDate((prev) => prev || meta.latest_date);
    });
  }, []);

  useEffect(() => {
    loadDates();
  }, [loadDates]);

  // Reset theme highlight when switching date
  useEffect(() => {
    setSelectedTheme(null);
  }, [tradeDate]);

  // Fetch overview, broken tracker, KPL auction, and sentiment curve when tradeDate changes
  useEffect(() => {
    if (!tradeDate) return;
    let alive = true;
    Promise.all([
      api.getOverview(tradeDate),
      api.getBroken(tradeDate),
      api.getSentimentCurve(tradeDate, curveDays),
      api.getKplAuction(tradeDate, 80).catch(() => null),
    ])
      .then(([ov, brk, crv, auc]) => {
        if (!alive) return;
        setOverview(ov);
        setBroken(brk);
        setCurvePoints(crv.items);
        setKplAuction(auc);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [tradeDate, curveDays]);

  // Fetch ladder when date or ladder filters change
  useEffect(() => {
    if (!tradeDate) return;
    let alive = true;
    api
      .getLadder(tradeDate, { includeSt, boardFilter, excludeYizi, sortBy })
      .then((res) => {
        if (!alive) return;
        setLadder(res);
        // Initialize workbench stock & queue automatically if empty
        if (res.items.length > 0 && !workbenchStock) {
          setWorkbenchStock(res.items[0].ts_code);
          setStockQueue(
            res.items.map((s) => ({
              ts_code: s.ts_code,
              name: s.name,
              badge: s.lianban_days > 1 ? `${s.lianban_days}板` : '首板',
              pct_chg: s.pct_chg,
              subtext: s.reason,
            })),
          );
          setQueueTitle('当日涨停梯队');
        }
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [tradeDate, includeSt, boardFilter, excludeYizi, sortBy]);

  // Fetch theme strength
  useEffect(() => {
    if (!tradeDate) return;
    let alive = true;
    api
      .getThemes(tradeDate, themeLevel, includeSt, themeCluster, themeSortBy)
      .then((res) => {
        if (alive) setThemes(res);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [tradeDate, themeLevel, includeSt, themeCluster, themeSortBy]);

  const handleSetEmotionPhase = async (phase: string) => {
    if (!tradeDate) return;
    await api.setEmotionPhase(tradeDate, phase);
    setOverview((prev) => (prev ? { ...prev, emotion_phase: phase } : prev));
    setCurvePoints((prev) =>
      prev.map((pt) => (pt.trade_date === tradeDate ? { ...pt, emotion_phase: phase } : pt)),
    );
  };

  const handleSelectDateWithTrail = (d: string) => {
    setTradeDate(d);
    recordJump(`${TAB_LABELS[activeTab]} · ${d}`, 'date', { tradeDate: d });
  };

  const handleOpenConceptWithTrail = (cname: string) => {
    setActiveConcept(cname);
    recordJump(`概念 · ${cname}`, 'concept', { activeConcept: cname });
  };

  const handleCloseConceptWithTrail = () => {
    setActiveConcept(null);
    recordJump(`${TAB_LABELS[activeTab]} · ${tradeDate.slice(5)}`, 'tab', { activeConcept: null });
  };

  const handlePickFromOverview = (tsCode: string, queue: QueueItem[], title: string) => {
    const nm = queue.find((x) => x.ts_code === tsCode)?.name || tsCode;
    setStockQueue(queue);
    setQueueTitle(title);
    setWorkbenchStock(tsCode);
    setDrawerStock(tsCode);
    recordJump(`抽屉 · ${nm}`, 'drawer', { workbenchStock: tsCode, drawerStock: tsCode, activeConcept: null });
  };

  const handleOpenInWorkbench = (tsCode: string, queue: QueueItem[], title: string) => {
    const nm = queue.find((x) => x.ts_code === tsCode)?.name || tsCode;
    setStockQueue(queue);
    setQueueTitle(title);
    setWorkbenchStock(tsCode);
    setChartInitialMode('split');
    setCompareCodes(undefined);
    setDrawerStock(null);
    setActiveConcept(null);
    setActiveTab('chart');
    recordJump(`看图 · ${nm}`, 'stock', {
      activeTab: 'chart',
      workbenchStock: tsCode,
      drawerStock: null,
      activeConcept: null,
    });
  };

  const handleCompareThemeIntraday = (theme: ThemeStrengthItem) => {
    const codes = theme.ts_codes.slice(0, 6);
    if (codes.length === 0) return;
    setWorkbenchStock(codes[0]);
    setCompareCodes(codes);
    setChartInitialMode('compare');
    setQueueTitle(`题材对比: ${theme.theme_name}`);
    setStockQueue(codes.map((c) => ({ ts_code: c, name: c === theme.leader.ts_code ? theme.leader.name : c })));
    setDrawerStock(null);
    setActiveTab('chart');
    recordJump(`分时对比 · ${theme.theme_name}`, 'stock', {
      activeTab: 'chart',
      workbenchStock: codes[0],
      drawerStock: null,
    });
  };

  const handleGlobalSearchSelect = (tsCode: string, name?: string) => {
    const labelName = name || tsCode;
    setWorkbenchStock(tsCode);
    setStockQueue((prev) => {
      if (prev.some((x) => x.ts_code === tsCode)) return prev;
      return [{ ts_code: tsCode, name: labelName, badge: '搜索' }, ...prev];
    });
    if (activeTab === 'overview') {
      setDrawerStock(tsCode);
      recordJump(`抽屉 · ${labelName}`, 'drawer', { workbenchStock: tsCode, drawerStock: tsCode });
    } else {
      setActiveTab('chart');
      recordJump(`看图 · ${labelName}`, 'stock', { activeTab: 'chart', workbenchStock: tsCode, drawerStock: null });
    }
  };

  const handleSendGroupToRadar = (title: string, codes: string[]) => {
    setRadarCustomPool({ title, codes });
    setDrawerStock(null);
    setActiveConcept(null);
    setActiveTab('radar');
    recordJump(`盘中雷达 · ${title}`, 'tab', { activeTab: 'radar', drawerStock: null, activeConcept: null });
  };

  const handleToggleTheme = (item: ThemeStrengthItem) => {
    setSelectedTheme((prev) => {
      if (prev && prev.name === item.theme_name) return null;
      return { name: item.theme_name, tsCodes: new Set(item.ts_codes) };
    });
  };

  const handleStepNextDay = () => {
    if (overview?.next_trade_date) {
      setTradeDate(overview.next_trade_date);
    }
  };

  const handleJumpDateFromHistory = (d: string) => {
    setTradeDate(d);
    setDrawerStock(null);
    setActiveTab('overview');
    recordJump(`时光机 · ${d}`, 'date', { activeTab: 'overview', tradeDate: d, drawerStock: null });
  };

  return (
    <div className="h-screen flex flex-col bg-terminal-bg text-slate-100 overflow-hidden">
      <TopBar
        tradeDate={tradeDate}
        datesMeta={datesMeta}
        prevDate={overview?.prev_trade_date ?? null}
        nextDate={overview?.next_trade_date ?? null}
        spoilerFree={spoilerFree}
        onToggleSpoilerFree={() => setSpoilerFree((v) => !v)}
        onSelectDate={handleSelectDateWithTrail}
        onSelectStock={handleGlobalSearchSelect}
        onSelectConcept={handleOpenConceptWithTrail}
        navEntries={navHistory.entries}
        navCursor={navHistory.cursor}
        canGoBack={navHistory.canGoBack}
        canGoForward={navHistory.canGoForward}
        onGoBack={navHistory.goBack}
        onGoForward={navHistory.goForward}
        onJumpNavIndex={navHistory.jumpToIndex}
      />

      <div className="flex-1 flex min-h-0 overflow-hidden">
        <Sidebar
          activeTab={activeTab}
          onChangeTab={(tab) => {
            setDrawerStock(null);
            setActiveConcept(null);
            setActiveTab(tab);
            recordJump(`${TAB_LABELS[tab]} · ${tradeDate.slice(5)}`, 'tab', {
              activeTab: tab,
              drawerStock: null,
              activeConcept: null,
            });
          }}
        />

        <main className="flex-1 overflow-y-auto p-3.5 lg:p-4">
          {activeTab === 'overview' && (
            <div className="max-w-[1720px] mx-auto space-y-3">
              {overview ? (
                <SentimentKpiStrip
                  overview={overview}
                  onSelectStock={(code, name) => handleGlobalSearchSelect(code, name)}
                  onSetEmotionPhase={handleSetEmotionPhase}
                />
              ) : (
                <div className="h-28 rounded-xl bg-terminal-surface border border-terminal-border animate-pulse" />
              )}

              <SentimentCycleChart
                points={curvePoints}
                currentDate={tradeDate}
                days={curveDays}
                onChangeDays={setCurveDays}
                onJumpDate={setTradeDate}
              />

              <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
                <div className="xl:col-span-8">
                  <LimitUpLadder
                    ladder={ladder}
                    broken={broken}
                    kplAuction={kplAuction}
                    selectedTheme={selectedTheme}
                    onClearTheme={() => setSelectedTheme(null)}
                    includeSt={includeSt}
                    onToggleSt={() => setIncludeSt((v) => !v)}
                    boardFilter={boardFilter}
                    onChangeBoardFilter={setBoardFilter}
                    excludeYizi={excludeYizi}
                    onToggleExcludeYizi={() => setExcludeYizi((v) => !v)}
                    sortBy={sortBy}
                    onChangeSortBy={setSortBy}
                    activeStockCode={drawerStock}
                    onPickStock={handlePickFromOverview}
                    onOpenConcept={handleOpenConceptWithTrail}
                  />
                </div>
                <div className="xl:col-span-4">
                  <ThemeStrengthPanel
                    data={themes}
                    level={themeLevel}
                    onChangeLevel={(lvl) => {
                      setThemeLevel(lvl);
                      setSelectedTheme(null);
                    }}
                    cluster={themeCluster}
                    onToggleCluster={() => setThemeCluster((v) => !v)}
                    sortBy={themeSortBy}
                    onChangeSortBy={setThemeSortBy}
                    selectedThemeName={selectedTheme?.name ?? null}
                    onToggleTheme={handleToggleTheme}
                    onSelectLeader={(code, name) => handleGlobalSearchSelect(code, name)}
                    onCompareThemeIntraday={handleCompareThemeIntraday}
                    onOpenConcept={handleOpenConceptWithTrail}
                  />
                </div>
              </div>
            </div>
          )}

          {activeTab === 'chart' && (
            <div className="max-w-[1720px] mx-auto h-full">
              <ChartWorkbench
                tsCode={workbenchStock || ladder?.items[0]?.ts_code || '002931.SZ'}
                queue={stockQueue}
                queueTitle={queueTitle}
                tradeDate={tradeDate}
                nextDate={overview?.next_trade_date ?? null}
                spoilerFree={spoilerFree}
                initialMode={chartInitialMode}
                compareCodes={compareCodes}
                onSelectStock={(code) => {
                  const nm = stockQueue.find((x) => x.ts_code === code)?.name || code;
                  setWorkbenchStock(code);
                  recordJump(`看图 · ${nm}`, 'stock', { activeTab: 'chart', workbenchStock: code });
                }}
                onStepNextDay={handleStepNextDay}
                onJumpDate={handleJumpDateFromHistory}
                onOpenConcept={handleOpenConceptWithTrail}
              />
            </div>
          )}

          {activeTab === 'diary' && (
            <DiaryPage
              tradeDate={tradeDate}
              onSelectDate={setTradeDate}
              onOpenStock={handleOpenInWorkbench}
              onEmotionUpdated={(phase) => {
                setOverview((prev) => (prev ? { ...prev, emotion_phase: phase } : prev));
                setCurvePoints((prev) =>
                  prev.map((pt) => (pt.trade_date === tradeDate ? { ...pt, emotion_phase: phase } : pt)),
                );
              }}
            />
          )}

          {activeTab === 'watchlist' && (
            <WatchlistScreenerPage
              tradeDate={tradeDate}
              onOpenStock={handleOpenInWorkbench}
              onOpenConcept={handleOpenConceptWithTrail}
              onSendToRadar={handleSendGroupToRadar}
            />
          )}

          {activeTab === 'ledger' && (
            <LedgerPage tradeDate={tradeDate} onOpenStock={handleOpenInWorkbench} />
          )}

          {activeTab === 'lhb' && (
            <LhbRadarPage
              tradeDate={tradeDate}
              onOpenStock={handleOpenInWorkbench}
              onOpenConcept={handleOpenConceptWithTrail}
            />
          )}

          {activeTab === 'radar' && (
            <IntradayRadarPage
              tradeDate={tradeDate}
              onOpenStock={handleOpenInWorkbench}
              customPool={radarCustomPool}
              onClearCustomPool={() => setRadarCustomPool(null)}
            />
          )}

          {activeTab === 'ai' && (
            <AiAssistantPage tradeDate={tradeDate} onOpenStock={handleOpenInWorkbench} />
          )}

          {activeTab === 'backtest' && (
            <BacktestReplayPage tradeDate={tradeDate} onOpenStock={handleOpenInWorkbench} />
          )}

          {activeTab === 'data' && <DataCenterPage onDataRefreshed={loadDates} />}
        </main>
      </div>

      {/* Quick Slide-Over K-Line Drawer on Overview Page */}
      <QuickChartDrawer
        tsCode={activeTab === 'overview' ? drawerStock : null}
        queue={stockQueue}
        queueTitle={queueTitle}
        tradeDate={tradeDate}
        nextDate={overview?.next_trade_date ?? null}
        spoilerFree={spoilerFree}
        onSelectStock={(code) => {
          const nm = stockQueue.find((x) => x.ts_code === code)?.name || code;
          setDrawerStock(code);
          setWorkbenchStock(code);
          recordJump(`抽屉 · ${nm}`, 'drawer', { workbenchStock: code, drawerStock: code });
        }}
        onClose={() => {
          setDrawerStock(null);
          recordJump(`${TAB_LABELS[activeTab]} · ${tradeDate.slice(5)}`, 'tab', { drawerStock: null });
        }}
        onOpenFullWorkbench={(code) => {
          const nm = stockQueue.find((x) => x.ts_code === code)?.name || code;
          setWorkbenchStock(code);
          setDrawerStock(null);
          setActiveTab('chart');
          recordJump(`看图 · ${nm}`, 'stock', { activeTab: 'chart', workbenchStock: code, drawerStock: null });
        }}
        onStepNextDay={handleStepNextDay}
        onJumpDate={handleJumpDateFromHistory}
        onOpenConcept={handleOpenConceptWithTrail}
      />

      {/* Global Concept Members Reverse-Lookup Drawer */}
      <ConceptMembersDrawer
        conceptName={activeConcept}
        tradeDate={tradeDate}
        onChangeConcept={handleOpenConceptWithTrail}
        onClose={handleCloseConceptWithTrail}
        onSelectStock={handleOpenInWorkbench}
      />
    </div>
  );
}
