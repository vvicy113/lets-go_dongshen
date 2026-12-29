"""
Limit-up board quality metrics engine (最大封单额、涨停板上成交额、封后成交额、封单留存率、封成比、封流比).
Used across Daily Review Ladder, K-line ZT gene strip, Live ZT pools, and Special / SSP Pattern Hunter.
"""
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from backend.ingestion.minute_extractor import _parse_minute_csv, _read_day_csv_from_local, _fetch_free_5min_day_fallback


def _clean_pos(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f if f > 0 else None
    except Exception:
        return None


def compute_zt_derived_metrics(
    seal_amount: Optional[float],
    max_seal_amount: Optional[float],
    turnover_amount: Optional[float],
    board_turnover_amount: Optional[float] = None,
    post_seal_turnover_amount: Optional[float] = None,
    circ_mv: Optional[float] = None,
    free_float: Optional[float] = None,
    open_times: int = 0,
    seal_style: str = "",
) -> Dict[str, Any]:
    """
    Compute canonical derived A-share limit-up seal & board-turnover metrics.
    All monetary inputs/outputs are in 万元 except circ_mv/free_float (亿元).
    """
    seal = _clean_pos(seal_amount)
    raw_max = _clean_pos(max_seal_amount)
    max_seal = max(raw_max, seal) if (raw_max is not None and seal is not None) else (raw_max if raw_max is not None else None)
    turnover = _clean_pos(turnover_amount)
    board_amt = _clean_pos(board_turnover_amount)
    post_amt = _clean_pos(post_seal_turnover_amount)
    float_yi = _clean_pos(free_float) or _clean_pos(circ_mv)

    # Seal retain ratio = closing seal / intraday max seal (%)
    seal_retain: Optional[float] = None
    if seal is not None and max_seal is not None and max_seal > 0:
        seal_retain = round(min(100.0, (seal / max_seal) * 100.0), 1)

    # Board turnover share of total daily turnover (%)
    board_ratio: Optional[float] = None
    if board_amt is not None and turnover is not None and turnover > 0:
        board_ratio = round(min(100.0, (board_amt / turnover) * 100.0), 1)

    # Seal-to-turnover ratios (封成比 / 最大封成比)
    seal_to_turnover: Optional[float] = None
    if seal is not None and turnover is not None and turnover > 0:
        seal_to_turnover = round(seal / turnover, 2)

    max_seal_to_turnover: Optional[float] = None
    if max_seal is not None and turnover is not None and turnover > 0:
        max_seal_to_turnover = round(max_seal / turnover, 2)

    # Seal-to-float % (封流比 = 封单 / 实际流通盘 %)
    seal_to_float_pct: Optional[float] = None
    if seal is not None and float_yi is not None and float_yi > 0:
        seal_to_float_pct = round(seal / (float_yi * 1e4) * 100.0, 2)

    max_seal_to_float_pct: Optional[float] = None
    if max_seal is not None and float_yi is not None and float_yi > 0:
        max_seal_to_float_pct = round(max_seal / (float_yi * 1e4) * 100.0, 2)

    # Diagnostic quality tag for rapid review & Special filtering
    # V3.5 Bugfix: Check `yizi` BEFORE `巨单强封`/`强封锁筹`! Previously 87% of yizi boards
    # (320/366 in Special, -0.63% 3/3 negative) were misclassified as 巨单强封/强封锁筹 (+4 bonus).
    ot = int(open_times or 0)
    tag = ""
    if max_seal is not None and max_seal >= 5000 and seal_retain is not None and seal_retain < 22.0 and (ot >= 1 or (board_amt or 0) >= 30000):
        tag = "撤单漏单"
    elif seal_style == "yizi":
        tag = "缩量一字" if (turnover or 0) < 15000 else "放量一字"
    elif (max_seal or seal or 0) >= 20000 and (seal or 0) >= 10000 and (seal_retain is None or seal_retain >= 45.0):
        tag = "巨单强封"
    elif (seal or 0) >= 8000 and ot <= 1 and (seal_retain is None or seal_retain >= 55.0):
        tag = "强封锁筹"
    elif ot >= 4 or (seal_style == "lan" and (seal or 0) < 3000):
        tag = "放量烂板"
    elif (seal or 0) >= 3000 and ot <= 2:
        tag = "健康换手"
    elif seal is not None and seal < 1500:
        tag = "弱封"

    return {
        "lu_limit_order": round(max_seal, 2) if max_seal is not None else None,
        "seal_retain_ratio": seal_retain,
        "board_turnover_amount": round(board_amt, 2) if board_amt is not None else None,
        "board_turnover_ratio": board_ratio,
        "post_seal_turnover_amount": round(post_amt, 2) if post_amt is not None else None,
        "seal_to_turnover": seal_to_turnover,
        "max_seal_to_turnover": max_seal_to_turnover,
        "seal_to_float_pct": seal_to_float_pct,
        "max_seal_to_float_pct": max_seal_to_float_pct,
        "zt_quality_tag": tag,
    }


def record_live_peak_seals(
    conn: sqlite3.Connection,
    trade_date: str,
    seal_wan_map: Dict[str, float],
) -> Dict[str, float]:
    """
    Atomically track the intraday running peak seal amount (万元) for each live limit-up stock,
    persisting across requests/restarts in `live_zt_peak_seal`, and returning the peak map.
    """
    if not trade_date:
        return {}
    rows = [(trade_date, c, round(float(v), 2)) for c, v in seal_wan_map.items() if c and v and v > 0]
    if rows:
        try:
            conn.executemany(
                """
                INSERT INTO live_zt_peak_seal (trade_date, ts_code, max_seal_amount, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                    max_seal_amount = MAX(live_zt_peak_seal.max_seal_amount, excluded.max_seal_amount),
                    updated_at = CURRENT_TIMESTAMP
                """,
                rows,
            )
            conn.commit()
        except Exception:
            pass

    out: Dict[str, float] = {}
    try:
        for r in conn.execute(
            "SELECT ts_code, max_seal_amount FROM live_zt_peak_seal WHERE trade_date = ?",
            (trade_date,),
        ).fetchall():
            out[r["ts_code"]] = float(r["max_seal_amount"] or 0.0)
    except Exception:
        pass
    return out


def _calc_board_turnover_from_points(
    points: List[Dict[str, Any]],
    zt_price: float,
    first_seal_hhmm: str = "",
) -> Tuple[Optional[float], Optional[float]]:
    """
    Compute (board_turnover_wan, post_seal_turnover_wan) from 1min/5min bars:
      - board_turnover_wan: sum of bar amounts where bar high >= zt_price - 0.005 (成交在涨停板上的资金)
      - post_seal_turnover_wan: sum of bar amounts where bar time >= first_seal_hhmm (首封之后的承接/烂板成交)
    """
    if not points or zt_price <= 0:
        return None, None
    thr = zt_price - max(0.005, zt_price * 0.0005)
    board_yuan = 0.0
    post_yuan = 0.0
    valid_fs = bool(first_seal_hhmm and first_seal_hhmm not in ("00:00", "00:0") and "09:25" <= first_seal_hhmm <= "15:00")
    for p in points:
        amt = float(p.get("amount") or 0.0)
        if amt <= 0:
            continue
        hi = float(p.get("high") or p.get("close") or 0.0)
        if hi >= thr:
            board_yuan += amt
        if valid_fs and str(p.get("time") or "") >= first_seal_hhmm:
            post_yuan += amt
    board_wan = round(board_yuan / 1e4, 2) if board_yuan > 0 else None
    post_wan = round(post_yuan / 1e4, 2) if (valid_fs and post_yuan > 0) else None
    return board_wan, post_wan


def enrich_limit_up_day_metrics(
    conn: sqlite3.Connection,
    trade_date: str,
    allow_remote_5min: bool = False,
) -> Dict[str, int]:
    """
    Enrich all `limit_up_records` on `trade_date` with:
      1. Missing `turnover_amount` (万元) & `close_price` from `daily_bars`
      2. Tracked live intraday `max_seal_amount` -> `lu_limit_order` (never overwriting higher KPL official value)
      3. Exact `board_turnover_amount` (板上成交额, 万元) & `post_seal_turnover_amount` (封后成交额, 万元)
         from local/cached 1min tapes (and optional 5min fallback)
      4. `seal_retain_ratio` (收盘封单 / 最大封单 %)
    """
    from pathlib import Path
    from backend.config import DEFAULT_DATAS_DIR

    row_cfg = conn.execute("SELECT value FROM app_settings WHERE key='datas_dir'").fetchone()
    datas_dir = Path(row_cfg["value"]) if (row_cfg and row_cfg["value"]) else DEFAULT_DATAS_DIR

    # 1. Backfill missing turnover_amount / close_price from daily_bars
    conn.execute(
        """
        UPDATE limit_up_records
        SET turnover_amount = COALESCE(
                NULLIF(turnover_amount, 0),
                (SELECT ROUND(b.amount / 10000.0, 2) FROM daily_bars b WHERE b.ts_code = limit_up_records.ts_code AND b.trade_date = limit_up_records.trade_date AND b.amount > 0)
            ),
            close_price = COALESCE(
                NULLIF(close_price, 0),
                (SELECT b.close FROM daily_bars b WHERE b.ts_code = limit_up_records.ts_code AND b.trade_date = limit_up_records.trade_date AND b.close > 0)
            )
        WHERE trade_date = ?
        """,
        (trade_date,),
    )

    # 2. Merge live peak seal tracker if available
    try:
        conn.execute(
            """
            UPDATE limit_up_records
            SET lu_limit_order = MAX(
                COALESCE(lu_limit_order, 0),
                COALESCE((SELECT p.max_seal_amount FROM live_zt_peak_seal p WHERE p.trade_date = limit_up_records.trade_date AND p.ts_code = limit_up_records.ts_code), 0)
            )
            WHERE trade_date = ?
              AND EXISTS (SELECT 1 FROM live_zt_peak_seal p WHERE p.trade_date = limit_up_records.trade_date AND p.ts_code = limit_up_records.ts_code AND p.max_seal_amount > 0)
            """,
            (trade_date,),
        )
    except Exception:
        pass

    # 3. Compute board_turnover_amount, post_seal_turnover_amount & seal_retain_ratio
    rows = conn.execute(
        """
        SELECT ts_code, close_price, first_seal_time, seal_amount, lu_limit_order,
               turnover_amount, board_turnover_amount, post_seal_turnover_amount, seal_style
        FROM limit_up_records
        WHERE trade_date = ?
        """,
        (trade_date,),
    ).fetchall()

    updates = []
    board_filled = 0
    retain_filled = 0
    for r in rows:
        code = r["ts_code"]
        seal = _clean_pos(r["seal_amount"])
        max_seal = _clean_pos(r["lu_limit_order"])
        if seal is not None and max_seal is not None and seal > max_seal:
            max_seal = seal
        retain = round(min(100.0, (seal / max_seal) * 100.0), 1) if (seal and max_seal and max_seal > 0) else None

        board_amt = _clean_pos(r["board_turnover_amount"])
        post_amt = _clean_pos(r["post_seal_turnover_amount"])

        if board_amt is None:
            # For pure 0-open yizi boards, 100% of daily turnover occurred at the limit-up price!
            if r["seal_style"] == "yizi" and _clean_pos(r["turnover_amount"]):
                board_amt = round(float(r["turnover_amount"]), 2)
                post_amt = board_amt
            else:
                raw_txt = _read_day_csv_from_local(datas_dir, code, trade_date, "1min")
                if not raw_txt and allow_remote_5min:
                    raw_txt = _fetch_free_5min_day_fallback(code, trade_date)
                pts = _parse_minute_csv(raw_txt, target_date=trade_date) if raw_txt else []
                zt_p = float(r["close_price"] or 0.0)
                if zt_p <= 0 and pts:
                    zt_p = float(pts[-1]["close"])
                fs_hhmm = (r["first_seal_time"] or "").split(" ")[-1][:5]
                b_wan, p_wan = _calc_board_turnover_from_points(pts, zt_p, fs_hhmm)
                if b_wan is not None:
                    board_amt = b_wan
                if p_wan is not None:
                    post_amt = p_wan

        if board_amt is not None:
            board_filled += 1
        if retain is not None:
            retain_filled += 1

        updates.append((max_seal, board_amt, post_amt, retain, trade_date, code))

    if updates:
        conn.executemany(
            """
            UPDATE limit_up_records
            SET lu_limit_order = COALESCE(?, lu_limit_order),
                board_turnover_amount = COALESCE(?, board_turnover_amount),
                post_seal_turnover_amount = COALESCE(?, post_seal_turnover_amount),
                seal_retain_ratio = COALESCE(?, seal_retain_ratio)
            WHERE trade_date = ? AND ts_code = ?
            """,
            updates,
        )
    conn.commit()
    return {"total": len(rows), "board_filled": board_filled, "retain_filled": retain_filled}
