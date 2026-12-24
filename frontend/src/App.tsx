import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api } from './api/client';
import { AiAssistantPage } from './components/AiAssistantPage';
import { BacktestReplayPage } from './components/BacktestReplayPage';
import { ChartWorkbench } from './components/ChartWorkbench';
import { ConceptMembersDrawer } from './components/ConceptMembersDrawer';
import { ConceptZtImportModal } from './components/ConceptZtImportModal';
import { DataCenterPage } from './components/DataCenterPage';
import { DecisionJournalPage } from './components/DecisionJournalPage';
import { DiaryPage } from './components/DiaryPage';
import { IntradayRadarPage } from './components/IntradayRadarPage';
import { LedgerPage } from './components/LedgerPage';
import { LhbRadarPage } from './components/LhbRadarPage';
import { LimitUpLadder } from './components/LimitUpLadder';
import { MarketRegimeBar } from './components/MarketRegimeBar';
import { QuickChartDrawer } from './components/QuickChartDrawer';
import { SentimentCycleChart } from './components/SentimentCycleChart';
import { SentimentKpiStrip } from './components/SentimentKpiStrip';
import { Sidebar, type NavTab } from './components/Sidebar';
import { SpecialPatternPage } from './components/SpecialPatternPage';
import { ThemeStrengthPanel } from './components/ThemeStrengthPanel';
import { TopBar } from './components/TopBar';
import { WatchlistScreenerPage } from './components/WatchlistScreenerPage';
import { useDisplayScale } from './hooks/useDisplayScale';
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

  // V2.7 LIVE-FIRST state
  const [liveMode, setLiveMode] = useState<boolean>(false);
  const [autoRefreshSec, setAutoRefreshSec] = useState<0 | 5 | 10>(0);
  const [refreshNonce, setRefreshNonce] = useState<number>(0);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const forceRefreshRef = useRef<boolean>(false);
  const liveInitRef = useRef<boolean>(false);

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
  const [drawerDateOverride, setDrawerDateOverride] = useState<string | null>(null);
  const [drawerSpoilerOverride, setDrawerSpoilerOverride] = useState<boolean | null>(null);
  const [workbenchStock, setWorkbenchStock] = useState<string>('');
  const [stockQueue, setStockQueue] = useState<QueueItem[]>([]);
  const [queueTitle, setQueueTitle] = useState<string>('当日涨停梯队');
  const [activeConcept, setActiveConcept] = useState<string | null>(null);
  const [radarCustomPool, setRadarCustomPool] = useState<{ title: string; codes: string[] } | null>(null);
  const [periodImportModal, setPeriodImportModal] = useState<{ open: boolean; concept: string }>({
    open: false,
    concept: '',
  });
  const [watchlistFocusGroupId, setWatchlistFocusGroupId] = useState<number | null>(null);
  const [watchlistRefreshKey, setWatchlistRefreshKey] = useState<number>(0);
  const [specialBadge, setSpecialBadge] = useState<{ text: string; open: boolean } | null>(null);

  // 27-inch responsive display scale controller
  const displayScale = useDisplayScale();

  const TAB_LABELS: Record<NavTab, string> = {
    overview: '每日复盘',
    chart: '极速看图',
    diary: '催化日记',
    watchlist: '自选/选股',
    ledger: '交割归因',
    lhb: '游资龙虎榜',
    special: '形态猎手',
    journal: '验证账本',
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

  const session = datesMeta?.session;
  const isViewingToday = Boolean(session?.today_active && tradeDate === session.today);
  const effectiveLive = Boolean(isViewingToday && liveMode);

  const loadDates = useCallback(() => {
    api.getDates().then((meta) => {
      setDatesMeta(meta);
      setTradeDate((prev) => {
        const nextDate = prev || meta.latest_date;
        if (!liveInitRef.current && meta.session) {
          liveInitRef.current = true;
          const onToday = Boolean(meta.session.today_active && nextDate === meta.session.today);
          setLiveMode(onToday && Boolean(meta.session.should_use_live));
          setAutoRefreshSec(onToday && meta.session.is_live_session ? 10 : 0);
        }
        return nextDate;
      });
    });
  }, []);

  useEffect(() => {
    loadDates();
    const pullSpecialBadge = () => {
      api
        .getSpecialWindow()
        .then((w) => {
          if (!w.effective_open) {
            setSpecialBadge({ text: '🔒14:00', open: false });
          } else if (w.is_live_scan) {
            setSpecialBadge({ text: `LIVE ${w.special_count ?? 0}`, open: true });
          } else {
            setSpecialBadge({ text: `${w.special_count ?? 0}星`, open: true });
          }
        })
        .catch(() => {});
    };
    pullSpecialBadge();
    // Periodically refresh market session & Special badge every 60s
    const timer = setInterval(() => {
      api
        .getDates()
        .then((meta) => setDatesMeta(meta))
        .catch(() => {});
      pullSpecialBadge();
    }, 60000);
    return () => clearInterval(timer);
  }, [loadDates]);

  // Reset theme highlight & sync LIVE mode cleanly when switching date
  useEffect(() => {
    setSelectedTheme(null);
    if (!session || !tradeDate) return;
    if (session.today_active && tradeDate === session.today) {
      setLiveMode(Boolean(session.should_use_live));
      if (session.is_live_session) {
        setAutoRefreshSec((prev) => (prev === 0 ? 10 : prev));
      }
    } else {
      setLiveMode(false);
    }
  }, [tradeDate, session?.today, session?.today_active]);

  // Auto-refresh live dashboard every 5s / 10s when viewing Today in LIVE mode
  useEffect(() => {
    if (activeTab !== 'overview' || !effectiveLive || autoRefreshSec <= 0) return;
    const timer = setInterval(() => {
      setRefreshNonce((n) => n + 1);
    }, autoRefreshSec * 1000);
    return () => clearInterval(timer);
  }, [activeTab, effectiveLive, autoRefreshSec]);

  const handleManualRefresh = () => {
    forceRefreshRef.current = true;
    setRefreshNonce((n) => n + 1);
  };

  const handleToggleLiveMode = () => {
    if (!isViewingToday) return;
    setLiveMode((prev) => {
      const next = !prev;
      if (next && session?.is_live_session && autoRefreshSec === 0) {
        setAutoRefreshSec(10);
      }
      if (!next && !session?.today_archived) {
        // Stay live if today hasn't been archived to local DB yet
        return true;
      }
      return next;
    });
  };

  // Fetch overview, broken tracker, KPL auction, and sentiment curve when tradeDate / live / refresh changes
  useEffect(() => {
    if (!tradeDate) return;
    let alive = true;
    const isForce = forceRefreshRef.current;
    forceRefreshRef.current = false;
    setIsRefreshing(true);
    Promise.all([
      api.getOverview(tradeDate, effectiveLive, isForce),
      api.getBroken(tradeDate, effectiveLive),
      api.getSentimentCurve(tradeDate, curveDays, effectiveLive),
      api.getKplAuction(tradeDate, 80).catch(() => null),
    ])
      .then(([ov, brk, crv, auc]) => {
        if (!alive) return;
        setOverview(ov);
        setBroken(brk);
        setCurvePoints(crv.items);
        setKplAuction(auc);
      })
      .catch(() => {})
      .finally(() => {
        if (alive) setIsRefreshing(false);
      });
    return () => {
      alive = false;
    };
  }, [tradeDate, curveDays, effectiveLive, refreshNonce]);

  // Fetch ladder when date, filters, live mode, or refresh tick changes
  useEffect(() => {
    if (!tradeDate) return;
    let alive = true;
    api
      .getLadder(tradeDate, { includeSt, boardFilter, excludeYizi, sortBy, live: effectiveLive })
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
  }, [tradeDate, includeSt, boardFilter, excludeYizi, sortBy, effectiveLive, refreshNonce]);

  // Fetch theme strength
  useEffect(() => {
    if (!tradeDate) return;
    let alive = true;
    api
      .getThemes(tradeDate, themeLevel, includeSt, themeCluster, themeSortBy, effectiveLive)
      .then((res) => {
        if (alive) setThemes(res);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [tradeDate, themeLevel, includeSt, themeCluster, themeSortBy, effectiveLive, refreshNonce]);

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
    setDrawerDateOverride(null);
    setDrawerSpoilerOverride(null);
    setDrawerStock(tsCode);
    recordJump(`抽屉 · ${nm}`, 'drawer', { workbenchStock: tsCode, drawerStock: tsCode, activeConcept: null });
  };

  const handleOpenDrawerAtDate = (
    tsCode: string,
    queue: QueueItem[],
    title: string,
    targetDate: string,
    forceSpoilerFree?: boolean,
  ) => {
    const nm = queue.find((x) => x.ts_code === tsCode)?.name || tsCode;
    setStockQueue(queue);
    setQueueTitle(title);
    setWorkbenchStock(tsCode);
    setDrawerDateOverride(targetDate);
    setDrawerSpoilerOverride(forceSpoilerFree !== undefined ? forceSpoilerFree : null);
    setDrawerStock(tsCode);
    recordJump(`回测抽屉 · ${nm} (${targetDate.slice(5)})`, 'drawer', {
      workbenchStock: tsCode,
      drawerStock: tsCode,
      activeConcept: null,
    });
  };

  const handleJumpDateTab = (targetDate: string, tab: 'overview' | 'special') => {
    setTradeDate(targetDate);
    setDrawerStock(null);
    setDrawerDateOverride(null);
    setDrawerSpoilerOverride(null);
    setActiveTab(tab);
    recordJump(`${TAB_LABELS[tab]} · ${targetDate}`, 'date', {
      activeTab: tab,
      tradeDate: targetDate,
      drawerStock: null,
    });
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

  const handleCompareCodes = (title: string, codes: string[], names?: Record<string, string>) => {
    const clean = codes.filter(Boolean).slice(0, 6);
    if (clean.length === 0) return;
    setWorkbenchStock(clean[0]);
    setCompareCodes(clean);
    setChartInitialMode('compare');
    setQueueTitle(title);
    setStockQueue(clean.map((c) => ({ ts_code: c, name: names?.[c] || c })));
    setDrawerStock(null);
    setActiveTab('chart');
    recordJump(`对比 · ${title}`, 'stock', {
      activeTab: 'chart',
      workbenchStock: clean[0],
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
        isLiveMode={effectiveLive}
        liveTimestamp={overview?.live_timestamp || ''}
        autoRefreshSec={autoRefreshSec}
        isRefreshing={isRefreshing}
        onToggleLiveMode={handleToggleLiveMode}
        onChangeAutoRefresh={setAutoRefreshSec}
        onManualRefresh={handleManualRefresh}
        displayScaleMode={displayScale.mode}
        displayScalePct={displayScale.scalePct}
        onChangeDisplayScale={displayScale.setMode}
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
          specialBadge={specialBadge}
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

        <main className="flex-1 overflow-y-auto p-3.5 lg:p-4 2xl:p-5">
          {activeTab === 'overview' && (
            <div className="max-w-[2460px] mx-auto space-y-3">
              {tradeDate && (
                <MarketRegimeBar
                  tradeDate={tradeDate}
                  isLive={effectiveLive}
                  compact
                  onOpenStock={(code, nm) => handleGlobalSearchSelect(code, nm)}
                />
              )}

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
                    themes={themes}
                    themeLevel={themeLevel}
                    onChangeThemeLevel={(lvl) => {
                      setThemeLevel(lvl);
                      setSelectedTheme(null);
                    }}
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
                    onOpenWorkbenchQueue={handleOpenInWorkbench}
                    onOpenConcept={handleOpenConceptWithTrail}
                    onOpenPeriodImport={(cname) => setPeriodImportModal({ open: true, concept: cname })}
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
                    onOpenPeriodImport={(cname) => setPeriodImportModal({ open: true, concept: cname })}
                  />
                </div>
              </div>
            </div>
          )}

          {activeTab === 'chart' && (
            <div className="max-w-[2460px] mx-auto h-full">
              <ChartWorkbench
                tsCode={workbenchStock || ladder?.items[0]?.ts_code || '002931.SZ'}
                queue={stockQueue}
                queueTitle={queueTitle}
                tradeDate={tradeDate}
                nextDate={overview?.next_trade_date ?? null}
                spoilerFree={spoilerFree}
                isTodayLive={isViewingToday}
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
              isLiveMode={effectiveLive}
              isLiveSession={Boolean(session?.is_live_session)}
              focusGroupId={watchlistFocusGroupId}
              refreshKey={watchlistRefreshKey}
              onOpenStock={handleOpenInWorkbench}
              onOpenConcept={handleOpenConceptWithTrail}
              onSendToRadar={handleSendGroupToRadar}
              onOpenPeriodImport={(cname) => setPeriodImportModal({ open: true, concept: cname || '' })}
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

          {activeTab === 'special' && (
            <SpecialPatternPage
              tradeDate={tradeDate}
              onOpenStock={handleOpenInWorkbench}
              onOpenConcept={handleOpenConceptWithTrail}
              onSendToRadar={handleSendGroupToRadar}
              onGroupsChanged={() => setWatchlistRefreshKey((k) => k + 1)}
            />
          )}

          {activeTab === 'journal' && (
            <DecisionJournalPage
              onOpenDrawer={handlePickFromOverview}
              onOpenDrawerAtDate={handleOpenDrawerAtDate}
              onOpenWorkbench={handleOpenInWorkbench}
              onCompareCodes={handleCompareCodes}
              onJumpDateTab={handleJumpDateTab}
            />
          )}

          {activeTab === 'radar' && (
            <IntradayRadarPage
              tradeDate={tradeDate}
              isLiveSession={Boolean(session?.is_live_session)}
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

      {/* Quick Slide-Over K-Line Drawer on Overview & Verification Journal Pages */}
      <QuickChartDrawer
        tsCode={activeTab === 'overview' || activeTab === 'journal' ? drawerStock : null}
        queue={stockQueue}
        queueTitle={queueTitle}
        tradeDate={drawerDateOverride || tradeDate}
        nextDate={drawerDateOverride ? null : (overview?.next_trade_date ?? null)}
        spoilerFree={drawerSpoilerOverride !== null ? drawerSpoilerOverride : spoilerFree}
        isTodayLive={drawerDateOverride ? Boolean(session?.today_active && drawerDateOverride === session.today) : isViewingToday}
        onSelectStock={(code) => {
          const nm = stockQueue.find((x) => x.ts_code === code)?.name || code;
          setDrawerStock(code);
          setWorkbenchStock(code);
          recordJump(`抽屉 · ${nm}`, 'drawer', { workbenchStock: code, drawerStock: code });
        }}
        onClose={() => {
          setDrawerStock(null);
          setDrawerDateOverride(null);
          setDrawerSpoilerOverride(null);
          recordJump(`${TAB_LABELS[activeTab]} · ${tradeDate.slice(5)}`, 'tab', { drawerStock: null });
        }}
        onOpenFullWorkbench={(code) => {
          const nm = stockQueue.find((x) => x.ts_code === code)?.name || code;
          if (drawerDateOverride) setTradeDate(drawerDateOverride);
          setWorkbenchStock(code);
          setDrawerStock(null);
          setDrawerDateOverride(null);
          setDrawerSpoilerOverride(null);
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
        defaultLive={effectiveLive}
        onChangeConcept={handleOpenConceptWithTrail}
        onClose={handleCloseConceptWithTrail}
        onSelectStock={handleOpenInWorkbench}
        onOpenPeriodImport={(cname) => setPeriodImportModal({ open: true, concept: cname })}
      />

      {/* Period Concept / Sector Limit-Up -> Watchlist Group Import Modal */}
      <ConceptZtImportModal
        open={periodImportModal.open}
        initialConcept={periodImportModal.concept}
        tradeDate={tradeDate}
        hotThemes={(themes?.themes || []).slice(0, 8).map((t) => t.theme_name)}
        onClose={() => setPeriodImportModal((prev) => ({ ...prev, open: false }))}
        onImported={() => setWatchlistRefreshKey((k) => k + 1)}
        onJumpWatchlist={(groupId) => {
          setWatchlistFocusGroupId(groupId);
          setWatchlistRefreshKey((k) => k + 1);
          setDrawerStock(null);
          setActiveConcept(null);
          setActiveTab('watchlist');
        }}
        onSelectStock={handleOpenInWorkbench}
      />
    </div>
  );
}
