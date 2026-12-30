export interface MarketSessionInfo {
  today: string;
  now_time: string;
  is_trading_day: boolean;
  phase: 'pre_market' | 'pre_open' | 'auction' | 'trading' | 'lunch_break' | 'post_close' | 'closed' | string;
  is_live_session: boolean;
  today_active: boolean;
  today_archived: boolean;
  today_has_official_pools: boolean;
  should_use_live: boolean;
  prev_trade_date: string;
}

export interface DatesResponse {
  dates: string[];
  full_bar_dates: string[];
  latest_date: string;
  latest_any_date: string;
  min_date: string;
  total_days: number;
  session?: MarketSessionInfo;
}

export interface MaxBoardStock {
  ts_code: string;
  name: string;
  lianban_days: number;
  reason: string;
}

export interface IndexQuote {
  ts_code: string;
  name: string;
  close: number;
  pct_chg: number;
  amount: number;
}

export interface DailyOverview {
  trade_date: string;
  prev_trade_date: string | null;
  next_trade_date: string | null;
  total_stocks: number;
  up_count: number;
  down_count: number;
  flat_count: number;
  up_5_count: number;
  down_5_count: number;
  total_amount: number;
  amount_delta: number | null;
  zt_count: number;
  zt_st_count: number;
  zt_20cm_count: number;
  yizi_count: number;
  nat_zt_count?: number;
  broken_count: number;
  broken_rate: number;
  broken_source?: 'official' | 'inferred';
  broken_avg_pct?: number | null;
  high_board_broken_count?: number;
  dt_count: number;
  big_noodle_count: number;
  max_board: number;
  max_board_stocks: MaxBoardStock[];
  lianban_count: number;
  p1to2_num: number;
  p1to2_den: number;
  p2to3_num: number;
  p2to3_den: number;
  p3plus_num: number;
  p3plus_den: number;
  nat_p1to2_num?: number;
  nat_p1to2_den?: number;
  nat_p2to3_num?: number;
  nat_p2to3_den?: number;
  promo_1to2_rate: number | null;
  promo_2to3_rate: number | null;
  promo_3plus_rate: number | null;
  nat_promo_1to2_rate?: number | null;
  nat_promo_2to3_rate?: number | null;
  prev_zt_avg_pct: number | null;
  prev_zt_open_avg_pct: number | null;
  nat_prev_zt_avg_pct?: number | null;
  nat_prev_zt_open_avg_pct?: number | null;
  prev_zt_intraday_scissors?: number | null;
  prev_zt_red_rate: number | null;
  prev_lb_avg_pct: number | null;
  prev_lb_broken_count: number;
  prev_zt_count?: number;
  prev_max_board?: number;
  emotion_phase: string;
  has_review: boolean;
  indices?: IndexQuote[];
  is_live?: boolean;
  live_timestamp?: string;
  market_phase?: string;
  projected_amount?: number | null;
}

export interface SentimentPoint {
  trade_date: string;
  amount_yi: number;
  up_count: number;
  down_count: number;
  zt_count: number;
  zt_20cm_count: number;
  broken_count: number;
  broken_rate: number;
  dt_count: number;
  big_noodle_count: number;
  max_board: number;
  lianban_count: number;
  promo_1to2_rate: number | null;
  promo_2to3_rate: number | null;
  prev_zt_avg_pct: number | null;
  nat_prev_zt_avg_pct?: number | null;
  prev_zt_intraday_scissors?: number | null;
  prev_lb_avg_pct: number | null;
  emotion_phase: string;
}

export interface RegulatoryStatus {
  ts_code: string;
  benchmark: string;
  dev_10d: number;
  dev_30d: number;
  stock_ret_10d: number;
  stock_ret_30d: number;
  next_day_trigger_10d_pct: number | null;
  next_day_trigger_30d_pct: number | null;
  rolloff_days_10d: number | null;
  risk_level: 'triggered' | 'imminent' | 'watch' | 'safe';
  badge: string;
}

export interface TrendLeaderItem {
  ts_code: string;
  name: string;
  boards_15d: number;
  span_days: number;
  multi_board_tag: string;
  lianban_days: number;
  is_today_zt: boolean;
  reason: string;
  industry: string;
  board_type: string;
  circ_mv: number | null;
  pct_chg: number | null;
  close: number | null;
  amount_yi: number | null;
  regulatory?: RegulatoryStatus | null;
}

export interface LimitUpStock {
  trade_date: string;
  ts_code: string;
  name: string;
  lianban_days: number;
  popularity_rank: number | null;
  industry: string;
  reason: string;
  first_seal_time: string;
  last_seal_time: string;
  first_seal_hhmm: string;
  last_seal_hhmm: string;
  open_times: number;
  seal_amount: number | null;
  main_net_flow: number | null;
  close_price: number | null;
  pct_chg: number | null;
  turnover_amount: number | null;
  turnover_rate: number | null;
  circ_mv: number | null;
  auction_pct: number | null;
  auction_amount: number | null;
  activity_score: number | null;
  board_type: string;
  seal_style: string;
  is_st: number;
  reason_themes: string[];
  concepts_list?: string[];
  kpl_status?: string;
  kpl_theme?: string;
  is_natural_zt?: number;
  lu_limit_order?: number | null;
  free_float?: number | null;
  board_turnover_amount?: number | null;
  board_turnover_ratio?: number | null;
  post_seal_turnover_amount?: number | null;
  seal_retain_ratio?: number | null;
  seal_to_turnover?: number | null;
  max_seal_to_turnover?: number | null;
  seal_to_float_pct?: number | null;
  max_seal_to_float_pct?: number | null;
  zt_quality_tag?: string;
  multi_board_tag?: string;
  regulatory?: RegulatoryStatus | null;
}

export interface LadderTier {
  lianban_days: number;
  count: number;
  stocks: LimitUpStock[];
}

export interface LadderResponse {
  trade_date: string;
  total: number;
  tiers: LadderTier[];
  items: LimitUpStock[];
  trend_leaders?: TrendLeaderItem[];
  is_live?: boolean;
  live_timestamp?: string;
}

export interface PrevLbBrokenItem {
  ts_code: string;
  name: string;
  lianban_days: number;
  reason: string;
  industry: string;
  board_type: string;
  circ_mv: number | null;
  open: number | null;
  close: number | null;
  pct_chg: number | null;
  open_pct: number | null;
  amount_yi: number;
}

export interface IntradayBrokenItem {
  ts_code: string;
  name: string;
  board_type: string;
  industry: string;
  close: number;
  limit_up_price?: number | null;
  pct_chg: number;
  drawdown_from_high: number;
  amount_yi: number;
  circ_mv?: number | null;
  turnover_rate?: number | null;
  amplitude?: number | null;
  first_seal_hhmm?: string;
  open_time?: string;
  open_hhmm?: string;
  kpl_theme?: string;
  net_change?: number | null;
  free_float?: number | null;
  open_times?: number;
  up_stat?: string;
  prev_lianban_days?: number;
  source?: string;
}

export interface LimitDownItem {
  ts_code: string;
  name: string;
  board_type: string;
  industry: string;
  close: number;
  pct_chg: number;
  amount_yi: number;
  seal_amount?: number | null;
  last_seal_hhmm?: string;
  continuous_days?: number;
  open_times?: number;
  source?: string;
}

