import type {
  AnchorOverlayResponse,
  BrokenTrackerResponse,
  CombatCockpitResponse,
  ConceptMembersResponse,
  ConceptPeriodZtResponse,
  ConceptTagItem,
  DailyOverview,
  DailyReviewData,
  D1AuctionScanResponse,
  DataCoverage,
  DataHealthMatrixResponse,
  DatesResponse,
  DragonWatchResponse,
  ExtractedStock,
  IntradayResponse,
  KplAuctionResponse,
  LadderResponse,
  LiveQuote5Level,
  LiveZtLadderResponse,
  MarketRegimeResponse,
  MarketSessionInfo,
  MinuteBarsResponse,
  MultidimLadderClustersResponse,
  NormalBacktestResponse,
  NormalDashboardState,
  NormalPatternConfig,
  NormalWindowStatus,
  RegimeBriefResponse,
  SearchStockItem,
  SentimentPoint,
  SpecialBacktestResponse,
  SpecialDashboardState,
  SpecialPatternConfig,
  SpecialWindowStatus,
  StockAnchorsResponse,
  StockChartBundle,
  StockDragonTigerItem,
  ThemeStrengthResponse,
  WatchlistGroup,
} from '../types/market';

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url);
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`API ${res.status}: ${text}`);
  }
  return res.json() as Promise<T>;
}

