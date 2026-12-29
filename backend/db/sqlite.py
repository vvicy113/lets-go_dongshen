import sqlite3
from contextlib import contextmanager
from typing import Iterator

from backend.config import DB_PATH, DEFAULT_DATAS_DIR, ensure_dirs

SCHEMA_SQL = """
-- ========================
-- A. 行情与基础数据域
-- ========================
CREATE TABLE IF NOT EXISTS trade_calendar (
    cal_date TEXT PRIMARY KEY,
    is_open INTEGER NOT NULL,
    pretrade_date TEXT
);
CREATE INDEX IF NOT EXISTS idx_trade_cal_open ON trade_calendar(is_open, cal_date);

CREATE TABLE IF NOT EXISTS stock_basic (
    ts_code TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    pinyin TEXT NOT NULL DEFAULT '',
    exchange TEXT NOT NULL DEFAULT '',
    board TEXT NOT NULL DEFAULT 'main',
    industry TEXT NOT NULL DEFAULT '',
    concepts TEXT NOT NULL DEFAULT '',
    circ_mv REAL,
    activity_score REAL,
    is_st INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_stock_symbol ON stock_basic(symbol);
CREATE INDEX IF NOT EXISTS idx_stock_name ON stock_basic(name);
CREATE INDEX IF NOT EXISTS idx_stock_pinyin ON stock_basic(pinyin);

CREATE TABLE IF NOT EXISTS daily_bars (
    ts_code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    pre_close REAL NOT NULL,
    pct_chg REAL NOT NULL,
    vol REAL NOT NULL,
    amount REAL NOT NULL,
    adj_factor REAL,
    source TEXT NOT NULL DEFAULT 'local',
    PRIMARY KEY (ts_code, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_daily_bars_date ON daily_bars(trade_date);

CREATE TABLE IF NOT EXISTS index_daily (
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    trade_date TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    pct_chg REAL NOT NULL,
    amount REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (ts_code, trade_date)
);

CREATE TABLE IF NOT EXISTS daily_basic_ext (
    ts_code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    turnover_rate REAL,
    turnover_rate_f REAL,
    volume_ratio REAL,
    pe_ttm REAL,
    pb REAL,
    total_mv REAL,
    circ_mv REAL,
    PRIMARY KEY (ts_code, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_daily_basic_date ON daily_basic_ext(trade_date);

CREATE TABLE IF NOT EXISTS stock_name_history (
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL DEFAULT '',
    change_reason TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (ts_code, start_date, name)
);
CREATE INDEX IF NOT EXISTS idx_snh_code_date ON stock_name_history(ts_code, start_date, end_date);

CREATE TABLE IF NOT EXISTS stk_limit_daily (
    ts_code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    pre_close REAL,
    up_limit REAL,
    down_limit REAL,
    PRIMARY KEY (ts_code, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_stk_limit_date ON stk_limit_daily(trade_date);

CREATE TABLE IF NOT EXISTS convertible_bonds (
    bond_code TEXT PRIMARY KEY,
    bond_name TEXT NOT NULL DEFAULT '',
    stock_ts_code TEXT NOT NULL,
    stock_name TEXT NOT NULL DEFAULT '',
    premium_rate REAL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_cb_stock ON convertible_bonds(stock_ts_code);

-- ========================
-- B. 短线生态域 (涨停/题材/情绪/龙虎榜/公告)
-- ========================
CREATE TABLE IF NOT EXISTS limit_up_records (
    trade_date TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    lianban_days INTEGER NOT NULL DEFAULT 1,
    popularity_rank INTEGER,
    industry TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    first_seal_time TEXT NOT NULL DEFAULT '',
    last_seal_time TEXT NOT NULL DEFAULT '',
    open_times INTEGER NOT NULL DEFAULT 0,
    seal_amount REAL,
    main_net_flow REAL,
    close_price REAL,
    pct_chg REAL,
    turnover_amount REAL,
    turnover_rate REAL,
    circ_mv REAL,
    auction_pct REAL,
    auction_amount REAL,
    activity_score REAL,
    concepts TEXT NOT NULL DEFAULT '',
    board_type TEXT NOT NULL DEFAULT 'main',
    seal_style TEXT NOT NULL DEFAULT 'normal',
    is_st INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'local_xls',
    PRIMARY KEY (trade_date, ts_code)
);
CREATE INDEX IF NOT EXISTS idx_zt_stock_date ON limit_up_records(ts_code, trade_date);
CREATE INDEX IF NOT EXISTS idx_zt_date_lb ON limit_up_records(trade_date, lianban_days DESC);

CREATE TABLE IF NOT EXISTS limit_up_themes (
    trade_date TEXT NOT NULL,
    theme_name TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    theme_level TEXT NOT NULL DEFAULT 'reason',
    lianban_days INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (trade_date, theme_name, ts_code, theme_level)
);
CREATE INDEX IF NOT EXISTS idx_themes_name_date ON limit_up_themes(theme_name, trade_date);
CREATE INDEX IF NOT EXISTS idx_themes_date_level ON limit_up_themes(trade_date, theme_level);

CREATE TABLE IF NOT EXISTS market_daily_stats (
    trade_date TEXT PRIMARY KEY,
    total_stocks INTEGER NOT NULL DEFAULT 0,
    up_count INTEGER NOT NULL DEFAULT 0,
    down_count INTEGER NOT NULL DEFAULT 0,
    flat_count INTEGER NOT NULL DEFAULT 0,
    up_5_count INTEGER NOT NULL DEFAULT 0,
    down_5_count INTEGER NOT NULL DEFAULT 0,
    total_amount REAL NOT NULL DEFAULT 0,
    zt_count INTEGER NOT NULL DEFAULT 0,
    zt_st_count INTEGER NOT NULL DEFAULT 0,
    zt_20cm_count INTEGER NOT NULL DEFAULT 0,
    yizi_count INTEGER NOT NULL DEFAULT 0,
    broken_count INTEGER NOT NULL DEFAULT 0,
    broken_rate REAL NOT NULL DEFAULT 0,
    dt_count INTEGER NOT NULL DEFAULT 0,
    big_noodle_count INTEGER NOT NULL DEFAULT 0,
    max_board INTEGER NOT NULL DEFAULT 0,
    max_board_stocks_json TEXT NOT NULL DEFAULT '[]',
    lianban_count INTEGER NOT NULL DEFAULT 0,
    p1to2_num INTEGER NOT NULL DEFAULT 0,
    p1to2_den INTEGER NOT NULL DEFAULT 0,
    p2to3_num INTEGER NOT NULL DEFAULT 0,
    p2to3_den INTEGER NOT NULL DEFAULT 0,
    p3plus_num INTEGER NOT NULL DEFAULT 0,
    p3plus_den INTEGER NOT NULL DEFAULT 0,
    prev_zt_avg_pct REAL,
    prev_zt_open_avg_pct REAL,
    prev_zt_red_rate REAL,
    prev_lb_avg_pct REAL,
    prev_lb_broken_count INTEGER NOT NULL DEFAULT 0,
    stats_source TEXT NOT NULL DEFAULT 'local_calc',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS broken_board_records (
    trade_date TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    close_price REAL,
    limit_up_price REAL,
    pct_chg REAL,
    drawdown_from_high REAL,
    amount_wan REAL,
    circ_mv REAL,
    turnover_rate REAL,
    amplitude REAL,
    first_seal_time TEXT NOT NULL DEFAULT '',
    last_seal_time TEXT NOT NULL DEFAULT '',
    open_times INTEGER NOT NULL DEFAULT 1,
    up_stat TEXT NOT NULL DEFAULT '',
    industry TEXT NOT NULL DEFAULT '',
    board_type TEXT NOT NULL DEFAULT 'main',
    prev_lianban_days INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'akshare_em',
    PRIMARY KEY (trade_date, ts_code)
);
CREATE INDEX IF NOT EXISTS idx_broken_stock_date ON broken_board_records(ts_code, trade_date);
CREATE INDEX IF NOT EXISTS idx_broken_date_amt ON broken_board_records(trade_date, amount_wan DESC);

CREATE TABLE IF NOT EXISTS limit_down_records (
    trade_date TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    close_price REAL,
    pct_chg REAL,
    amount_wan REAL,
    circ_mv REAL,
    turnover_rate REAL,
    seal_amount REAL,
    last_seal_time TEXT NOT NULL DEFAULT '',
    board_amount_wan REAL,
    continuous_days INTEGER NOT NULL DEFAULT 1,
    open_times INTEGER NOT NULL DEFAULT 0,
    industry TEXT NOT NULL DEFAULT '',
    board_type TEXT NOT NULL DEFAULT 'main',
    source TEXT NOT NULL DEFAULT 'akshare_em',
    PRIMARY KEY (trade_date, ts_code)
);
CREATE INDEX IF NOT EXISTS idx_dt_stock_date ON limit_down_records(ts_code, trade_date);

CREATE TABLE IF NOT EXISTS kpl_auction_records (
    trade_date TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    theme TEXT NOT NULL DEFAULT '',
    bid_amount REAL,
    bid_change REAL,
    bid_turnover REAL,
    lu_bid_vol REAL,
    bid_pct_chg REAL,
    rt_pct_chg REAL,
    free_float REAL,
    source TEXT NOT NULL DEFAULT 'tushare_kpl',
    PRIMARY KEY (trade_date, ts_code)
);
CREATE INDEX IF NOT EXISTS idx_kpl_auc_stock ON kpl_auction_records(ts_code, trade_date);

CREATE TABLE IF NOT EXISTS kpl_concepts (
    trade_date TEXT NOT NULL,
    concept_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    z_t_num INTEGER,
    up_num INTEGER,
    PRIMARY KEY (trade_date, concept_code)
);

CREATE TABLE IF NOT EXISTS kpl_stock_logic (
    trade_date TEXT NOT NULL,
    concept_code TEXT NOT NULL,
    concept_name TEXT NOT NULL DEFAULT '',
    ts_code TEXT NOT NULL,
    stock_name TEXT NOT NULL DEFAULT '',
    logic_desc TEXT NOT NULL DEFAULT '',
    hot_num REAL,
    PRIMARY KEY (trade_date, concept_code, ts_code)
);
CREATE INDEX IF NOT EXISTS idx_kpl_logic_stock ON kpl_stock_logic(ts_code, trade_date DESC);

CREATE TABLE IF NOT EXISTS stock_concept_index (
    concept_name TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'ths',
    PRIMARY KEY (concept_name, ts_code, source)
);
CREATE INDEX IF NOT EXISTS idx_sci_concept ON stock_concept_index(concept_name);
CREATE INDEX IF NOT EXISTS idx_sci_stock ON stock_concept_index(ts_code);

CREATE TABLE IF NOT EXISTS moneyflow_daily (
    trade_date TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    net_amount REAL,
    net_amount_rate REAL,
    buy_elg_amount REAL,
    buy_lg_amount REAL,
    buy_md_amount REAL,
    buy_sm_amount REAL,
    PRIMARY KEY (trade_date, ts_code)
);
CREATE INDEX IF NOT EXISTS idx_mf_stock ON moneyflow_daily(ts_code, trade_date);

CREATE TABLE IF NOT EXISTS moneyflow_ind_daily (
    trade_date TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    content_type TEXT NOT NULL DEFAULT '行业',
    pct_chg REAL,
    net_amount REAL,
    net_amount_rate REAL,
    lead_stock TEXT NOT NULL DEFAULT '',
    rank_num INTEGER,
    PRIMARY KEY (trade_date, ts_code, content_type)
);
CREATE INDEX IF NOT EXISTS idx_mf_ind_date ON moneyflow_ind_daily(trade_date, content_type);

CREATE TABLE IF NOT EXISTS hot_money_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    ts_name TEXT NOT NULL DEFAULT '',
    hm_name TEXT NOT NULL,
    buy_amount REAL NOT NULL DEFAULT 0,
    sell_amount REAL NOT NULL DEFAULT 0,
    net_amount REAL NOT NULL DEFAULT 0,
    hm_orgs TEXT NOT NULL DEFAULT '',
    UNIQUE(trade_date, ts_code, hm_name)
);
CREATE INDEX IF NOT EXISTS idx_hm_trades_date ON hot_money_trades(trade_date);
CREATE INDEX IF NOT EXISTS idx_hm_trades_stock ON hot_money_trades(ts_code, trade_date);
CREATE INDEX IF NOT EXISTS idx_hm_trades_hm ON hot_money_trades(hm_name, trade_date);

CREATE TABLE IF NOT EXISTS dragon_tiger_records (
    trade_date TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    net_buy REAL,
    buy_amount REAL,
    sell_amount REAL,
    seats_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (trade_date, ts_code, reason)
);
CREATE INDEX IF NOT EXISTS idx_lhb_stock ON dragon_tiger_records(ts_code, trade_date);

CREATE TABLE IF NOT EXISTS hot_money_seats (
    seat_name TEXT PRIMARY KEY,
    alias TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'hot_money',
    remark TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS stock_announcements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    title TEXT NOT NULL,
    sentiment TEXT NOT NULL DEFAULT 'neutral',
    tags_json TEXT NOT NULL DEFAULT '[]',
    url TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    UNIQUE(ts_code, trade_date, title)
);
CREATE INDEX IF NOT EXISTS idx_ann_date ON stock_announcements(trade_date);

-- ========================
-- C. 个人复盘与自选域
-- ========================
CREATE TABLE IF NOT EXISTS daily_reviews (
    trade_date TEXT PRIMARY KEY,
    emotion_phase TEXT NOT NULL DEFAULT '',
    kaipanla_text TEXT NOT NULL DEFAULT '',
    extracted_stocks_json TEXT NOT NULL DEFAULT '[]',
    main_themes_note TEXT NOT NULL DEFAULT '',
    tomorrow_plan TEXT NOT NULL DEFAULT '',
    self_review TEXT NOT NULL DEFAULT '',
    score INTEGER,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS watchlist_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    color TEXT NOT NULL DEFAULT '#F59E0B',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS watchlist_items (
    group_id INTEGER NOT NULL,
    ts_code TEXT NOT NULL,
    added_date TEXT NOT NULL DEFAULT '',
    added_price REAL,
    tag TEXT NOT NULL DEFAULT '',
    remark TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (group_id, ts_code),
    FOREIGN KEY (group_id) REFERENCES watchlist_groups(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS stock_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_code TEXT NOT NULL,
    trade_date TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_stock_notes_code ON stock_notes(ts_code, trade_date);

CREATE TABLE IF NOT EXISTS trade_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    plan_type TEXT NOT NULL DEFAULT '强转强',
    buy_condition TEXT NOT NULL DEFAULT '',
    abort_condition TEXT NOT NULL DEFAULT '',
    target_position_pct REAL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(trade_date, ts_code)
);
CREATE INDEX IF NOT EXISTS idx_trade_plans_date ON trade_plans(trade_date);

CREATE TABLE IF NOT EXISTS ai_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL DEFAULT '',
    report_type TEXT NOT NULL DEFAULT 'daily_summary',
    prompt_summary TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    sql_used TEXT NOT NULL DEFAULT '',
    model_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- ========================
-- D. 交割与执行域 (V1.5 交割单 / V2.5 模拟盘 / V3 实盘接口预留)
-- ========================
CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    account_type TEXT NOT NULL DEFAULT 'ledger',
    broker TEXT NOT NULL DEFAULT '',
    initial_cash REAL NOT NULL DEFAULT 0,
    current_cash REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    client_order_id TEXT UNIQUE,
    account_id TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    side TEXT NOT NULL,
    price_type TEXT NOT NULL DEFAULT 'limit',
    limit_price REAL,
    qty INTEGER NOT NULL,
    filled_qty INTEGER NOT NULL DEFAULT 0,
    avg_price REAL,
    status TEXT NOT NULL DEFAULT 'pending',
    risk_reason TEXT NOT NULL DEFAULT '',
    trade_date TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_orders_acc_date ON orders(account_id, trade_date);

CREATE TABLE IF NOT EXISTS trade_executions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL DEFAULT 'default_ledger',
    order_id TEXT,
    trade_date TEXT NOT NULL,
    trade_time TEXT NOT NULL DEFAULT '',
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    side TEXT NOT NULL,
    price REAL NOT NULL,
    qty INTEGER NOT NULL,
    amount REAL NOT NULL,
    fee REAL NOT NULL DEFAULT 0,
    tax REAL NOT NULL DEFAULT 0,
    pattern_tag TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_exec_acc_date ON trade_executions(account_id, trade_date);
CREATE INDEX IF NOT EXISTS idx_exec_stock ON trade_executions(ts_code, trade_date);

CREATE TABLE IF NOT EXISTS positions_daily (
    account_id TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    total_asset REAL NOT NULL,
    cash REAL NOT NULL,
    market_value REAL NOT NULL,
    daily_pnl REAL NOT NULL DEFAULT 0,
    daily_return_pct REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (account_id, trade_date)
);

CREATE TABLE IF NOT EXISTS paper_positions (
    account_id TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    qty INTEGER NOT NULL DEFAULT 0,
    available_qty INTEGER NOT NULL DEFAULT 0,
    cost_price REAL NOT NULL DEFAULT 0,
    buy_date TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (account_id, ts_code)
);

CREATE TABLE IF NOT EXISTS broker_import_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    mapping_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- ========================
-- E. 盘中监控域 (V2)
-- ========================
CREATE TABLE IF NOT EXISTS alert_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    rule_type TEXT NOT NULL,
    params_json TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS alert_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    trigger_time TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    rule_type TEXT NOT NULL,
    message TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_alert_events_date ON alert_events(trade_date);

-- ========================
-- F. 回测与系统域
-- ========================
CREATE TABLE IF NOT EXISTS backtest_runs (
    run_id TEXT PRIMARY KEY,
    strategy_name TEXT NOT NULL,
    params_json TEXT NOT NULL DEFAULT '{}',
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    metrics_json TEXT NOT NULL DEFAULT '{}',
    equity_curve_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'completed',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS backtest_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    buy_date TEXT NOT NULL,
    buy_price REAL NOT NULL,
    sell_date TEXT,
    sell_price REAL,
    qty INTEGER NOT NULL,
    pnl REAL,
    return_pct REAL,
    reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_bt_trades_run ON backtest_trades(run_id);

CREATE TABLE IF NOT EXISTS sync_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    progress INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- ========================
-- G. 形态猎手域 (Special 尾盘缩量十字星 & SSP 追踪淘汰池)
-- ========================
CREATE TABLE IF NOT EXISTS special_pool_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pool_type TEXT NOT NULL,           -- 'special' | 'ssp'
    pattern_id TEXT NOT NULL DEFAULT 'zt_shrink_doji',
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    industry TEXT NOT NULL DEFAULT '',
    board_type TEXT NOT NULL DEFAULT 'main',
    first_special_date TEXT NOT NULL,
    latest_special_date TEXT NOT NULL,
    entered_ssp_date TEXT NOT NULL DEFAULT '',
    last_zt_date TEXT NOT NULL,
    peak_vol_date TEXT NOT NULL DEFAULT '',
    trigger_close REAL,
    trigger_low REAL,
    trigger_pct_chg REAL,
    trigger_body_pct REAL,
    trigger_shrink_ratio REAL,
    hit_count INTEGER NOT NULL DEFAULT 1,
    pattern_grade TEXT NOT NULL DEFAULT 'A',
    pattern_score REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',  -- 'active' | 'detached_up' | 'detached_down' | 'breakout' | 'removed' | 'muted'
    removed_date TEXT NOT NULL DEFAULT '',
    remove_reason TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(pool_type, pattern_id, ts_code)
);
CREATE INDEX IF NOT EXISTS idx_special_pool_type_status ON special_pool_entries(pool_type, status);

CREATE TABLE IF NOT EXISTS special_pool_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_date TEXT NOT NULL,
    event_time TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,              -- 'enter_special' | 'move_to_ssp' | 'remove_expired' | 'remove_breakdown' | 'breakout_zt' | 'manual_remove' | 'manual_move'
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_special_audit_date ON special_pool_audit_log(event_date DESC, id DESC);

CREATE TABLE IF NOT EXISTS live_zt_peak_seal (
    trade_date TEXT NOT NULL,
    ts_code TEXT NOT NULL,
    max_seal_amount REAL NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (trade_date, ts_code)
);

-- ========================
-- F. V3 实战副驾域 (情绪周期 / 个股锚定图谱 / 实战持仓)
-- ========================
CREATE TABLE IF NOT EXISTS market_regime_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    snap_time TEXT NOT NULL,
    is_final INTEGER NOT NULL DEFAULT 0,
    regime_phase TEXT NOT NULL DEFAULT 'unknown',
    regime_label TEXT NOT NULL DEFAULT '',
    regime_score REAL NOT NULL DEFAULT 50,
    sub_scores_json TEXT NOT NULL DEFAULT '{}',
    style_tags_json TEXT NOT NULL DEFAULT '[]',
    outflow_culprits_json TEXT NOT NULL DEFAULT '[]',
    inflow_leaders_json TEXT NOT NULL DEFAULT '[]',
    prev_zt_metrics_json TEXT NOT NULL DEFAULT '{}',
    action_stance TEXT NOT NULL DEFAULT '',
    summary_text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(trade_date, snap_time)
);
CREATE INDEX IF NOT EXISTS idx_regime_date_time ON market_regime_snapshots(trade_date DESC, snap_time DESC);

CREATE TABLE IF NOT EXISTS stock_anchor_links (
    ts_code TEXT NOT NULL,
    anchor_code TEXT NOT NULL,
    base_score REAL NOT NULL DEFAULT 0,
    theme_score REAL NOT NULL DEFAULT 0,
    entity_score REAL NOT NULL DEFAULT 0,
    daily_corr REAL NOT NULL DEFAULT 0,
    leadlag_score REAL NOT NULL DEFAULT 0,
    lead_mins INTEGER NOT NULL DEFAULT 0,
    shared_tags_json TEXT NOT NULL DEFAULT '[]',
    updated_date TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (ts_code, anchor_code)
);
CREATE INDEX IF NOT EXISTS idx_anchor_links_code ON stock_anchor_links(ts_code, base_score DESC);

CREATE TABLE IF NOT EXISTS user_anchor_overrides (
    ts_code TEXT NOT NULL,
    anchor_code TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT 'pin', -- 'pin' | 'mute'
    custom_role TEXT NOT NULL DEFAULT '',
    remark TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (ts_code, anchor_code)
);

CREATE TABLE IF NOT EXISTS active_positions (
    ts_code TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    cost_price REAL NOT NULL DEFAULT 0,
    position_pct REAL NOT NULL DEFAULT 0,
    shares INTEGER NOT NULL DEFAULT 0,
    buy_date TEXT NOT NULL DEFAULT '',
    thesis TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'holding', -- 'holding' | 'closed'
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- ========================
-- H. 决策验证账本域 (会话推演归档 / 四组对照 / 人机观点验真)
-- ========================
CREATE TABLE IF NOT EXISTS decision_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    session_type TEXT NOT NULL DEFAULT 'switch', -- 'switch' | 'special_audit' | 'review'
    title TEXT NOT NULL DEFAULT '',
    regime_summary TEXT NOT NULL DEFAULT '',
    sold_json TEXT NOT NULL DEFAULT '{}',
    bought_json TEXT NOT NULL DEFAULT '{}',
    lhb_summary_json TEXT NOT NULL DEFAULT '{}',
    discussion_md TEXT NOT NULL DEFAULT '',
    verdict_summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open', -- 'open' | 'partial' | 'verified'
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(trade_date, session_type)
);
CREATE INDEX IF NOT EXISTS idx_dec_sessions_date ON decision_sessions(trade_date DESC, id DESC);

CREATE TABLE IF NOT EXISTS decision_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    ts_code TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'candidate', -- 'bought' | 'sold' | 'candidate' | 'avoided' | 'anchor' | 'special_batch'
    source_pool TEXT NOT NULL DEFAULT '',
    grade TEXT NOT NULL DEFAULT '',
    sector_tag TEXT NOT NULL DEFAULT '',
    zt_quality_tag TEXT NOT NULL DEFAULT '',
    ref_price REAL NOT NULL DEFAULT 0,
    close_price REAL NOT NULL DEFAULT 0,
    stop_price REAL,
    reason TEXT NOT NULL DEFAULT '',
    snapshots_json TEXT NOT NULL DEFAULT '[]',
    sort_order INTEGER NOT NULL DEFAULT 0,
    UNIQUE(session_id, ts_code, role),
    FOREIGN KEY(session_id) REFERENCES decision_sessions(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_dec_items_session ON decision_items(session_id, role, sort_order);

CREATE TABLE IF NOT EXISTS decision_hypotheses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    trade_date TEXT NOT NULL,
    owner TEXT NOT NULL DEFAULT 'consensus', -- 'user' | 'ai' | 'consensus'
    category TEXT NOT NULL DEFAULT 'theme', -- 'theme_top' | 'theme_new' | 'stock_rank' | 'avoid_rule' | 'lhb_signal'
    claim TEXT NOT NULL,
    direction TEXT NOT NULL DEFAULT 'bullish', -- 'bullish' | 'bearish' | 'compare'
    watch_codes_json TEXT NOT NULL DEFAULT '[]',
    expected_rule TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending', -- 'pending' | 'hit' | 'miss' | 'partial'
    manual_override INTEGER NOT NULL DEFAULT 0,
    auto_metrics_json TEXT NOT NULL DEFAULT '{}',
    verdict_note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(session_id) REFERENCES decision_sessions(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_dec_hyp_session ON decision_hypotheses(session_id, id);

CREATE TABLE IF NOT EXISTS daily_pattern_replay_cache (
    trade_date TEXT PRIMARY KEY,
    next_date TEXT NOT NULL DEFAULT '',
    cache_version INTEGER NOT NULL DEFAULT 1,
    summary_json TEXT NOT NULL DEFAULT '{}',
    special_json TEXT NOT NULL DEFAULT '[]',
    normal_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS nightly_ecology_reports (
    trade_date TEXT PRIMARY KEY,
    regime_phase TEXT NOT NULL DEFAULT '',
    regime_score REAL NOT NULL DEFAULT 0,
    cycle_transition_tag TEXT NOT NULL DEFAULT '',
    summary_json TEXT NOT NULL DEFAULT '{}',
    report_md TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

DEFAULT_WATCHLIST_GROUPS = [
    ("明日核心锚定", "#EF4444", 1),
    ("龙头观察", "#F59E0B", 2),
    ("分歧低吸", "#3B82F6", 3),
    ("风险/核按钮警示", "#10B981", 4),
]

DEFAULT_SETTINGS = {
    "datas_dir": str(DEFAULT_DATAS_DIR),
    "tushare_token": "",
    "tushare_http_url": "https://t.xiaodefa.top/",
    "ai_provider_base_url": "https://api.deepseek.com/v1",
    "ai_api_key": "",
    "ai_model": "deepseek-chat",
    "execution_adapter": "paper",
    "emergency_halt": "0",
    "risk_max_single_pct": "0.30",
    "risk_max_total_pct": "0.95",
    "risk_max_daily_loss_pct": "0.05",
    "risk_allow_st": "0",
    "auto_schedule_enabled": "1",
    "weekly_zt_share_url": "http://39.98.238.239:8080/share/xEvUltk-",
    "super_l2_api_key": "",
    "super_l2_enabled": "1",
}

DEFAULT_ALERT_RULES = [
    ("竞价爆量抢筹", "auction_surge", '{"min_pct": 3.0, "min_amount_wan": 2000}'),
    ("9:20 假一字撤单监控", "auction_cancel", '{"drop_ratio": 0.5, "min_peak_wan": 1500}'),
    ("买一封单骤降预警", "seal_order_drop", '{"drop_ratio": 0.5, "min_peak_wan": 2000}'),
    ("3分钟直线急拉", "rapid_rally", '{"pct_delta": 3.0, "window_sec": 180}'),
    ("触板封板提醒", "hit_limit_up", '{"near_pct": 0.5}'),
    ("盘中炸板报警", "board_break", '{"min_drop_pct": 1.5}'),
    ("高标核按钮急杀", "nuclear_drop", '{"max_pct": -6.0}'),
    ("情绪周期盘中切换", "regime_shift", '{"confirm_ticks": 2}'),
    ("空间最高板炸板预警", "high_board_break", '{"min_lianban": 3}'),
    ("全市场炸板率飙升", "broken_rate_spike", '{"max_rate": 42.0, "min_total": 20}'),
    ("持仓锚定股核按钮联防", "anchor_nuclear", '{"max_pct": -4.5, "drop_3m": -3.0}'),
    ("持仓锚定股炸板/漏单联防", "anchor_break", '{"drop_ratio": 0.5}'),
    ("持仓锚定股率先脉冲联防", "anchor_surge", '{"min_pct_delta": 3.0, "window_sec": 180}'),
]

DEFAULT_BROKER_TEMPLATES = [
    (
        "通用标准模板",
        '{"trade_date": "成交日期", "trade_time": "成交时间", "ts_code": "证券代码", "name": "证券名称", "side": "买卖标志", "price": "成交均价", "qty": "成交数量", "amount": "成交金额", "fee": "佣金", "tax": "印花税"}',
    ),
    (
        "东方财富交割单",
        '{"trade_date": "发生日期", "trade_time": "成交时间", "ts_code": "证券代码", "name": "证券名称", "side": "业务名称", "price": "成交价格", "qty": "成交数量", "amount": "成交金额", "fee": "手续费", "tax": "印花税"}',
    ),
    (
        "同花顺/华泰交割单",
        '{"trade_date": "成交日期", "trade_time": "成交时间", "ts_code": "证券代码", "name": "证券名称", "side": "操作", "price": "成交均价", "qty": "成交数量", "amount": "发生金额", "fee": "佣金", "tax": "印花税"}',
    ),
]

COLUMN_MIGRATIONS = [
    ("broken_board_records", "open_time", "TEXT NOT NULL DEFAULT ''"),
    ("broken_board_records", "kpl_theme", "TEXT NOT NULL DEFAULT ''"),
    ("broken_board_records", "net_change", "REAL"),
    ("broken_board_records", "free_float", "REAL"),
    ("limit_up_records", "kpl_status", "TEXT NOT NULL DEFAULT ''"),
    ("limit_up_records", "kpl_theme", "TEXT NOT NULL DEFAULT ''"),
    ("limit_up_records", "is_natural_zt", "INTEGER NOT NULL DEFAULT 0"),
    ("limit_up_records", "lu_limit_order", "REAL"),
    ("limit_up_records", "free_float", "REAL"),
    ("limit_up_records", "board_turnover_amount", "REAL"),
    ("limit_up_records", "post_seal_turnover_amount", "REAL"),
    ("limit_up_records", "seal_retain_ratio", "REAL"),
    ("daily_reviews", "kpl_market_score", "REAL"),
    ("daily_reviews", "kpl_hot_sector_note", "TEXT NOT NULL DEFAULT ''"),
    ("daily_reviews", "kpl_hot_stocks_note", "TEXT NOT NULL DEFAULT ''"),
    ("limit_up_records", "multi_board_tag", "TEXT NOT NULL DEFAULT ''"),
    ("market_daily_stats", "nat_zt_count", "INTEGER NOT NULL DEFAULT 0"),
    ("market_daily_stats", "nat_prev_zt_avg_pct", "REAL"),
    ("market_daily_stats", "nat_prev_zt_open_avg_pct", "REAL"),
    ("market_daily_stats", "prev_zt_intraday_scissors", "REAL"),
    ("market_daily_stats", "nat_p1to2_num", "INTEGER NOT NULL DEFAULT 0"),
    ("market_daily_stats", "nat_p1to2_den", "INTEGER NOT NULL DEFAULT 0"),
    ("market_daily_stats", "nat_p2to3_num", "INTEGER NOT NULL DEFAULT 0"),
    ("market_daily_stats", "nat_p2to3_den", "INTEGER NOT NULL DEFAULT 0"),
    ("trade_executions", "is_planned", "INTEGER NOT NULL DEFAULT 1"),
    ("trade_executions", "exec_hash", "TEXT NOT NULL DEFAULT ''"),
    ("watchlist_groups", "group_type", "TEXT NOT NULL DEFAULT 'manual'"),
    ("watchlist_groups", "ref_date", "TEXT NOT NULL DEFAULT ''"),
    ("watchlist_groups", "is_pinned", "INTEGER NOT NULL DEFAULT 0"),
    ("watchlist_groups", "meta_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("special_pool_audit_log", "suite", "TEXT NOT NULL DEFAULT 'special'"),
    ("trade_plans", "role_type", "TEXT NOT NULL DEFAULT 'watch'"),
    ("trade_plans", "defense_price", "REAL"),
    ("trade_plans", "pivot_price", "REAL"),
    ("trade_plans", "reduce_zone_low", "REAL"),
    ("trade_plans", "reduce_zone_high", "REAL"),
    ("trade_plans", "target_price", "REAL"),
    ("trade_plans", "anchors_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("trade_plans", "scenarios_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("trade_plans", "ai_brief", "TEXT NOT NULL DEFAULT ''"),
    ("trade_plans", "updated_at", "TEXT NOT NULL DEFAULT ''"),
]


def _ensure_columns(conn: sqlite3.Connection) -> None:
    by_table: dict = {}
    for table, col, col_def in COLUMN_MIGRATIONS:
        if table not in by_table:
            by_table[table] = {
                r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
            }
        if col not in by_table[table]:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
            by_table[table].add(col)


def get_connection() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA cache_size=-65536;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def db_session() -> Iterator[sqlite3.Connection]:
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with db_session() as conn:
        conn.executescript(SCHEMA_SQL)
        _ensure_columns(conn)
        # Older page refreshes could write the same event twice after the
        # in-memory alert state was reset. Keep the first occurrence and make
        # the natural event identity unique for future writes.
        conn.execute(
            """
            DELETE FROM alert_events
            WHERE id NOT IN (
                SELECT MIN(id)
                FROM alert_events
                GROUP BY trade_date, trigger_time, ts_code, rule_type
            )
            """
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_alert_event_natural_key
            ON alert_events(trade_date, trigger_time, ts_code, rule_type)
            """
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_exec_hash_uniq ON trade_executions(exec_hash) WHERE exec_hash != ''"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_wg_type_date ON watchlist_groups(group_type, ref_date DESC)"
        )
        for name, color, order in DEFAULT_WATCHLIST_GROUPS:
            conn.execute(
                "INSERT OR IGNORE INTO watchlist_groups (name, color, sort_order) VALUES (?, ?, ?)",
                (name, color, order),
            )
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
                (key, value),
            )
        existing_types = {
            r[0] for r in conn.execute("SELECT rule_type FROM alert_rules").fetchall()
        }
        for rname, rtype, rparams in DEFAULT_ALERT_RULES:
            if rtype not in existing_types:
                conn.execute(
                    "INSERT INTO alert_rules (name, rule_type, params_json, enabled) VALUES (?, ?, ?, 1)",
                    (rname, rtype, rparams),
                )
        for tname, mapping in DEFAULT_BROKER_TEMPLATES:
            conn.execute(
                "INSERT OR IGNORE INTO broker_import_templates (name, mapping_json) VALUES (?, ?)",
                (tname, mapping),
            )
        conn.execute(
            """
            INSERT OR IGNORE INTO accounts (account_id, name, account_type, broker, initial_cash, current_cash)
            VALUES
                ('default_ledger', '实盘交割单账本', 'ledger', '导入账本', 0, 0),
                ('default_paper', '本地模拟盘账户', 'paper', 'AlphaReview Paper', 1000000, 1000000)
            """
        )