export interface BrokenTrackerResponse {
  trade_date: string;
  prev_trade_date: string | null;
  prev_lb_promoted_count: number;
  prev_lb_broken: PrevLbBrokenItem[];
  broken_source?: 'official' | 'inferred';
  broken_avg_pct?: number | null;
  broken_avg_drawdown?: number | null;
  intraday_broken: IntradayBrokenItem[];
  intraday_broken_total: number;
  dt_source?: 'official' | 'inferred';
  limit_down_stocks: LimitDownItem[];
  limit_down_total: number;
  is_live?: boolean;
  live_timestamp?: string;
}

export interface KplAuctionItem {
  trade_date: string;
  ts_code: string;
  name: string;
  theme: string;
  bid_amount: number | null;
  bid_change: number | null;
  bid_turnover: number | null;
  lu_bid_vol: number | null;
  bid_pct_chg: number | null;
  rt_pct_chg: number | null;
  free_float: number | null;
  lianban_days?: number | null;
  kpl_status?: string | null;
  result_tag: string;
}

export interface KplAuctionResponse {
  trade_date: string;
  total: number;
  sealed_count: number;
  noodle_count: number;
  items: KplAuctionItem[];
}

export interface ThemeHistoryPoint {
  date: string;
  count: number;
  max_board: number;
}

export interface ThemeStrengthItem {
  theme_name: string;
  sub_themes?: string[];
  count: number;
  max_board: number;
  lianban_count: number;
  first_board_count: number;
  total_seal_wan: number;
  total_amount_yi?: number;
  market_share_pct?: number;
  broken_count?: number;
  dt_count?: number;
  health_tag?: string;
  leader: {
    ts_code: string;
    name: string;
    lianban_days: number;
  };
  ts_codes: string[];
  history: ThemeHistoryPoint[];
  active_days: number;
}

export interface ThemeStrengthResponse {
  trade_date: string;
  level: string;
  recent_dates: string[];
  themes: ThemeStrengthItem[];
  is_live?: boolean;
  live_timestamp?: string;
}

export interface KlineBar {
  trade_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  pre_close: number;
  pct_chg: number;
  vol: number;
  amount: number;
  ma5: number | null;
  ma10: number | null;
  ma20: number | null;
  ma60: number | null;
  boll_mid: number | null;
  boll_upper: number | null;
  boll_lower: number | null;
  macd_dif: number;
  macd_dea: number;
  macd_hist: number;
}

export interface ZtMarker {
  time: string;
  lianban_days: number;
  label: string;
  reason: string;
  seal_style: string;
  seal_amount: number | null;
  lu_limit_order?: number | null;
  turnover_amount?: number | null;
  board_turnover_amount?: number | null;
  seal_retain_ratio?: number | null;
  zt_quality_tag?: string;
  first_seal_hhmm: string;
  open_times: number;
}

export interface BrokenMarker {
  time: string;
  label: string;
  pct_chg: number | null;
  drawdown: number | null;
  open_times: number;
  open_time: string;
}

export interface DtMarker {
  time: string;
  label: string;
  pct_chg: number | null;
}

export interface LhbMarker {
  time: string;
  label: string;
  net_amount: number;
}

export interface TradeMarker {
  trade_date: string;
  side: string;
  price: number;
  qty: number;
  pattern_tag: string;
}

export interface StockGeneRecord {
  trade_date: string;
  lianban_days: number;
  reason: string;
  first_seal_time: string;
  open_times: number;
  seal_amount: number | null;
  lu_limit_order?: number | null;
  turnover_amount?: number | null;
  board_turnover_amount?: number | null;
  board_turnover_ratio?: number | null;
  post_seal_turnover_amount?: number | null;
  seal_retain_ratio?: number | null;
  seal_to_turnover?: number | null;
  zt_quality_tag?: string;
  seal_style: string;
  turnover_rate: number | null;
  circ_mv: number | null;
  auction_pct: number | null;
  popularity_rank: number | null;
  activity_score: number | null;
}

export interface KplLogicItem {
  trade_date: string;
  concept_code: string;
  concept_name: string;
  logic_desc: string;
  hot_num: number | null;
}

export interface StockAnnouncementItem {
  id: number;
  trade_date: string;
  ts_code?: string;
  name?: string;
  title: string;
  sentiment: 'negative' | 'positive' | 'neutral';
  tags?: string[];
  tags_json?: string;
  url: string;
  published_at: string;
}

export interface StockNoteItem {
  id: number;
  ts_code?: string;
  trade_date: string;
  content: string;
  updated_at: string;
}

export interface ConceptTagItem {
  concept_name: string;
  source: 'kpl' | 'ths' | 'industry' | string;
  sources: string[];
  member_count: number;
  zt_count: number;
  is_noise?: boolean;
  logic_desc?: string;
}

export interface ConceptMemberItem {
  ts_code: string;
  name: string;
  board: string;
  is_st: boolean;
  industry: string;
  price: number | null;
  pct_chg: number | null;
  amount_yi: number;
  turnover_rate: number | null;
  circ_mv: number | null;
  pe_ttm: number | null;
  is_zt: boolean;
  is_broken: boolean;
  is_dt: boolean;
  lianban_days: number;
  seal_amount: number | null;
  first_seal_hhmm: string;
  reason: string;
  multi_board_tag: string;
  logic_desc: string;
  activity_score: number | null;
}

export interface ConceptMembersResponse {
  concept_name: string;
  matched_name: string;
  trade_date: string;
  source: string;
  available_sources: string[];
  is_live: boolean;
  quote_time: string;
  summary: {
    total_members: number;
    shown_members: number;
    zt_count: number;
    broken_count: number;
    dt_count: number;
    up_count: number;
    down_count: number;
    avg_pct_chg: number;
    total_amount_yi: number;
  };
  items: ConceptMemberItem[];
}

export interface ConceptPeriodZtItem {
  ts_code: string;
  name: string;
  board_type: string;
  industry: string;
  circ_mv: number | null;
  zt_count: number;
  zb_count: number;
  max_lianban: number;
  today_lianban: number;
  is_today_zt: boolean;
  is_today_broken: boolean;
  latest_zt_date: string;
  first_zt_date: string;
  zt_dates: string[];
  zb_dates: string[];
  latest_reason: string;
  latest_seal_amount: number | null;
  latest_first_seal_hhmm: string;
  latest_close: number | null;
  latest_pct_chg: number | null;
  latest_amount_yi: number | null;
  echelon_tag: string;
}

export interface ConceptPeriodZtTier {
  key: string;
  label: string;
  count: number;
  stocks: ConceptPeriodZtItem[];
}

export interface ConceptPeriodZtResponse {
  concept_name: string;
  matched_name: string;
  start_date: string;
  end_date: string;
  trading_days: number;
  total: number;
  zt_only_total: number;
  broken_only_total: number;
  today_zt_total?: number;
  max_board?: number;
  tiers: ConceptPeriodZtTier[];
  items: ConceptPeriodZtItem[];
}

export interface OrderBookLevel {
  level: number;
  price: number;
  vol: number;
}

