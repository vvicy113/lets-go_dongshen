"""
AlphaReview Pattern Hunter Engine — Normal (Full-Day Shrinking Pullback) & SSN (Tracking Pool).
Complementary to Special (<1% Doji): captures conventional post-ZT shrinking pullbacks (body >= 1.0%)
classified into 4 combat subtypes with 6 anti-trap guardrails and a 100-point ZT-gene-aware score:
  - N1 首阴急缩: D+1~2 shrinking bearish pullback after low-board (1-2b) ZT, holding ZT open
  - N2 探底/假阴承接: long lower shadow (>=2%) rebound OR high-open pseudo-yin holding support
  - N3 阶梯回踩均线: D+2~5 multi-day shrinking trend (<=55% peak vol) touching MA5/MA10
  - N4 高位横盘/企稳阳: high consolidation above ZT close OR first mild stabilizing red candle
Lifecycle:
  - Normal: OPEN ALL DAY (real-time Tencent quotes + A-share U-shaped volume projection during live hours;
    frozen post-close for review).
  - SSN: Every trading day at 09:15, auto-rolls previous day's qualifying Normal stocks (default S-grade,
    configurable S / A / ALL) into SSN; auto-cleans after 5 tracked trading days without new ZT (or >10d
    since last ZT, or heavy breakdown below trigger low).
"""
import datetime
import json
import sqlite3
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.core.concept_repo import is_noise_concept, split_concept_text
from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.live_market import _estimate_volume_progress_ratio, get_market_session_info
from backend.core.pattern_special import (
    _count_trading_days_between,
    _get_trading_dates_up_to,
    get_point_in_time_market_regime,
    get_top3_hot_industries_3d,
)
from backend.core.pattern_v32 import (
    build_trigger_candidate_pool,
    compute_burst_tag_v34,
    compute_intraday_micro_batch,
    compute_ma5_trend_v34,
    compute_price_cap_v34,
    compute_wave_position_batch,
    detect_sector_ignition_signals,
    diagnose_call_auction_signal,
    fetch_call_auction_batch,
    resolve_pit_circ_mv_map,
)
from backend.core.stock_utils import extract_reason_themes
from backend.core.zt_metrics import compute_zt_derived_metrics

PATTERN_ID = "zt_shrink_normal"
CONFIG_SETTING_KEY = "normal_pattern_config_v1"
ROLLOVER_SETTING_KEY = "normal_last_rollover_date"
SEEDED_SETTING_KEY = "normal_initial_seeded_v1"

SUBTYPE_META: Dict[str, Dict[str, Any]] = {
    "N1": {"label": "N1 首阴急缩", "short": "首阴急缩", "base_score": 32.0},
    "N2A": {"label": "N2A 假阴真阳(T+1)", "short": "假阴真阳", "base_score": 26.0},
    "N2": {"label": "N2 长下影探底(慎)", "short": "长下影探底", "base_score": 2.0},
    "N3": {"label": "N3 阶梯回踩均线", "short": "回踩均线", "base_score": 15.0},
    "N4": {"label": "N4 高位横盘微阴", "short": "高位横盘", "base_score": 17.0},
}

DEFAULT_NORMAL_CONFIG: Dict[str, Any] = {
    "zt_lookback_days": 7,
    "max_prior_lianban": 2,
    "min_body_pct": 1.0,
    "max_body_pct": 5.5,
    "max_drop_pct": -6.5,
    "max_upper_shadow_yin": 4.0,
    "max_shrink_ratio": 0.65,
    "max_bounce_days": 1,
    "max_bounce_ratio": 1.18,
    "max_bounce_vs_peak": 0.80,
    "min_amount_yi": 1.0,
    "exclude_st": True,
    "exclude_star_bse": True,
    "min_circ_mv_yi": 30.0,
    "exclude_leaky_zt": False,
    "use_projected_vol_intraday": True,
    "rollover_time": "09:15",
    "ssn_auto_min_grade": "S",  # 'S' | 'A' | 'ALL'
    "ssn_expire_track_days": 5,
    "ssn_expire_zt_days": 10,
    "ssn_remove_on_breakdown": True,
    "ssn_breakdown_pct": -5.0,
    "include_surge_broken": True,
    "surge_10cm_min_pct": 9.0,
    "surge_20cm_min_pct": 17.0,
}


def get_normal_config(conn: sqlite3.Connection) -> Dict[str, Any]:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (CONFIG_SETTING_KEY,)).fetchone()
    cfg = dict(DEFAULT_NORMAL_CONFIG)
    if row and row["value"]:
        try:
            saved = json.loads(row["value"])
            if isinstance(saved, dict):
                for k, v in saved.items():
                    if k in cfg:
                        cfg[k] = v
        except Exception:
            pass
    return cfg


def save_normal_config(conn: sqlite3.Connection, patch: Dict[str, Any]) -> Dict[str, Any]:
    cfg = get_normal_config(conn)
    for k, v in patch.items():
        if k in DEFAULT_NORMAL_CONFIG and v is not None:
            cfg[k] = v

    cfg["zt_lookback_days"] = max(4, min(15, int(cfg["zt_lookback_days"])))
    cfg["max_prior_lianban"] = max(1, min(10, int(cfg["max_prior_lianban"])))
    cfg["min_body_pct"] = max(0.0, min(2.5, float(cfg["min_body_pct"])))
    cfg["max_body_pct"] = max(2.0, min(8.5, float(cfg["max_body_pct"])))
    cfg["max_drop_pct"] = max(-9.0, min(-2.0, float(cfg["max_drop_pct"])))
    cfg["max_upper_shadow_yin"] = max(1.5, min(8.0, float(cfg["max_upper_shadow_yin"])))
    cfg["max_shrink_ratio"] = max(0.30, min(0.92, float(cfg["max_shrink_ratio"])))
    cfg["max_bounce_days"] = max(0, min(3, int(cfg["max_bounce_days"])))
    cfg["max_bounce_ratio"] = max(1.0, min(1.5, float(cfg["max_bounce_ratio"])))
    cfg["max_bounce_vs_peak"] = max(0.55, min(0.95, float(cfg["max_bounce_vs_peak"])))
    cfg["min_amount_yi"] = max(0.2, min(10.0, float(cfg["min_amount_yi"])))
    cfg["exclude_st"] = bool(cfg["exclude_st"])
    cfg["exclude_star_bse"] = bool(cfg.get("exclude_star_bse", True))
    cfg["min_circ_mv_yi"] = max(0.0, min(500.0, float(cfg.get("min_circ_mv_yi", 30.0))))
    cfg["exclude_leaky_zt"] = bool(cfg["exclude_leaky_zt"])
    cfg["use_projected_vol_intraday"] = bool(cfg["use_projected_vol_intraday"])
    grade_v = str(cfg.get("ssn_auto_min_grade") or "S").upper()
    cfg["ssn_auto_min_grade"] = grade_v if grade_v in ("S", "A", "ALL") else "S"
    cfg["ssn_expire_track_days"] = max(2, min(15, int(cfg["ssn_expire_track_days"])))
    cfg["ssn_expire_zt_days"] = max(5, min(20, int(cfg["ssn_expire_zt_days"])))
    cfg["ssn_remove_on_breakdown"] = bool(cfg["ssn_remove_on_breakdown"])
    cfg["ssn_breakdown_pct"] = max(-15.0, min(-1.0, float(cfg["ssn_breakdown_pct"])))
    cfg["include_surge_broken"] = bool(cfg.get("include_surge_broken", True))
    cfg["surge_10cm_min_pct"] = max(7.0, min(9.8, float(cfg.get("surge_10cm_min_pct", 9.0))))
    cfg["surge_20cm_min_pct"] = max(12.0, min(19.5, float(cfg.get("surge_20cm_min_pct", 17.0))))

    conn.execute(
        """
        INSERT INTO app_settings (key, value, updated_at)
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
        """,
        (CONFIG_SETTING_KEY, json.dumps(cfg, ensure_ascii=False)),
    )
    return cfg


