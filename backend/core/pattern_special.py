"""
AlphaReview Pattern Hunter Engine — Special & SSP (Extensible Pattern Architecture).
First built-in pattern (`zt_shrink_doji`):
  1. Hit limit-up at least once within the past N trading days (default 10, excl. ST)
  2. Volume peaked on a prior day (`peak_vol_date`) after/around the latest ZT and has been shrinking
     (strictly monotonic OR downward trend with <= 1 minor bounce day)
  3. Today's daily K-line (real-time intraday OHLCV stitched when live!) forms a small-body Doji
     (|close - open| / pre_close < 1.0%, with real shadows/amplitude >= 1.0%)
Lifecycle State Machine:
  - Trading day 09:15 ~ 13:59: Special is LOCKED; previous day's Special automatically rolls into SSP;
    SSP automatically removes stocks > 10 trading days since last ZT (and optional breakdown filter).
  - Trading day 14:00 ~ 15:02: Special UNLOCKS in LIVE mode (re-scans ~400 10d-ZT pool via Tencent in ~0.35s,
    projecting full-day volume fairly via A-share U-shaped intraday progress ratio!).
  - Post-close / Overnight / Weekend: Frozen Special list stays readable until next trading day 09:15!
"""
import datetime
import json
import sqlite3
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.core.concept_repo import is_noise_concept, split_concept_text
from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.live_market import _estimate_volume_progress_ratio, get_market_session_info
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

PATTERN_ID = "zt_shrink_doji"
CONFIG_SETTING_KEY = "special_pattern_config_v1"
ROLLOVER_SETTING_KEY = "special_last_rollover_date"
SEEDED_SETTING_KEY = "special_initial_seeded_v1"

DEFAULT_SPECIAL_CONFIG: Dict[str, Any] = {
    "zt_lookback_days": 10,
    "max_body_pct": 1.0,
    "min_amp_pct": 1.0,
    "max_shrink_ratio": 0.65,
    "max_bounce_days": 1,
    "max_bounce_ratio": 1.20,
    "max_bounce_vs_peak": 0.82,
    "min_days_after_peak": 1,
    "use_projected_vol_intraday": True,
    "exclude_st": True,
    "exclude_star_bse": True,
    "min_circ_mv_yi": 30.0,
    "open_time": "14:00",
    "close_rollover_time": "09:15",
    "ssp_expire_zt_days": 10,
    "ssp_remove_on_breakdown": True,
    "ssp_breakdown_pct": -5.0,
    "allow_early_preview": False,
    "include_surge_broken": True,
    "surge_10cm_min_pct": 9.0,
    "surge_20cm_min_pct": 17.0,
}


def get_special_config(conn: sqlite3.Connection) -> Dict[str, Any]:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (CONFIG_SETTING_KEY,)).fetchone()
    cfg = dict(DEFAULT_SPECIAL_CONFIG)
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


def save_special_config(conn: sqlite3.Connection, patch: Dict[str, Any]) -> Dict[str, Any]:
    cfg = get_special_config(conn)
    for k, v in patch.items():
        if k in DEFAULT_SPECIAL_CONFIG and v is not None:
            cfg[k] = v
    # Clamp numeric bounds safely
    cfg["zt_lookback_days"] = max(3, min(30, int(cfg["zt_lookback_days"])))
    cfg["max_body_pct"] = max(0.1, min(3.0, float(cfg["max_body_pct"])))
    cfg["min_amp_pct"] = max(0.2, min(5.0, float(cfg["min_amp_pct"])))
    cfg["max_shrink_ratio"] = max(0.2, min(0.95, float(cfg["max_shrink_ratio"])))
    cfg["max_bounce_days"] = max(0, min(3, int(cfg["max_bounce_days"])))
    cfg["max_bounce_ratio"] = max(1.0, min(1.5, float(cfg["max_bounce_ratio"])))
    cfg["max_bounce_vs_peak"] = max(0.5, min(0.98, float(cfg["max_bounce_vs_peak"])))
    cfg["min_days_after_peak"] = max(1, min(5, int(cfg["min_days_after_peak"])))
    cfg["ssp_expire_zt_days"] = max(3, min(30, int(cfg["ssp_expire_zt_days"])))
    cfg["ssp_breakdown_pct"] = max(-15.0, min(-1.0, float(cfg["ssp_breakdown_pct"])))
    cfg["use_projected_vol_intraday"] = bool(cfg["use_projected_vol_intraday"])
    cfg["exclude_st"] = bool(cfg["exclude_st"])
    cfg["exclude_star_bse"] = bool(cfg.get("exclude_star_bse", True))
    cfg["min_circ_mv_yi"] = max(0.0, min(500.0, float(cfg.get("min_circ_mv_yi", 30.0))))
    cfg["ssp_remove_on_breakdown"] = bool(cfg["ssp_remove_on_breakdown"])
    cfg["allow_early_preview"] = bool(cfg["allow_early_preview"])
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


def _get_trading_dates_up_to(conn: sqlite3.Connection, ref_date: str, limit: int = 30) -> List[str]:
    """Return up to `limit` trading dates <= ref_date in chronological ASC order (includes ref_date if trading day)."""
    cal_rows = conn.execute(
        "SELECT cal_date FROM trade_calendar WHERE is_open = 1 AND cal_date <= ? ORDER BY cal_date DESC LIMIT ?",
        (ref_date, limit),
    ).fetchall()
    if cal_rows:
        return [r[0] for r in reversed(cal_rows)]
    bar_rows = conn.execute(
        "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date <= ? ORDER BY trade_date DESC LIMIT ?",
        (ref_date, limit),
    ).fetchall()
    return [r[0] for r in reversed(bar_rows)]


def _count_trading_days_between(conn: sqlite3.Connection, start_date: str, end_date: str) -> int:
    """Number of trading days strictly AFTER start_date up to and including end_date."""
    if not start_date or not end_date or end_date <= start_date:
        return 0
    r = conn.execute(
        "SELECT COUNT(*) FROM trade_calendar WHERE is_open = 1 AND cal_date > ? AND cal_date <= ?",
        (start_date, end_date),
    ).fetchone()
    if r and r[0] > 0:
        return int(r[0])
    r2 = conn.execute(
        "SELECT COUNT(DISTINCT trade_date) FROM daily_bars WHERE trade_date > ? AND trade_date <= ?",
        (start_date, end_date),
    ).fetchone()
    return int(r2[0]) if r2 else 0


