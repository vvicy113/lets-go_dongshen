"""
A-Share Short-Term Regulatory Deviation Tracker (严重异动红线倒计时) & Multi-Board (N天M板) Engine.
Computes:
  - 10-trading-day cumulative closing deviation vs board benchmark index (100% redline)
  - 30-trading-day cumulative closing deviation vs board benchmark index (200% redline)
  - Exact next-day % gain threshold that would trigger severe abnormal volatility suspension watch
  - Days remaining until the largest surge day rolls out of the 10-day window
  - True N天M板 multi-board tags (e.g., 8天6板, 12天9板) for反包/趋势总龙头
"""
import sqlite3
from collections import defaultdict
from typing import Any, Dict, List, Optional

from backend.core.stock_utils import parse_board_info

BENCHMARK_BY_BOARD = {
    "chinext": "399006.SZ",
    "star": "000688.SH",
    "bse": "899050.BJ",
}


def _benchmark_for_stock(ts_code: str, board: Optional[str] = None) -> str:
    b = board or parse_board_info(ts_code)[1]
    if b in BENCHMARK_BY_BOARD:
        return BENCHMARK_BY_BOARD[b]
    return "000001.SH" if ts_code.upper().endswith(".SH") else "399001.SZ"


def _adj_close_series(rows: List[dict]) -> List[Dict[str, Any]]:
    """Forward-adjust a short slice of daily_bars so splits/ex-div don't distort 10d/30d cumulative returns."""
    n = len(rows)
    if n == 0:
        return []
    factors = [1.0] * n
    cum = 1.0
    for i in range(n - 1, 0, -1):
        prev_c = rows[i - 1]["close"]
        curr_pre = rows[i]["pre_close"]
        if prev_c and prev_c > 0 and curr_pre and curr_pre > 0:
            if abs(curr_pre - prev_c) > max(0.015, prev_c * 0.002):
                ratio = curr_pre / prev_c
                if 0.05 < ratio < 20.0:
                    cum *= ratio
        factors[i - 1] = cum
    out = []
    for i, r in enumerate(rows):
        out.append(
            {
                "trade_date": r["trade_date"],
                "close": r["close"] * factors[i],
                "pct_chg": r["pct_chg"],
            }
        )
    return out