def get_normal_window_status(conn: sqlite3.Connection, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Normal is OPEN ALL DAY — live U-shaped projection during trading hours, frozen post-close."""
    c = cfg or get_normal_config(conn)
    sess = get_market_session_info(conn)
    now = datetime.datetime.now()
    today = sess["today"]
    hhmm = now.strftime("%H:%M")
    rollover_time = str(c.get("rollover_time") or "09:15")
    is_trading = bool(sess["is_trading_day"])

    r_prev = conn.execute("SELECT MAX(trade_date) FROM daily_bars WHERE trade_date < ?", (today,)).fetchone()
    prev_data_date = (r_prev[0] if (r_prev and r_prev[0]) else sess.get("prev_trade_date")) or today

    r_latest = conn.execute("SELECT MAX(trade_date) FROM daily_bars WHERE trade_date <= ?", (today,)).fetchone()
    latest_data_date = (r_latest[0] if (r_latest and r_latest[0]) else prev_data_date) or today

    if is_trading and "09:30" <= hhmm <= "15:02":
        phase = "live_open"
        phase_label = "全天实时扫描开放中"
        is_live_scan = True
        active_date = today
    elif is_trading and hhmm > "15:02":
        phase = "post_close_frozen"
        phase_label = f"今日已定格 · 次日 {rollover_time} S级自动入 SSN"
        is_live_scan = False
        active_date = today
    elif is_trading and rollover_time <= hhmm < "09:30":
        phase = "pre_open"
        phase_label = "竞价预热中 · 09:30 自动开启盘中扫描"
        is_live_scan = False
        active_date = prev_data_date
    else:
        phase = "overnight_review"
        phase_label = f"盘后复盘可读 · 下一交易日 {rollover_time} 滚动至 SSN"
        is_live_scan = False
        active_date = latest_data_date if latest_data_date < today else prev_data_date

    return {
        "today": today,
        "now_time": now.strftime("%H:%M:%S"),
        "is_trading_day": is_trading,
        "market_phase": sess["phase"],
        "is_live_session": sess["is_live_session"],
        "phase": phase,
        "phase_label": phase_label,
        "normal_open": True,
        "is_live_scan": is_live_scan,
        "active_date": active_date,
        "rollover_time": rollover_time,
        "vol_progress_ratio": round(_estimate_volume_progress_ratio(), 3) if is_live_scan else 1.0,
    }


def _log_normal_audit(
    conn: sqlite3.Connection,
    event_date: str,
    action: str,
    ts_code: str,
    name: str,
    reason: str,
    meta: Optional[Dict[str, Any]] = None,
) -> None:
    conn.execute(
        """
        INSERT INTO special_pool_audit_log (event_date, event_time, action, ts_code, name, reason, meta_json, suite)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'normal')
        """,
        (
            event_date,
            datetime.datetime.now().strftime("%H:%M:%S"),
            action,
            ts_code,
            name,
            reason,
            json.dumps(meta or {}, ensure_ascii=False),
        ),
    )


def _get_hot_themes_3d(conn: sqlite3.Connection, target_date: str) -> Set[str]:
    """Identify Top 5 hot themes across the most recent 3 trading days for mainstream resonance scoring."""
    d3 = _get_trading_dates_up_to(conn, target_date, limit=3)
    if not d3:
        return set()
    ph = ",".join("?" for _ in d3)
    rows = conn.execute(
        f"""
        SELECT theme_name, COUNT(DISTINCT ts_code) AS cnt
        FROM limit_up_themes
        WHERE trade_date IN ({ph}) AND theme_level IN ('reason', 'industry')
        GROUP BY theme_name
        ORDER BY cnt DESC
        LIMIT 8
        """,
        d3,
    ).fetchall()
    return {str(r["theme_name"]).strip() for r in rows if r["theme_name"] and int(r["cnt"] or 0) >= 3}


def evaluate_normal_candidate(
    bars_asc: List[Dict[str, Any]],
    zt_info: Dict[str, Any],
    cfg: Dict[str, Any],
    target_date: str,
    hot_themes: Optional[Set[str]] = None,
    vol_progress_ratio: float = 1.0,
    is_live_bar: bool = False,
    top3_industries: Optional[Set[str]] = None,
    market_regime: Optional[Dict[str, Any]] = None,
    wave_info: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Evaluate whether a single stock on `target_date` matches the Normal Shrinking Pullback criteria
    and classify it into N1/N2/N3/N4 with a 0-100 composite score & S/A/B grade.
    """
    if not bars_asc or len(bars_asc) < 5 or bars_asc[-1]["trade_date"] != target_date:
        return None

    today_b = bars_asc[-1]
    prev_b = bars_asc[-2]
    last_zt_date = str(zt_info.get("last_zt_date") or "")
    if not last_zt_date or last_zt_date >= target_date:
        return None

    # Guardrail 1: Exclude high-board fading knives (>= max_prior_lianban + 1)
    trigger_type = str(zt_info.get("trigger_type") or "zt")
    max_lb = int(zt_info.get("max_lb") or (1 if trigger_type == "zt" else 0))
    if max_lb > int(cfg["max_prior_lianban"]):
        return None

    o = float(today_b.get("open") or 0.0)
    h = float(today_b.get("high") or 0.0)
    l = float(today_b.get("low") or 0.0)
    c = float(today_b.get("close") or 0.0)
    pc = float(today_b.get("pre_close") or o or 0.0)
    today_vol_raw = float(today_b.get("vol") or 0.0)
    today_amt_raw = float(today_b.get("amount") or 0.0)
    if o <= 0 or c <= 0 or pc <= 0 or today_vol_raw <= 0:
        return None

    # Fair intraday volume/amount projection when live before 15:00
    use_proj = bool(is_live_bar and cfg.get("use_projected_vol_intraday") and 0.12 <= vol_progress_ratio < 0.99)
    eff_today_vol = (today_vol_raw / vol_progress_ratio) if use_proj else today_vol_raw
    eff_today_amt_yi = ((today_amt_raw / vol_progress_ratio) if use_proj else today_amt_raw) / 1e8

    # Guardrail 6: Minimum liquidity filter (avoid dead <1亿 stocks)
    if eff_today_amt_yi < float(cfg["min_amount_yi"]):
        return None

    pct_chg = float(today_b.get("pct_chg") if today_b.get("pct_chg") is not None else ((c / pc - 1.0) * 100.0))
    if abs(pct_chg) >= 9.2:
        return None

    # Guardrail 2: Exclude panic crash bars
    if pct_chg < float(cfg["max_drop_pct"]):
        return None

    # Mutual exclusion with Special Doji (< min_body_pct) and cap oversized bodies
    body_pct = abs(c - o) / pc * 100.0
    amp_pct = ((h - l) / pc * 100.0) if (h >= l and l > 0) else 0.0
    if body_pct < float(cfg["min_body_pct"]) or body_pct > float(cfg["max_body_pct"]):
        return None

    upper_shadow = max(0.0, h - max(o, c)) / pc * 100.0
    lower_shadow = max(0.0, min(o, c) - l) / pc * 100.0

    # Guardrail 3: Exclude long-upper-shadow distribution yin bar
    if c < o and upper_shadow >= float(cfg["max_upper_shadow_yin"]):
        return None

    # Locate ZT bar & peak volume day (Guardrail 5: handle low-vol yizi board opening surge cleanly!)
    zt_idx = next((i for i, b in enumerate(bars_asc) if b["trade_date"] == last_zt_date), -1)
    if zt_idx < 0:
        return None
    zt_bar = bars_asc[zt_idx]
    zt_seal_style = str(zt_info.get("zt_seal_style") or "")
    if zt_seal_style == "yizi" and zt_idx + 1 < len(bars_asc) - 1:
        # Start from ZT day itself (not before) so true open-board peak volume is captured
        search_start = zt_idx
    else:
        search_start = max(0, zt_idx - 1)

    before_today = bars_asc[search_start:-1]
    if not before_today:
        return None

    peak_rel = max(range(len(before_today)), key=lambda i: float(before_today[i].get("vol") or 0.0))
    peak_idx = search_start + peak_rel
    seq = bars_asc[peak_idx:]
    days_after_peak = len(seq) - 1
    if days_after_peak < 1:
        return None

    vols = [float(b.get("vol") or 0.0) for b in seq[:-1]] + [eff_today_vol]
    peak_vol = vols[0]
    if peak_vol <= 0:
        return None

    shrink_ratio = eff_today_vol / peak_vol
    raw_shrink_ratio = today_vol_raw / peak_vol
    if shrink_ratio > float(cfg["max_shrink_ratio"]):
        return None

    # Today must not surge in volume above yesterday
    if len(vols) >= 2 and vols[-1] > vols[-2] * 1.05:
        return None

    # Validate shrinking trend (allow <= max_bounce_days mild bounce, negative overall slope for len>=3)
    bounce_days = 0
    bounce_indices: Set[int] = set()
    max_bounce_ratio = float(cfg["max_bounce_ratio"])
    max_bounce_vs_peak = float(cfg["max_bounce_vs_peak"])
    for i in range(1, len(vols)):
        if vols[i] > vols[i - 1]:
            if vols[i] <= vols[i - 1] * max_bounce_ratio and vols[i] < peak_vol * max_bounce_vs_peak:
                bounce_days += 1
                bounce_indices.add(i)
            else:
                return None
    if bounce_days > int(cfg["max_bounce_days"]):
        return None

    if len(vols) >= 3:
        n = len(vols)
        mean_x = (n - 1) / 2.0
        mean_y = sum(vols) / n
        if sum((i - mean_x) * (vols[i] - mean_y) for i in range(n)) >= 0:
            return None

    # Structural support checks (ZT open, ZT close, MA5, MA10)
    zt_open = float(zt_bar.get("open") or zt_bar.get("low") or 0.0)
    zt_close = float(zt_bar.get("close") or 0.0)
    dist_zt_open_pct = round((c / zt_open - 1.0) * 100.0, 2) if zt_open > 0 else None
    hold_zt_open = bool(zt_open > 0 and c >= zt_open * 0.99)

    closes = [float(b.get("close") or 0.0) for b in bars_asc if b.get("close")]
    ma5 = round(sum(closes[-5:]) / min(5, len(closes)), 2) if len(closes) >= 3 else None
    prev_ma5 = round(sum(closes[-6:-1]) / 5.0, 2) if len(closes) >= 6 else None
    ma10 = round(sum(closes[-10:]) / min(10, len(closes)), 2) if len(closes) >= 5 else None
    hold_ma10 = bool(ma10 and c >= ma10 * 0.985)
    near_ma5 = bool(ma5 and l <= ma5 * 1.018 and c >= ma5 * 0.975)
    near_ma10 = bool(ma10 and l <= ma10 * 1.022 and c >= ma10 * 0.985)
    near_ma = near_ma5 or near_ma10

    if not (hold_zt_open or hold_ma10):
        return None

    if hold_zt_open and near_ma5:
        pos_tag = "守起涨+贴MA5"
    elif hold_zt_open and near_ma10:
        pos_tag = "守起涨+踩MA10"
    elif hold_zt_open:
        pos_tag = "守起涨位"
    else:
        pos_tag = "回踩MA10"

    # Classify into the 4 combat Normal subtypes (ordered by empirical win-rate priority!)
    days_since_zt = len(bars_asc) - 1 - zt_idx
    prev_pct = float(prev_b.get("pct_chg") or 0.0)
    matched_subtypes: List[str] = []

    # N1: 首阴急缩 (D+1~2, bearish pullback -6%~-0.5%, hold ZT open, shrink <= 65%)
    if days_since_zt in (1, 2) and -6.0 <= pct_chg <= -0.5 and c < o and hold_zt_open and shrink_ratio <= 0.65:
        matched_subtypes.append("N1")

    # V3.5 Split N2: N2A 纯假阴真阳 (exclude long-lower! 震荡 O1=+0.07%, 隔夜核按0.8%, C1=+0.55% 3/3 pos, C2=+0.81%)
    # vs N2 长下影探底 (O1=-0.28%, C1=-0.47% 0/3 pos, BL 11.8%, C2=-0.81%)
    is_pseudo_yin = bool(o > pc and c < o and pct_chg >= -0.5)
    is_long_lower = bool(lower_shadow >= 2.0 and lower_shadow >= upper_shadow * 1.3 and -4.5 <= pct_chg <= 3.5)
    if shrink_ratio <= 0.65 and is_pseudo_yin and not is_long_lower:
        matched_subtypes.append("N2A")
    elif shrink_ratio <= 0.65 and is_long_lower:
        matched_subtypes.append("N2")

    # N3: 阶梯连缩回踩均线 (D+2~5, multi-day shrink <= 55%, body <= 4%, near MA5/MA10)
    if 2 <= days_since_zt <= 5 and len(seq) >= 3 and shrink_ratio <= 0.55 and body_pct <= 4.0 and -4.5 <= pct_chg <= 2.0 and near_ma:
        matched_subtypes.append("N3")

    # V3.5 Split N4: Only N4 高位横盘微阴/平 (pct < 0.5%, 震荡 +0.24% 3/3 pos / T+5 +0.85%);
    # falsified 阳线企稳 (pct >= 0.5%, -0.11%) is no longer rewarded!
    is_strong_flat = bool(zt_close > 0 and c >= zt_close * 0.97 and -3.0 <= pct_chg < 0.5 and hold_zt_open)
    if 2 <= days_since_zt <= 6 and shrink_ratio <= 0.60 and is_strong_flat:
        matched_subtypes.append("N4")

    if not matched_subtypes:
        return None

    primary_sub = matched_subtypes[0]
    sub_meta = SUBTYPE_META[primary_sub]

    # Prior trigger quality metrics (ZT seal anatomy vs V3.3 surge/broken-board empirical calibration)
    board_type = str(zt_info.get("board_type") or "main")
    trigger_label = str(zt_info.get("trigger_label") or ("20cm涨停·参考" if board_type != "main" else "涨停"))
    trigger_high_pct = zt_info.get("trigger_high_pct")
    trigger_close_pct = zt_info.get("trigger_close_pct")
    if trigger_close_pct is None and zt_bar.get("pct_chg") is not None:
        trigger_close_pct = round(float(zt_bar["pct_chg"]), 2)
    ref_only = bool(zt_info.get("ref_only", board_type != "main"))
    sector_surge_3d = int(zt_info.get("sector_surge_3d") or 0)

    zt_turn_wan = zt_info.get("zt_turnover_amount")
    if not zt_turn_wan and zt_bar.get("amount"):
        zt_turn_wan = round(float(zt_bar["amount"]) / 1e4, 2)
    zt_derived: Dict[str, Any] = {}
    zt_qtag = ""
    if trigger_type == "zt":
        zt_derived = compute_zt_derived_metrics(
            seal_amount=zt_info.get("zt_seal_amount"),
            max_seal_amount=zt_info.get("zt_lu_limit_order"),
            turnover_amount=zt_turn_wan,
            board_turnover_amount=zt_info.get("zt_board_turnover_amount"),
            post_seal_turnover_amount=zt_info.get("zt_post_seal_turnover_amount"),
            circ_mv=zt_info.get("circ_mv"),
            free_float=zt_info.get("zt_free_float"),
            open_times=int(zt_info.get("zt_open_times") or 0),
            seal_style=zt_seal_style,
        )
        zt_qtag = zt_derived.get("zt_quality_tag") or ""
        # Guardrail 4: Optional hard exclusion of leaky/cancelled ZT boards
        if cfg.get("exclude_leaky_zt") and zt_qtag in ("撤单漏单", "放量烂板"):
            return None
    elif trigger_type == "surge":
        tcl = float(trigger_close_pct) if trigger_close_pct is not None else 5.0
        zt_qtag = "冲高强承接" if tcl >= 5.0 else ("冲高试盘" if tcl >= 2.0 else "冲高回落")
    else:
        tcl = float(trigger_close_pct) if trigger_close_pct is not None else 4.0
        pre_runup = float((wave_info or {}).get("runup_60d") or 0.0)
        if tcl < 3.0:
            zt_qtag = "炸板深套"
        elif primary_sub == "N1" and pre_runup < 50.0 and shrink_ratio <= 0.55:
            zt_qtag = "低位缩量反包"
        else:
            zt_qtag = "炸板分歧"

    # Mainstream theme resonance check (strictly <= target_date)
    concepts = zt_info.get("concepts") or []
    industry = str(zt_info.get("industry") or "")
    reason = str(zt_info.get("reason") or "")
    in_top3_ind = bool(top3_industries and industry and industry in top3_industries)
    theme_hit = in_top3_ind
    if not theme_hit and hot_themes:
        blob = f"{reason} {industry} {' '.join(concepts)}"
        theme_hit = any(ht in blob for ht in hot_themes)

    # V3.1 Empirically Calibrated 100-Point Score (296 trading days, 10,007 zero-look-ahead signals):
    #   - N1 首阴急缩 (+0.08%, only positive subtype; +0.33% in 震荡市) >> N2 (-0.38%, 26.6% big-loss)
    #   - Main board 10cm (-0.09%) >> 20cm (-0.31%, 28.0% big-loss)
    #   - Large/Mid core cap (>=150亿 +0.03% only positive cap tier) > Mid > Small (<50亿 -0.20%)
    #   - 震荡甜点 (40-75板 +0.09%) >> 冰点 (-0.44%) & 高潮 (-0.38%)
    #   - 放量烂板 (-0.94%, 39.2% big-loss) hard penalty
    board_type = str(zt_info.get("board_type") or "main")
    circ_mv = float(zt_info.get("circ_mv") or 0.0)

    score = 0.0
    # 1. Subtype edge base (N1=32, N4=17, N3=15, N2=4)
    score += float(sub_meta["base_score"])
    # 2. Board type (10cm main vs 20cm meat-grinder)
    score += 12.0 if board_type == "main" else -10.0
    # 3. V3.4 Empirical Price × Circulating Market Cap Matrix (replaces legacy flat cap bonus)
    pc_v34 = compute_price_cap_v34("normal", c, circ_mv, trigger_type=trigger_type, board_type=board_type)
    score += float(pc_v34["price_cap_delta"])
    price_cap_tag = str(pc_v34["price_cap_tag"])
    price_cap_level = str(pc_v34["price_cap_level"])
    price_cap_delta = float(pc_v34["price_cap_delta"])
    price_cap_block_s = bool(pc_v34["price_cap_block_s"])
    # 4. V3.5 Monotonic volume shrink purity & depth (<35% +10 > 35-50% +7 > 50-65% +4)
    score += 6.0 if bounce_days == 0 else 2.0
    if shrink_ratio < 0.35:
        score += 10.0
    elif shrink_ratio <= 0.50:
        score += 7.0
    else:
        score += 4.0
    # 5. Structural support precision
    if hold_zt_open and near_ma:
        score += 10.0
    elif hold_zt_open:
        score += 6.0
    else:
        score += 2.0
    # 6. Mainstream Top-3 resonance (strictly <= target_date)
    if in_top3_ind:
        score += 10.0
    elif theme_hit:
        score += 6.0
    # 7. V3.5 Prior trigger quality guardrail (2025H2–2026H2 clean PIT audit)
    s_blocked_by_trigger = False
    if trigger_type == "zt":
        if zt_qtag in ("缩量一字", "放量一字"):
            score -= 6.0
            s_blocked_by_trigger = True
        elif zt_qtag == "撤单漏单":
            score -= 5.0
        elif zt_qtag == "放量烂板":
            # In 10cm >=30亿 震荡, Normal 放量烂板 is +0.19%/T+5 +0.39%; remove old -15/S-block
            score -= 2.0
        elif zt_qtag in ("巨单强封", "强封锁筹", "健康换手"):
            score += 3.0
    elif trigger_type == "surge":
        # V3.5 Clean PIT: Normal 震荡 + surge(close>=+5%) is 3/3 pos (+0.24% T+1 / +0.51% T+3, bl 3.3%)!
        if zt_qtag == "冲高强承接":
            score += 4.0
        elif zt_qtag == "冲高试盘":
            score -= 2.0
            s_blocked_by_trigger = True
        else:
            score -= 6.0
            s_blocked_by_trigger = True
    else:  # broken — V3.5 clean PIT: remove falsified 低位缩量反包 exemption, hard-block S
        if zt_qtag == "炸板深套":
            score -= 10.0
            s_blocked_by_trigger = True
        else:
            score -= 6.0
            s_blocked_by_trigger = True
    # 8. Strict point-in-time Day-T market regime traffic light
    if market_regime:
        score += float(market_regime.get("normal_delta") or 0.0)
    # 9. V3.2 Wave stage & 60-day position factor (strictly <= target_date)
    wi = wave_info or {}
    wave_num = int(wi.get("wave_num", 1))
    runup_60d = float(wi.get("runup_60d", 0.0))
    trf_20d = float(wi.get("trf_20d", 0.0))
    crash_rebound = bool(wi.get("crash_rebound", False))
    wave2_seq_tag = str(wi.get("wave2_seq_tag") or "")
    wave_tag = str(wi.get("wave_tag") or "")
    wave_level = str(wi.get("wave_level") or "neutral")
    high_risk_pos = bool(wi.get("high_risk_pos", False))
    if wi:
        score += float(wi.get("wave_delta") or 0.0)

    # 10. V3.4 Non-ZT Consecutive Stagnant / Repeat Signal Decay (strictly <= target_date)
    is_repeat_signal = False
    stale_tag = ""
    s_blocked_by_repeat = False
    if trigger_type != "zt" and days_after_peak >= 2 and len(seq) >= 3:
        yb = seq[-2]
        yo = float(yb.get("open") or 0.0)
        yc = float(yb.get("close") or 0.0)
        ypc = float(yb.get("pre_close") or yo or 0.0)
        yvol = float(yb.get("vol") or 0.0)
        if yo > 0 and yc > 0 and ypc > 0 and yvol > 0:
            y_body = abs(yc - yo) / ypc * 100.0
            y_pct = float(yb.get("pct_chg") if yb.get("pct_chg") is not None else ((yc / ypc - 1.0) * 100.0))
            if (
                float(cfg["min_body_pct"]) <= y_body <= float(cfg["max_body_pct"])
                and abs(y_pct) < 9.2
                and (yvol / peak_vol) <= float(cfg["max_shrink_ratio"])
            ):
                is_repeat_signal = True
                score -= 6.0
                s_blocked_by_repeat = True
                stale_tag = "⏳非板滞留"

    score = round(max(10.0, min(99.0, score)), 1)
    regime_block_s = bool((market_regime or {}).get("regime") in ("高潮", "首冰"))
    s_blocked_v34 = bool(
        primary_sub == "N2"
        or s_blocked_by_trigger
        or high_risk_pos
        or price_cap_block_s
        or s_blocked_by_repeat
        or regime_block_s
    )
    # S-grade reserved for non-20cm, non-N2, non-lanban/broken-trap, non-high-risk, non-price-cap-pitfall elite setups
    grade = (
        "S"
        if (score >= 72.0 and board_type == "main" and not ref_only and not s_blocked_v34)
        else ("A" if score >= 56.0 else "B")
    )
    burst = compute_burst_tag_v34(
        "normal",
        board_type=board_type,
        ref_only=ref_only,
        pattern_grade=grade,
        trigger_type=trigger_type,
        max_lb=max_lb,
        circ_mv=circ_mv,
        zt_quality_tag=zt_qtag,
        theme_resonance=theme_hit,
        wave_tag=wave_tag,
        runup_60d=runup_60d,
        regime=str((market_regime or {}).get("regime") or ""),
        subtype_code=primary_sub,
    )
    ma5_tr = compute_ma5_trend_v34(
        "normal",
        board_type=board_type,
        ref_only=ref_only,
        low=l,
        close=c,
        ma5=ma5,
        prev_ma5=prev_ma5,
        ma10=ma10,
        trigger_type=trigger_type,
        regime=str((market_regime or {}).get("regime") or ""),
        circ_mv=circ_mv,
        runup_60d=runup_60d,
        wave_tag=wave_tag,
        subtype_code=primary_sub,
        price_cap_block_s=price_cap_block_s,
    )

    sparkline = []
    for idx_s, b in enumerate(seq):
        v = vols[idx_s]
        sparkline.append(
            {
                "date": b["trade_date"],
                "vol": round(v, 1),
                "ratio": round(v / peak_vol, 3),
                "is_peak": idx_s == 0,
                "is_bounce": idx_s in bounce_indices,
                "is_today": idx_s == len(seq) - 1,
                "is_up": float(b.get("close") or 0) >= float(b.get("open") or 0),
            }
        )

    return {
        "ts_code": today_b["ts_code"],
        "name": zt_info.get("name") or today_b["ts_code"],
        "industry": industry,
        "board_type": zt_info.get("board_type") or "main",
        "circ_mv": zt_info.get("circ_mv"),
        "reason": reason,
        "concepts": concepts,
        "trade_date": target_date,
        "last_zt_date": last_zt_date,
        "days_since_zt": days_since_zt,
        "zt_count_window": int(zt_info.get("zt_cnt") or 1),
        "max_lb_window": max_lb,
        "peak_vol_date": seq[0]["trade_date"],
        "peak_vol": round(peak_vol, 1),
        "days_after_peak": days_after_peak,
        "today_vol_raw": round(today_vol_raw, 1),
        "today_vol_eff": round(eff_today_vol, 1),
        "is_projected_vol": use_proj,
        "shrink_ratio": round(shrink_ratio, 3),
        "shrink_pct": round(shrink_ratio * 100.0, 1),
        "raw_shrink_pct": round(raw_shrink_ratio * 100.0, 1),
        "bounce_days": bounce_days,
        "is_strict_monotonic": bounce_days == 0,
        "open": round(o, 2),
        "high": round(h, 2),
        "low": round(l, 2),
        "close": round(c, 2),
        "pre_close": round(pc, 2),
        "pct_chg": round(pct_chg, 2),
        "amount_yi": round(today_amt_raw / 1e8, 2),
        "body_pct": round(body_pct, 2),
        "amp_pct": round(amp_pct, 2),
        "upper_shadow_pct": round(upper_shadow, 2),
        "lower_shadow_pct": round(lower_shadow, 2),
        "subtype_code": primary_sub,
        "subtype_label": sub_meta["label"],
        "subtype_short": sub_meta["short"],
        "matched_subtypes": matched_subtypes,
        "hold_zt_open": hold_zt_open,
        "dist_zt_open_pct": dist_zt_open_pct,
        "pos_tag": pos_tag,
        "theme_resonance": theme_hit,
        "ma5": ma5,
        "ma10": ma10,
        "pattern_score": score,
        "pattern_grade": grade,
        "vol_sparkline": sparkline,
        "is_live": is_live_bar,
        "zt_seal_amount": zt_info.get("zt_seal_amount"),
        "zt_max_seal_amount": zt_derived.get("lu_limit_order"),
        "zt_seal_retain_pct": zt_derived.get("seal_retain_ratio"),
        "zt_turnover_wan": zt_turn_wan,
        "zt_turnover_yi": round(float(zt_turn_wan) / 1e4, 2) if zt_turn_wan else None,
        "zt_board_turnover_wan": zt_derived.get("board_turnover_amount"),
        "zt_board_turnover_yi": round(float(zt_derived["board_turnover_amount"]) / 1e4, 2) if zt_derived.get("board_turnover_amount") else None,
        "zt_board_turnover_pct": zt_derived.get("board_turnover_ratio"),
        "zt_post_seal_turnover_wan": zt_derived.get("post_seal_turnover_amount"),
        "zt_seal_to_turnover": zt_derived.get("seal_to_turnover"),
        "zt_seal_to_float_pct": zt_derived.get("seal_to_float_pct"),
        "zt_open_times": int(zt_info.get("zt_open_times") or 0),
        "zt_first_seal_hhmm": zt_info.get("zt_first_seal_hhmm") or "",
        "zt_seal_style": zt_seal_style,
        "zt_quality_tag": zt_qtag,
        "trigger_type": trigger_type,
        "trigger_label": trigger_label,
        "trigger_high_pct": trigger_high_pct,
        "trigger_close_pct": trigger_close_pct,
        "ref_only": ref_only,
        "sector_surge_3d": sector_surge_3d,
        "wave_num": wave_num,
        "runup_60d": runup_60d,
        "trf_20d": trf_20d,
        "crash_rebound": crash_rebound,
        "wave2_seq_tag": wave2_seq_tag,
        "wave_tag": wave_tag,
        "wave_level": wave_level,
        "high_risk_pos": high_risk_pos,
        "price_cap_tag": price_cap_tag,
        "price_cap_level": price_cap_level,
        "price_cap_delta": price_cap_delta,
        "price_cap_block_s": price_cap_block_s,
        "is_repeat_signal": is_repeat_signal,
        "stale_tag": stale_tag,
        "s_blocked_v34": s_blocked_v34,
        "burst_tag": burst["burst_tag"],
        "burst_level": burst["burst_level"],
        "burst_tip": burst["burst_tip"],
        "ma5_trend_tag": ma5_tr["ma5_trend_tag"],
        "ma5_trend_level": ma5_tr["ma5_trend_level"],
        "ma5_trend_tip": ma5_tr["ma5_trend_tip"],
        "is_ma5_hover": ma5_tr["is_ma5_hover"],
        "low_vs_ma5_pct": ma5_tr["low_vs_ma5_pct"],
        "close_vs_ma5_pct": ma5_tr["close_vs_ma5_pct"],
        "micro_tag": "",
        "micro_level": "neutral",
        "top10_vol_bias": None,
        "peak_3m_ret": None,
        "peak_3m_time": "",
        "fishing_line": False,
    }