export interface LiveQuote5Level {
  ts_code: string;
  name: string;
  quote_date: string;
  price: number;
  pre_close: number;
  open: number;
  high: number;
  low: number;
  change_amt?: number;
  pct_chg: number;
  vol: number;
  outer_vol?: number;
  inner_vol?: number;
  amount_wan: number;
  turnover_rate: number;
  amplitude?: number;
  circ_mv: number;
  total_mv?: number;
  pe_ttm?: number | null;
  pb?: number | null;
  volume_ratio?: number | null;
  avg_price?: number | null;
  weibi?: number;
  bids?: OrderBookLevel[];
  asks?: OrderBookLevel[];
  bid1: number;
  bid1_vol: number;
  bid1_amount_wan: number;
  ask1: number;
  ask1_vol: number;
  up_limit: number;
  down_limit: number;
  is_limit_up: boolean;
  is_limit_down: boolean;
  is_broken: boolean;
  quote_time: string;
}

export interface LiveZtLadderResponse {
  ok: boolean;
  is_live: boolean;
  is_trading_session: boolean;
  trade_date: string;
  timestamp: string;
  latency_ms: number;
  source: string;
  total: number;
  max_board?: number;
  broken_total: number;
  dt_total: number;
  tiers: LadderTier[];
  items: LimitUpStock[];
  broken_items: IntradayBrokenItem[];
  dt_items: LimitDownItem[];
}

export interface StockDragonTigerSeat {
  side: 'buy' | 'sell' | string;
  seat: string;
  alias?: string;
  buy_wan?: number;
  sell_wan?: number;
  net_wan: number;
}

export interface StockDragonTigerItem {
  trade_date: string;
  reason: string;
  net_buy: number | null;
  buy_amount: number | null;
  sell_amount: number | null;
  pct_chg?: number;
  close?: number;
  seats: StockDragonTigerSeat[];
}

export interface StockChartBundle {
  stock: {
    ts_code: string;
    symbol: string;
    name: string;
    board: string;
    industry: string;
    circ_mv: number | null;
    total_mv?: number | null;
    pe_ttm?: number | null;
    pb?: number | null;
    turnover_rate?: number | null;
    volume_ratio?: number | null;
    activity_score: number | null;
    is_st: boolean;
    concepts: string[];
    concept_tags?: ConceptTagItem[];
  };
  latest_basic?: {
    trade_date?: string;
    turnover_rate?: number | null;
    turnover_rate_f?: number | null;
    volume_ratio?: number | null;
    pe_ttm?: number | null;
    pb?: number | null;
    total_mv?: number | null;
    circ_mv?: number | null;
    up_limit?: number | null;
    down_limit?: number | null;
  };
  adj: string;
  freq?: string;
  end_date: string | null;
  bars: KlineBar[];
  zt_markers: ZtMarker[];
  broken_markers?: BrokenMarker[];
  dt_markers?: DtMarker[];
  lhb_markers?: LhbMarker[];
  trade_markers: TradeMarker[];
  regulatory?: RegulatoryStatus | null;
  gene: {
    total_zt_count: number;
    year_zt_count: number;
    max_lianban: number;
    history: StockGeneRecord[];
  };
  kpl_logic?: KplLogicItem[];
  convertible_bonds?: Array<{ bond_code: string; bond_name: string; premium_rate: number | null }>;
  announcements?: StockAnnouncementItem[];
  hot_money?: Array<{
    trade_date: string;
    hm_name: string;
    buy_amount: number;
    sell_amount: number;
    net_amount: number;
    hm_orgs: string;
  }>;
  dragon_tiger?: StockDragonTigerItem[];
  watchlist_group_ids?: number[];
  notes?: StockNoteItem[];
}

export interface DayMicroInfo {
  open: number | null;
  close: number | null;
  pre_close: number | null;
  pct_chg: number | null;
  auction_pct: number | null;
  auction_amount_wan: number | null;
  volume_ratio: number | null;
  turnover_rate: number | null;
  turnover_rate_f: number | null;
  circ_mv: number | null;
  free_float: number | null;
}

export interface IntradayResponse {
  ts_code: string;
  name?: string;
  trade_date: string;
  pre_close: number | null;
  source?: string;
  resolution?: '1min' | '5min' | string;
  day_micro?: DayMicroInfo;
  available: boolean;
  points: Array<{
    time: string;
    price: number;
    open: number;
    high: number;
    low: number;
    vwap: number;
    vol: number;
    amount: number;
    pct_chg: number;
  }>;
  events: Array<{ time: string; type: string; label: string }>;
}

export interface MinuteBarsResponse {
  ts_code: string;
  period: string;
  end_date: string;
  available: boolean;
  bars: Array<{
    date: string;
    time: string;
    datetime: string;
    open: number;
    high: number;
    low: number;
    close: number;
    vol: number;
    amount: number;
    pct_chg: number;
    ma5: number | null;
    ma10: number | null;
    ma20: number | null;
  }>;
}

export interface SearchStockItem {
  ts_code: string;
  symbol: string;
  name: string;
  pinyin: string;
  board: string;
  industry: string;
  circ_mv: number | null;
  activity_score: number | null;
  is_st: number;
}

export interface WatchlistItem {
  group_id: number;
  ts_code: string;
  name: string;
  industry: string;
  board: string;
  added_date: string;
  added_price: number | null;
  close: number | null;
  pct_chg: number | null;
  amount_yi: number | null;
  gain_since_added: number | null;
  circ_mv: number | null;
  activity_score: number | null;
  tag: string;
  remark: string;
  status_badge: string;
  limit_up_meta?: {
    lianban_days: number;
    first_seal_time: string;
    seal_amount: number | null;
    open_times: number;
  } | null;
  risk_ann_count: number;
}

export interface WatchlistGroup {
  id: number;
  name: string;
  color: string;
  sort_order: number;
  group_type?: 'manual' | 'daily_zt' | 'daily_zb' | 'daily_dt' | 'concept_cluster' | 'smart_pool' | string;
  ref_date?: string;
  meta?: Record<string, any>;
  avg_gain_since_added?: number | null;
  red_ratio?: number | null;
  count: number;
  items: WatchlistItem[];
}

export interface ExtractedStock {
  ts_code: string;
  symbol: string;
  name: string;
  industry: string;
  close: number | null;
  pct_chg: number | null;
  status_badge: string;
  reason: string;
}

export interface TradePlanItem {
  id: number;
  trade_date: string;
  ts_code: string;
  name: string;
  plan_type: string;
  buy_condition: string;
  abort_condition: string;
  target_position_pct: number | null;
  status: string;
}

export interface DailyReviewData {
  trade_date: string;
  emotion_phase: string;
  kaipanla_text: string;
  extracted_stocks: ExtractedStock[];
  main_themes_note: string;
  tomorrow_plan: string;
  self_review: string;
  score: number | null;
  kpl_market_score: number | null;
  kpl_hot_sector_note: string;
  kpl_hot_stocks_note: string;
  updated_at: string | null;
  plans?: TradePlanItem[];
  prev_review: {
    trade_date: string;
    emotion_phase: string;
    tomorrow_plan: string;
    main_themes_note: string;
  } | null;
}