def get_special_window_status(conn: sqlite3.Connection, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Compute authoritative Special open/locked phase, active date, and countdown seconds."""
    c = cfg or get_special_config(conn)
    sess = get_market_session_info(conn)
    now = datetime.datetime.now()
    today = sess["today"]
    hhmm = now.strftime("%H:%M")
    open_time = str(c.get("open_time") or "14:00")
    rollover_time = str(c.get("close_rollover_time") or "09:15")
    is_trading = bool(sess["is_trading_day"])

    # Determine latest archived trade date <= today
    r_prev = conn.execute(
        "SELECT MAX(trade_date) FROM daily_bars WHERE trade_date < ?", (today,)
    ).fetchone()
    prev_data_date = (r_prev[0] if (r_prev and r_prev[0]) else sess.get("prev_trade_date")) or today

    r_latest = conn.execute(
        "SELECT MAX(trade_date) FROM daily_bars WHERE trade_date <= ?", (today,)
    ).fetchone()
    latest_data_date = (r_latest[0] if (r_latest and r_latest[0]) else prev_data_date) or today

    seconds_to_open = 0
    if is_trading and rollover_time <= hhmm < open_time:
        # Morning / midday locked window!
        oh, om = [int(x) for x in open_time.split(":")]
        open_dt = now.replace(hour=oh, minute=om, second=0, microsecond=0)
        seconds_to_open = max(0, int((open_dt - now).total_seconds()))
        phase = "morning_locked"
        phase_label = f"闭门蓄力中 · {open_time} 自动开放"
        special_open = False
        is_live_scan = False
        active_date = today
    elif is_trading and open_time <= hhmm <= "15:02":
        phase = "live_open"
        phase_label = "尾盘实时扫描开放中"
        special_open = True
        is_live_scan = True
        active_date = today
    elif is_trading and hhmm > "15:02":
        phase = "post_close_frozen"
        phase_label = f"今日已定格 · 次日 {rollover_time} 移入 SSP"
        special_open = True
        is_live_scan = False
        active_date = today
    else:
        # Before 09:15 on a trading day OR weekend/holiday -> keep previous day's frozen Special readable!
        phase = "overnight_review"
        phase_label = f"盘后复盘可读 · 下一交易日 {rollover_time} 移入 SSP"
        special_open = True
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
        "special_open": special_open,
        "effective_open": special_open or bool(c.get("allow_early_preview")),
        "is_live_scan": is_live_scan,
        "active_date": active_date,
        "open_time": open_time,
        "rollover_time": rollover_time,
        "seconds_to_open": seconds_to_open,
        "vol_progress_ratio": round(_estimate_volume_progress_ratio(), 3) if is_live_scan else 1.0,
    }


def _log_audit(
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
        INSERT INTO special_pool_audit_log (event_date, event_time, action, ts_code, name, reason, meta_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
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


def get_point_in_time_market_regime(
    conn: sqlite3.Connection,
    target_date: str,
    use_live_quotes: bool = False,
) -> Dict[str, Any]:
    """Strictly point-in-time (`<= target_date`) market water-level traffic light (zero look-ahead).

    Empirically calibrated over 296 trading days (2025-10 ~ 2026-12, 21,492 signals):
      - 40 <= zt_cnt <= 75: 震荡甜点 (green) — both Special (+0.09%) & Normal (+0.09%) positive
      - zt_cnt < 40:        冰点 (blue)     — Special T+2 +0.42% rebound; Normal -0.44% caution
      - zt_cnt > 75:        高潮预警 (red)   — Special -0.34% & Normal -0.38% high risk
    """
    zt_cnt: Optional[int] = None
    row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM limit_up_records WHERE trade_date = ? AND is_st = 0",
        (target_date,),
    ).fetchone()
    if row and int(row["cnt"] or 0) > 0:
        zt_cnt = int(row["cnt"])
    elif use_live_quotes:
        try:
            from backend.core.feed.live_zt_pool import fetch_live_zt_ladder

            live = fetch_live_zt_ladder(conn, include_st=False)
            if live and live.get("ok") and live.get("total") is not None:
                zt_cnt = int(live["total"])
        except Exception:
            zt_cnt = None

    if zt_cnt is None:
        return {
            "zt_cnt": None,
            "regime": "未知",
            "light": "neutral",
            "label": "水位待同步",
            "special_delta": 0.0,
            "normal_delta": 0.0,
            "tip": "等待当日涨停数统计",
        }
    if zt_cnt < 40:
        # V3.4 Empirical Ice Sub-Regimes (2026 full-year 238d audit):
        #   - 周五冰点 (n=233): Special T+1 +0.56% (59.7% win, 6.0% big-loss, T+2 +2.41%) -> +10
        #   - 周内连冰≥2日 (n=136): Special T+1 +0.56% (52.9% win, high +3.39%) -> +6
        #   - 周内首冰第1日 (n=519): Special -0.68% (19.5% big-loss), Normal -0.83% -> hard knife guard (-10 / -14)
        try:
            is_friday = datetime.date.fromisoformat(target_date).weekday() == 4
        except Exception:
            is_friday = False
        prev_zt_cnt: Optional[int] = None
        prev_dates = _get_trading_dates_up_to(conn, target_date, limit=2)
        if len(prev_dates) >= 2 and prev_dates[-1] == target_date:
            p_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM limit_up_records WHERE trade_date = ? AND is_st = 0",
                (prev_dates[-2],),
            ).fetchone()
            if p_row and int(p_row["cnt"] or 0) > 0:
                prev_zt_cnt = int(p_row["cnt"])
        if is_friday:
            return {
                "zt_cnt": zt_cnt,
                "regime": "冰点(周五)",
                "light": "blue",
                "label": f"周五冰点 ({zt_cnt}板)",
                "special_delta": 10.0,
                "normal_delta": -8.0,
                "tip": "周五冰点(全场最强隔夜溢价王：O1 +0.44%/高开63.7%/C1 +0.60%/T+2 +2.42%)，Special可择优博周一早盘；Normal仍控仓",
            }
        if prev_zt_cnt is not None and prev_zt_cnt < 40:
            return {
                "zt_cnt": zt_cnt,
                "regime": "连冰",
                "light": "blue",
                "label": f"连冰防惯性 ({zt_cnt}板)",
                "special_delta": -2.0,
                "normal_delta": -8.0,
                "tip": "V3.5实证：连冰加分属单期样本过拟合且T+2转负(-0.83%)，降为中性偏防守，仅聚焦绝对主线或等修复首日",
            }
        return {
            "zt_cnt": zt_cnt,
            "regime": "首冰",
            "light": "red",
            "label": f"首冰防刀 ({zt_cnt}板)",
            "special_delta": -10.0,
            "normal_delta": -14.0,
            "tip": "退潮首日冰点极易惯性低开闷杀(隔夜核按2.6~3.0%/T+1 -0.50%~-0.56%)，硬锁S级严禁接飞刀！",
        }
    if zt_cnt <= 75:
        return {
            "zt_cnt": zt_cnt,
            "regime": "震荡",
            "light": "green",
            "label": f"震荡甜点 ({zt_cnt}板)",
            "special_delta": 8.0,
            "normal_delta": 10.0,
            "tip": "黄金出手区！震荡市 Special(40-65%长上影) / Normal(N1/N2A纯假阴/N4A) 跨三期T+1/T+2全胜",
        }
    return {
        "zt_cnt": zt_cnt,
        "regime": "高潮",
        "light": "red",
        "label": f"高潮预警 ({zt_cnt}板)",
        "special_delta": -12.0,
        "normal_delta": -12.0,
        "tip": "高潮核雷区(>75板次日高开仅32~33%/T+1 -0.31%~-0.33%/T+2 -0.55%~-0.67%)，硬锁S级等分歧",
    }


def get_top3_hot_industries_3d(conn: sqlite3.Connection, target_date: str) -> Set[str]:
    """Strictly point-in-time Top-3 hot industries across the most recent 3 trading days (`<= target_date`)."""
    d3 = _get_trading_dates_up_to(conn, target_date, limit=3)
    if not d3:
        return set()
    ph = ",".join("?" for _ in d3)
    rows = conn.execute(
        f"""
        SELECT industry, COUNT(*) AS cnt
        FROM limit_up_records
        WHERE trade_date IN ({ph}) AND is_st = 0 AND industry != ''
        GROUP BY industry
        ORDER BY cnt DESC
        LIMIT 3
        """,
        d3,
    ).fetchall()
    return {str(r["industry"]).strip() for r in rows if r["industry"]}


def evaluate_doji_candidate(
    bars_asc: List[Dict[str, Any]],
    zt_info: Dict[str, Any],
    cfg: Dict[str, Any],
    target_date: str,
    vol_progress_ratio: float = 1.0,
    is_live_bar: bool = False,
    top3_industries: Optional[Set[str]] = None,
    market_regime: Optional[Dict[str, Any]] = None,
    wave_info: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Evaluate whether a single stock on `target_date` matches the Shrinking-Volume Doji after 10d ZT pattern.
    Returns rich scored match payload (including inline volume sparkline) or None.
    """
    if not bars_asc or bars_asc[-1]["trade_date"] != target_date:
        return None

    today_b = bars_asc[-1]
    last_zt_date = str(zt_info.get("last_zt_date") or "")
    if not last_zt_date or last_zt_date >= target_date:
        return None

    o = float(today_b.get("open") or 0.0)
    h = float(today_b.get("high") or 0.0)
    l = float(today_b.get("low") or 0.0)
    c = float(today_b.get("close") or 0.0)
    pc = float(today_b.get("pre_close") or o or 0.0)
    today_vol_raw = float(today_b.get("vol") or 0.0)
    if o <= 0 or c <= 0 or pc <= 0 or today_vol_raw <= 0:
        return None

    # 1. Doji geometry check
    body_pct = abs(c - o) / pc * 100.0
    amp_pct = ((h - l) / pc * 100.0) if (h >= l and l > 0) else 0.0
    if body_pct >= float(cfg["max_body_pct"]):
        return None
    if amp_pct < float(cfg["min_amp_pct"]):
        return None

    # Exclude today's limit-up / limit-down stocks (not a balanced doji)
    pct_chg = float(today_b.get("pct_chg") if today_b.get("pct_chg") is not None else ((c / pc - 1.0) * 100.0))
    if abs(pct_chg) >= 9.5:
        return None

    # 2. Locate peak volume day around/after latest ZT (strictly before today)
    zt_idx = next((i for i, b in enumerate(bars_asc) if b["trade_date"] == last_zt_date), -1)
    if zt_idx < 0:
        return None
    search_start = max(0, zt_idx - 1)
    before_today = bars_asc[search_start:-1]
    if not before_today:
        return None

    peak_rel = max(range(len(before_today)), key=lambda i: float(before_today[i].get("vol") or 0.0))
    peak_idx = search_start + peak_rel
    seq = bars_asc[peak_idx:]  # [peak_day, ..., today]
    days_after_peak = len(seq) - 1
    if days_after_peak < int(cfg["min_days_after_peak"]):
        return None

    # Fair intraday volume projection when live before 15:00
    use_proj = bool(is_live_bar and cfg.get("use_projected_vol_intraday") and 0.12 <= vol_progress_ratio < 0.99)
    eff_today_vol = (today_vol_raw / vol_progress_ratio) if use_proj else today_vol_raw

    vols = [float(b.get("vol") or 0.0) for b in seq[:-1]] + [eff_today_vol]
    peak_vol = vols[0]
    if peak_vol <= 0:
        return None

    shrink_ratio = eff_today_vol / peak_vol
    raw_shrink_ratio = today_vol_raw / peak_vol
    if shrink_ratio > float(cfg["max_shrink_ratio"]):
        return None

    # Today itself shouldn't be suddenly surging above yesterday's volume
    if len(vols) >= 2 and vols[-1] > vols[-2] * 1.05:
        return None

    # Check shrinking trajectory (allow up to `max_bounce_days` minor bounce without breaking trend)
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

    # Ensure overall linear slope is negative when len(vols) >= 3
    if len(vols) >= 3:
        n = len(vols)
        mean_x = (n - 1) / 2.0
        mean_y = sum(vols) / n
        num = sum((i - mean_x) * (vols[i] - mean_y) for i in range(n))
        if num >= 0:
            return None

    # 3. Shadow shape & Structural position analysis
    upper_shadow = max(0.0, h - max(o, c)) / pc * 100.0
    lower_shadow = max(0.0, min(o, c) - l) / pc * 100.0
    if lower_shadow >= max(body_pct * 1.8, 1.0) and lower_shadow >= upper_shadow * 1.35:
        doji_shape = "长下影探底星"
    elif upper_shadow >= max(body_pct * 1.8, 1.0) and upper_shadow >= lower_shadow * 1.35:
        doji_shape = "长上影试盘星"
    elif body_pct <= 0.30:
        doji_shape = "极致十字星"
    else:
        doji_shape = "标准小星线"

    zt_bar = bars_asc[zt_idx]
    zt_open = float(zt_bar.get("open") or zt_bar.get("low") or 0.0)
    dist_zt_open_pct = round((c / zt_open - 1.0) * 100.0, 2) if zt_open > 0 else None
    hold_zt_open = bool(zt_open > 0 and c >= zt_open * 0.99)

    closes = [float(b.get("close") or 0.0) for b in bars_asc if b.get("close")]
    ma5 = round(sum(closes[-5:]) / min(5, len(closes)), 2) if len(closes) >= 3 else None
    prev_ma5 = round(sum(closes[-6:-1]) / 5.0, 2) if len(closes) >= 6 else None
    ma10 = round(sum(closes[-10:]) / min(10, len(closes)), 2) if len(closes) >= 5 else None

    if hold_zt_open:
        pos_tag = "守起涨位"
    elif ma10 and c >= ma10 * 0.97:
        pos_tag = "回踩MA10"
    else:
        pos_tag = "已破起涨位"

    # 4. V3.1 Empirically Calibrated Quality Score (0-100) & S / A / B Grade
    # Calibrated on 296 trading days (2025-10 ~ 2026-12, 11,485 zero-look-ahead signals):
    #   - Main board 10cm (-0.05%, 16.9% drop) >> 20cm (-0.45%, 27.0% drop)
    #   - 长上影试盘星 (+0.02%, 48.7% win, 3.8% ZT) >> 长下影探底星 (-0.20%, 43.8% win)
    #   - Shrink sweet spot 30-58% >> >=65% (-0.39%, 26.1% drop)
    #   - Small cap (<50亿) > Mid cap > Large cap (>=150亿)
    #   - Regime 40-75板 (+0.09%) >> >75板 (-0.34%); 放量烂板 (-1.44%) hard penalty
    board_type = str(zt_info.get("board_type") or "main")
    circ_mv = float(zt_info.get("circ_mv") or 0.0)
    industry = str(zt_info.get("industry") or "")
    in_top3 = bool(top3_industries and industry and industry in top3_industries)

    score = 0.0
    # (1) Board type: 10cm main board strongly outperforms 20cm meat-grinder
    score += 12.0 if board_type == "main" else -12.0

    # (2) Doji shape empirical alpha order
    if doji_shape == "长上影试盘星":
        score += 24.0
    elif doji_shape in ("极致十字星", "标准小星线"):
        score += 10.0
    else:  # 长下影探底星 (empirical worst -0.20%)
        score += 3.0

    # (3) V3.5 Volume shrink sweet spot (2025H2–2026H2 clean PIT T+1 morning-exit calibration):
    #   - 40%–65% is the true offensive sweet spot in 震荡 (H1 +2.96%, >=+2% 53.1%, C1 +0.23% 3/3 pos; 58–65% H1 +3.26%, C1 +0.36%, C2 +0.52%)
    #   - <30% has low T+1 elasticity (H1 +1.79%, only 31.7% >=+2%), defensive only
    #   - >=65% is a razor-sharp overnight cliff (O1 drops to -0.33%, O1<=-3% nuclear gap triples 2.0%->6.2%, BL 10.1%!)
    if 0.40 <= shrink_ratio <= 0.65:
        score += 16.0
    elif shrink_ratio < 0.30:
        score += 8.0
    elif shrink_ratio < 0.40:
        score += 9.0
    else:
        score -= 6.0
    score += 7.0 if bounce_days == 0 else 2.0

    # (4) Structural support, body tightness & washout window
    if hold_zt_open:
        score += 9.0
    elif pos_tag == "回踩MA10":
        score += 4.0
    score += 5.0 if body_pct <= 0.60 else 2.0
    if 2 <= days_after_peak <= 5:
        score += 4.0

    # (5) V3.4 Empirical Price × Circulating Market Cap Matrix (replaces legacy flat cap bonus)
    trigger_type = str(zt_info.get("trigger_type") or "zt")
    pc_v34 = compute_price_cap_v34("special", c, circ_mv, trigger_type=trigger_type, board_type=board_type)
    score += float(pc_v34["price_cap_delta"])
    price_cap_tag = str(pc_v34["price_cap_tag"])
    price_cap_level = str(pc_v34["price_cap_level"])
    price_cap_delta = float(pc_v34["price_cap_delta"])
    price_cap_block_s = bool(pc_v34["price_cap_block_s"])

    # (6) Strict point-in-time Top-3 hot industry resonance
    if in_top3:
        score += 8.0

    # (7) Prior trigger quality metrics (ZT seal anatomy vs V3.3 surge/broken-board empirical calibration)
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
    s_blocked_by_trigger = False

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
            seal_style=str(zt_info.get("zt_seal_style") or ""),
        )
        zt_qtag = zt_derived.get("zt_quality_tag") or ""
        if zt_qtag in ("缩量一字", "放量一字"):
            # V3.5 PIT audit: yizi Special is 3/3 negative (-0.30% ~ -0.63%)
            score -= 8.0
            s_blocked_by_trigger = True
        elif zt_qtag == "弱封":
            # V3.5 PIT audit: Special 弱封 is 3/3 negative (-0.32%, bl 9.3%)
            score -= 6.0
        elif zt_qtag == "撤单漏单":
            score -= 5.0
        elif zt_qtag == "放量烂板":
            # V3.5 PIT audit: in 10cm >=30亿 震荡, 放量烂板 is +0.07%/T+5 +0.45% (only toxic in 高潮 which already blocks S)
            score -= 3.0
        elif zt_qtag in ("巨单强封", "强封锁筹", "健康换手"):
            score += 4.0
        if int(zt_info.get("zt_open_times") or 0) == 0 and zt_qtag not in ("缩量一字", "放量一字"):
            score += 2.0
    elif trigger_type == "surge":
        # V3.5 Clean PIT audit: after removing static circ_mv leak, Special surge (-0.11%, 0/3 pos) trails ZT (-0.05%).
        # Remove inverted V3.3 +5/+5 bonuses; keep as secondary reference without distorting ZT priority.
        tcl = float(trigger_close_pct) if trigger_close_pct is not None else 5.0
        if tcl >= 5.0:
            zt_qtag = "冲高强承接"
        elif tcl >= 2.0:
            zt_qtag = "冲高试盘"
            score -= 2.0
        else:
            zt_qtag = "冲高回落"
            score -= 6.0
            s_blocked_by_trigger = True
    else:  # broken board
        # V3.5 Clean PIT audit: broken-board ice exemption failed in 26H2 (-0.31% T+1 / -2.07% T+3); hard-block S.
        tcl = float(trigger_close_pct) if trigger_close_pct is not None else 4.0
        if tcl < 3.0:
            zt_qtag = "炸板深套"
            score -= 10.0
            s_blocked_by_trigger = True
        else:
            zt_qtag = "炸板分歧"
            score -= 6.0
            s_blocked_by_trigger = True

    # (8) Strict point-in-time Day-T market regime traffic light
    if market_regime:
        score += float(market_regime.get("special_delta") or 0.0)

    # (9) V3.2 Wave stage & 60-day position factor + 5B+ A-kill guardrail (strictly <= target_date)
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
    max_lb_10d = int(zt_info.get("max_lb") or 0)
    if max_lb_10d >= 5:
        score -= 8.0
    is_dragon_pullback = bool(3 <= max_lb_10d <= 4 and runup_60d < 60.0 and board_type == "main")

    # (10) V3.4 Consecutive Stagnant / Repeat Signal Decay (strictly <= target_date, zero extra SQL)
    is_repeat_signal = False
    stale_tag = ""
    s_blocked_by_repeat = False
    if days_after_peak >= 2 and len(seq) >= 3:
        yb = seq[-2]
        yo = float(yb.get("open") or 0.0)
        yh = float(yb.get("high") or 0.0)
        yl = float(yb.get("low") or 0.0)
        yc = float(yb.get("close") or 0.0)
        ypc = float(yb.get("pre_close") or yo or 0.0)
        yvol = float(yb.get("vol") or 0.0)
        if yo > 0 and yc > 0 and ypc > 0 and yvol > 0:
            y_body = abs(yc - yo) / ypc * 100.0
            y_amp = ((yh - yl) / ypc * 100.0) if (yh >= yl and yl > 0) else 0.0
            y_pct = float(yb.get("pct_chg") if yb.get("pct_chg") is not None else ((yc / ypc - 1.0) * 100.0))
            if (
                y_body < float(cfg["max_body_pct"])
                and y_amp >= float(cfg["min_amp_pct"])
                and abs(y_pct) < 9.5
                and (yvol / peak_vol) <= float(cfg["max_shrink_ratio"])
            ):
                is_repeat_signal = True
                if trigger_type != "zt":
                    score -= 7.0
                    s_blocked_by_repeat = True
                    stale_tag = "⏳非板滞留"
                else:
                    score -= 3.0
                    stale_tag = "⏳连星滞留"

    score = round(max(10.0, min(99.0, score)), 1)
    regime_block_s = bool((market_regime or {}).get("regime") in ("高潮", "首冰"))
    s_blocked_v34 = bool(s_blocked_by_trigger or high_risk_pos or price_cap_block_s or s_blocked_by_repeat or regime_block_s)
    # S-grade reserved for elite 10cm main-board setups (20cm is always ref_only, never S!)
    grade = (
        "S"
        if (score >= 76.0 and board_type == "main" and not ref_only and not s_blocked_v34)
        else ("A" if score >= 58.0 else "B")
    )
    burst = compute_burst_tag_v34(
        "special",
        board_type=board_type,
        ref_only=ref_only,
        pattern_grade=grade,
        trigger_type=trigger_type,
        max_lb=max_lb_10d,
        circ_mv=circ_mv,
        zt_quality_tag=zt_qtag,
        theme_resonance=in_top3,
        wave_tag=wave_tag,
        runup_60d=runup_60d,
        regime=str((market_regime or {}).get("regime") or ""),
    )
    ma5_tr = compute_ma5_trend_v34(
        "special",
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
        price_cap_block_s=price_cap_block_s,
    )

    # Inline volume sparkline from peak day -> today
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

    days_since_zt = len(bars_asc) - 1 - zt_idx

    return {
        "ts_code": today_b["ts_code"],
        "name": zt_info.get("name") or today_b["ts_code"],
        "industry": zt_info.get("industry") or "",
        "board_type": zt_info.get("board_type") or "main",
        "circ_mv": zt_info.get("circ_mv"),
        "reason": zt_info.get("reason") or "",
        "concepts": zt_info.get("concepts") or [],
        "trade_date": target_date,
        "last_zt_date": last_zt_date,
        "days_since_zt": days_since_zt,
        "zt_count_10d": int(zt_info.get("zt_cnt") or 1),
        "max_lb_10d": int(zt_info.get("max_lb") or 1),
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
        "amount_yi": round(float(today_b.get("amount") or 0.0) / 1e8, 2),
        "body_pct": round(body_pct, 2),
        "amp_pct": round(amp_pct, 2),
        "upper_shadow_pct": round(upper_shadow, 2),
        "lower_shadow_pct": round(lower_shadow, 2),
        "doji_shape": doji_shape,
        "hold_zt_open": hold_zt_open,
        "dist_zt_open_pct": dist_zt_open_pct,
        "pos_tag": pos_tag,
        "theme_resonance": in_top3,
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
        "zt_seal_style": zt_info.get("zt_seal_style") or "",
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
        "is_dragon_pullback": is_dragon_pullback,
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


def scan_special_candidates(
    conn: sqlite3.Connection,
    target_date: str,
    cfg: Optional[Dict[str, Any]] = None,
    use_live_quotes: bool = False,
    pit_mv_override: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """
    Scan ALL stocks that hit limit-up / >=9% surge / broken board within `zt_lookback_days` for `target_date`.
    Applies V3.4 universe rules (excl. ST / STAR / BSE / <30亿 circ_mv) and Price × CircMV scoring.
    """
    t0 = time.time()
    c = cfg or get_special_config(conn)
    lookback = int(c["zt_lookback_days"])
    # Fetch slightly wider window (lookback + 4) so peak-day before ZT & MA10 always have bars
    cal_dates = _get_trading_dates_up_to(conn, target_date, limit=lookback + 4)
    if not cal_dates:
        return {"trade_date": target_date, "candidate_count": 0, "matches": [], "live_quotes": {}, "elapsed_ms": 0}
    zt_dates = cal_dates[-lookback:] if len(cal_dates) >= lookback else cal_dates
    if target_date not in cal_dates:
        cal_dates.append(target_date)
    if target_date not in zt_dates:
        zt_dates = (zt_dates + [target_date])[-lookback:]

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
        return {"trade_date": target_date, "candidate_count": 0, "matches": [], "live_quotes": {}, "sector_ignition": [], "elapsed_ms": 0}

    codes = list(zt_map.keys())
    c_ph = ",".join("?" for _ in codes)

    # Pull historical daily bars across cal_dates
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

    # Optionally overlay real-time Tencent OHLCV candle for `target_date`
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
        # Resolve point-in-time circ_mv (live quote > override/daily_basic_ext > static fallback)
        lq_mv = float((live_quote_map.get(code) or {}).get("circ_mv") or 0.0) if use_live_quotes else 0.0
        eff_mv = lq_mv if lq_mv > 0 else float(pit_mv_map.get(code) or zinfo.get("circ_mv") or 0.0)
        if eff_mv > 0:
            zinfo["circ_mv"] = round(eff_mv, 2)
        if min_mv_yi > 0 and 0 < eff_mv < min_mv_yi:
            filtered_small_cap_cnt += 1
            continue
        # Only mark as live_bar if quote actually came from Tencent intraday stream
        is_live_b = bool(use_live_quotes and code in live_quote_map)
        m = evaluate_doji_candidate(
            blist,
            zinfo,
            c,
            target_date=target_date,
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
                        new_sc >= 76.0
                        and m["board_type"] == "main"
                        and not m.get("ref_only")
                        and not m.get("s_blocked_v34")
                        and not m.get("fishing_line")
                    )
                    else ("A" if new_sc >= 58.0 else "B")
                )
                b_re = compute_burst_tag_v34(
                    "special",
                    board_type=m["board_type"],
                    ref_only=bool(m.get("ref_only")),
                    pattern_grade=m["pattern_grade"],
                    trigger_type=str(m.get("trigger_type") or "zt"),
                    max_lb=int(m.get("max_lb_10d") or 0),
                    circ_mv=float(m.get("circ_mv") or 0.0),
                    zt_quality_tag=str(m.get("zt_quality_tag") or ""),
                    theme_resonance=bool(m.get("theme_resonance")),
                    wave_tag=str(m.get("wave_tag") or ""),
                    runup_60d=float(m.get("runup_60d") or 0.0),
                    regime=str((regime_info or {}).get("regime") or ""),
                )
                m["burst_tag"] = b_re["burst_tag"]
                m["burst_level"] = b_re["burst_level"]
                m["burst_tip"] = b_re["burst_tip"]

    matches.sort(key=lambda x: (-x["pattern_score"], x["body_pct"], x["shrink_ratio"]))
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


def persist_special_scan(
    conn: sqlite3.Connection,
    scan_res: Dict[str, Any],
    is_live_session: bool = False,
) -> Dict[str, int]:
    """
    Persist today's Special scan into `special_pool_entries` (`pool_type='special'`):
    - New hits -> insert/update as status='active'
    - Previously active hits on the SAME `trade_date` that moved out of Doji during 14:00-15:00
      -> mark `detached_up` (surging!) or `detached_down` instead of silently disappearing!
    - Preserves `muted` items so user-muted stocks don't pop back up.
    """
    td = scan_res["trade_date"]
    matches = scan_res.get("matches") or []
    live_quotes = scan_res.get("live_quotes") or {}
    matched_codes = {m["ts_code"] for m in matches}

    # Clear stale Special rows from OLDER dates (safety guard if rollover ran late)
    existing_rows = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            "SELECT * FROM special_pool_entries WHERE pool_type = 'special' AND pattern_id = ?",
            (PATTERN_ID,),
        ).fetchall()
    }

    added_cnt = 0
    for m in matches:
        code = m["ts_code"]
        ex = existing_rows.get(code)
        if ex and ex["status"] == "muted" and ex["latest_special_date"] == td:
            continue
        meta_payload = {
            "doji_shape": m["doji_shape"],
            "pos_tag": m["pos_tag"],
            "hold_zt_open": m["hold_zt_open"],
            "dist_zt_open_pct": m["dist_zt_open_pct"],
            "days_since_zt": m["days_since_zt"],
            "days_after_peak": m["days_after_peak"],
            "zt_count_10d": m["zt_count_10d"],
            "max_lb_10d": m["max_lb_10d"],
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
            "is_dragon_pullback": m.get("is_dragon_pullback"),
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
        if not ex or ex["latest_special_date"] != td:
            added_cnt += 1
            _log_audit(
                conn,
                td,
                "enter_special",
                code,
                m["name"],
                f"命中{m['pattern_grade']}级{m['doji_shape']} (实体{m['body_pct']}%, 缩量{m['shrink_pct']}%)",
                {"score": m["pattern_score"], "body_pct": m["body_pct"], "shrink_pct": m["shrink_pct"]},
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
                'special', ?, ?, ?, ?, ?,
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

    # Handle previously active rows from today that detached (e.g. surged or dropped after 14:00!)
    detached_cnt = 0
    for code, ex in existing_rows.items():
        if code in matched_codes:
            continue
        if ex["latest_special_date"] != td:
            # Stale row from another date that wasn't rolled over yet -> remove from Special
            conn.execute("DELETE FROM special_pool_entries WHERE id = ?", (ex["id"],))
            continue
        if ex["status"] == "muted":
            continue
        if is_live_session:
            lq = live_quotes.get(code)
            cur_pct = lq.get("pct_chg") if lq else None
            trig_pct = ex.get("trigger_pct_chg") or 0.0
            if cur_pct is not None and (cur_pct >= trig_pct + 1.2 or cur_pct >= 2.5):
                new_st = "detached_up"
                reason = f"盘中拉升脱离 (现{cur_pct:+.2f}%)"
            else:
                new_st = "detached_down"
                reason = f"盘中波动脱离 ({cur_pct:+.2f}%)" if cur_pct is not None else "盘中不再满足形态"
            conn.execute(
                "UPDATE special_pool_entries SET status = ?, remove_reason = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_st, reason, ex["id"]),
            )
            detached_cnt += 1
        else:
            # Post-close config change re-scan -> remove non-matching items cleanly
            conn.execute("DELETE FROM special_pool_entries WHERE id = ?", (ex["id"],))

    return {"active": len(matches), "newly_added": added_cnt, "detached": detached_cnt}


def clean_ssp_pool(conn: sqlite3.Connection, ref_date: str, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    """
    Inspect all active/breakout SSP entries as of `ref_date`:
      1. Update `last_zt_date` & mark `breakout` if stock hit a NEW limit-up after entering SSP!
      2. Remove if `trading_days_since_last_zt > ssp_expire_zt_days` (default 10 trading days).
      3. Optionally remove if post-entry bar broke below `trigger_low` with heavy drop <= `ssp_breakdown_pct`.
    """
    c = cfg or get_special_config(conn)
    max_days = int(c["ssp_expire_zt_days"])
    remove_brk = bool(c.get("ssp_remove_on_breakdown", True))
    brk_pct = float(c.get("ssp_breakdown_pct", -5.0))

    rows = conn.execute(
        """
        SELECT * FROM special_pool_entries
        WHERE pool_type = 'ssp' AND pattern_id = ? AND status IN ('active', 'breakout')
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
        latest_sp_date = r["latest_special_date"]
        trig_low = r["trigger_low"]

        # 1. Check if stock hit a NEW limit-up since `latest_special_date` up to `ref_date`
        new_zt = conn.execute(
            """
            SELECT MAX(trade_date) AS max_d
            FROM limit_up_records
            WHERE ts_code = ? AND trade_date > ? AND trade_date <= ? AND is_st = 0
            """,
            (code, latest_sp_date, ref_date),
        ).fetchone()
        if new_zt and new_zt["max_d"]:
            nz = str(new_zt["max_d"])
            if nz > last_zt:
                last_zt = nz
                conn.execute(
                    "UPDATE special_pool_entries SET last_zt_date = ?, status = 'breakout', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (last_zt, r["id"]),
                )
                if r["status"] != "breakout":
                    breakout_cnt += 1
                    _log_audit(
                        conn,
                        nz,
                        "breakout_zt",
                        code,
                        r["name"],
                        f"SSP 跟踪期间放量涨停爆发 ({nz})！已自动刷新10日有效期",
                    )

        # 2. Check expiration (> N trading days since last limit-up)
        days_since = _count_trading_days_between(conn, last_zt, ref_date)
        if days_since > max_days:
            reason = f"距最后涨停({last_zt})已过 {days_since} 个交易日 (超{max_days}日自动剔除)"
            conn.execute(
                """
                UPDATE special_pool_entries
                SET status = 'removed', removed_date = ?, remove_reason = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (ref_date, reason, r["id"]),
            )
            _log_audit(conn, ref_date, "remove_expired", code, r["name"], reason)
            expired_cnt += 1
            continue

        # 3. Optional breakdown removal (heavy drop below doji low after entering SSP)
        if remove_brk and trig_low and trig_low > 0 and r["status"] != "breakout":
            bad_bar = conn.execute(
                """
                SELECT trade_date, close, pct_chg, vol
                FROM daily_bars
                WHERE ts_code = ? AND trade_date > ? AND trade_date <= ?
                  AND close < ? AND pct_chg <= ?
                ORDER BY trade_date DESC LIMIT 1
                """,
                (code, latest_sp_date, ref_date, trig_low * 0.992, brk_pct),
            ).fetchone()
            if bad_bar:
                reason = f"{bad_bar['trade_date']} 破位大阴({bad_bar['pct_chg']:.1f}%)跌破十字星低点({trig_low:.2f})"
                conn.execute(
                    """
                    UPDATE special_pool_entries
                    SET status = 'removed', removed_date = ?, remove_reason = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (ref_date, reason, r["id"]),
                )
                _log_audit(conn, ref_date, "remove_breakdown", code, r["name"], reason)
                breakdown_cnt += 1

    return {
        "checked": len(rows),
        "expired": expired_cnt,
        "breakdown": breakdown_cnt,
        "breakout": breakout_cnt,
    }


def rollover_special_to_ssp(
    conn: sqlite3.Connection,
    today_iso: str,
    cfg: Optional[Dict[str, Any]] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Morning 09:15 atomic rollover:
      - Moves ALL prior-day active `Special` stocks into `SSP` (incrementing `hit_count` if already in SSP)
      - Empties `Special` (closing it cleanly for morning trading)
      - Runs `clean_ssp_pool` to remove expired (>10 trading days) & broken-down stocks
      - Records `special_last_rollover_date = today_iso` so it runs exactly once per trading day.
    """
    c = cfg or get_special_config(conn)
    row_lr = conn.execute("SELECT value FROM app_settings WHERE key = ?", (ROLLOVER_SETTING_KEY,)).fetchone()
    last_roll = row_lr["value"] if row_lr else ""
    if not force and last_roll >= today_iso:
        return {"skipped": True, "moved": 0, "last_rollover_date": last_roll}

    sp_rows = conn.execute(
        """
        SELECT * FROM special_pool_entries
        WHERE pool_type = 'special' AND pattern_id = ?
          AND status = 'active'
          AND latest_special_date < ?
        """,
        (PATTERN_ID, today_iso),
    ).fetchall()

    moved = 0
    for r in sp_rows:
        if (r["board_type"] or "main") != "main":
            continue
        code = r["ts_code"]
        ex_ssp = conn.execute(
            "SELECT * FROM special_pool_entries WHERE pool_type = 'ssp' AND pattern_id = ? AND ts_code = ?",
            (PATTERN_ID, code),
        ).fetchone()
        if ex_ssp:
            new_hits = (int(ex_ssp["hit_count"] or 1) + 1) if ex_ssp["status"] != "removed" else 1
            first_d = ex_ssp["first_special_date"] if ex_ssp["status"] != "removed" else r["first_special_date"]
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
                    ex_ssp["id"],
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
                    'ssp', ?, ?, ?, ?, ?,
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
        _log_audit(
            conn,
            today_iso,
            "move_to_ssp",
            code,
            r["name"],
            f"早盘自动由 Special({r['latest_special_date']}) 迁入 SSP 追踪池",
        )
        moved += 1

    # Close / clear Special entries from previous dates
    conn.execute(
        "DELETE FROM special_pool_entries WHERE pool_type = 'special' AND pattern_id = ? AND latest_special_date < ?",
        (PATTERN_ID, today_iso),
    )

    # Clean expired / broken-down SSP stocks
    cleanup = clean_ssp_pool(conn, today_iso, c)

    conn.execute(
        """
        INSERT INTO app_settings (key, value, updated_at)
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
        """,
        (ROLLOVER_SETTING_KEY, today_iso),
    )
    sync_special_watchlist_groups(conn, today_iso)
    return {"skipped": False, "moved": moved, "cleanup": cleanup, "rollover_date": today_iso}


def sync_special_watchlist_groups(conn: sqlite3.Connection, ref_date: str) -> Dict[str, int]:
    """Keep pinned `⚡ Special` and `🛡️ SSP` watchlist groups synchronized for instant chart flipping & radar monitoring."""
    from backend.core.automation import _upsert_auto_group

    cfg = get_special_config(conn)
    win = get_special_window_status(conn, cfg)

    sp_items: List[Dict[str, Any]] = []
    if win["effective_open"]:
        for r in conn.execute(
            """
            SELECT ts_code, latest_special_date, trigger_close, trigger_body_pct, trigger_shrink_ratio, pattern_grade, meta_json
            FROM special_pool_entries
            WHERE pool_type = 'special' AND pattern_id = ? AND status = 'active'
            ORDER BY pattern_score DESC
            """,
            (PATTERN_ID,),
        ).fetchall():
            meta = {}
            try:
                meta = json.loads(r["meta_json"] or "{}")
            except Exception:
                pass
            sp_items.append(
                {
                    "ts_code": r["ts_code"],
                    "added_date": r["latest_special_date"],
                    "added_price": r["trigger_close"],
                    "tag": f"{r['pattern_grade']}·星{r['trigger_body_pct']:.1f}%",
                    "remark": f"缩量{round((r['trigger_shrink_ratio'] or 0)*100)}% {meta.get('pos_tag', '')} {meta.get('reason', '')}".strip(),
                }
            )

    ssp_items: List[Dict[str, Any]] = []
    for r in conn.execute(
        """
        SELECT ts_code, latest_special_date, last_zt_date, trigger_close, trigger_body_pct, trigger_shrink_ratio, hit_count, pattern_grade, status, meta_json
        FROM special_pool_entries
        WHERE pool_type = 'ssp' AND pattern_id = ? AND status IN ('active', 'breakout')
        ORDER BY (status = 'breakout') DESC, latest_special_date DESC, pattern_score DESC
        """,
        (PATTERN_ID,),
    ).fetchall():
        meta = {}
        try:
            meta = json.loads(r["meta_json"] or "{}")
        except Exception:
            pass
        tag = "🎉已涨停爆发" if r["status"] == "breakout" else (
            f"连续{r['hit_count']}星" if (r["hit_count"] or 1) >= 2 else f"{r['latest_special_date'][5:]}入星"
        )
        ssp_items.append(
            {
                "ts_code": r["ts_code"],
                "added_date": r["latest_special_date"],
                "added_price": r["trigger_close"],
                "tag": tag,
                "remark": f"末涨停{r['last_zt_date'][5:]} · 缩{round((r['trigger_shrink_ratio'] or 0)*100)}% · {meta.get('reason', '')}".strip(),
            }
        )

    sp_cnt = _upsert_auto_group(
        conn,
        name="⚡ Special (尾盘缩量星)",
        group_type="special_live",
        color="#F59E0B",
        ref_date=win["active_date"],
        sort_order=1,
        items=sp_items,
        meta={
            "pool": "special",
            "special_open": win["effective_open"],
            "phase_label": win["phase_label"],
            "desc": "每日14:00开放：10日内涨停+爆量后缩量趋势+实体<1%十字星",
        },
    )
    ssp_cnt = _upsert_auto_group(
        conn,
        name="🛡️ SSP (十字星追踪池)",
        group_type="special_ssp",
        color="#06B6D4",
        ref_date=ref_date,
        sort_order=2,
        items=ssp_items,
        meta={
            "pool": "ssp",
            "desc": "早盘自动承接昨日Special标的，超10交易日无新涨停或破位自动淘汰",
        },
    )
    return {"special": sp_cnt, "ssp": ssp_cnt}


def _bootstrap_initial_pools_if_empty(conn: sqlite3.Connection, cfg: Dict[str, Any], win: Dict[str, Any]) -> None:
    """On first ever launch, seed SSP from prior 3 trading days + Special from active_date so UI is immediately rich."""
    seeded = conn.execute("SELECT value FROM app_settings WHERE key = ?", (SEEDED_SETTING_KEY,)).fetchone()
    if seeded and seeded["value"] == "1":
        return

    existing_cnt = conn.execute("SELECT COUNT(*) FROM special_pool_entries").fetchone()[0]
    if existing_cnt > 0:
        conn.execute(
            "INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES (?, '1', CURRENT_TIMESTAMP)",
            (SEEDED_SETTING_KEY,),
        )
        return

    active_d = win["active_date"]
    recent_dates = _get_trading_dates_up_to(conn, active_d, limit=4)
    # Seed SSP with prior 3 trading days' historical matches (then clean expired/broken-down)
    prior_dates = [d for d in recent_dates if d < active_d][-3:]
    for pd in prior_dates:
        scan = scan_special_candidates(conn, pd, cfg, use_live_quotes=False)
        for m in scan["matches"]:
            meta_payload = {
                "doji_shape": m["doji_shape"],
                "pos_tag": m["pos_tag"],
                "hold_zt_open": m["hold_zt_open"],
                "dist_zt_open_pct": m["dist_zt_open_pct"],
                "days_since_zt": m["days_since_zt"],
                "days_after_peak": m["days_after_peak"],
                "zt_count_10d": m["zt_count_10d"],
                "max_lb_10d": m["max_lb_10d"],
                "bounce_days": m["bounce_days"],
                "amp_pct": m["amp_pct"],
                "upper_shadow_pct": m["upper_shadow_pct"],
                "lower_shadow_pct": m["lower_shadow_pct"],
                "today_vol_raw": m["today_vol_raw"],
                "today_vol_eff": m["today_vol_eff"],
                "is_projected_vol": False,
                "raw_shrink_pct": m["raw_shrink_pct"],
                "amount_yi": m["amount_yi"],
                "reason": m["reason"],
                "concepts": m["concepts"],
                "vol_sparkline": m["vol_sparkline"],
                "circ_mv": m["circ_mv"],
                "ma5": m["ma5"],
                "ma10": m["ma10"],
            }
            conn.execute(
                """
                INSERT INTO special_pool_entries (
                    pool_type, pattern_id, ts_code, name, industry, board_type,
                    first_special_date, latest_special_date, entered_ssp_date,
                    last_zt_date, peak_vol_date, trigger_close, trigger_low,
                    trigger_pct_chg, trigger_body_pct, trigger_shrink_ratio,
                    hit_count, pattern_grade, pattern_score, status, meta_json, updated_at
                ) VALUES (
                    'ssp', ?, ?, ?, ?, ?,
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
    clean_ssp_pool(conn, active_d, cfg)

    # Seed Special if currently open (post-close / overnight / live >= 14:00)
    if win["effective_open"]:
        sp_scan = scan_special_candidates(conn, active_d, cfg, use_live_quotes=win["is_live_scan"])
        persist_special_scan(conn, sp_scan, is_live_session=win["is_live_scan"])

    conn.execute(
        "INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES (?, '1', CURRENT_TIMESTAMP)",
        (SEEDED_SETTING_KEY,),
    )
    sync_special_watchlist_groups(conn, active_d)


def get_special_dashboard_state(
    conn: sqlite3.Connection,
    trade_date: Optional[str] = None,
    force_scan: bool = False,
) -> Dict[str, Any]:
    """
    Main unified API payload for the Special & SSP Pattern Hunter page:
      - Ensures morning rollover happened if trading day >= 09:15
      - Bootstraps historical SSP/Special on first launch
      - Runs live or cached scan for Special when open (or historical preview if `trade_date` < active_date)
      - Overlays live Tencent quotes on SSP during trading hours so morning breakouts highlight immediately!
    """
    cfg = get_special_config(conn)
    win = get_special_window_status(conn, cfg)
    _bootstrap_initial_pools_if_empty(conn, cfg, win)

    # Ensure morning rollover happened once >= 09:15 on a trading day
    if win["is_trading_day"] and datetime.datetime.now().strftime("%H:%M") >= win["rollover_time"]:
        rollover_special_to_ssp(conn, win["today"], cfg, force=False)

    # Historical replay mode when user selects an older date in Time Machine
    is_historical_view = bool(trade_date and trade_date < win["active_date"])
    target_date = trade_date if is_historical_view else win["active_date"]

    scan_meta = {"candidate_count": 0, "elapsed_ms": 0.0, "vol_progress_ratio": win["vol_progress_ratio"]}
    special_items: List[Dict[str, Any]] = []
    detached_items: List[Dict[str, Any]] = []

    if is_historical_view:
        # Pure historical scan on `target_date` (does NOT overwrite live Special table!)
        scan = scan_special_candidates(conn, target_date, cfg, use_live_quotes=False)
        scan_meta["candidate_count"] = scan["candidate_count"]
        scan_meta["elapsed_ms"] = scan["elapsed_ms"]
        special_items = scan["matches"]
    else:
        # Live / current active_date mode
        if win["effective_open"]:
            need_scan = force_scan or win["is_live_scan"]
            if not need_scan:
                cur_rows = conn.execute(
                    "SELECT meta_json FROM special_pool_entries WHERE pool_type='special' AND pattern_id=? AND latest_special_date=?",
                    (PATTERN_ID, target_date),
                ).fetchall()
                if not cur_rows:
                    need_scan = True
                elif not any('"ma5_trend_tag"' in (r["meta_json"] or "") for r in cur_rows):
                    # Auto-refresh stale snapshot once so V3.4.3 MA5-hover + burst tags apply immediately
                    need_scan = True
            if need_scan:
                # Use live Tencent quotes when in live session OR today has no archived daily_bars yet
                bar_cnt = conn.execute("SELECT COUNT(*) FROM daily_bars WHERE trade_date=?", (target_date,)).fetchone()[0]
                use_live = win["is_live_scan"] or (target_date == win["today"] and bar_cnt < 3000)
                scan = scan_special_candidates(conn, target_date, cfg, use_live_quotes=use_live)
                scan_meta["candidate_count"] = scan["candidate_count"]
                scan_meta["elapsed_ms"] = scan["elapsed_ms"]
                scan_meta["vol_progress_ratio"] = scan["vol_progress_ratio"]
                persist_special_scan(conn, scan, is_live_session=win["is_live_scan"])
                sync_special_watchlist_groups(conn, target_date)

            # Read persisted Special entries (active + detached)
            for r in conn.execute(
                """
                SELECT * FROM special_pool_entries
                WHERE pool_type = 'special' AND pattern_id = ? AND latest_special_date = ?
                  AND status IN ('active', 'detached_up', 'detached_down')
                ORDER BY pattern_score DESC, trigger_body_pct ASC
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
                    special_items.append(entry)
                else:
                    detached_items.append(entry)

    # Load active + breakout SSP pool & enrich with live/latest quotes + remaining trading days!
    ssp_rows = conn.execute(
        """
        SELECT * FROM special_pool_entries
        WHERE pool_type = 'ssp' AND pattern_id = ? AND status IN ('active', 'breakout')
        ORDER BY (status = 'breakout') DESC, latest_special_date DESC, pattern_score DESC
        """,
        (PATTERN_ID,),
    ).fetchall()

    ssp_codes = [r["ts_code"] for r in ssp_rows]
    ssp_quote_map: Dict[str, Dict[str, Any]] = {}
    ssp_bar_map: Dict[str, Dict[str, Any]] = {}
    if ssp_codes:
        ph = ",".join("?" for _ in ssp_codes)
        ref_bar_d = win["active_date"]
        for b in conn.execute(
            f"SELECT ts_code, close, pct_chg, vol, amount FROM daily_bars WHERE trade_date = ? AND ts_code IN ({ph})",
            [ref_bar_d, *ssp_codes],
        ).fetchall():
            ssp_bar_map[b["ts_code"]] = dict(b)
        if win["is_live_session"]:
            snap_ssp = fetch_tencent_batch(ssp_codes)
            ssp_quote_map = {q["ts_code"]: q for q in snap_ssp.get("quotes") or []}

    max_zt_days = int(cfg["ssp_expire_zt_days"])
    ssp_items: List[Dict[str, Any]] = []
    for r in ssp_rows:
        code = r["ts_code"]
        meta = {}
        try:
            meta = json.loads(r["meta_json"] or "{}")
        except Exception:
            pass
        lq = ssp_quote_map.get(code)
        lb = ssp_bar_map.get(code)
        curr_price = (lq["price"] if (lq and lq.get("price")) else None) or (lb["close"] if lb else r["trigger_close"])
        curr_pct = (lq["pct_chg"] if lq else None)
        if curr_pct is None and lb:
            curr_pct = lb["pct_chg"]
        curr_amt_yi = (
            round((lq.get("amount_wan") or 0.0) / 1e4, 2)
            if lq
            else (round(float(lb["amount"] or 0.0) / 1e8, 2) if lb else meta.get("amount_yi"))
        )
        vol_ratio = lq.get("volume_ratio") if lq else None
        is_live_surge = bool(
            (lq and lq.get("is_limit_up"))
            or (curr_pct is not None and curr_pct >= 3.0 and (vol_ratio is None or vol_ratio >= 1.4))
        )
        gain_since = (
            round((curr_price / r["trigger_close"] - 1.0) * 100.0, 2)
            if (curr_price and r["trigger_close"] and r["trigger_close"] > 0)
            else None
        )
        days_since_zt = _count_trading_days_between(conn, r["last_zt_date"], win["active_date"])
        days_remaining = max(0, max_zt_days - days_since_zt)
        days_tracked = _count_trading_days_between(conn, r["latest_special_date"], win["active_date"])

        ssp_items.append(
            {
                "id": r["id"],
                "ts_code": code,
                "name": r["name"],
                "industry": r["industry"],
                "board_type": r["board_type"],
                "first_special_date": r["first_special_date"],
                "latest_special_date": r["latest_special_date"],
                "entered_ssp_date": r["entered_ssp_date"],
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

    # Hydrate 09:25 call-auction diagnostics on active SSP items (for morning ignition & hold/sell radar)
    if ssp_items:
        auc_map = fetch_call_auction_batch(
            conn,
            [x["ts_code"] for x in ssp_items],
            target_date=win["active_date"],
            use_live=bool(win.get("is_live_session") or win.get("market_phase") in ("auction", "pre_open")),
        )
        for it in ssp_items:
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

    # Sort SSP: live surging/breakout first -> auction ignition -> highest gain -> newest special date
    ssp_items.sort(
        key=lambda x: (
            0 if x["is_live_surge"] else (1 if x.get("auction_level") == "ignite" else (2 if x["status"] == "breakout" else 3)),
            -(x["current_pct_chg"] if x["current_pct_chg"] is not None else -99.0),
            -(int(x["latest_special_date"].replace("-", "")) if x["latest_special_date"] else 0),
        )
    )

    # Hydrate latest limit-up seal / max-seal / board-turnover metrics on ALL Special, Detached & SSP items
    # (so existing persisted entries immediately reflect backfilled max-seal & board-turnover data!)
    all_hydrate = special_items + detached_items + ssp_items
    pair_keys = list({(x["ts_code"], x["last_zt_date"]) for x in all_hydrate if x.get("ts_code") and x.get("last_zt_date")})
    if pair_keys:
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

        for item in all_hydrate:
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

    # Recent audit log (Special/SSP suite only)
    audit_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM special_pool_audit_log WHERE COALESCE(suite, 'special') = 'special' ORDER BY id DESC LIMIT 60"
        ).fetchall()
    ]

    regime_info = (scan_meta or {}).get("market_regime") or get_point_in_time_market_regime(
        conn, target_date, use_live_quotes=bool(not is_historical_view and win.get("is_live_scan"))
    )

    # Normalize trigger metadata defaults for older persisted items
    for it in special_items + detached_items + ssp_items:
        bt = str(it.get("board_type") or "main")
        tt = str(it.get("trigger_type") or "zt")
        it["trigger_type"] = tt
        if not it.get("trigger_label"):
            it["trigger_label"] = "20cm涨停·参考" if (tt == "zt" and bt != "main") else ("涨停" if tt == "zt" else tt)
        if "ref_only" not in it:
            it["ref_only"] = bool(bt != "main")

    top3_inds = get_top3_hot_industries_3d(conn, target_date)
    sector_ignition = detect_sector_ignition_signals(conn, target_date, special_items, top3_industries=top3_inds, days=3, limit=8)

    return {
        "window": win,
        "config": cfg,
        "is_historical_view": is_historical_view,
        "view_date": target_date,
        "scan_meta": scan_meta,
        "market_regime": regime_info,
        "sector_ignition": sector_ignition,
        "summary": {
            "special_count": len(special_items),
            "special_s_grade": sum(1 for x in special_items if x.get("pattern_grade") == "S"),
            "burst_count": sum(1 for x in special_items if x.get("burst_tag")),
            "ma5_hover_count": sum(1 for x in special_items if x.get("is_ma5_hover")),
            "zt_count": sum(1 for x in special_items if x.get("trigger_type", "zt") == "zt"),
            "surge_count": sum(1 for x in special_items if x.get("trigger_type") == "surge"),
            "broken_count": sum(1 for x in special_items if x.get("trigger_type") == "broken"),
            "ref_20cm_count": sum(1 for x in special_items if x.get("ref_only")),
            "detached_count": len(detached_items),
            "ssp_count": len(ssp_items),
            "ssp_surge_count": sum(1 for x in ssp_items if x["is_live_surge"]),
            "ssp_auction_ignite_count": sum(1 for x in ssp_items if x.get("auction_level") == "ignite"),
            "ssp_breakout_count": sum(1 for x in ssp_items if x["status"] == "breakout"),
        },
        "special_items": special_items,
        "detached_items": detached_items,
        "ssp_items": ssp_items,
        "audit_log": audit_rows,
    }


def backtest_special_pattern(
    conn: sqlite3.Connection,
    end_date: Optional[str] = None,
    days: int = 20,
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Quick multi-day forward return verification of the Special Shrinking-Doji pattern over recent N trading days."""
    t0 = time.time()
    c = cfg or get_special_config(conn)
    ed = end_date
    if not ed:
        r = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
        ed = r[0] if (r and r[0]) else datetime.date.today().isoformat()

    all_dates = _get_trading_dates_up_to(conn, ed, limit=days + 4)
    if len(all_dates) < 5:
        return {"days": 0, "total_signals": 0, "metrics": {}, "samples": []}

    # Exclude last 1 date so next-1d forward return is measurable
    eval_dates = all_dates[:-1][-days:]
    date_to_idx = {d: i for i, d in enumerate(all_dates)}

    samples: List[Dict[str, Any]] = []
    for d in eval_dates:
        scan = scan_special_candidates(conn, d, c, use_live_quotes=False)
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
                    "body_pct": m["body_pct"],
                    "shrink_pct": m["shrink_pct"],
                    "pos_tag": m["pos_tag"],
                    "doji_shape": m["doji_shape"],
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

    s_only = [x for x in samples if x["pattern_grade"] == "S"]
    hold_only = [x for x in samples if x["pos_tag"] == "守起涨位"]
    samples.sort(key=lambda x: (-int(x["trade_date"].replace("-", "")), -x["ret_3d_max"]))

    return {
        "start_date": eval_dates[0],
        "end_date": eval_dates[-1],
        "days": len(eval_dates),
        "total_signals": len(samples),
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
        "metrics": {
            "all": _agg(samples),
            "s_grade": _agg(s_only),
            "hold_zt_open": _agg(hold_only),
        },
        "samples": samples[:80],
    }
