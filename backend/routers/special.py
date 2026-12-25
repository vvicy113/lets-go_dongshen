"""Pattern Hunter API router: Special (14:00+ shrinking-doji) & SSP (auto-rollover surveillance pool)."""
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.core.pattern_special import (
    PATTERN_ID,
    _log_audit,
    backtest_special_pattern,
    clean_ssp_pool,
    get_special_config,
    get_special_dashboard_state,
    get_special_window_status,
    rollover_special_to_ssp,
    save_special_config,
    sync_special_watchlist_groups,
)
from backend.core.pattern_v32 import scan_dragon_pullback_watchlist
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/special", tags=["special"])


@router.get("/state")
def api_get_special_state(
    trade_date: Optional[str] = Query(None, description="Optional historical date YYYY-MM-DD for review"),
    force_scan: bool = Query(False, description="Force immediate re-scan"),
):
    with db_session() as conn:
        return get_special_dashboard_state(conn, trade_date=trade_date, force_scan=force_scan)


@router.get("/window")
def api_get_special_window():
    """Lightweight status endpoint for sidebar badge polling."""
    with db_session() as conn:
        cfg = get_special_config(conn)
        win = get_special_window_status(conn, cfg)
        sp_cnt = (
            conn.execute(
                "SELECT COUNT(*) FROM special_pool_entries WHERE pool_type='special' AND pattern_id=? AND status='active'",
                (PATTERN_ID,),
            ).fetchone()[0]
            if win["effective_open"]
            else 0
        )
        ssp_cnt = conn.execute(
            "SELECT COUNT(*) FROM special_pool_entries WHERE pool_type='ssp' AND pattern_id=? AND status IN ('active', 'breakout')",
            (PATTERN_ID,),
        ).fetchone()[0]
        return {**win, "special_count": sp_cnt, "ssp_count": ssp_cnt}


@router.post("/scan")
def api_trigger_special_scan(trade_date: Optional[str] = Query(None)):
    with db_session() as conn:
        return get_special_dashboard_state(conn, trade_date=trade_date, force_scan=True)


@router.post("/rollover")
def api_manual_rollover(force: bool = Query(False)):
    """Manually trigger Special -> SSP migration + SSP expiration cleanup (normally runs automatically at 09:15)."""
    with db_session() as conn:
        cfg = get_special_config(conn)
        win = get_special_window_status(conn, cfg)
        res = rollover_special_to_ssp(conn, win["today"], cfg, force=force)
        return {"ok": True, **res}


@router.post("/ssp/clean")
def api_clean_ssp():
    with db_session() as conn:
        cfg = get_special_config(conn)
        win = get_special_window_status(conn, cfg)
        res = clean_ssp_pool(conn, win["active_date"], cfg)
        sync_special_watchlist_groups(conn, win["active_date"])
        return {"ok": True, **res}


@router.get("/config")
def api_get_special_config():
    with db_session() as conn:
        return get_special_config(conn)


@router.post("/config")
def api_save_special_config(payload: Dict[str, Any]):
    with db_session() as conn:
        cfg = save_special_config(conn, payload)
        # Immediately re-evaluate with updated thresholds
        state = get_special_dashboard_state(conn, force_scan=True)
        return {"ok": True, "config": cfg, "state": state}


class SpecialActionPayload(BaseModel):
    action: str  # 'move_to_ssp' | 'mute_special' | 'remove_ssp' | 'restore_ssp'
    ts_code: str


@router.post("/action")
def api_special_item_action(payload: SpecialActionPayload):
    code = payload.ts_code.strip().upper()
    act = payload.action.strip()
    if not code:
        raise HTTPException(status_code=400, detail="ts_code 不能为空")

    with db_session() as conn:
        cfg = get_special_config(conn)
        win = get_special_window_status(conn, cfg)
        td = win["active_date"]

        if act == "mute_special":
            row = conn.execute(
                "SELECT id, name FROM special_pool_entries WHERE pool_type='special' AND pattern_id=? AND ts_code=?",
                (PATTERN_ID, code),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE special_pool_entries SET status='muted', remove_reason='手动屏蔽', updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (row["id"],),
                )
                _log_audit(conn, td, "manual_remove", code, row["name"], "手动从今日 Special 屏蔽")
        elif act == "move_to_ssp":
            row = conn.execute(
                "SELECT * FROM special_pool_entries WHERE pool_type='special' AND pattern_id=? AND ts_code=?",
                (PATTERN_ID, code),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Special 中未找到该标的")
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
                    entered_ssp_date = excluded.entered_ssp_date,
                    last_zt_date = excluded.last_zt_date,
                    trigger_close = excluded.trigger_close,
                    trigger_low = excluded.trigger_low,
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
            _log_audit(conn, td, "manual_move", code, row["name"], "手动提前加入 SSP 追踪池")
        elif act == "remove_ssp":
            row = conn.execute(
                "SELECT id, name FROM special_pool_entries WHERE pool_type='ssp' AND pattern_id=? AND ts_code=?",
                (PATTERN_ID, code),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE special_pool_entries SET status='removed', removed_date=?, remove_reason='手动移出 SSP', updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (td, row["id"]),
                )
                _log_audit(conn, td, "manual_remove", code, row["name"], "手动从 SSP 追踪池剔除")
        else:
            raise HTTPException(status_code=400, detail=f"不支持的操作: {act}")

        sync_special_watchlist_groups(conn, td)
    return {"ok": True, "action": act, "ts_code": code}


@router.get("/backtest")
def api_backtest_special(
    end_date: Optional[str] = Query(None),
    days: int = Query(20, ge=5, le=60),
):
    with db_session() as conn:
        return backtest_special_pattern(conn, end_date=end_date, days=days)


@router.get("/dragon-watch")
def api_dragon_pullback_watch(
    trade_date: Optional[str] = Query(None, description="Optional YYYY-MM-DD"),
    live: bool = Query(True, description="Overlay live quotes during trading day"),
    lookback_days: int = Query(15, ge=5, le=30),
):
    with db_session() as conn:
        return scan_dragon_pullback_watchlist(
            conn,
            target_date=trade_date,
            use_live_quotes=live,
            lookback_days=lookback_days,
        )