export interface DataCoverage {
  trade_calendar: { count: number; min_date: string | null; max_date: string | null };
  daily_bars: { count: number; min_date: string | null; max_date: string | null };
  limit_up_records: { count: number; min_date: string | null; max_date: string | null };
  broken_board_records?: { count: number; min_date: string | null; max_date: string | null };
  limit_down_records?: { count: number; min_date: string | null; max_date: string | null };
  index_daily?: { count: number; min_date: string | null; max_date: string | null };
  kpl_auction_records?: { count: number; min_date: string | null; max_date: string | null };
  kpl_stock_logic?: { count: number; min_date: string | null; max_date: string | null };
  dragon_tiger_records?: { count: number; min_date: string | null; max_date: string | null };
  hot_money_trades?: { count: number; min_date: string | null; max_date: string | null };
  stock_announcements?: { count: number; min_date: string | null; max_date: string | null };
  convertible_bonds?: { count: number };
  hot_money_seats?: { count: number };
  trade_executions?: { count: number; min_date: string | null; max_date: string | null };
  adj_factor_filled?: number;
  market_daily_stats: { count: number; min_date: string | null; max_date: string | null };
  stocks: { total: number; named: number };
  settings: {
    datas_dir: string;
    has_tushare_token: boolean;
    tushare_http_url?: string;
    ai_provider_base_url?: string;
    ai_model?: string;
    has_ai_api_key?: boolean;
    execution_adapter: string;
    emergency_halt: boolean;
    risk_max_single_pct?: number;
    risk_max_total_pct?: number;
    risk_max_daily_loss_pct?: number;
    risk_allow_st?: boolean;
    auto_schedule_enabled?: boolean;
    weekly_zt_share_url?: string;
    weekly_zt_last_sync_at?: string;
  };
  recent_jobs: Array<{
    id: number;
    job_type: string;
    status: string;
    progress: number;
    message: string;
    started_at: string;
    finished_at: string | null;
  }>;
}

export interface QueueItem {
  ts_code: string;
  name: string;
  badge?: string;
  pct_chg?: number | null;
  subtext?: string;
}

export interface SpecialVolumeBar {
  date: string;
  vol: number;
  ratio: number;
  is_peak: boolean;
  is_bounce: boolean;
  is_today: boolean;
  is_up: boolean;
}

export interface SpecialPatternConfig {
  zt_lookback_days: number;
  max_body_pct: number;
  min_amp_pct: number;
  max_shrink_ratio: number;
  max_bounce_days: number;
  max_bounce_ratio: number;
  max_bounce_vs_peak: number;
  min_days_after_peak: number;
  use_projected_vol_intraday: boolean;
  exclude_st: boolean;
  exclude_star_bse?: boolean;
  min_circ_mv_yi?: number;
  open_time: string;
  close_rollover_time: string;
  ssp_expire_zt_days: number;
  ssp_remove_on_breakdown: boolean;
  ssp_breakdown_pct: number;
  allow_early_preview: boolean;
  include_surge_broken?: boolean;
  surge_10cm_min_pct?: number;
  surge_20cm_min_pct?: number;
}

export interface SectorIgnitionItem {
  industry: string;
  stage: 'ignition' | 'mainline' | 'warming' | string;
  stage_label: string;
  ignition_score: number;
  pulse_total_3d: number;
  zt_cnt_3d: number;
  surge10_cnt_3d: number;
  broken_cnt_3d: number;
  pioneer_20cm_cnt_3d: number;
  match_total: number;
  match_10cm_cnt: number;
  match_20cm_ref_cnt: number;
  match_non_zt_cnt: number;
  match_codes: string[];
  match_names: string[];
  pioneers: string[];
}

export interface SpecialWindowStatus {
  today: string;
  now_time: string;
  is_trading_day: boolean;
  market_phase: string;
  is_live_session: boolean;
  phase: 'morning_locked' | 'live_open' | 'post_close_frozen' | 'overnight_review' | string;
  phase_label: string;
  special_open: boolean;
  effective_open: boolean;
  is_live_scan: boolean;
  active_date: string;
  open_time: string;
  rollover_time: string;
  seconds_to_open: number;
  vol_progress_ratio: number;
  special_count?: number;
  ssp_count?: number;
}

export interface SpecialPatternItem {
  id?: number;
  ts_code: string;
  name: string;
  industry: string;
  board_type: string;
  circ_mv?: number | null;
  reason?: string;
  concepts?: string[];
  trade_date: string;
  last_zt_date: string;
  days_since_zt?: number;
  zt_count_10d?: number;
  max_lb_10d?: number;
  peak_vol_date: string;
  days_after_peak?: number;
  today_vol_raw?: number;
  today_vol_eff?: number;
  is_projected_vol?: boolean;
  shrink_ratio: number;
  shrink_pct: number;
  raw_shrink_pct?: number;
  bounce_days?: number;
  close: number;
  low?: number;
  pct_chg: number;
  amount_yi?: number;
  body_pct: number;
  amp_pct?: number;
  upper_shadow_pct?: number;
  lower_shadow_pct?: number;
  doji_shape?: string;
  hold_zt_open?: boolean;
  dist_zt_open_pct?: number | null;
  pos_tag?: string;
  theme_resonance?: boolean;
  ma5?: number | null;
  ma10?: number | null;
  above_ma5?: boolean;
  pattern_score: number;
  pattern_grade: 'S' | 'A' | 'B' | string;
  vol_sparkline?: SpecialVolumeBar[];
  status?: string;
  detach_reason?: string;
  zt_seal_amount?: number | null;
  zt_max_seal_amount?: number | null;
  zt_seal_retain_pct?: number | null;
  zt_turnover_wan?: number | null;
  zt_turnover_yi?: number | null;
  zt_board_turnover_wan?: number | null;
  zt_board_turnover_yi?: number | null;
  zt_board_turnover_pct?: number | null;
  zt_post_seal_turnover_wan?: number | null;
  zt_seal_to_turnover?: number | null;
  zt_seal_to_float_pct?: number | null;
  zt_open_times?: number;
  zt_first_seal_hhmm?: string;
  zt_seal_style?: string;
  zt_quality_tag?: string;
  trigger_type?: 'zt' | 'surge' | 'broken' | string;
  trigger_label?: string;
  trigger_high_pct?: number | null;
  trigger_close_pct?: number | null;
  ref_only?: boolean;
  sector_surge_3d?: number;
  wave_num?: number;
  runup_60d?: number;
  wave_tag?: string;
  wave_level?: 'good' | 'neutral' | 'warn' | 'danger' | string;
  high_risk_pos?: boolean;
  is_dragon_pullback?: boolean;
  price_cap_tag?: string;
  price_cap_level?: 'good' | 'neutral' | 'warn' | 'danger' | string;
  price_cap_delta?: number;
  price_cap_block_s?: boolean;
  is_repeat_signal?: boolean;
  stale_tag?: string;
  burst_tag?: string;
  burst_level?: 'elite' | 'high' | 'offense' | string;
  burst_tip?: string;
  ma5_trend_tag?: string;
  ma5_trend_level?: 'elite' | 'high' | 'danger' | string;
  ma5_trend_tip?: string;
  is_ma5_hover?: boolean;
  low_vs_ma5_pct?: number | null;
  close_vs_ma5_pct?: number | null;
  micro_tag?: string;
  micro_level?: 'good' | 'neutral' | 'warn' | 'danger' | string;
  top10_vol_bias?: number | null;
  peak_3m_ret?: number | null;
  peak_3m_time?: string;
  fishing_line?: boolean;
}