def calc_regulatory_status(
    conn: sqlite3.Connection,
    ts_code: str,
    trade_date: str,
    board: Optional[str] = None,
) -> Dict[str, Any]:
    bm_code = _benchmark_for_stock(ts_code, board)
    b = board or parse_board_info(ts_code)[1]
    limit_cap = 30.0 if b == "bse" else (20.0 if b in ("chinext", "star") else 10.0)

    bar_rows = conn.execute(
        """
        SELECT trade_date, close, pre_close, pct_chg
        FROM daily_bars
        WHERE ts_code = ? AND trade_date <= ?
        ORDER BY trade_date DESC
        LIMIT 32
        """,
        (ts_code, trade_date),
    ).fetchall()
    if len(bar_rows) < 2:
        return {
            "ts_code": ts_code,
            "benchmark": bm_code,
            "dev_10d": 0.0,
            "dev_30d": 0.0,
            "stock_ret_10d": 0.0,
            "stock_ret_30d": 0.0,
            "next_day_trigger_10d_pct": None,
            "next_day_trigger_30d_pct": None,
            "rolloff_days_10d": None,
            "risk_level": "safe",
            "badge": "",
        }

    bars = _adj_close_series([dict(r) for r in reversed(bar_rows)])
    dates = [x["trade_date"] for x in bars]
    ph = ",".join("?" for _ in dates)
    idx_map = dict(
        conn.execute(
            f"SELECT trade_date, close FROM index_daily WHERE ts_code = ? AND trade_date IN ({ph})",
            [bm_code, *dates],
        ).fetchall()
    )

    cur_close = bars[-1]["close"]
    cur_date = bars[-1]["trade_date"]
    cur_idx = idx_map.get(cur_date)

    def _window_dev(k: int):
        if len(bars) <= k:
            base_bar = bars[0]
        else:
            base_bar = bars[-(k + 1)]
        base_c = base_bar["close"]
        s_ret = ((cur_close / base_c) - 1.0) * 100.0 if base_c > 0 else 0.0
        base_idx = idx_map.get(base_bar["trade_date"])
        i_ret = ((cur_idx / base_idx) - 1.0) * 100.0 if (cur_idx and base_idx and base_idx > 0) else 0.0
        return round(s_ret, 2), round(s_ret - i_ret, 2)

    s_ret_10, dev_10 = _window_dev(10)
    s_ret_30, dev_30 = _window_dev(30)

    # Next-day trigger threshold: tomorrow becomes day t+1, so 10-day window base shifts to bars[-10] (if len>=10)
    def _next_trigger(k: int, redline: float) -> Optional[float]:
        if len(bars) < k:
            base_bar = bars[0]
        else:
            base_bar = bars[-k]
        base_c = base_bar["close"]
        if base_c <= 0 or cur_close <= 0:
            return None
        base_idx = idx_map.get(base_bar["trade_date"])
        i_ret = ((cur_idx / base_idx) - 1.0) * 100.0 if (cur_idx and base_idx and base_idx > 0) else 0.0
        # Need (next_close / base_c - 1)*100 - i_ret >= redline
        target_close = base_c * (1.0 + (redline + i_ret) / 100.0)
        needed_pct = (target_close / cur_close - 1.0) * 100.0
        return round(needed_pct, 2)

    trig_10 = _next_trigger(10, 100.0)
    trig_30 = _next_trigger(30, 200.0)

    # Roll-off countdown: days until earliest big surge (>=7%) in last 10 trading days exits the 10-day window
    recent_10 = bars[-10:]
    rolloff_days = None
    for idx_pos, rb in enumerate(recent_10):
        if (rb.get("pct_chg") or 0.0) >= 7.0:
            rolloff_days = idx_pos + 1  # number of trading days until this bar drops out
            break

    risk_level = "safe"
    badge = ""
    if dev_10 >= 100.0 or dev_30 >= 200.0:
        risk_level = "triggered"
        badge = f"已触异动(10日{dev_10:+.0f}%)" if dev_10 >= 100.0 else f"已触30日异动({dev_30:+.0f}%)"
    elif (trig_10 is not None and trig_10 <= limit_cap + 0.5) or (trig_30 is not None and trig_30 <= limit_cap + 0.5):
        risk_level = "imminent"
        min_t = min(x for x in (trig_10, trig_30) if x is not None)
        badge = f"明{min_t:+.1f}%触异动"
    elif dev_10 >= 65.0 or dev_30 >= 140.0:
        risk_level = "watch"
        badge = f"10日偏离{dev_10:+.0f}%" if dev_10 >= 65.0 else f"30日偏离{dev_30:+.0f}%"

    return {
        "ts_code": ts_code,
        "benchmark": bm_code,
        "dev_10d": dev_10,
        "dev_30d": dev_30,
        "stock_ret_10d": s_ret_10,
        "stock_ret_30d": s_ret_30,
        "next_day_trigger_10d_pct": trig_10,
        "next_day_trigger_30d_pct": trig_30,
        "rolloff_days_10d": rolloff_days,
        "risk_level": risk_level,
        "badge": badge,
    }