def scan_normal_candidates(
    conn: sqlite3.Connection,
    target_date: str,
    cfg: Optional[Dict[str, Any]] = None,
    use_live_quotes: bool = False,
    pit_mv_override: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """Scan all stocks hitting limit-up / >=9% surge / broken board within `zt_lookback_days` for Normal pullback subtypes."""
    t0 = time.time()
    c = cfg or get_normal_config(conn)
    lookback = int(c["zt_lookback_days"])
    cal_dates = _get_trading_dates_up_to(conn, target_date, limit=max(lookback + 6, 14))
    if not cal_dates:
        return {"trade_date": target_date, "candidate_count": 0, "matches": [], "live_quotes": {}, "vol_progress_ratio": 1.0, "elapsed_ms": 0}
    if target_date not in cal_dates:
        cal_dates.append(target_date)
    zt_dates = cal_dates[-lookback:]

    zt_map, _sector_surge_map = build_trigger_candidate_pool(
        conn,
        zt_dates=zt_dates,
        target_date=target_date,
        exclude_st=bool(c.get("exclude_st", True)),
        exclude_star_bse=bool(c.get("exclude_star_bse", True)),
        include_surge_broken=bool(c.get("include_surge_broken", True)),
        surge_10cm_min_pct=float(c.get("surge_10cm_min_pct", 9.0)),
        surge_20cm_min_pct=float(c.get("surge_20cm_min_pct", 17.0)),
    )
    if not zt_map:
        return {"trade_date": target_date, "candidate_count": 0, "matches": [], "live_quotes": {}, "vol_progress_ratio": 1.0, "sector_ignition": [], "elapsed_ms": 0}

    codes = list(zt_map.keys())
    c_ph = ",".join("?" for _ in codes)

    b_ph = ",".join("?" for _ in cal_dates)
    by_code: Dict[str, List[Dict[str, Any]]] = {}
    for b in conn.execute(
        f"""
        SELECT ts_code, trade_date, open, high, low, close, pre_close, pct_chg, vol, amount
        FROM daily_bars
        WHERE trade_date IN ({b_ph}) AND ts_code IN ({c_ph})
        ORDER BY ts_code, trade_date ASC
        """,
        [*cal_dates, *codes],
    ).fetchall():
        by_code.setdefault(b["ts_code"], []).append(dict(b))

    live_quote_map: Dict[str, Dict[str, Any]] = {}
    vol_progress = 1.0
    if use_live_quotes:
        vol_progress = _estimate_volume_progress_ratio()
        if vol_progress <= 0:
            vol_progress = 1.0
        snap = fetch_tencent_batch(codes)
        for q in snap.get("quotes") or []:
            if not q.get("price") or not q.get("vol"):
                continue
            q_date = q.get("quote_date") or target_date
            if q_date != target_date:
                continue
            live_quote_map[q["ts_code"]] = q
            live_bar = {
                "ts_code": q["ts_code"],
                "trade_date": target_date,
                "open": q["open"] or q["price"],
                "high": q["high"] or max(q["open"] or q["price"], q["price"]),
                "low": q["low"] or min(q["open"] or q["price"], q["price"]),
                "close": q["price"],
                "pre_close": q["pre_close"] or q["open"] or q["price"],
                "pct_chg": q["pct_chg"],
                "vol": q["vol"],
                "amount": (q.get("amount_wan") or 0.0) * 1e4,
            }
            blist = by_code.setdefault(q["ts_code"], [])
            if blist and blist[-1]["trade_date"] == target_date:
                blist[-1] = live_bar
            else:
                blist.append(live_bar)

    hot_themes = _get_hot_themes_3d(conn, target_date)
    top3_inds = get_top3_hot_industries_3d(conn, target_date)
    regime_info = get_point_in_time_market_regime(conn, target_date, use_live_quotes=use_live_quotes)
    pit_mv_map = pit_mv_override if pit_mv_override is not None else resolve_pit_circ_mv_map(conn, codes, target_date)
    min_mv_yi = float(c.get("min_circ_mv_yi", 30.0))
    wave_map = compute_wave_position_batch(
        conn,
        codes,
        target_date,
        last_zt_map={tc: z.get("last_zt_date", "") for tc, z in zt_map.items()},
        live_quote_map=live_quote_map if use_live_quotes else None,
    )
    matches: List[Dict[str, Any]] = []
    filtered_small_cap_cnt = 0
    for code, zinfo in zt_map.items():
        blist = by_code.get(code)
        if not blist:
            continue
        lq_mv = float((live_quote_map.get(code) or {}).get("circ_mv") or 0.0) if use_live_quotes else 0.0
        eff_mv = lq_mv if lq_mv > 0 else float(pit_mv_map.get(code) or zinfo.get("circ_mv") or 0.0)
        if eff_mv > 0:
            zinfo["circ_mv"] = round(eff_mv, 2)
        if min_mv_yi > 0 and 0 < eff_mv < min_mv_yi:
            filtered_small_cap_cnt += 1
            continue
        is_live_b = bool(use_live_quotes and code in live_quote_map)
        m = evaluate_normal_candidate(
            blist,
            zinfo,
            c,
            target_date=target_date,
            hot_themes=hot_themes,
            vol_progress_ratio=vol_progress if is_live_b else 1.0,
            is_live_bar=is_live_b,
            top3_industries=top3_inds,
            market_regime=regime_info,
            wave_info=wave_map.get(code),
        )
        if m:
            matches.append(m)

    # V3.2 1-min intraday microstructure badges (matched stocks only; light -4 penalty for fishing-line only)
    if matches:
        micro_map = compute_intraday_micro_batch(
            [m["ts_code"] for m in matches],
            target_date=target_date,
            use_live=use_live_quotes,
        )
        for m in matches:
            mi = micro_map.get(m["ts_code"])
            if not mi:
                continue
            m["micro_tag"] = mi["micro_tag"]
            m["micro_level"] = mi["micro_level"]
            m["top10_vol_bias"] = mi["top10_vol_bias"]
            m["peak_3m_ret"] = mi["peak_3m_ret"]
            m["peak_3m_time"] = mi["peak_3m_time"]
            m["fishing_line"] = mi["fishing_line"]
            mdelta = float(mi.get("micro_delta") or 0.0)
            if mdelta != 0.0:
                new_sc = round(max(10.0, min(99.0, float(m["pattern_score"]) + mdelta)), 1)
                m["pattern_score"] = new_sc
                m["pattern_grade"] = (
                    "S"
                    if (
                        new_sc >= 72.0
                        and m["board_type"] == "main"
                        and not m.get("ref_only")
                        and not m.get("s_blocked_v34")
                        and not m.get("fishing_line")
                    )
                    else ("A" if new_sc >= 56.0 else "B")
                )

    matches.sort(key=lambda x: (-x["pattern_score"], x["subtype_code"], x["shrink_ratio"]))
    sector_ignition = detect_sector_ignition_signals(conn, target_date, matches, top3_industries=top3_inds, days=3, limit=8)
    return {
        "trade_date": target_date,
        "candidate_count": len(codes),
        "filtered_small_cap_count": filtered_small_cap_cnt,
        "matches": matches,
        "live_quotes": live_quote_map,
        "vol_progress_ratio": round(vol_progress, 3),
        "market_regime": regime_info,
        "top3_industries": sorted(top3_inds),
        "sector_ignition": sector_ignition,
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }


def _build_normal_meta(m: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "subtype_code": m["subtype_code"],
        "subtype_label": m["subtype_label"],
        "subtype_short": m["subtype_short"],
        "matched_subtypes": m["matched_subtypes"],
        "pos_tag": m["pos_tag"],
        "hold_zt_open": m["hold_zt_open"],
        "dist_zt_open_pct": m["dist_zt_open_pct"],
        "theme_resonance": m["theme_resonance"],
        "days_since_zt": m["days_since_zt"],
        "days_after_peak": m["days_after_peak"],
        "zt_count_window": m["zt_count_window"],
        "max_lb_window": m["max_lb_window"],
        "bounce_days": m["bounce_days"],
        "amp_pct": m["amp_pct"],
        "upper_shadow_pct": m["upper_shadow_pct"],
        "lower_shadow_pct": m["lower_shadow_pct"],
        "today_vol_raw": m["today_vol_raw"],
        "today_vol_eff": m["today_vol_eff"],
        "is_projected_vol": m["is_projected_vol"],
        "raw_shrink_pct": m["raw_shrink_pct"],
        "amount_yi": m["amount_yi"],
        "reason": m["reason"],
        "concepts": m["concepts"],
        "vol_sparkline": m["vol_sparkline"],
        "circ_mv": m["circ_mv"],
        "ma5": m["ma5"],
        "ma10": m["ma10"],
        "zt_seal_amount": m.get("zt_seal_amount"),
        "zt_max_seal_amount": m.get("zt_max_seal_amount"),
        "zt_seal_retain_pct": m.get("zt_seal_retain_pct"),
        "zt_turnover_wan": m.get("zt_turnover_wan"),
        "zt_turnover_yi": m.get("zt_turnover_yi"),
        "zt_board_turnover_wan": m.get("zt_board_turnover_wan"),
        "zt_board_turnover_yi": m.get("zt_board_turnover_yi"),
        "zt_board_turnover_pct": m.get("zt_board_turnover_pct"),
        "zt_post_seal_turnover_wan": m.get("zt_post_seal_turnover_wan"),
        "zt_seal_to_turnover": m.get("zt_seal_to_turnover"),
        "zt_seal_to_float_pct": m.get("zt_seal_to_float_pct"),
        "zt_open_times": m.get("zt_open_times"),
        "zt_first_seal_hhmm": m.get("zt_first_seal_hhmm"),
        "zt_seal_style": m.get("zt_seal_style"),
        "zt_quality_tag": m.get("zt_quality_tag"),
        "trigger_type": m.get("trigger_type", "zt"),
        "trigger_label": m.get("trigger_label", "涨停"),
        "trigger_high_pct": m.get("trigger_high_pct"),
        "trigger_close_pct": m.get("trigger_close_pct"),
        "ref_only": bool(m.get("ref_only", m.get("board_type") != "main")),
        "sector_surge_3d": m.get("sector_surge_3d", 0),
        "wave_num": m.get("wave_num"),
        "runup_60d": m.get("runup_60d"),
        "wave_tag": m.get("wave_tag"),
        "wave_level": m.get("wave_level"),
        "high_risk_pos": m.get("high_risk_pos"),
        "price_cap_tag": m.get("price_cap_tag", ""),
        "price_cap_level": m.get("price_cap_level", "neutral"),
        "price_cap_delta": m.get("price_cap_delta", 0.0),
        "price_cap_block_s": m.get("price_cap_block_s", False),
        "is_repeat_signal": m.get("is_repeat_signal", False),
        "stale_tag": m.get("stale_tag", ""),
        "burst_tag": m.get("burst_tag", ""),
        "burst_level": m.get("burst_level", ""),
        "burst_tip": m.get("burst_tip", ""),
        "ma5_trend_tag": m.get("ma5_trend_tag", ""),
        "ma5_trend_level": m.get("ma5_trend_level", ""),
        "ma5_trend_tip": m.get("ma5_trend_tip", ""),
        "is_ma5_hover": bool(m.get("is_ma5_hover", False)),
        "low_vs_ma5_pct": m.get("low_vs_ma5_pct"),
        "close_vs_ma5_pct": m.get("close_vs_ma5_pct"),
        "micro_tag": m.get("micro_tag"),
        "micro_level": m.get("micro_level"),
        "top10_vol_bias": m.get("top10_vol_bias"),
        "peak_3m_ret": m.get("peak_3m_ret"),
        "peak_3m_time": m.get("peak_3m_time"),
        "fishing_line": m.get("fishing_line"),
    }


def persist_normal_scan(
    conn: sqlite3.Connection,
    scan_res: Dict[str, Any],
    is_live_session: bool = False,
) -> Dict[str, int]:
    """Persist today's Normal scan into `special_pool_entries` (`pool_type='normal'`, `pattern_id='zt_shrink_normal'`)."""
    td = scan_res["trade_date"]
    matches = scan_res.get("matches") or []
    live_quotes = scan_res.get("live_quotes") or {}
    matched_codes = {m["ts_code"] for m in matches}

    existing_rows = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            "SELECT * FROM special_pool_entries WHERE pool_type = 'normal' AND pattern_id = ?",
            (PATTERN_ID,),
        ).fetchall()
    }

    added_cnt = 0
    for m in matches:
        code = m["ts_code"]
        ex = existing_rows.get(code)
        if ex and ex["status"] == "muted" and ex["latest_special_date"] == td:
            continue
        meta_payload = _build_normal_meta(m)
        if not ex or ex["latest_special_date"] != td:
            added_cnt += 1
            if m["pattern_grade"] in ("S", "A"):
                _log_normal_audit(
                    conn,
                    td,
                    "enter_normal",
                    code,
                    m["name"],
                    f"命中{m['pattern_grade']}级 {m['subtype_label']} (缩量{m['shrink_pct']}%, {m['pos_tag']})",
                    {"score": m["pattern_score"], "subtype": m["subtype_code"], "shrink_pct": m["shrink_pct"]},
                )
        conn.execute(
            """
            INSERT INTO special_pool_entries (
                pool_type, pattern_id, ts_code, name, industry, board_type,
                first_special_date, latest_special_date, last_zt_date, peak_vol_date,
                trigger_close, trigger_low, trigger_pct_chg, trigger_body_pct,
                trigger_shrink_ratio, hit_count, pattern_grade, pattern_score,
                status, removed_date, remove_reason, meta_json, updated_at
            ) VALUES (
                'normal', ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, 1, ?, ?,
                'active', '', '', ?, CURRENT_TIMESTAMP
            )
            ON CONFLICT(pool_type, pattern_id, ts_code) DO UPDATE SET
                name = excluded.name,
                industry = excluded.industry,
                board_type = excluded.board_type,
                latest_special_date = excluded.latest_special_date,
                last_zt_date = excluded.last_zt_date,
                peak_vol_date = excluded.peak_vol_date,
                trigger_close = excluded.trigger_close,
                trigger_low = excluded.trigger_low,
                trigger_pct_chg = excluded.trigger_pct_chg,
                trigger_body_pct = excluded.trigger_body_pct,
                trigger_shrink_ratio = excluded.trigger_shrink_ratio,
                pattern_grade = excluded.pattern_grade,
                pattern_score = excluded.pattern_score,
                status = CASE WHEN special_pool_entries.status = 'muted' AND special_pool_entries.latest_special_date = excluded.latest_special_date THEN 'muted' ELSE 'active' END,
                meta_json = excluded.meta_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                PATTERN_ID,
                code,
                m["name"],
                m["industry"],
                m["board_type"],
                td,
                td,
                m["last_zt_date"],
                m["peak_vol_date"],
                m["close"],
                m["low"],
                m["pct_chg"],
                m["body_pct"],
                m["shrink_ratio"],
                m["pattern_grade"],
                m["pattern_score"],
                json.dumps(meta_payload, ensure_ascii=False),
            ),
        )

    detached_cnt = 0
    for code, ex in existing_rows.items():
        if code in matched_codes:
            continue
        if ex["latest_special_date"] != td:
            conn.execute("DELETE FROM special_pool_entries WHERE id = ?", (ex["id"],))
            continue
        if ex["status"] == "muted":
            continue
        if is_live_session:
            lq = live_quotes.get(code)
            cur_pct = lq.get("pct_chg") if lq else None
            trig_pct = ex.get("trigger_pct_chg") or 0.0
            if cur_pct is not None and (cur_pct >= trig_pct + 2.0 or cur_pct >= 4.0):
                new_st = "detached_up"
                reason = f"盘中放量反包拉升 (现{cur_pct:+.2f}%)"
            else:
                new_st = "detached_down"
                reason = f"盘中波动脱离 ({cur_pct:+.2f}%)" if cur_pct is not None else "盘中不再满足回调形态"
            conn.execute(
                "UPDATE special_pool_entries SET status = ?, remove_reason = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_st, reason, ex["id"]),
            )
            detached_cnt += 1
        else:
            conn.execute("DELETE FROM special_pool_entries WHERE id = ?", (ex["id"],))

    return {"active": len(matches), "newly_added": added_cnt, "detached": detached_cnt}


def clean_ssn_pool(conn: sqlite3.Connection, ref_date: str, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    """
    Inspect all active/breakout SSN entries as of `ref_date`:
      1. Mark `breakout` & refresh `last_zt_date` if stock hit a NEW limit-up after entering SSN
      2. Remove if `days_tracked > ssn_expire_track_days` (default 5 trading days) OR `days_since_zt > ssn_expire_zt_days` (default 10)
      3. Remove if post-entry bar broke below `trigger_low` with drop <= `ssn_breakdown_pct`
    """
    c = cfg or get_normal_config(conn)
    max_track = int(c["ssn_expire_track_days"])
    max_zt_days = int(c["ssn_expire_zt_days"])
    remove_brk = bool(c.get("ssn_remove_on_breakdown", True))
    brk_pct = float(c.get("ssn_breakdown_pct", -5.0))

    rows = conn.execute(
        """
        SELECT * FROM special_pool_entries
        WHERE pool_type = 'ssn' AND pattern_id = ? AND status IN ('active', 'breakout')
        """,
        (PATTERN_ID,),
    ).fetchall()
    if not rows:
        return {"checked": 0, "expired": 0, "breakdown": 0, "breakout": 0}

    expired_cnt = 0
    breakdown_cnt = 0
    breakout_cnt = 0

    for r in rows:
        code = r["ts_code"]
        last_zt = r["last_zt_date"]
        latest_norm_date = r["latest_special_date"]
        trig_low = r["trigger_low"]

        new_zt = conn.execute(
            """
            SELECT MAX(trade_date) AS max_d
            FROM limit_up_records
            WHERE ts_code = ? AND trade_date > ? AND trade_date <= ? AND is_st = 0
            """,
            (code, latest_norm_date, ref_date),
        ).fetchone()
        if new_zt and new_zt["max_d"]:
            nz = str(new_zt["max_d"])
            if nz > last_zt:
                last_zt = nz
                conn.execute(
                    "UPDATE special_pool_entries SET last_zt_date = ?, latest_special_date = ?, status = 'breakout', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (last_zt, nz, r["id"]),
                )
                latest_norm_date = nz
                if r["status"] != "breakout":
                    breakout_cnt += 1
                    _log_normal_audit(
                        conn,
                        nz,
                        "breakout_ssn",
                        code,
                        r["name"],
                        f"SSN 跟踪期间反包涨停爆发 ({nz})！已自动刷新跟踪窗口",
                    )

        days_tracked = _count_trading_days_between(conn, latest_norm_date, ref_date)
        days_since_zt = _count_trading_days_between(conn, last_zt, ref_date)
        if days_tracked > max_track or days_since_zt > max_zt_days:
            reason = (
                f"入 SSN 跟踪已满 {days_tracked} 交易日未爆发 (超{max_track}日自动剔除)"
                if days_tracked > max_track
                else f"距末涨停({last_zt})已过 {days_since_zt} 交易日 (超{max_zt_days}日自动剔除)"
            )
            conn.execute(
                """
                UPDATE special_pool_entries
                SET status = 'removed', removed_date = ?, remove_reason = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (ref_date, reason, r["id"]),
            )
            _log_normal_audit(conn, ref_date, "remove_ssn_expired", code, r["name"], reason)
            expired_cnt += 1
            continue

        if remove_brk and trig_low and trig_low > 0 and r["status"] != "breakout":
            bad_bar = conn.execute(
                """
                SELECT trade_date, close, pct_chg
                FROM daily_bars
                WHERE ts_code = ? AND trade_date > ? AND trade_date <= ?
                  AND close < ? AND pct_chg <= ?
                ORDER BY trade_date DESC LIMIT 1
                """,
                (code, latest_norm_date, ref_date, trig_low * 0.992, brk_pct),
            ).fetchone()
            if bad_bar:
                reason = f"{bad_bar['trade_date']} 破位大阴({bad_bar['pct_chg']:.1f}%)跌破回调低点({trig_low:.2f})"
                conn.execute(
                    """
                    UPDATE special_pool_entries
                    SET status = 'removed', removed_date = ?, remove_reason = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (ref_date, reason, r["id"]),
                )
                _log_normal_audit(conn, ref_date, "remove_ssn_breakdown", code, r["name"], reason)
                breakdown_cnt += 1

    return {
        "checked": len(rows),
        "expired": expired_cnt,
        "breakdown": breakdown_cnt,
        "breakout": breakout_cnt,
    }


def _grade_qualifies_for_ssn(grade: str, min_grade: str) -> bool:
    g = (grade or "B").upper()
    m = (min_grade or "S").upper()
    if m == "ALL":
        return True
    if m == "A":
        return g in ("S", "A")
    return g == "S"


def rollover_normal_to_ssn(
    conn: sqlite3.Connection,
    today_iso: str,
    cfg: Optional[Dict[str, Any]] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Morning 09:15 atomic rollover:
      - Moves prior-day qualifying Normal stocks (default S-grade) into SSN
      - Clears stale prior-day Normal rows
      - Cleans expired / broken-down SSN entries
    """
    c = cfg or get_normal_config(conn)
    row_lr = conn.execute("SELECT value FROM app_settings WHERE key = ?", (ROLLOVER_SETTING_KEY,)).fetchone()
    last_roll = row_lr["value"] if row_lr else ""
    if not force and last_roll >= today_iso:
        return {"skipped": True, "moved": 0, "last_rollover_date": last_roll}

    min_grade = str(c.get("ssn_auto_min_grade") or "S").upper()
    norm_rows = conn.execute(
        """
        SELECT * FROM special_pool_entries
        WHERE pool_type = 'normal' AND pattern_id = ?
          AND status = 'active'
          AND latest_special_date < ?
        """,
        (PATTERN_ID, today_iso),
    ).fetchall()

    moved = 0
    for r in norm_rows:
        if (r["board_type"] or "main") != "main":
            continue
        if not _grade_qualifies_for_ssn(r["pattern_grade"], min_grade):
            continue
        code = r["ts_code"]
        ex_ssn = conn.execute(
            "SELECT * FROM special_pool_entries WHERE pool_type = 'ssn' AND pattern_id = ? AND ts_code = ?",
            (PATTERN_ID, code),
        ).fetchone()
        if ex_ssn:
            new_hits = (int(ex_ssn["hit_count"] or 1) + 1) if ex_ssn["status"] != "removed" else 1
            first_d = ex_ssn["first_special_date"] if ex_ssn["status"] != "removed" else r["first_special_date"]
            conn.execute(
                """
                UPDATE special_pool_entries
                SET name = ?, industry = ?, board_type = ?,
                    first_special_date = ?, latest_special_date = ?, entered_ssp_date = ?,
                    last_zt_date = ?, peak_vol_date = ?,
                    trigger_close = ?, trigger_low = ?, trigger_pct_chg = ?,
                    trigger_body_pct = ?, trigger_shrink_ratio = ?,
                    hit_count = ?, pattern_grade = ?, pattern_score = ?,
                    status = 'active', removed_date = '', remove_reason = '',
                    meta_json = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (
                    r["name"],
                    r["industry"],
                    r["board_type"],
                    first_d,
                    r["latest_special_date"],
                    today_iso,
                    r["last_zt_date"],
                    r["peak_vol_date"],
                    r["trigger_close"],
                    r["trigger_low"],
                    r["trigger_pct_chg"],
                    r["trigger_body_pct"],
                    r["trigger_shrink_ratio"],
                    new_hits,
                    r["pattern_grade"],
                    r["pattern_score"],
                    r["meta_json"],
                    ex_ssn["id"],
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO special_pool_entries (
                    pool_type, pattern_id, ts_code, name, industry, board_type,
                    first_special_date, latest_special_date, entered_ssp_date,
                    last_zt_date, peak_vol_date, trigger_close, trigger_low,
                    trigger_pct_chg, trigger_body_pct, trigger_shrink_ratio,
                    hit_count, pattern_grade, pattern_score, status, meta_json, updated_at
                ) VALUES (
                    'ssn', ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?,
                    1, ?, ?, 'active', ?, CURRENT_TIMESTAMP
                )
                """,
                (
                    PATTERN_ID,
                    code,
                    r["name"],
                    r["industry"],
                    r["board_type"],
                    r["first_special_date"],
                    r["latest_special_date"],
                    today_iso,
                    r["last_zt_date"],
                    r["peak_vol_date"],
                    r["trigger_close"],
                    r["trigger_low"],
                    r["trigger_pct_chg"],
                    r["trigger_body_pct"],
                    r["trigger_shrink_ratio"],
                    r["pattern_grade"],
                    r["pattern_score"],
                    r["meta_json"],
                ),
            )
        _log_normal_audit(
            conn,
            today_iso,
            "move_to_ssn",
            code,
            r["name"],
            f"早盘自动由 Normal({r['latest_special_date']} {r['pattern_grade']}级) 迁入 SSN 追踪池",
        )
        moved += 1

    conn.execute(
        "DELETE FROM special_pool_entries WHERE pool_type = 'normal' AND pattern_id = ? AND latest_special_date < ?",
        (PATTERN_ID, today_iso),
    )

    cleanup = clean_ssn_pool(conn, today_iso, c)
    conn.execute(
        """
        INSERT INTO app_settings (key, value, updated_at)
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
        """,
        (ROLLOVER_SETTING_KEY, today_iso),
    )
    sync_normal_watchlist_groups(conn, today_iso)
    return {"skipped": False, "moved": moved, "cleanup": cleanup, "rollover_date": today_iso}


def sync_normal_watchlist_groups(conn: sqlite3.Connection, ref_date: str) -> Dict[str, int]:
    """Keep pinned `🌿 Normal (缩量回调)` and `🧭 SSN (回调追踪池)` watchlist groups synced."""
    from backend.core.automation import _upsert_auto_group

    cfg = get_normal_config(conn)
    win = get_normal_window_status(conn, cfg)

    norm_items: List[Dict[str, Any]] = []
    for r in conn.execute(
        """
        SELECT ts_code, latest_special_date, trigger_close, trigger_shrink_ratio, pattern_grade, meta_json
        FROM special_pool_entries
        WHERE pool_type = 'normal' AND pattern_id = ? AND status = 'active'
          AND pattern_grade IN ('S', 'A')
        ORDER BY pattern_score DESC
        """,
        (PATTERN_ID,),
    ).fetchall():
        meta = {}
        try:
            meta = json.loads(r["meta_json"] or "{}")
        except Exception:
            pass
        sub_short = meta.get("subtype_short") or meta.get("subtype_code") or "回调"
        norm_items.append(
            {
                "ts_code": r["ts_code"],
                "added_date": r["latest_special_date"],
                "added_price": r["trigger_close"],
                "tag": f"{r['pattern_grade']}·{sub_short}",
                "remark": f"缩量{round((r['trigger_shrink_ratio'] or 0)*100)}% {meta.get('pos_tag', '')} {meta.get('reason', '')}".strip(),
            }
        )

    ssn_items: List[Dict[str, Any]] = []
    for r in conn.execute(
        """
        SELECT ts_code, latest_special_date, last_zt_date, trigger_close, trigger_shrink_ratio, hit_count, pattern_grade, status, meta_json
        FROM special_pool_entries
        WHERE pool_type = 'ssn' AND pattern_id = ? AND status IN ('active', 'breakout')
        ORDER BY (status = 'breakout') DESC, latest_special_date DESC, pattern_score DESC
        """,
        (PATTERN_ID,),
    ).fetchall():
        meta = {}
        try:
            meta = json.loads(r["meta_json"] or "{}")
        except Exception:
            pass
        sub_short = meta.get("subtype_short") or "回调"
        tag = "🎉已涨停爆发" if r["status"] == "breakout" else f"{r['pattern_grade']}·{sub_short}"
        ssn_items.append(
            {
                "ts_code": r["ts_code"],
                "added_date": r["latest_special_date"],
                "added_price": r["trigger_close"],
                "tag": tag,
                "remark": f"末涨停{r['last_zt_date'][5:]} · 缩{round((r['trigger_shrink_ratio'] or 0)*100)}% · {meta.get('reason', '')}".strip(),
            }
        )

    norm_cnt = _upsert_auto_group(
        conn,
        name="🌿 Normal (缩量回调)",
        group_type="normal_live",
        color="#10B981",
        ref_date=win["active_date"],
        sort_order=3,
        items=norm_items,
        meta={
            "pool": "normal",
            "phase_label": win["phase_label"],
            "desc": "全天开放：近7日低位1-2板涨停+缩量回调(N1首阴/N2探底假阴/N3回踩均线/N4横盘企稳)，同步S+A级精选",
        },
    )
    ssn_cnt = _upsert_auto_group(
        conn,
        name="🧭 SSN (回调追踪池)",
        group_type="normal_ssn",
        color="#3B82F6",
        ref_date=ref_date,
        sort_order=4,
        items=ssn_items,
        meta={
            "pool": "ssn",
            "desc": "早盘自动承接昨日Normal S级标的（支持手动移入），跟踪超5交易日无新涨停或破位自动淘汰",
        },
    )
    return {"normal": norm_cnt, "ssn": ssn_cnt}


def _bootstrap_initial_normal_pools_if_empty(conn: sqlite3.Connection, cfg: Dict[str, Any], win: Dict[str, Any]) -> None:
    """Seed SSN from prior 3 trading days' S-grade Normal matches + active_date Normal pool on first launch."""
    seeded = conn.execute("SELECT value FROM app_settings WHERE key = ?", (SEEDED_SETTING_KEY,)).fetchone()
    if seeded and seeded["value"] == "1":
        return

    existing_cnt = conn.execute(
        "SELECT COUNT(*) FROM special_pool_entries WHERE pattern_id = ?", (PATTERN_ID,)
    ).fetchone()[0]
    if existing_cnt > 0:
        conn.execute(
            "INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES (?, '1', CURRENT_TIMESTAMP)",
            (SEEDED_SETTING_KEY,),
        )
        return

    active_d = win["active_date"]
    recent_dates = _get_trading_dates_up_to(conn, active_d, limit=4)
    prior_dates = [d for d in recent_dates if d < active_d][-3:]
    min_grade = str(cfg.get("ssn_auto_min_grade") or "S").upper()

    for pd in prior_dates:
        scan = scan_normal_candidates(conn, pd, cfg, use_live_quotes=False)
        for m in scan["matches"]:
            if not _grade_qualifies_for_ssn(m["pattern_grade"], min_grade):
                continue
            meta_payload = _build_normal_meta(m)
            conn.execute(
                """
                INSERT INTO special_pool_entries (
                    pool_type, pattern_id, ts_code, name, industry, board_type,
                    first_special_date, latest_special_date, entered_ssp_date,
                    last_zt_date, peak_vol_date, trigger_close, trigger_low,
                    trigger_pct_chg, trigger_body_pct, trigger_shrink_ratio,
                    hit_count, pattern_grade, pattern_score, status, meta_json, updated_at
                ) VALUES (
                    'ssn', ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?,
                    1, ?, ?, 'active', ?, CURRENT_TIMESTAMP
                )
                ON CONFLICT(pool_type, pattern_id, ts_code) DO UPDATE SET
                    latest_special_date = excluded.latest_special_date,
                    last_zt_date = excluded.last_zt_date,
                    trigger_close = excluded.trigger_close,
                    trigger_low = excluded.trigger_low,
                    trigger_body_pct = excluded.trigger_body_pct,
                    trigger_shrink_ratio = excluded.trigger_shrink_ratio,
                    hit_count = special_pool_entries.hit_count + 1,
                    pattern_grade = excluded.pattern_grade,
                    pattern_score = excluded.pattern_score,
                    meta_json = excluded.meta_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    PATTERN_ID,
                    m["ts_code"],
                    m["name"],
                    m["industry"],
                    m["board_type"],
                    pd,
                    pd,
                    active_d,
                    m["last_zt_date"],
                    m["peak_vol_date"],
                    m["close"],
                    m["low"],
                    m["pct_chg"],
                    m["body_pct"],
                    m["shrink_ratio"],
                    m["pattern_grade"],
                    m["pattern_score"],
                    json.dumps(meta_payload, ensure_ascii=False),
                ),
            )
    clean_ssn_pool(conn, active_d, cfg)

    bar_cnt = conn.execute("SELECT COUNT(*) FROM daily_bars WHERE trade_date=?", (active_d,)).fetchone()[0]
    use_live = win["is_live_scan"] or (active_d == win["today"] and bar_cnt < 3000)
    norm_scan = scan_normal_candidates(conn, active_d, cfg, use_live_quotes=use_live)
    persist_normal_scan(conn, norm_scan, is_live_session=win["is_live_scan"])

    conn.execute(
        "INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES (?, '1', CURRENT_TIMESTAMP)",
        (SEEDED_SETTING_KEY,),
    )
    sync_normal_watchlist_groups(conn, active_d)


def _hydrate_zt_quality(conn: sqlite3.Connection, items: List[Dict[str, Any]]) -> None:
    pair_keys = list({(x["ts_code"], x["last_zt_date"]) for x in items if x.get("ts_code") and x.get("last_zt_date")})
    if not pair_keys:
        return
    z_codes = list({c for c, _ in pair_keys})
    z_dates = list({d for _, d in pair_keys})
    c_ph = ",".join("?" for _ in z_codes)
    d_ph = ",".join("?" for _ in z_dates)
    zt_lookup: Dict[Tuple[str, str], dict] = {}
    for zr in conn.execute(
        f"""
        SELECT r.ts_code, r.trade_date, r.seal_amount, r.lu_limit_order,
               COALESCE(NULLIF(r.turnover_amount, 0), ROUND(b.amount / 10000.0, 2)) AS turnover_amount,
               r.board_turnover_amount, r.post_seal_turnover_amount,
               r.free_float, r.circ_mv, r.open_times, r.first_seal_time, r.seal_style
        FROM limit_up_records r
        LEFT JOIN daily_bars b ON r.ts_code = b.ts_code AND r.trade_date = b.trade_date
        WHERE r.ts_code IN ({c_ph}) AND r.trade_date IN ({d_ph})
        """,
        [*z_codes, *z_dates],
    ).fetchall():
        zt_lookup[(zr["ts_code"], zr["trade_date"])] = dict(zr)

    for item in items:
        zr = zt_lookup.get((item.get("ts_code", ""), item.get("last_zt_date", "")))
        if not zr:
            continue
        dm = compute_zt_derived_metrics(
            seal_amount=zr.get("seal_amount"),
            max_seal_amount=zr.get("lu_limit_order"),
            turnover_amount=zr.get("turnover_amount"),
            board_turnover_amount=zr.get("board_turnover_amount"),
            post_seal_turnover_amount=zr.get("post_seal_turnover_amount"),
            circ_mv=zr.get("circ_mv") or item.get("circ_mv"),
            free_float=zr.get("free_float"),
            open_times=int(zr.get("open_times") or 0),
            seal_style=str(zr.get("seal_style") or ""),
        )
        t_wan = zr.get("turnover_amount")
        b_wan = dm.get("board_turnover_amount")
        item["zt_seal_amount"] = zr.get("seal_amount")
        item["zt_max_seal_amount"] = dm.get("lu_limit_order")
        item["zt_seal_retain_pct"] = dm.get("seal_retain_ratio")
        item["zt_turnover_wan"] = t_wan
        item["zt_turnover_yi"] = round(float(t_wan) / 1e4, 2) if t_wan else None
        item["zt_board_turnover_wan"] = b_wan
        item["zt_board_turnover_yi"] = round(float(b_wan) / 1e4, 2) if b_wan else None
        item["zt_board_turnover_pct"] = dm.get("board_turnover_ratio")
        item["zt_post_seal_turnover_wan"] = dm.get("post_seal_turnover_amount")
        item["zt_seal_to_turnover"] = dm.get("seal_to_turnover")
        item["zt_seal_to_float_pct"] = dm.get("seal_to_float_pct")
        item["zt_open_times"] = int(zr.get("open_times") or 0)
        item["zt_first_seal_hhmm"] = (zr.get("first_seal_time") or "").split(" ")[-1][:5]
        item["zt_seal_style"] = zr.get("seal_style") or ""
        item["zt_quality_tag"] = dm.get("zt_quality_tag") or ""


def get_normal_dashboard_state(
    conn: sqlite3.Connection,
    trade_date: Optional[str] = None,
    force_scan: bool = False,
) -> Dict[str, Any]:
    """Unified API payload for Normal (all-day shrinking pullback) & SSN tracking pool."""
    cfg = get_normal_config(conn)
    win = get_normal_window_status(conn, cfg)
    _bootstrap_initial_normal_pools_if_empty(conn, cfg, win)

    if win["is_trading_day"] and datetime.datetime.now().strftime("%H:%M") >= win["rollover_time"]:
        rollover_normal_to_ssn(conn, win["today"], cfg, force=False)

    is_historical_view = bool(trade_date and trade_date < win["active_date"])
    target_date = trade_date if is_historical_view else win["active_date"]

    scan_meta = {"candidate_count": 0, "elapsed_ms": 0.0, "vol_progress_ratio": win["vol_progress_ratio"]}
    normal_items: List[Dict[str, Any]] = []
    detached_items: List[Dict[str, Any]] = []

    if is_historical_view:
        scan = scan_normal_candidates(conn, target_date, cfg, use_live_quotes=False)
        scan_meta["candidate_count"] = scan["candidate_count"]
        scan_meta["elapsed_ms"] = scan["elapsed_ms"]
        normal_items = scan["matches"]
    else:
        need_scan = force_scan or win["is_live_scan"]
        if not need_scan:
            cur_rows = conn.execute(
                "SELECT meta_json FROM special_pool_entries WHERE pool_type='normal' AND pattern_id=? AND latest_special_date=?",
                (PATTERN_ID, target_date),
            ).fetchall()
            if not cur_rows:
                need_scan = True
            elif not any('"ma5_trend_tag"' in (r["meta_json"] or "") for r in cur_rows):
                need_scan = True
        if need_scan:
            bar_cnt = conn.execute("SELECT COUNT(*) FROM daily_bars WHERE trade_date=?", (target_date,)).fetchone()[0]
            use_live = win["is_live_scan"] or (target_date == win["today"] and bar_cnt < 3000)
            scan = scan_normal_candidates(conn, target_date, cfg, use_live_quotes=use_live)
            scan_meta["candidate_count"] = scan["candidate_count"]
            scan_meta["elapsed_ms"] = scan["elapsed_ms"]
            scan_meta["vol_progress_ratio"] = scan["vol_progress_ratio"]
            persist_normal_scan(conn, scan, is_live_session=win["is_live_scan"])
            sync_normal_watchlist_groups(conn, target_date)

        for r in conn.execute(
            """
            SELECT * FROM special_pool_entries
            WHERE pool_type = 'normal' AND pattern_id = ? AND latest_special_date = ?
              AND status IN ('active', 'detached_up', 'detached_down')
            ORDER BY pattern_score DESC, trigger_shrink_ratio ASC
            """,
            (PATTERN_ID, target_date),
        ).fetchall():
            meta = {}
            try:
                meta = json.loads(r["meta_json"] or "{}")
            except Exception:
                pass
            entry = {
                "id": r["id"],
                "ts_code": r["ts_code"],
                "name": r["name"],
                "industry": r["industry"],
                "board_type": r["board_type"],
                "trade_date": r["latest_special_date"],
                "last_zt_date": r["last_zt_date"],
                "peak_vol_date": r["peak_vol_date"],
                "close": r["trigger_close"],
                "low": r["trigger_low"],
                "pct_chg": r["trigger_pct_chg"],
                "body_pct": r["trigger_body_pct"],
                "shrink_ratio": r["trigger_shrink_ratio"],
                "shrink_pct": round((r["trigger_shrink_ratio"] or 0.0) * 100.0, 1),
                "pattern_grade": r["pattern_grade"],
                "pattern_score": r["pattern_score"],
                "status": r["status"],
                "detach_reason": r["remove_reason"],
                **meta,
            }
            if r["status"] == "active":
                normal_items.append(entry)
            else:
                detached_items.append(entry)

    # Load active + breakout SSN pool with live/latest quotes & remaining countdown
    ssn_rows = conn.execute(
        """
        SELECT * FROM special_pool_entries
        WHERE pool_type = 'ssn' AND pattern_id = ? AND status IN ('active', 'breakout')
        ORDER BY (status = 'breakout') DESC, latest_special_date DESC, pattern_score DESC
        """,
        (PATTERN_ID,),
    ).fetchall()

    ssn_codes = [r["ts_code"] for r in ssn_rows]
    ssn_quote_map: Dict[str, Dict[str, Any]] = {}
    ssn_bar_map: Dict[str, Dict[str, Any]] = {}
    if ssn_codes:
        ph = ",".join("?" for _ in ssn_codes)
        ref_bar_d = win["active_date"]
        for b in conn.execute(
            f"SELECT ts_code, close, pct_chg, vol, amount FROM daily_bars WHERE trade_date = ? AND ts_code IN ({ph})",
            [ref_bar_d, *ssn_codes],
        ).fetchall():
            ssn_bar_map[b["ts_code"]] = dict(b)
        if win["is_live_session"] or not ssn_bar_map:
            snap_ssn = fetch_tencent_batch(ssn_codes)
            ssn_quote_map = {q["ts_code"]: q for q in snap_ssn.get("quotes") or []}

    max_track = int(cfg["ssn_expire_track_days"])
    max_zt_days = int(cfg["ssn_expire_zt_days"])
    ssn_items: List[Dict[str, Any]] = []
    for r in ssn_rows:
        code = r["ts_code"]
        meta = {}
        try:
            meta = json.loads(r["meta_json"] or "{}")
        except Exception:
            pass
        lq = ssn_quote_map.get(code)
        lb = ssn_bar_map.get(code)
        curr_price = (lq["price"] if (lq and lq.get("price")) else None) or (lb["close"] if lb else r["trigger_close"])
        curr_pct = lq["pct_chg"] if lq else (lb["pct_chg"] if lb else None)
        curr_amt_yi = (
            round((lq.get("amount_wan") or 0.0) / 1e4, 2)
            if lq
            else (round(float(lb["amount"] or 0.0) / 1e8, 2) if lb else meta.get("amount_yi"))
        )
        vol_ratio = lq.get("volume_ratio") if lq else None
        is_live_surge = bool(
            (lq and lq.get("is_limit_up"))
            or (curr_pct is not None and curr_pct >= 3.0 and (vol_ratio is None or vol_ratio >= 1.3))
        )
        gain_since = (
            round((curr_price / r["trigger_close"] - 1.0) * 100.0, 2)
            if (curr_price and r["trigger_close"] and r["trigger_close"] > 0)
            else None
        )
        days_since_zt = _count_trading_days_between(conn, r["last_zt_date"], win["active_date"])
        days_tracked = _count_trading_days_between(conn, r["latest_special_date"], win["active_date"])
        days_remaining = max(0, min(max_track - days_tracked, max_zt_days - days_since_zt))

        ssn_items.append(
            {
                "id": r["id"],
                "ts_code": code,
                "name": r["name"],
                "industry": r["industry"],
                "board_type": r["board_type"],
                "first_normal_date": r["first_special_date"],
                "latest_normal_date": r["latest_special_date"],
                "entered_ssn_date": r["entered_ssp_date"],
                "last_zt_date": r["last_zt_date"],
                "peak_vol_date": r["peak_vol_date"],
                "trigger_close": r["trigger_close"],
                "trigger_low": r["trigger_low"],
                "body_pct": r["trigger_body_pct"],
                "shrink_pct": round((r["trigger_shrink_ratio"] or 0.0) * 100.0, 1),
                "hit_count": r["hit_count"],
                "pattern_grade": r["pattern_grade"],
                "pattern_score": r["pattern_score"],
                "status": r["status"],
                "current_price": round(float(curr_price), 2) if curr_price is not None else None,
                "current_pct_chg": round(float(curr_pct), 2) if curr_pct is not None else None,
                "current_amount_yi": curr_amt_yi,
                "volume_ratio": vol_ratio,
                "is_live_surge": is_live_surge,
                "is_live_zt": bool(lq and lq.get("is_limit_up")),
                "gain_since_trigger": gain_since,
                **meta,
                "days_since_zt": days_since_zt,
                "days_remaining": days_remaining,
                "days_tracked": days_tracked,
            }
        )

    # Hydrate 09:25 call-auction diagnostics on active SSN items
    if ssn_items:
        auc_map = fetch_call_auction_batch(
            conn,
            [x["ts_code"] for x in ssn_items],
            target_date=win["active_date"],
            use_live=bool(win.get("is_live_session") or win.get("market_phase") in ("auction", "pre_open")),
        )
        for it in ssn_items:
            ai = auc_map.get(it["ts_code"])
            if not ai:
                continue
            diag = diagnose_call_auction_signal(
                "pullback",
                open_pct=ai.get("open_pct"),
                auc_ratio_pct=ai.get("auc_ratio_pct"),
                auc_mult=ai.get("auc_mult"),
                days_since_zt=int(it.get("days_since_zt") or 0),
            )
            it["auction_open_pct"] = ai.get("open_pct")
            it["auction_amt_wan"] = ai.get("auc_amt_wan")
            it["auction_ratio_pct"] = ai.get("auc_ratio_pct")
            it["auction_mult"] = ai.get("auc_mult")
            it["auction_tag"] = diag["auction_tag"]
            it["auction_level"] = diag["auction_level"]
            it["auction_action"] = diag["auction_action"]

    ssn_items.sort(
        key=lambda x: (
            0 if x["is_live_surge"] else (1 if x.get("auction_level") == "ignite" else (2 if x["status"] == "breakout" else 3)),
            -(x["current_pct_chg"] if x["current_pct_chg"] is not None else -99.0),
            -(int(x["latest_normal_date"].replace("-", "")) if x["latest_normal_date"] else 0),
        )
    )

    _hydrate_zt_quality(conn, normal_items + detached_items + ssn_items)

    audit_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM special_pool_audit_log WHERE suite = 'normal' ORDER BY id DESC LIMIT 60"
        ).fetchall()
    ]

    subtype_counts = {
        k: sum(1 for x in normal_items if x.get("subtype_code") == k)
        for k in ("N1", "N2", "N3", "N4")
    }

    regime_info = (scan_meta or {}).get("market_regime") or get_point_in_time_market_regime(
        conn, target_date, use_live_quotes=bool(not is_historical_view and win.get("is_live_scan"))
    )

    for it in normal_items + detached_items + ssn_items:
        bt = str(it.get("board_type") or "main")
        tt = str(it.get("trigger_type") or "zt")
        it["trigger_type"] = tt
        if not it.get("trigger_label"):
            it["trigger_label"] = "20cm涨停·参考" if (tt == "zt" and bt != "main") else ("涨停" if tt == "zt" else tt)
        if "ref_only" not in it:
            it["ref_only"] = bool(bt != "main")

    top3_inds = get_top3_hot_industries_3d(conn, target_date)
    sector_ignition = detect_sector_ignition_signals(conn, target_date, normal_items, top3_industries=top3_inds, days=3, limit=8)

    return {
        "window": win,
        "config": cfg,
        "is_historical_view": is_historical_view,
        "view_date": target_date,
        "scan_meta": scan_meta,
        "market_regime": regime_info,
        "sector_ignition": sector_ignition,
        "summary": {
            "normal_count": len(normal_items),
            "normal_s_grade": sum(1 for x in normal_items if x.get("pattern_grade") == "S"),
            "normal_sa_grade": sum(1 for x in normal_items if x.get("pattern_grade") in ("S", "A")),
            "burst_count": sum(1 for x in normal_items if x.get("burst_tag")),
            "ma5_hover_count": sum(1 for x in normal_items if x.get("is_ma5_hover")),
            "zt_count": sum(1 for x in normal_items if x.get("trigger_type", "zt") == "zt"),
            "surge_count": sum(1 for x in normal_items if x.get("trigger_type") == "surge"),
            "broken_count": sum(1 for x in normal_items if x.get("trigger_type") == "broken"),
            "ref_20cm_count": sum(1 for x in normal_items if x.get("ref_only")),
            "detached_count": len(detached_items),
            "ssn_count": len(ssn_items),
            "ssn_surge_count": sum(1 for x in ssn_items if x["is_live_surge"]),
            "ssn_auction_ignite_count": sum(1 for x in ssn_items if x.get("auction_level") == "ignite"),
            "ssn_breakout_count": sum(1 for x in ssn_items if x["status"] == "breakout"),
            "subtype_counts": subtype_counts,
        },
        "normal_items": normal_items,
        "detached_items": detached_items,
        "ssn_items": ssn_items,
        "audit_log": audit_rows,
    }


def backtest_normal_pattern(
    conn: sqlite3.Connection,
    end_date: Optional[str] = None,
    days: int = 20,
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Multi-day forward return verification of Normal pullback subtypes (all / S+A / S / N1 / N2 / N3 / N4)."""
    t0 = time.time()
    c = cfg or get_normal_config(conn)
    ed = end_date
    if not ed:
        r = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
        ed = r[0] if (r and r[0]) else datetime.date.today().isoformat()

    all_dates = _get_trading_dates_up_to(conn, ed, limit=days + 4)
    if len(all_dates) < 5:
        return {"days": 0, "total_signals": 0, "metrics": {}, "samples": []}

    eval_dates = all_dates[:-1][-days:]
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    samples: List[Dict[str, Any]] = []

    for d in eval_dates:
        scan = scan_normal_candidates(conn, d, c, use_live_quotes=False)
        idx = date_to_idx[d]
        fwd_dates = all_dates[idx + 1 : idx + 4]
        if not fwd_dates or not scan["matches"]:
            continue
        codes = [m["ts_code"] for m in scan["matches"]]
        c_ph = ",".join("?" for _ in codes)
        f_ph = ",".join("?" for _ in fwd_dates)
        fwd_bars: Dict[str, List[Dict[str, Any]]] = {}
        for b in conn.execute(
            f"SELECT ts_code, trade_date, high, close, pct_chg FROM daily_bars WHERE trade_date IN ({f_ph}) AND ts_code IN ({c_ph}) ORDER BY trade_date ASC",
            [*fwd_dates, *codes],
        ).fetchall():
            fwd_bars.setdefault(b["ts_code"], []).append(dict(b))
        fwd_zt: Set[Tuple[str, str]] = {
            (r[0], r[1])
            for r in conn.execute(
                f"SELECT ts_code, trade_date FROM limit_up_records WHERE trade_date IN ({f_ph}) AND ts_code IN ({c_ph})",
                [*fwd_dates, *codes],
            ).fetchall()
        }

        for m in scan["matches"]:
            code = m["ts_code"]
            fb = fwd_bars.get(code) or []
            entry_p = m["close"]
            if not fb or not entry_p or entry_p <= 0:
                continue
            d1 = fb[0]
            ret_1d_close = round((d1["close"] / entry_p - 1.0) * 100.0, 2)
            ret_1d_high = round((d1["high"] / entry_p - 1.0) * 100.0, 2)
            max_h_3d = max(float(x["high"]) for x in fb)
            ret_3d_max = round((max_h_3d / entry_p - 1.0) * 100.0, 2)
            hit_zt_3d = any((code, x["trade_date"]) in fwd_zt for x in fb)
            samples.append(
                {
                    "trade_date": d,
                    "ts_code": code,
                    "name": m["name"],
                    "pattern_grade": m["pattern_grade"],
                    "pattern_score": m["pattern_score"],
                    "subtype_code": m["subtype_code"],
                    "subtype_label": m["subtype_label"],
                    "body_pct": m["body_pct"],
                    "shrink_pct": m["shrink_pct"],
                    "pos_tag": m["pos_tag"],
                    "zt_quality_tag": m.get("zt_quality_tag") or "",
                    "entry_price": entry_p,
                    "ret_1d_close": ret_1d_close,
                    "ret_1d_high": ret_1d_high,
                    "ret_3d_max": ret_3d_max,
                    "hit_zt_3d": hit_zt_3d,
                }
            )

    def _agg(arr: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not arr:
            return {"count": 0, "win_1d_pct": 0.0, "avg_1d_close": 0.0, "avg_1d_high": 0.0, "avg_3d_max": 0.0, "zt_3d_rate": 0.0}
        n = len(arr)
        return {
            "count": n,
            "win_1d_pct": round(sum(1 for x in arr if x["ret_1d_close"] > 0) / n * 100.0, 1),
            "avg_1d_close": round(sum(x["ret_1d_close"] for x in arr) / n, 2),
            "avg_1d_high": round(sum(x["ret_1d_high"] for x in arr) / n, 2),
            "avg_3d_max": round(sum(x["ret_3d_max"] for x in arr) / n, 2),
            "zt_3d_rate": round(sum(1 for x in arr if x["hit_zt_3d"]) / n * 100.0, 1),
        }

    samples.sort(key=lambda x: (-int(x["trade_date"].replace("-", "")), -x["pattern_score"], -x["ret_3d_max"]))
    return {
        "start_date": eval_dates[0],
        "end_date": eval_dates[-1],
        "days": len(eval_dates),
        "total_signals": len(samples),
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
        "metrics": {
            "all": _agg(samples),
            "sa_grade": _agg([x for x in samples if x["pattern_grade"] in ("S", "A")]),
            "s_grade": _agg([x for x in samples if x["pattern_grade"] == "S"]),
            "N1": _agg([x for x in samples if x["subtype_code"] == "N1"]),
            "N2": _agg([x for x in samples if x["subtype_code"] == "N2"]),
            "N3": _agg([x for x in samples if x["subtype_code"] == "N3"]),
            "N4": _agg([x for x in samples if x["subtype_code"] == "N4"]),
        },
        "samples": samples[:100],
    }