export interface DragonWatchItem {
  ts_code: string;
  name: string;
  industry: string;
  circ_mv?: number | null;
  peak_lb: number;
  peak_date: string;
  days_since_peak: number;
  reason?: string;
  concepts?: string[];
  multi_concept_cnt: number;
  sector_life_5d: number;
  sector_life_tag: string;
  sector_life_level: 'good' | 'warn' | 'danger' | string;
  pre_runup_60d: number;
  close: number;
  pct_chg: number;
  amount_yi: number;
  shrink_pct: number;
  first_open: number;
  peak_close: number;
  dist_first_open_pct?: number | null;
  drawdown_from_peak_pct?: number | null;
  hold_first_open: boolean;
  stage_tag: string;
  stage_level: 'good' | 'warn' | 'danger' | 'purple' | 'neutral' | string;
  is_live?: boolean;
}

export interface DragonWatchResponse {
  trade_date: string;
  lookback_days: number;
  disclaimer: string;
  summary: {
    total: number;
    deep_shrink_cnt?: number;
    hot_sector_cnt?: number;
    dead_sector_cnt?: number;
    rezt_cnt?: number;
  };
  items: DragonWatchItem[];
  elapsed_ms: number;
}

export interface SspTrackItem {
  id: number;
  ts_code: string;
  name: string;
  industry: string;
  board_type: string;
  first_special_date: string;
  latest_special_date: string;
  entered_ssp_date: string;
  last_zt_date: string;
  peak_vol_date: string;
  trigger_close: number;
  trigger_low: number;
  body_pct: number;
  shrink_pct: number;
  hit_count: number;
  pattern_grade: string;
  pattern_score: number;
  status: 'active' | 'breakout' | 'removed' | string;
  current_price: number | null;
  current_pct_chg: number | null;
  current_amount_yi?: number | null;
  volume_ratio?: number | null;
  is_live_surge: boolean;
  is_live_zt: boolean;
  gain_since_trigger: number | null;
  days_since_zt: number;
  days_remaining: number;
  days_tracked: number;
  doji_shape?: string;
  pos_tag?: string;
  reason?: string;
  concepts?: string[];
  vol_sparkline?: SpecialVolumeBar[];
  zt_seal_amount?: number | null;
  zt_max_seal_amount?: number | null;
  zt_seal_retain_pct?: number | null;
  zt_turnover_wan?: number | null;
  zt_turnover_yi?: number | null;
  zt_board_turnover_wan?: number | null;
  zt_board_turnover_yi?: number | null;
  zt_board_turnover_pct?: number | null;
  zt_post_seal_turnover_wan?: number | null;
  zt_seal_to_turnover?: number | null;
  zt_seal_to_float_pct?: number | null;
  zt_open_times?: number;
  zt_first_seal_hhmm?: string;
  zt_seal_style?: string;
  zt_quality_tag?: string;
  burst_tag?: string;
  burst_level?: string;
  burst_tip?: string;
  ma5_trend_tag?: string;
  ma5_trend_level?: string;
  ma5_trend_tip?: string;
  is_ma5_hover?: boolean;
  auction_open_pct?: number | null;
  auction_amt_wan?: number | null;
  auction_ratio_pct?: number | null;
  auction_mult?: number | null;
  auction_tag?: string;
  auction_level?: 'ignite' | 'good' | 'neutral' | 'warn' | 'danger' | string;
  auction_action?: string;
}

export interface SpecialAuditLogItem {
  id: number;
  event_date: string;
  event_time: string;
  action: string;
  ts_code: string;
  name: string;
  reason: string;
}

export interface PatternMarketRegime {
  zt_cnt: number | null;
  regime: string;
  light: 'green' | 'blue' | 'red' | 'neutral';
  label: string;
  special_delta: number;
  normal_delta: number;
  tip: string;
}

export interface SpecialDashboardState {
  window: SpecialWindowStatus;
  config: SpecialPatternConfig;
  is_historical_view: boolean;
  view_date: string;
  market_regime?: PatternMarketRegime;
  sector_ignition?: SectorIgnitionItem[];
  scan_meta: {
    candidate_count: number;
    elapsed_ms: number;
    vol_progress_ratio: number;
  };
  summary: {
    special_count: number;
    special_s_grade: number;
    burst_count?: number;
    ma5_hover_count?: number;
    zt_count?: number;
    surge_count?: number;
    broken_count?: number;
    ref_20cm_count?: number;
    detached_count: number;
    ssp_count: number;
    ssp_surge_count: number;
    ssp_auction_ignite_count?: number;
    ssp_breakout_count: number;
  };
  special_items: SpecialPatternItem[];
  detached_items: SpecialPatternItem[];
  ssp_items: SspTrackItem[];
  audit_log: SpecialAuditLogItem[];
}

export interface SpecialBacktestResponse {
  start_date: string;
  end_date: string;
  days: number;
  total_signals: number;
  elapsed_ms: number;
  metrics: {
    all: { count: number; win_1d_pct: number; avg_1d_close: number; avg_1d_high: number; avg_3d_max: number; zt_3d_rate: number };
    s_grade: { count: number; win_1d_pct: number; avg_1d_close: number; avg_1d_high: number; avg_3d_max: number; zt_3d_rate: number };
    hold_zt_open: { count: number; win_1d_pct: number; avg_1d_close: number; avg_1d_high: number; avg_3d_max: number; zt_3d_rate: number };
  };
  samples: Array<{
    trade_date: string;
    ts_code: string;
    name: string;
    pattern_grade: string;
    pattern_score: number;
    body_pct: number;
    shrink_pct: number;
    pos_tag: string;
    doji_shape: string;
    entry_price: number;
    ret_1d_close: number;
    ret_1d_high: number;
    ret_3d_max: number;
    hit_zt_3d: boolean;
  }>;
}

export interface NormalPatternConfig {
  zt_lookback_days: number;
  max_prior_lianban: number;
  min_body_pct: number;
  max_body_pct: number;
  max_drop_pct: number;
  max_upper_shadow_yin: number;
  max_shrink_ratio: number;
  max_bounce_days: number;
  max_bounce_ratio: number;
  max_bounce_vs_peak: number;
  min_amount_yi: number;
  exclude_st: boolean;
  exclude_star_bse?: boolean;
  min_circ_mv_yi?: number;
  exclude_leaky_zt: boolean;
  use_projected_vol_intraday: boolean;
  rollover_time: string;
  ssn_auto_min_grade: 'S' | 'A' | 'ALL' | string;
  ssn_expire_track_days: number;
  ssn_expire_zt_days: number;
  ssn_remove_on_breakdown: boolean;
  ssn_breakdown_pct: number;
  include_surge_broken?: boolean;
  surge_10cm_min_pct?: number;
  surge_20cm_min_pct?: number;
}

export interface NormalWindowStatus {
  today: string;
  now_time: string;
  is_trading_day: boolean;
  market_phase: string;
  is_live_session: boolean;
  phase: string;
  phase_label: string;
  normal_open: boolean;
  is_live_scan: boolean;
  active_date: string;
  rollover_time: string;
  vol_progress_ratio: number;
  normal_sa_count?: number;
  normal_count?: number;
  ssn_count?: number;
}

