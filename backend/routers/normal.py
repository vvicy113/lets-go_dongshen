"""Pattern Hunter API router: Normal (all-day shrinking pullback) & SSN (auto-rollover tracking pool)."""
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.core.pattern_normal import (
    PATTERN_ID,
    _log_normal_audit,
    backtest_normal_pattern,
    clean_ssn_pool,
    get_normal_config,
    get_normal_dashboard_state,
    get_normal_window_status,
    rollover_normal_to_ssn,
    save_normal_config,
    sync_normal_watchlist_groups,
)
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/normal", tags=["normal"])


@router.get("/state")
def api_get_normal_state(
    trade_date: Optional[str] = Query(None, description="Optional historical date YYYY-MM-DD for review"),
    force_scan: bool = Query(False, description="Force immediate re-scan"),
):
    with db_session() as conn:
        return get_normal_dashboard_state(conn, trade_date=trade_date, force_scan=force_scan)


@router.get("/window")
def api_get_normal_window():
    """Lightweight status endpoint for header/tab badge counts."""
    with db_session() as conn:
        cfg = get_normal_config(conn)
        win = get_normal_window_status(conn, cfg)
        norm_sa_cnt = conn.execute(
            "SELECT COUNT(*) FROM special_pool_entries WHERE pool_type='normal' AND pattern_id=? AND status='active' AND pattern_grade IN ('S','A')",
            (PATTERN_ID,),
        ).fetchone()[0]
        norm_all_cnt = conn.execute(
            "SELECT COUNT(*) FROM special_pool_entries WHERE pool_type='normal' AND pattern_id=? AND status='active'",
            (PATTERN_ID,),
        ).fetchone()[0]
        ssn_cnt = conn.execute(
            "SELECT COUNT(*) FROM special_pool_entries WHERE pool_type='ssn' AND pattern_id=? AND status IN ('active', 'breakout')",
            (PATTERN_ID,),
        ).fetchone()[0]
        return {**win, "normal_sa_count": norm_sa_cnt, "normal_count": norm_all_cnt, "ssn_count": ssn_cnt}


@router.post("/scan")
def api_trigger_normal_scan(trade_date: Optional[str] = Query(None)):
    with db_session() as conn:
        return get_normal_dashboard_state(conn, trade_date=trade_date, force_scan=True)


@router.post("/rollover")
def api_manual_normal_rollover(force: bool = Query(False)):
    with db_session() as conn:
        cfg = get_normal_config(conn)
        win = get_normal_window_status(conn, cfg)
        res = rollover_normal_to_ssn(conn, win["today"], cfg, force=force)
        return {"ok": True, **res}


@router.post("/ssn/clean")
def api_clean_ssn():
    with db_session() as conn:
        cfg = get_normal_config(conn)
        win = get_normal_window_status(conn, cfg)
        res = clean_ssn_pool(conn, win["active_date"], cfg)
        sync_normal_watchlist_groups(conn, win["active_date"])
        return {"ok": True, **res}


@router.get("/config")
def api_get_normal_config():
    with db_session() as conn:
        return get_normal_config(conn)


@router.post("/config")
def api_save_normal_config(payload: Dict[str, Any]):
    with db_session() as conn:
        cfg = save_normal_config(conn, payload)
        state = get_normal_dashboard_state(conn, force_scan=True)
        return {"ok": True, "config": cfg, "state": state}


class NormalActionPayload(BaseModel):
    action: str  # 'move_to_ssn' | 'mute_normal' | 'remove_ssn'
    ts_code: str


@router.post("/action")
def api_normal_item_action(payload: NormalActionPayload):
    code = payload.ts_code.strip().upper()
    act = payload.action.strip()
    if not code:
        raise HTTPException(status_code=400, detail="ts_code 不能为空")

    with db_session() as conn:
        cfg = get_normal_config(conn)
        win = get_normal_window_status(conn, cfg)
        td = win["active_date"]

        if act == "mute_normal":
            row = conn.execute(
                "SELECT id, name FROM special_pool_entries WHERE pool_type='normal' AND pattern_id=? AND ts_code=?",
                (PATTERN_ID, code),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE special_pool_entries SET status='muted', remove_reason='手动屏蔽', updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (row["id"],),
                )
                _log_normal_audit(conn, td, "manual_remove", code, row["name"], "手动从今日 Normal 屏蔽")
        elif act == "move_to_ssn":
            row = conn.execute(
                "SELECT * FROM special_pool_entries WHERE pool_type='normal' AND pattern_id=? AND ts_code=?",
                (PATTERN_ID, code),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Normal 中未找到该标的")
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
                    entered_ssp_date = excluded.entered_ssp_date,
                    last_zt_date = excluded.last_zt_date,
                    trigger_close = excluded.trigger_close,
                    trigger_low = excluded.trigger_low,
                    pattern_grade = excluded.pattern_grade,
                    pattern_score = excluded.pattern_score,
                    status = 'active',
                    removed_date = '',
                    remove_reason = '',
                    hit_count = special_pool_entries.hit_count + 1,
                    meta_json = excluded.meta_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    PATTERN_ID,
                    code,
                    row["name"],
                    row["industry"],
                    row["board_type"],
                    row["first_special_date"],
                    row["latest_special_date"],
                    td,
                    row["last_zt_date"],
                    row["peak_vol_date"],
                    row["trigger_close"],
                    row["trigger_low"],
                    row["trigger_pct_chg"],
                    row["trigger_body_pct"],
                    row["trigger_shrink_ratio"],
                    row["pattern_grade"],
                    row["pattern_score"],
                    row["meta_json"],
                ),
            )
            _log_normal_audit(conn, td, "manual_move_ssn", code, row["name"], "手动加入 SSN 回调追踪池")
        elif act == "remove_ssn":
            row = conn.execute(
                "SELECT id, name FROM special_pool_entries WHERE pool_type='ssn' AND pattern_id=? AND ts_code=?",
                (PATTERN_ID, code),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE special_pool_entries SET status='removed', removed_date=?, remove_reason='手动移出 SSN', updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (td, row["id"]),
                )
                _log_normal_audit(conn, td, "manual_remove_ssn", code, row["name"], "手动从 SSN 追踪池剔除")
        else:
            raise HTTPException(status_code=400, detail=f"不支持的操作: {act}")

        sync_normal_watchlist_groups(conn, td)
    return {"ok": True, "action": act, "ts_code": code}


@router.get("/backtest")
def api_backtest_normal(
    end_date: Optional[str] = Query(None),
    days: int = Query(20, ge=5, le=60),
):
    with db_session() as conn:
        return backtest_normal_pattern(conn, end_date=end_date, days=days)