def compute_multi_board_summary(
    conn: sqlite3.Connection,
    trade_date: str,
    lookback_days: int = 15,
) -> Dict[str, Any]:
    """
    Compute rolling `N天M板` tags for all stocks that hit limit-up within recent `lookback_days`
    trading days up to `trade_date`, and identify non-consecutive total/rebound trend leaders!
    """
    date_rows = conn.execute(
        """
        SELECT trade_date FROM market_daily_stats
        WHERE trade_date <= ?
        ORDER BY trade_date DESC
        LIMIT ?
        """,
        (trade_date, lookback_days),
    ).fetchall()
    if not date_rows:
        return {"tag_map": {}, "trend_leaders": []}

    window_dates = [r["trade_date"] for r in reversed(date_rows)]
    date_pos = {d: i for i, d in enumerate(window_dates)}
    start_d = window_dates[0]

    zt_rows = conn.execute(
        """
        SELECT trade_date, ts_code, name, lianban_days, reason, industry,
               board_type, seal_style, kpl_status, circ_mv, close_price
        FROM limit_up_records
        WHERE trade_date BETWEEN ? AND ? AND is_st = 0
        ORDER BY trade_date ASC
        """,
        (start_d, trade_date),
    ).fetchall()

    dates_by_code: Dict[str, List[int]] = defaultdict(list)
    latest_rec: Dict[str, dict] = {}
    today_zt_set = set()
    for r in zt_rows:
        code = r["ts_code"]
        pos = date_pos.get(r["trade_date"])
        if pos is None:
            continue
        dates_by_code[code].append(pos)
        latest_rec[code] = dict(r)
        if r["trade_date"] == trade_date:
            today_zt_set.add(code)

    tag_map: Dict[str, str] = {}
    candidates = []
    cur_pos = len(window_dates) - 1

    for code, positions in dates_by_code.items():
        m = len(positions)
        if m < 2:
            continue
        span_days = (positions[-1] - positions[0]) + 1
        rec = latest_rec[code]
        is_today = code in today_zt_set
        lb_today = int(rec["lianban_days"] or 1) if is_today else 0
        # Build N天M板 tag when non-consecutive (span > m) or >=3 boards
        if span_days > m and m >= 2:
            tag = f"{span_days}天{m}板"
        elif m >= 3:
            tag = f"{m}连板" if span_days == m else f"{span_days}天{m}板"
        else:
            tag = ""
        if tag:
            tag_map[code] = tag

        # Surface high-recognition trend/rebound leaders: >=3 limit-ups in 15 days and active within last 3 days
        if m >= 3 and (cur_pos - positions[-1]) <= 3:
            candidates.append(
                {
                    "ts_code": code,
                    "name": rec["name"],
                    "boards_15d": m,
                    "span_days": span_days,
                    "multi_board_tag": f"{span_days}天{m}板" if span_days > m else f"{m}连板",
                    "lianban_days": lb_today,
                    "is_today_zt": is_today,
                    "reason": rec["reason"],
                    "industry": rec["industry"],
                    "board_type": rec["board_type"],
                    "circ_mv": rec["circ_mv"],
                }
            )

    candidates.sort(key=lambda x: (-x["boards_15d"], -int(x["is_today_zt"]), -x["lianban_days"], x["span_days"]))
    top_leaders = candidates[:12]

    # Attach exact regulatory status & today's pct_chg to top_leaders
    if top_leaders:
        codes = [x["ts_code"] for x in top_leaders]
        ph = ",".join("?" for _ in codes)
        bar_map = {
            r["ts_code"]: dict(r)
            for r in conn.execute(
                f"SELECT ts_code, close, pct_chg, amount FROM daily_bars WHERE trade_date=? AND ts_code IN ({ph})",
                [trade_date, *codes],
            ).fetchall()
        }
        for item in top_leaders:
            b = bar_map.get(item["ts_code"])
            item["pct_chg"] = round(b["pct_chg"], 2) if b else None
            item["close"] = b["close"] if b else None
            item["amount_yi"] = round((b["amount"] or 0.0) / 1e8, 2) if b else None
            item["regulatory"] = calc_regulatory_status(conn, item["ts_code"], trade_date, item["board_type"])

    return {"tag_map": tag_map, "trend_leaders": top_leaders}