export interface NormalPatternItem {
  id?: number;
  ts_code: string;
  name: string;
  industry: string;
  board_type: string;
  circ_mv?: number | null;
  reason?: string;
  concepts?: string[];
  trade_date: string;
  last_zt_date: string;
  days_since_zt?: number;
  zt_count_window?: number;
  max_lb_window?: number;
  peak_vol_date: string;
  days_after_peak?: number;
  today_vol_raw?: number;
  today_vol_eff?: number;
  is_projected_vol?: boolean;
  shrink_ratio: number;
  shrink_pct: number;
  raw_shrink_pct?: number;
  bounce_days?: number;
  close: number;
  low?: number;
  pct_chg: number;
  amount_yi?: number;
  body_pct: number;
  amp_pct?: number;
  upper_shadow_pct?: number;
  lower_shadow_pct?: number;
  subtype_code: 'N1' | 'N2' | 'N3' | 'N4' | string;
  subtype_label: string;
  subtype_short?: string;
  matched_subtypes?: string[];
  hold_zt_open?: boolean;
  dist_zt_open_pct?: number | null;
  pos_tag?: string;
  theme_resonance?: boolean;
  ma5?: number | null;
  ma10?: number | null;
  above_ma5?: boolean;
  pattern_score: number;
  pattern_grade: 'S' | 'A' | 'B' | string;
  vol_sparkline?: SpecialVolumeBar[];
  status?: string;
  detach_reason?: string;
  zt_seal_amount?: number | null;
  zt_max_seal_amount?: number | null;
  zt_seal_retain_pct?: number | null;
  zt_turnover_wan?: number | null;
  zt_turnover_yi?: number | null;
  zt_board_turnover_wan?: number | null;
  zt_board_turnover_yi?: number | null;
  zt_board_turnover_pct?: number | null;
  zt_post_seal_turnover_wan?: number | null;
  zt_seal_to_turnover?: number | null;
  zt_seal_to_float_pct?: number | null;
  zt_open_times?: number;
  zt_first_seal_hhmm?: string;
  zt_seal_style?: string;
  zt_quality_tag?: string;
  trigger_type?: 'zt' | 'surge' | 'broken' | string;
  trigger_label?: string;
  trigger_high_pct?: number | null;
  trigger_close_pct?: number | null;
  ref_only?: boolean;
  sector_surge_3d?: number;
  wave_num?: number;
  runup_60d?: number;
  wave_tag?: string;
  wave_level?: 'good' | 'neutral' | 'warn' | 'danger' | string;
  high_risk_pos?: boolean;
  price_cap_tag?: string;
  price_cap_level?: 'good' | 'neutral' | 'warn' | 'danger' | string;
  price_cap_delta?: number;
  price_cap_block_s?: boolean;
  is_repeat_signal?: boolean;
  stale_tag?: string;
  burst_tag?: string;
  burst_level?: 'elite' | 'high' | 'offense' | string;
  burst_tip?: string;
  ma5_trend_tag?: string;
  ma5_trend_level?: 'elite' | 'high' | 'danger' | string;
  ma5_trend_tip?: string;
  is_ma5_hover?: boolean;
  low_vs_ma5_pct?: number | null;
  close_vs_ma5_pct?: number | null;
  micro_tag?: string;
  micro_level?: 'good' | 'neutral' | 'warn' | 'danger' | string;
  top10_vol_bias?: number | null;
  peak_3m_ret?: number | null;
  peak_3m_time?: string;
  fishing_line?: boolean;
}

export interface SsnTrackItem {
  id: number;
  ts_code: string;
  name: string;
  industry: string;
  board_type: string;
  first_normal_date: string;
  latest_normal_date: string;
  entered_ssn_date: string;
  last_zt_date: string;
  peak_vol_date: string;
  trigger_close: number;
  trigger_low: number;
  body_pct: number;
  shrink_pct: number;
  hit_count: number;
  pattern_grade: string;
  pattern_score: number;
  status: 'active' | 'breakout' | 'removed' | string;
  current_price: number | null;
  current_pct_chg: number | null;
  current_amount_yi?: number | null;
  volume_ratio?: number | null;
  is_live_surge: boolean;
  is_live_zt: boolean;
  gain_since_trigger: number | null;
  days_since_zt: number;
  days_remaining: number;
  days_tracked: number;
  subtype_code?: string;
  subtype_label?: string;
  subtype_short?: string;
  pos_tag?: string;
  theme_resonance?: boolean;
  reason?: string;
  concepts?: string[];
  vol_sparkline?: SpecialVolumeBar[];
  zt_seal_amount?: number | null;
  zt_max_seal_amount?: number | null;
  zt_seal_retain_pct?: number | null;
  zt_turnover_wan?: number | null;
  zt_turnover_yi?: number | null;
  zt_board_turnover_wan?: number | null;
  zt_board_turnover_yi?: number | null;
  zt_board_turnover_pct?: number | null;
  zt_post_seal_turnover_wan?: number | null;
  zt_seal_to_turnover?: number | null;
  zt_seal_to_float_pct?: number | null;
  zt_open_times?: number;
  zt_first_seal_hhmm?: string;
  zt_seal_style?: string;
  zt_quality_tag?: string;
  burst_tag?: string;
  burst_level?: string;
  burst_tip?: string;
  ma5_trend_tag?: string;
  ma5_trend_level?: string;
  ma5_trend_tip?: string;
  is_ma5_hover?: boolean;
  auction_open_pct?: number | null;
  auction_amt_wan?: number | null;
  auction_ratio_pct?: number | null;
  auction_mult?: number | null;
  auction_tag?: string;
  auction_level?: 'ignite' | 'good' | 'neutral' | 'warn' | 'danger' | string;
  auction_action?: string;
}

export interface NormalDashboardState {
  window: NormalWindowStatus;
  config: NormalPatternConfig;
  is_historical_view: boolean;
  view_date: string;
  market_regime?: PatternMarketRegime;
  sector_ignition?: SectorIgnitionItem[];
  scan_meta: {
    candidate_count: number;
    elapsed_ms: number;
    vol_progress_ratio: number;
  };
  summary: {
    normal_count: number;
    normal_s_grade: number;
    normal_sa_grade: number;
    burst_count?: number;
    ma5_hover_count?: number;
    zt_count?: number;
    surge_count?: number;
    broken_count?: number;
    ref_20cm_count?: number;
    detached_count: number;
    ssn_count: number;
    ssn_surge_count: number;
    ssn_auction_ignite_count?: number;
    ssn_breakout_count: number;
    subtype_counts: Record<string, number>;
  };
  normal_items: NormalPatternItem[];
  detached_items: NormalPatternItem[];
  ssn_items: SsnTrackItem[];
  audit_log: SpecialAuditLogItem[];
}

export interface NormalBacktestBucket {
  count: number;
  win_1d_pct: number;
  avg_1d_close: number;
  avg_1d_high: number;
  avg_3d_max: number;
  zt_3d_rate: number;
}

export interface NormalBacktestResponse {
  start_date: string;
  end_date: string;
  days: number;
  total_signals: number;
  elapsed_ms: number;
  metrics: {
    all: NormalBacktestBucket;
    sa_grade: NormalBacktestBucket;
    s_grade: NormalBacktestBucket;
    N1: NormalBacktestBucket;
    N2: NormalBacktestBucket;
    N3: NormalBacktestBucket;
    N4: NormalBacktestBucket;
  };
  samples: Array<{
    trade_date: string;
    ts_code: string;
    name: string;
    pattern_grade: string;
    pattern_score: number;
    subtype_code: string;
    subtype_label: string;
    body_pct: number;
    shrink_pct: number;
    pos_tag: string;
    zt_quality_tag?: string;
    entry_price: number;
    ret_1d_close: number;
    ret_1d_high: number;
    ret_3d_max: number;
    hit_zt_3d: boolean;
  }>;
}