async function sendJson<T>(url: string, method: 'POST' | 'PATCH' | 'DELETE', body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`API ${res.status}: ${text}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  // === Market & Overview ===
  getSession: () => getJson<MarketSessionInfo>('/api/market/session'),
  getDates: () => getJson<DatesResponse>('/api/market/dates'),
  getOverview: (tradeDate: string, live?: boolean, refresh = false) => {
    const params = new URLSearchParams({ trade_date: tradeDate });
    if (live !== undefined) params.set('live', String(live));
    if (refresh) params.set('refresh', 'true');
    return getJson<DailyOverview>(`/api/market/overview?${params.toString()}`);
  },
  getSentimentCurve: (endDate: string, days = 60, live?: boolean) => {
    const params = new URLSearchParams({ end_date: endDate, days: String(days) });
    if (live !== undefined) params.set('live', String(live));
    return getJson<{ end_date: string; days: number; items: SentimentPoint[] }>(
      `/api/market/sentiment-curve?${params.toString()}`,
    );
  },
  getLadder: (
    tradeDate: string,
    opts: {
      includeSt?: boolean;
      boardFilter?: string;
      excludeYizi?: boolean;
      naturalOnly?: boolean;
      sortBy?: string;
      live?: boolean;
    } = {},
  ) => {
    const params = new URLSearchParams({
      trade_date: tradeDate,
      include_st: String(Boolean(opts.includeSt)),
      board_filter: opts.boardFilter || 'all',
      exclude_yizi: String(Boolean(opts.excludeYizi)),
      natural_only: String(Boolean(opts.naturalOnly)),
      sort_by: opts.sortBy || 'first_seal_time',
    });
    if (opts.live !== undefined) params.set('live', String(opts.live));
    return getJson<LadderResponse>(`/api/market/ladder?${params.toString()}`);
  },
  getBroken: (tradeDate: string, live?: boolean) => {
    const params = new URLSearchParams({ trade_date: tradeDate });
    if (live !== undefined) params.set('live', String(live));
    return getJson<BrokenTrackerResponse>(`/api/market/broken?${params.toString()}`);
  },
  getKplAuction: (tradeDate: string, limit = 80) =>
    getJson<KplAuctionResponse>(`/api/market/kpl-auction?trade_date=${encodeURIComponent(tradeDate)}&limit=${limit}`),
  getThemes: (
    tradeDate: string,
    level: 'reason' | 'industry' | 'concept' = 'reason',
    includeSt = false,
    cluster = true,
    sortBy: 'count' | 'amount' = 'count',
    live?: boolean,
  ) => {
    const params = new URLSearchParams({
      trade_date: tradeDate,
      level,
      include_st: String(includeSt),
      cluster: String(cluster),
      sort_by: sortBy,
      lookback_days: '5',
      limit: '25',
    });
    if (live !== undefined) params.set('live', String(live));
    return getJson<ThemeStrengthResponse>(`/api/market/themes?${params.toString()}`);
  },
  setEmotionPhase: (tradeDate: string, emotionPhase: string) =>
    sendJson<{ ok: boolean }>('/api/market/emotion-phase', 'POST', {
      trade_date: tradeDate,
      emotion_phase: emotionPhase,
    }),

  // === Charting (Daily / Weekly / Intraday 1min / Multi-period Minutes) ===
  getKline: (
    tsCode: string,
    adj: 'qfq' | 'raw' = 'qfq',
    endDate?: string | null,
    limit = 320,
    freq: 'daily' | 'weekly' = 'daily',
  ) => {
    const params = new URLSearchParams({ adj, freq, limit: String(limit) });
    if (endDate) params.set('end_date', endDate);
    return getJson<StockChartBundle>(`/api/chart/kline/${encodeURIComponent(tsCode)}?${params.toString()}`);
  },
  getIntraday: (tsCode: string, tradeDate: string, live = false) =>
    getJson<IntradayResponse>(
      `/api/chart/intraday/${encodeURIComponent(tsCode)}?trade_date=${encodeURIComponent(tradeDate)}&live=${live}`,
    ),
  getBatchIntraday: (tsCodes: string[], tradeDate: string, live = false) =>
    sendJson<{ trade_date: string; items: IntradayResponse[] }>('/api/chart/intraday/batch', 'POST', {
      ts_codes: tsCodes,
      trade_date: tradeDate,
      live,
    }),
  getLiveBar: (tsCode: string) =>
    getJson<{ available: boolean; ts_code: string; timestamp?: string; bar: any; quote?: LiveQuote5Level }>(
      `/api/chart/live-bar/${encodeURIComponent(tsCode)}`,
    ),
  // === Concepts Reverse Lookup ===
  searchConcepts: (q = '', tradeDate?: string, limit = 30) => {
    const params = new URLSearchParams({ q, limit: String(limit) });
    if (tradeDate) params.set('trade_date', tradeDate);
    return getJson<{ query: string; trade_date: string; items: ConceptTagItem[] }>(
      `/api/concepts/search?${params.toString()}`,
    );
  },
  getStockConcepts: (tsCode: string, tradeDate?: string) =>
    getJson<{ ts_code: string; trade_date: string; items: ConceptTagItem[] }>(
      `/api/concepts/stock/${encodeURIComponent(tsCode)}${tradeDate ? `?trade_date=${encodeURIComponent(tradeDate)}` : ''}`,
    ),
  getConceptMembers: (
    name: string,
    opts: { tradeDate?: string; source?: 'all' | 'kpl' | 'ths' | 'industry'; live?: boolean; limit?: number } = {},
  ) => {
    const params = new URLSearchParams({
      name,
      source: opts.source || 'all',
      live: String(Boolean(opts.live)),
      limit: String(opts.limit || 240),
    });
    if (opts.tradeDate) params.set('trade_date', opts.tradeDate);
    return getJson<ConceptMembersResponse>(`/api/concepts/members?${params.toString()}`);
  },
  getConceptPeriodZt: (
    name: string,
    opts: {
      endDate?: string;
      startDate?: string;
      lookbackDays?: number;
      includeBroken?: boolean;
      includeSt?: boolean;
      minLianban?: number;
      matchMode?: 'focused' | 'broad';
    } = {},
  ) => {
    const params = new URLSearchParams({
      name,
      lookback_days: String(opts.lookbackDays ?? 10),
      include_broken: String(Boolean(opts.includeBroken)),
      include_st: String(Boolean(opts.includeSt)),
      min_lianban: String(opts.minLianban ?? 1),
      match_mode: opts.matchMode || 'focused',
    });
    if (opts.endDate) params.set('end_date', opts.endDate);
    if (opts.startDate) params.set('start_date', opts.startDate);
    return getJson<ConceptPeriodZtResponse>(`/api/concepts/period-zt?${params.toString()}`);
  },
  importConceptZtToWatchlist: (payload: {
    concept_name: string;
    end_date?: string;
    start_date?: string;
    lookback_days?: number;
    include_broken?: boolean;
    include_st?: boolean;
    min_lianban?: number;
    match_mode?: 'focused' | 'broad';
    ts_codes?: string[];
    group_id?: number;
    new_group_name?: string;
    color?: string;
  }) =>
    sendJson<{
      ok: boolean;
      group_id: number;
      group_name: string;
      imported: number;
      concept_name: string;
      start_date: string;
      end_date: string;
    }>('/api/watchlist/import-concept-zt', 'POST', payload),
  getMinutes: (tsCode: string, endDate: string, period: '5min' | '15min' | '30min' | '60min', days = 8) =>
    getJson<MinuteBarsResponse>(
      `/api/chart/minutes/${encodeURIComponent(tsCode)}?end_date=${encodeURIComponent(endDate)}&period=${period}&days=${days}`,
    ),
  searchStocks: (q: string, limit = 20) =>
    getJson<{ query: string; items: SearchStockItem[] }>(
      `/api/chart/search?q=${encodeURIComponent(q)}&limit=${limit}`,
    ),

  // === M2 Diary & Watchlist ===
  getReview: (tradeDate: string) => getJson<DailyReviewData>(`/api/review/${encodeURIComponent(tradeDate)}`),
  saveReview: (tradeDate: string, payload: Record<string, unknown>) =>
    sendJson<{ ok: boolean; extracted_stocks: ExtractedStock[] }>(
      `/api/review/${encodeURIComponent(tradeDate)}`,
      'POST',
      payload,
    ),
  extractStocks: (text: string, tradeDate: string) =>
    sendJson<{ items: ExtractedStock[] }>('/api/review/extract-stocks', 'POST', { text, trade_date: tradeDate }),
  getReviewHistory: (q = '', emotionPhase = '') =>
    getJson<{ items: Array<{ trade_date: string; emotion_phase: string; kaipanla_text: string; tomorrow_plan: string; score: number | null; kpl_market_score: number | null }> }>(
      `/api/review/list/history?q=${encodeURIComponent(q)}&emotion_phase=${encodeURIComponent(emotionPhase)}`,
    ),
  getTradePlans: (tradeDate: string) =>
    getJson<{ trade_date: string; items: Array<any> }>(`/api/review/plans/${encodeURIComponent(tradeDate)}`),
  upsertTradePlan: (payload: {
    trade_date: string;
    ts_code: string;
    name?: string;
    plan_type: string;
    buy_condition: string;
    abort_condition: string;
    target_position_pct?: number | null;
  }) => sendJson<{ ok: boolean; ts_code: string; name: string }>('/api/review/plans', 'POST', payload),
  deleteTradePlan: (planId: number) => sendJson<{ ok: boolean }>(`/api/review/plans/${planId}`, 'DELETE'),
  getWatchlistGroups: (tradeDate?: string, live?: boolean) => {
    const params = new URLSearchParams();
    if (tradeDate) params.set('trade_date', tradeDate);
    if (live !== undefined) params.set('live', String(live));
    const qs = params.toString();
    return getJson<{ trade_date: string; is_live?: boolean; live_timestamp?: string; groups: WatchlistGroup[] }>(
      `/api/watchlist/groups${qs ? `?${qs}` : ''}`,
    );
  },
  createWatchlistGroup: (name: string, color = '#F59E0B') =>
    sendJson<{ id: number; name: string }>('/api/watchlist/groups', 'POST', { name, color }),
  deleteWatchlistGroup: (groupId: number) => sendJson<{ ok: boolean }>(`/api/watchlist/groups/${groupId}`, 'DELETE'),
  addWatchlistItem: (payload: { group_id: number; ts_code: string; added_date?: string; tag?: string; remark?: string }) =>
    sendJson<{ ok: boolean }>('/api/watchlist/items', 'POST', payload),
  batchAddWatchlist: (groupId: number, tsCodes: string[], addedDate = '', tag = '') =>
    sendJson<{ ok: boolean; added: number }>('/api/watchlist/items/batch', 'POST', {
      group_id: groupId,
      ts_codes: tsCodes,
      added_date: addedDate,
      tag,
    }),
  removeWatchlistItem: (groupId: number, tsCode: string) =>
    sendJson<{ ok: boolean }>(`/api/watchlist/items/${groupId}/${encodeURIComponent(tsCode)}`, 'DELETE'),
  runWatchlistAutomations: (payload: { trade_date?: string; lookback_days?: number; backfill_recent_days?: number } = {}) =>
    sendJson<any>('/api/watchlist/automations/run', 'POST', payload),
  saveStockNote: (tsCode: string, content: string, tradeDate = '') =>
    sendJson<{ ok: boolean; id: number }>('/api/watchlist/notes', 'POST', {
      ts_code: tsCode,
      trade_date: tradeDate,
      content,
    }),

  // === M3 Screener ===
  getScreenerPresets: () =>
    getJson<{ presets: Array<{ id: string; name: string; desc: string; tag: string }> }>('/api/screener/presets'),
  runScreener: (tradeDate: string, preset: string, params: Record<string, unknown> = {}) =>
    sendJson<{
      trade_date: string;
      preset: string;
      total: number;
      items: Array<{
        ts_code: string;
        name: string;
        board: string;
        industry: string;
        close: number | null;
        pct_chg: number;
        amount_yi: number;
        circ_mv: number | null;
        activity_score: number | null;
        highlight: string;
        reason: string;
      }>;
    }>('/api/screener/run', 'POST', { trade_date: tradeDate, preset, params, limit: 100 }),

  // === V1.5 Ledger Attribution ===
  getLedgerTemplates: () => getJson<{ items: Array<{ id: number; name: string; mapping: Record<string, string> }> }>('/api/ledger/templates'),
  importLedgerFile: async (file: File, templateId?: number) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('account_id', 'default_ledger');
    if (templateId) fd.append('template_id', String(templateId));
    const res = await fetch('/api/ledger/import-file', { method: 'POST', body: fd });
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<{ ok: boolean; imported: number; skipped_duplicates?: number }>;
  },
  getLedgerInboxStatus: () =>
    getJson<{
      inbox_dir: string;
      pending_count: number;
      pending_files: Array<{ name: string; size: number; modified: string }>;
      processed_recent: Array<{ name: string; size: number; modified: string }>;
    }>('/api/ledger/inbox/status'),
  scanLedgerInbox: () => sendJson<any>('/api/ledger/inbox/scan', 'POST'),
  ocrTradeScreenshot: async (file: File | Blob, defaultDate = '') => {
    const fd = new FormData();
    fd.append('file', file, (file as File).name || 'clipboard.png');
    if (defaultDate) fd.append('default_date', defaultDate);
    const res = await fetch('/api/ledger/ocr-screenshot', { method: 'POST', body: fd });
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<{
      ok: boolean;
      engine?: string;
      detected_count: number;
      candidates: Array<any>;
      raw_lines: string[];
      message?: string;
    }>;
  },
  batchInsertTrades: (items: Array<Record<string, unknown>>, accountId = 'default_ledger') =>
    sendJson<{ ok: boolean; imported: number; skipped_duplicates: number }>('/api/ledger/trades/batch', 'POST', {
      account_id: accountId,
      items,
    }),
  addManualTrade: (payload: Record<string, unknown>) => sendJson<{ ok: boolean; id: number }>('/api/ledger/trades', 'POST', payload),
  updateTrade: (id: number, payload: { pattern_tag?: string; note?: string; is_planned?: number }) =>
    sendJson<{ ok: boolean }>(`/api/ledger/trades/${id}`, 'PATCH', payload),
  deleteTrade: (id: number) => sendJson<{ ok: boolean }>(`/api/ledger/trades/${id}`, 'DELETE'),
  getLedgerTrades: (accountId = 'default_ledger') =>
    getJson<{ items: Array<Record<string, any>> }>(`/api/ledger/trades?account_id=${encodeURIComponent(accountId)}`),
  getLedgerAnalytics: (accountId = 'default_ledger') =>
    getJson<any>(`/api/ledger/analytics?account_id=${encodeURIComponent(accountId)}`),

  // === V1.5 LHB / Hot Money / Announcements ===
  getLhbDaily: (tradeDate: string) => getJson<any>(`/api/lhb/daily?trade_date=${encodeURIComponent(tradeDate)}`),
  getStockLhb: (tsCode: string, endDate?: string | null) =>
    getJson<{ ts_code: string; dragon_tiger: StockDragonTigerItem[]; hot_money: Array<any> }>(
      `/api/lhb/stock/${encodeURIComponent(tsCode)}${endDate ? `?end_date=${encodeURIComponent(endDate)}` : ''}`,
    ),
  getHotMoneyProfile: (hmName: string) => getJson<any>(`/api/lhb/hot-money/${encodeURIComponent(hmName)}`),
  getHotMoneySeats: (q = '') => getJson<{ items: Array<any> }>(`/api/lhb/seats?q=${encodeURIComponent(q)}`),
  upsertHotMoneySeat: (payload: { seat_name: string; alias: string; category?: string; remark?: string }) =>
    sendJson<{ ok: boolean }>('/api/lhb/seats', 'POST', payload),
  getAnnouncements: (sentiment = 'all') => getJson<{ items: Array<any> }>(`/api/lhb/announcements?sentiment=${sentiment}`),
  scanAnnouncements: (tradeDate: string) => sendJson<any>('/api/lhb/announcements/scan', 'POST', { trade_date: tradeDate }),
  syncLhbDay: (tradeDate: string) => sendJson<any>('/api/lhb/sync-day', 'POST', { trade_date: tradeDate }),

  // === V2 Radar & AI ===
  getRadarPool: () => getJson<{ codes: string[]; items: Array<{ ts_code: string; name: string }> }>('/api/radar/pool'),
  getLiveZtLadder: (
    opts: { includeSt?: boolean; boardFilter?: string; excludeYizi?: boolean; sortBy?: string } = {},
  ) => {
    const params = new URLSearchParams({
      include_st: String(Boolean(opts.includeSt)),
      board_filter: opts.boardFilter || 'all',
      exclude_yizi: String(Boolean(opts.excludeYizi)),
      sort_by: opts.sortBy || 'first_seal_time',
    });
    return getJson<LiveZtLadderResponse>(`/api/radar/live-zt-ladder?${params.toString()}`);
  },
  getRadarSnapshot: (codes?: string[], includeMovers = true) =>
    getJson<any>(
      `/api/radar/snapshot?include_movers=${includeMovers}${codes?.length ? `&codes=${encodeURIComponent(codes.join(','))}` : ''}`,
    ),
  getRadarPlans: () => getJson<{ plan_date: string; plans: Array<any>; latest_diary_plan: any }>('/api/radar/plans'),
  triggerAuctionBurst: (tradeDate = '') => sendJson<any>('/api/radar/auction-burst', 'POST', { trade_date: tradeDate }),
  getAlertRules: () => getJson<{ items: Array<any> }>('/api/radar/rules'),
  toggleAlertRule: (ruleId: number, enabled: boolean) =>
    sendJson<{ ok: boolean }>(`/api/radar/rules/${ruleId}`, 'PATCH', { enabled }),
  getAlertEvents: (opts: { tradeDate?: string; afterId?: number; limit?: number } = {}) => {
    const params = new URLSearchParams();
    if (opts.tradeDate) params.set('trade_date', opts.tradeDate);
    if (opts.afterId) params.set('after_id', String(opts.afterId));
    if (opts.limit) params.set('limit', String(opts.limit));
    const query = params.toString();
    return getJson<{ trade_date: string; items: Array<any> }>(`/api/radar/events${query ? `?${query}` : ''}`);
  },
  generateAiPlaybook: (tradeDate: string) => sendJson<any>('/api/ai/playbook', 'POST', { trade_date: tradeDate }),
  nlQueryStocks: (question: string, tradeDate: string) =>
    sendJson<any>('/api/ai/nl-query', 'POST', { question, trade_date: tradeDate }),
  runReadonlySql: (sql: string) => sendJson<any>('/api/ai/readonly-sql', 'POST', { sql }),
  getAiHistory: () => getJson<{ items: Array<any> }>('/api/ai/history'),

  // === V2.5 Backtest & Paper Execution ===
  getBacktestStrategies: () => getJson<{ strategies: Array<any> }>('/api/backtest/strategies'),
  runBacktest: (payload: { strategy_id: string; start_date: string; end_date: string; params: Record<string, unknown> }) =>
    sendJson<any>('/api/backtest/run', 'POST', payload),
  getBacktestRuns: () => getJson<{ items: Array<any> }>('/api/backtest/runs'),
  getBacktestRunDetail: (runId: string) => getJson<any>(`/api/backtest/runs/${encodeURIComponent(runId)}`),

  // === Pattern Hunter: Special & SSP ===
  getSpecialState: (tradeDate?: string, forceScan = false) => {
    const params = new URLSearchParams();
    if (tradeDate) params.set('trade_date', tradeDate);
    if (forceScan) params.set('force_scan', 'true');
    const qs = params.toString();
    return getJson<SpecialDashboardState>(`/api/special/state${qs ? `?${qs}` : ''}`);
  },
  getSpecialWindow: () => getJson<SpecialWindowStatus>('/api/special/window'),
  triggerSpecialScan: (tradeDate?: string) =>
    sendJson<SpecialDashboardState>(
      `/api/special/scan${tradeDate ? `?trade_date=${encodeURIComponent(tradeDate)}` : ''}`,
      'POST',
    ),
  saveSpecialConfig: (payload: Partial<SpecialPatternConfig>) =>
    sendJson<{ ok: boolean; config: SpecialPatternConfig; state: SpecialDashboardState }>(
      '/api/special/config',
      'POST',
      payload,
    ),
  triggerSpecialRollover: (force = false) =>
    sendJson<any>(`/api/special/rollover?force=${force}`, 'POST'),
  triggerSspClean: () => sendJson<any>('/api/special/ssp/clean', 'POST'),
  specialItemAction: (action: 'move_to_ssp' | 'mute_special' | 'remove_ssp', tsCode: string) =>
    sendJson<{ ok: boolean }>('/api/special/action', 'POST', { action, ts_code: tsCode }),
  getSpecialBacktest: (endDate?: string, days = 20) => {
    const params = new URLSearchParams({ days: String(days) });
    if (endDate) params.set('end_date', endDate);
    return getJson<SpecialBacktestResponse>(`/api/special/backtest?${params.toString()}`);
  },

  // === Pattern Hunter: Normal & SSN ===
  getNormalState: (tradeDate?: string, forceScan = false) => {
    const params = new URLSearchParams();
    if (tradeDate) params.set('trade_date', tradeDate);
    if (forceScan) params.set('force_scan', 'true');
    const qs = params.toString();
    return getJson<NormalDashboardState>(`/api/normal/state${qs ? `?${qs}` : ''}`);
  },
  getNormalWindow: () => getJson<NormalWindowStatus>('/api/normal/window'),
  triggerNormalScan: (tradeDate?: string) =>
    sendJson<NormalDashboardState>(
      `/api/normal/scan${tradeDate ? `?trade_date=${encodeURIComponent(tradeDate)}` : ''}`,
      'POST',
    ),
  saveNormalConfig: (payload: Partial<NormalPatternConfig>) =>
    sendJson<{ ok: boolean; config: NormalPatternConfig; state: NormalDashboardState }>(
      '/api/normal/config',
      'POST',
      payload,
    ),
  triggerNormalRollover: (force = false) =>
    sendJson<any>(`/api/normal/rollover?force=${force}`, 'POST'),
  triggerSsnClean: () => sendJson<any>('/api/normal/ssn/clean', 'POST'),
  normalItemAction: (action: 'move_to_ssn' | 'mute_normal' | 'remove_ssn', tsCode: string) =>
    sendJson<{ ok: boolean }>('/api/normal/action', 'POST', { action, ts_code: tsCode }),
  getNormalBacktest: (endDate?: string, days = 20) => {
    const params = new URLSearchParams({ days: String(days) });
    if (endDate) params.set('end_date', endDate);
    return getJson<NormalBacktestResponse>(`/api/normal/backtest?${params.toString()}`);
  },
  getDragonWatch: (tradeDate?: string, live = true, lookbackDays = 15) => {
    const params = new URLSearchParams({ live: String(live), lookback_days: String(lookbackDays) });
    if (tradeDate) params.set('trade_date', tradeDate);
    return getJson<DragonWatchResponse>(`/api/special/dragon-watch?${params.toString()}`);
  },
  getPaperSummary: (currentDate = '') =>
    getJson<any>(`/api/execution/paper/summary?current_date=${encodeURIComponent(currentDate)}`),
  placePaperOrder: (payload: Record<string, unknown>) => sendJson<any>('/api/execution/paper/order', 'POST', payload),
  resetPaperAccount: (initialCash = 1000000) =>
    sendJson<any>('/api/execution/paper/reset', 'POST', { initial_cash: initialCash }),

  // === V3 P0: Data Health Matrix ===
  getHealthMatrix: (days = 5) => getJson<DataHealthMatrixResponse>(`/api/system/health-matrix?days=${days}`),
  triggerBackfillRecent: (days = 3) =>
    sendJson<{ job_id: number; status: string }>('/api/system/backfill-recent', 'POST', { days }),

  // === V3 P1: Real-Time Market Regime & AI Brief ===
  getRegimeLive: (tradeDate?: string, live?: boolean) => {
    const params = new URLSearchParams();
    if (tradeDate) params.set('trade_date', tradeDate);
    if (live !== undefined) params.set('live', String(live));
    const qs = params.toString();
    return getJson<MarketRegimeResponse>(`/api/regime/live${qs ? `?${qs}` : ''}`);
  },
  getRegimeHistory: (days = 20) => getJson<{ days: number; items: Array<any> }>(`/api/regime/history?days=${days}`),
  getRegimeIntradayCurve: (tradeDate: string) =>
    getJson<{ trade_date: string; points: Array<any> }>(
      `/api/regime/intraday-curve?trade_date=${encodeURIComponent(tradeDate)}`,
    ),
  generateRegimeBrief: (payload: { trade_date?: string; checkpoint?: string; use_llm?: boolean }) =>
    sendJson<RegimeBriefResponse>('/api/regime/brief', 'POST', payload),

  // === V3 P2: Five-Role Stock Anchor Graph & Intraday Overlay ===
  getStockAnchors: (tsCode: string, tradeDate?: string, refresh = false) => {
    const params = new URLSearchParams();
    if (tradeDate) params.set('trade_date', tradeDate);
    if (refresh) params.set('refresh', 'true');
    const qs = params.toString();
    return getJson<StockAnchorsResponse>(`/api/anchors/${encodeURIComponent(tsCode)}${qs ? `?${qs}` : ''}`);
  },
  getAnchorOverlay: (tsCode: string, anchorCode: string, tradeDate: string) => {
    const params = new URLSearchParams({ anchor_code: anchorCode, trade_date: tradeDate });
    return getJson<AnchorOverlayResponse>(`/api/anchors/${encodeURIComponent(tsCode)}/overlay?${params.toString()}`);
  },
  setAnchorOverride: (payload: {
    ts_code: string;
    anchor_code: string;
    action: 'pin' | 'mute' | 'clear';
    custom_role?: string;
    remark?: string;
  }) => sendJson<{ ok: boolean }>('/api/anchors/override', 'POST', payload),

  // === V3 P3: Holding Risk Cockpit & Scenario Plans ===
  getCombatCockpit: (tradeDate?: string) =>
    getJson<CombatCockpitResponse>(`/api/combat/cockpit${tradeDate ? `?trade_date=${encodeURIComponent(tradeDate)}` : ''}`),
  upsertActivePosition: (payload: {
    ts_code: string;
    cost_price: number;
    position_pct: number;
    shares?: number;
    buy_date?: string;
    thesis?: string;
  }) => sendJson<{ ok: boolean; position: any }>('/api/combat/positions', 'POST', payload),
  closeActivePosition: (tsCode: string) =>
    sendJson<{ ok: boolean }>(`/api/combat/positions/${encodeURIComponent(tsCode)}`, 'DELETE'),
  generateScenarioPlan: (payload: {
    ts_code: string;
    trade_date?: string;
    role_type?: 'holding' | 'watch';
    use_llm?: boolean;
  }) => sendJson<any>('/api/combat/plans/generate', 'POST', payload),
  archiveCombatPlan: (planId: number) => sendJson<{ ok: boolean }>(`/api/combat/plans/${planId}`, 'DELETE'),

  // === Decision Verification Journal (Hybrid Chat + Visual Ledger) ===
  getD1AuctionScan: (opts: {
    tradeDate?: string;
    live?: boolean;
    include20cm?: boolean;
    includeSmallCap?: boolean;
    includeContext?: boolean;
  } = {}) => {
    const params = new URLSearchParams();
    if (opts.tradeDate) params.set('trade_date', opts.tradeDate);
    if (opts.live !== undefined) params.set('live', String(opts.live));
    if (opts.include20cm) params.set('include_20cm', 'true');
    if (opts.includeSmallCap) params.set('include_small_cap', 'true');
    if (opts.includeContext === false) params.set('include_context', 'false');
    const qs = params.toString();
    return getJson<D1AuctionScanResponse>(`/api/ai-hub/auction-scan${qs ? `?${qs}` : ''}`);
  },
  getLadderClusters: (opts: { tradeDate?: string; live?: boolean; includeSt?: boolean; lookbackLhbDays?: number } = {}) => {
    const params = new URLSearchParams();
    if (opts.tradeDate) params.set('trade_date', opts.tradeDate);
    if (opts.live !== undefined) params.set('live', String(opts.live));
    if (opts.includeSt) params.set('include_st', 'true');
    if (opts.lookbackLhbDays) params.set('lookback_lhb_days', String(opts.lookbackLhbDays));
    const qs = params.toString();
    return getJson<MultidimLadderClustersResponse>(`/api/ai-hub/ladder/clusters${qs ? `?${qs}` : ''}`);
  },

  listJournalSessions: (live = true) => getJson<any>(`/api/journal/sessions?live=${live ? 'true' : 'false'}`),
  getJournalSession: (sessionId: number, live = true) =>
    getJson<any>(`/api/journal/sessions/${sessionId}?live=${live ? 'true' : 'false'}`),
  upsertJournalSession: (payload: Record<string, unknown>) => sendJson<any>('/api/journal/sessions', 'POST', payload),
  deleteJournalSession: (sessionId: number) => sendJson<{ ok: boolean }>(`/api/journal/sessions/${sessionId}`, 'DELETE'),
  updateJournalHypothesis: (
    hypId: number,
    payload: { status: 'pending' | 'hit' | 'miss' | 'partial'; verdict_note?: string; manual_override?: boolean },
  ) => sendJson<any>(`/api/journal/hypotheses/${hypId}`, 'PATCH', payload),
  getJournalSpecialAudit: (tradeDate: string) =>
    getJson<any>(`/api/journal/special-audit?trade_date=${encodeURIComponent(tradeDate)}`),
  getDailyReplayOverview: (startDate = '2026-08-01', refresh = false) =>
    getJson<any>(`/api/journal/daily-replay?start_date=${encodeURIComponent(startDate)}&refresh=${refresh ? 'true' : 'false'}`),
  getDailyReplayDay: (tradeDate: string) =>
    getJson<any>(`/api/journal/daily-replay/${encodeURIComponent(tradeDate)}`),

  // === System & Data Pipelines ===
  getCoverage: () => getJson<DataCoverage>('/api/system/coverage'),
  triggerLocalImport: (datasDir?: string) =>
    sendJson<{ job_id: number; status: string }>('/api/system/import/local', 'POST', { datas_dir: datasDir || null }),
  getJobStatus: (jobId: number) =>
    getJson<{ id: number; status: string; progress: number; message: string }>(`/api/system/jobs/${jobId}`),
  updateSettings: (payload: Record<string, unknown>) => sendJson<{ ok: boolean }>('/api/system/settings', 'POST', payload),
  testTushare: (payload: { tushare_token?: string; tushare_http_url?: string }) =>
    sendJson<{ ok: boolean; latency_ms: number; sample_rows: number; message: string; http_url: string }>(
      '/api/system/tushare/test',
      'POST',
      payload,
    ),
  triggerAkshareSync: () => sendJson<{ job_id: number; status: string }>('/api/system/sync/akshare', 'POST', {}),
  triggerTushareSync: (startDate = '20220101', endDate = '20261214') =>
    sendJson<{ job_id: number; status: string }>('/api/system/sync/tushare', 'POST', {
      start_date: startDate,
      end_date: endDate,
    }),
  triggerKplSync: (days = 20) => sendJson<{ job_id: number; status: string }>('/api/system/sync/kpl', 'POST', { days }),
  triggerFastToday: (tradeDate?: string) =>
    sendJson<any>('/api/system/pipeline/fast-today', 'POST', { trade_date: tradeDate || null }),
  triggerMainPipeline1535: (tradeDate?: string) =>
    sendJson<{ job_id: number; status: string }>('/api/system/pipeline/main-1535', 'POST', { trade_date: tradeDate || null }),
  triggerDeepPipeline1800: (tradeDate?: string) =>
    sendJson<{ job_id: number; status: string }>('/api/system/pipeline/deep-1800', 'POST', { trade_date: tradeDate || null }),
  triggerWeeklyMeta: () => sendJson<{ job_id: number; status: string }>('/api/system/pipeline/weekly-meta', 'POST', {}),
  triggerCalibration: (startDate = '2026-10-21', endDate = '2026-12-11') =>
    sendJson<{ job_id: number; status: string }>('/api/system/pipeline/calibrate', 'POST', {
      start_date: startDate,
      end_date: endDate,
    }),
  getSchedulerStatus: () => getJson<{ enabled: boolean; running: boolean; slots: Array<any> }>('/api/system/scheduler/status'),
  triggerArchiveMinutes: (tradeDate?: string) =>
    sendJson<{ job_id: number; status: string }>('/api/system/pipeline/archive-minutes', 'POST', {
      trade_date: tradeDate || null,
    }),
  triggerWeeklyZtShare: (force = false, shareUrl?: string) =>
    sendJson<{ job_id: number; status: string }>('/api/system/pipeline/weekly-zt-share', 'POST', {
      force,
      share_url: shareUrl || null,
    }),
};