// === V3 P0: Data Health Matrix ===
export interface DataHealthLayer {
  status: 'ok' | 'partial' | 'missing' | string;
  count: number;
  label: string;
}

export interface DataHealthMatrixResponse {
  overall: 'ok' | 'degraded' | 'critical' | string;
  days: number;
  gap_count: number;
  gaps: Array<{ trade_date: string; missing: string[]; partial: string[] }>;
  matrix: Array<{
    trade_date: string;
    status: 'ok' | 'degraded' | 'critical' | string;
    layers: Record<string, DataHealthLayer>;
  }>;
  ai_configured: boolean;
  ai_model: string;
  tushare_configured: boolean;
}

// === V3 P1: Real-Time Market Regime & Sentiment Cycle ===
export interface MoneyflowItem {
  code?: string;
  ts_code?: string;
  name: string;
  price?: number;
  pct_chg: number | null;
  net_yi: number;
  net_rate: number;
  lead_stock?: string;
}

export interface MarketRegimeInfo {
  phase: 'ice' | 'repair' | 'ferment' | 'climax' | 'divergence' | 'ebb' | string;
  raw_phase: string;
  just_shifted: boolean;
  is_double_ice: boolean;
  label: string;
  badge: string;
  color: string;
  score: number;
  prev_score: number | null;
  score_delta: number | null;
  sub_scores: Record<string, number>;
  max_total_pct: number;
  max_single_pct: number;
  action_stance: string;
  style_tags: string[];
  summary_line: string;
}

export interface MarketRegimeResponse {
  trade_date: string;
  is_live: boolean;
  session_phase: string;
  snap_time: string;
  elapsed_ms: number;
  regime: MarketRegimeInfo;
  metrics: {
    trade_date: string;
    indices: Array<{ ts_code: string; name: string; close: number; pct_chg: number; amount: number }>;
    sh_pct: number;
    cyb_pct: number;
    kc_pct: number;
    zz1000_pct: number;
    total_amount_yi: number;
    projected_amount_yi: number | null;
    avg_5d_amount_yi: number;
    vol_ratio_5d: number;
    up_count: number;
    down_count: number;
    flat_count: number;
    red_ratio: number;
    zt_count: number;
    broken_count: number;
    broken_rate: number;
    dt_count: number;
    max_board: number;
    lianban_count: number;
    p1to2_num: number;
    p1to2_den: number;
    p1to2_rate: number;
    p2to3_num: number;
    p2to3_den: number;
    p2to3_rate: number;
    prev_zt_avg_pct: number | null;
    prev_zt_open_avg_pct: number | null;
    prev_zt_red_rate: number | null;
    prev_zt_scissors: number | null;
    prev_lb_avg_pct: number | null;
    nuclear_count: number;
    nuclear_list: Array<{ ts_code: string; name: string; prev_lb: number; pct_chg: number; industry: string }>;
    top_themes: Array<{ name: string; count: number; max_lb: number }>;
    top_zt: Array<any>;
  };
  moneyflow: {
    source: string;
    ind_inflow: MoneyflowItem[];
    ind_outflow: MoneyflowItem[];
    stock_inflow: MoneyflowItem[];
    stock_outflow: MoneyflowItem[];
  };
  hot_money: Array<{ hm_name: string; ts_code: string; ts_name: string; net_wan: number }>;
}

export interface RegimeBriefResponse {
  ok: boolean;
  trade_date: string;
  checkpoint: string;
  checkpoint_label: string;
  used_llm: boolean;
  model: string;
  regime: MarketRegimeInfo;
  content: string;
}

// === V3 P2: Five-Role Stock Anchor Graph ===
export interface AnchorStockItem {
  ts_code: string;
  name: string;
  industry: string;
  board: string;
  circ_mv: number;
  price: number;
  pct_chg: number;
  avg_amt_5d_yi: number;
  ret_5d: number;
  above_ma10: boolean;
  max_lb_5d: number;
  is_zt: boolean;
  is_zb: boolean;
  is_dt: boolean;
  first_seal_time: string;
  seal_amount_wan: number | null;
  open_times: number;
  status_tag: string;
  base_score: number;
  theme_score: number;
  entity_score: number;
  daily_corr: number;
  leadlag_score: number;
  lead_mins: number;
  shared_tags: string[];
  role: string;
  role_label: string;
  role_short: string;
  role_icon: string;
  role_color: string;
  is_pinned: boolean;
  remark: string;
}

export interface StockAnchorsResponse {
  ts_code: string;
  name: string;
  industry: string;
  trade_date: string;
  is_live: boolean;
  anchors: AnchorStockItem[];
  elapsed_ms: number;
}

export interface AnchorOverlayResponse {
  ts_code: string;
  anchor_code: string;
  anchor_name: string;
  trade_date: string;
  anchor_first_seal: string;
  anchor_open_times: number;
  points: Array<{ time: string; main_pct: number | null; anchor_pct: number | null }>;
}

// === V3 P3: Holding Risk Cockpit & Scenario Combat Plans ===
export interface ScenarioItem {
  id: string;
  title: string;
  trigger: string;
  action: string;
  bias: 'reduce_profit' | 'neutral' | 'stop_loss' | 'buy' | string;
}

export interface CombatPlanCard {
  id: number;
  trade_date: string;
  ts_code: string;
  name: string;
  plan_type: string;
  role_type: 'holding' | 'watch' | string;
  buy_condition: string;
  abort_condition: string;
  target_position_pct: number | null;
  status: string;
  defense_price: number | null;
  pivot_price: number | null;
  reduce_zone_low: number | null;
  reduce_zone_high: number | null;
  target_price: number | null;
  anchors: Array<{
    ts_code: string;
    name: string;
    role: string;
    role_label: string;
    role_icon: string;
    pct_chg: number;
    live_price?: number | null;
    live_pct?: number | null;
    status_tag: string;
    lead_mins?: number;
  }>;
  scenarios: ScenarioItem[];
  ai_brief: string;
  current_price: number;
  pct_chg: number;
  trigger_state: 'normal' | 'breach_defense' | 'in_reduce_zone' | string;
}

export interface ActivePositionItem {
  ts_code: string;
  name: string;
  cost_price: number;
  position_pct: number;
  shares: number;
  buy_date: string;
  thesis: string;
  status: string;
  current_price: number;
  pct_chg: number;
  pnl_pct: number | null;
  overweight: boolean;
  trigger_state: 'normal' | 'breach_defense' | 'in_reduce_zone' | string;
  trigger_msg: string;
  plan?: CombatPlanCard | null;
}

export interface CombatCockpitResponse {
  trade_date: string;
  regime: MarketRegimeInfo;
  risk: {
    level: 'green' | 'amber' | 'red' | string;
    total_position_pct: number;
    max_total_pct: number;
    max_single_held: number;
    max_single_pct: number;
    alerts: string[];
  };
  positions: ActivePositionItem[];
  plans: CombatPlanCard[];
}

export interface D1AuctionItem {
  ts_code: string;
  name: string;
  industry: string;
  reason: string;
  board_type: string;
  ref_only: boolean;
  circ_mv: number | null;
  prev_lb: number;
  board_tier: '1B' | '2B' | '3B+' | string;
  seal_tier: 'yizi' | 'turnover' | string;
  is_yizi_prev: boolean;
  prev_open_times: number;
  prev_seal_wan: number | null;
  prev_turnover_yi: number | null;
  runup_60d: number;
  wave_tag: string;
  height_tier: 'high' | 'low_mid' | string;
  open_price: number | null;
  open_pct: number | null;
  auc_amt_wan: number | null;
  prev_day_amt_wan: number | null;
  auc_ratio_pct: number | null;
  auc_mult: number | null;
  auc_source: string;
  auction_tag: string;
  auction_level: 'ignite' | 'good' | 'neutral' | 'warn' | 'danger' | string;
  auction_action: string;
  threshold_rule: string;
  cur_price: number | null;
  cur_pct_chg: number | null;
  open_to_close_pct: number | null;
  is_zt_today: boolean;
  is_broken_today: boolean;
  intraday_status: string;
}

export interface D1AuctionTierRow {
  key: string;
  label: string;
  rule_tip: string;
  count: number;
  avg_open_pct: number | null;
  avg_auc_ratio: number | null;
  golden_cnt: number;
  good_cnt: number;
  danger_cnt: number;
  promoted_cnt: number | null;
  promotion_rate: number | null;
}

export interface D1AuctionSectorRankItem {
  industry: string;
  count: number;
  avg_open_pct: number | null;
  avg_auc_ratio: number | null;
  strong_cnt: number;
  nuclear_cnt: number;
  promoted_cnt: number | null;
  leaders: Array<{
    ts_code: string;
    name: string;
    prev_lb: number;
    open_pct: number | null;
    auction_tag: string;
  }>;
}

export interface AuctionHoldingCheckItem {
  ts_code: string;
  name: string;
  industry: string;
  cost_price: number;
  buy_date: string;
  open_price: number | null;
  open_pct: number | null;
  open_pnl_pct: number | null;
  auc_amt_wan: number | null;
  prev_day_amt_wan: number | null;
  auc_ratio_pct: number | null;
  auc_mult: number | null;
  auc_source: string;
  auction_tag: string;
  auction_level: string;
  auction_action: string;
}

export interface AuctionPullbackCheckItem {
  pool: string;
  ts_code: string;
  name: string;
  industry: string;
  circ_mv: number | null;
  pattern_grade: string;
  pattern_score: number | null;
  days_since_zt: number | null;
  burst_tag: string;
  open_price: number | null;
  open_pct: number | null;
  auc_amt_wan: number | null;
  auc_ratio_pct: number | null;
  auc_mult: number | null;
  auc_source: string;
  auction_tag: string;
  auction_level: string;
  auction_action: string;
}

export interface D1AuctionScanResponse {
  trade_date: string;
  prev_trade_date: string;
  is_live: boolean;
  has_outcome: boolean;
  thermometer: {
    total_10cm: number;
    checked_cnt: number;
    excluded_small_cap: number;
    excluded_20cm: number;
    excluded_star_bse: number;
    avg_open_pct: number | null;
    median_open_pct: number | null;
    red_open_rate: number | null;
    yizi_lock_cnt: number;
    golden_lock_cnt: number;
    high_strong_cnt: number;
    sweet_cnt: number;
    nuclear_cnt: number;
    high_bleed_cnt: number;
    danger_rate: number | null;
    promoted_cnt: number | null;
    promotion_rate: number | null;
    sentiment_verdict: string;
    sentiment_level: string;
  };
  tier_matrix: D1AuctionTierRow[];
  sector_auction_rank: D1AuctionSectorRankItem[];
  items: D1AuctionItem[];
  context?: {
    summary: Record<string, number>;
    holdings: AuctionHoldingCheckItem[];
    pullback_ignites: AuctionPullbackCheckItem[];
    pullback_alerts: AuctionPullbackCheckItem[];
  } | null;
  elapsed_ms: number;
}

export interface LadderClusterMember {
  ts_code: string;
  name: string;
  lianban_days: number;
  industry: string;
  board_type: string;
  is_20cm: boolean;
  first_seal_hhmm: string;
  seal_style: string;
  seal_amount_wan: number | null;
  circ_mv: number | null;
  reason: string;
  hm_buy_wan?: number;
  hm_net_wan?: number;
  hm_date?: string;
  hm_is_today?: boolean;
  evidence?: string;
  memberships?: string[];
  dimensions?: string[];
  dim_count?: number;
  cluster_count?: number;
  solo_hint?: string;
}

export interface LadderThemeCluster {
  id: string;
  dimension: 'theme';
  name: string;
  count: number;
  max_lb: number;
  dragon: { ts_code: string; name: string; lb: number };
  cnt_20cm: number;
  total_seal_wan: number;
  tier_summary: string;
  echelon_gaps: string[];
  members: LadderClusterMember[];
}

export interface LadderHotMoneyCluster {
  id: string;
  dimension: 'hot_money';
  name: string;
  seat_kind: string;
  count: number;
  max_lb: number;
  total_buy_wan: number;
  cross_industry: boolean;
  tip: string;
  members: LadderClusterMember[];
}

export interface LadderSeatRotation {
  hm_name: string;
  sold: Array<{ ts_code: string; name: string; sell_wan: number }>;
  bought_zt: Array<{ ts_code: string; name: string; buy_wan: number }>;
}

export interface LadderNameMemeCluster {
  id: string;
  dimension: 'name_meme';
  name: string;
  keyword: string;
  meme_kind: string;
  count: number;
  max_lb: number;
  tip: string;
  members: LadderClusterMember[];
}

export interface LadderEventCluster {
  id: string;
  dimension: 'event';
  name: string;
  event_category: string;
  count: number;
  max_lb: number;
  tip: string;
  members: LadderClusterMember[];
}

export interface LadderCoMovePair {
  stock_a: { ts_code: string; name: string; lb: number; industry: string };
  stock_b: { ts_code: string; name: string; lb: number; industry: string };
  cross_industry: boolean;
  daily_corr: number;
  leadlag_score: number;
  lead_mins: number | null;
  shared_tags: string[];
}

export interface MultidimLadderClustersResponse {
  trade_date: string;
  is_live: boolean;
  total_zt: number;
  lhb_window_dates?: string[];
  summary: {
    total_zt?: number;
    theme_cluster_count?: number;
    hot_money_cluster_count?: number;
    seat_rotation_count?: number;
    name_meme_count?: number;
    event_cluster_count?: number;
    co_move_count?: number;
    bridge_count?: number;
    loner_count?: number;
    covered_rate_pct?: number;
  };
  theme_clusters: LadderThemeCluster[];
  hot_money_clusters: LadderHotMoneyCluster[];
  seat_rotations: LadderSeatRotation[];
  name_meme_clusters: LadderNameMemeCluster[];
  event_clusters: LadderEventCluster[];
  intraday_co_moves: LadderCoMovePair[];
  bridge_stocks: LadderClusterMember[];
  loner_stocks: LadderClusterMember[];
  stock_profiles: Record<
    string,
    {
      memberships: string[];
      dimensions: string[];
      cluster_count: number;
      dim_count: number;
      is_bridge: boolean;
      is_loner: boolean;
    }
  >;
  elapsed_ms: number;
}
