"""V3 P2 Router: Five-Role Stock Anchor Graph, Intraday Overlay & User Overrides."""
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.core.anchor_graph import (
    get_intraday_overlay,
    get_stock_anchors,
    precompute_active_anchors,
)
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/anchors", tags=["anchors"])


@router.get("/{ts_code}")
def api_get_stock_anchors(
    ts_code: str,
    trade_date: Optional[str] = Query(None, description="Optional YYYY-MM-DD"),
    refresh: bool = Query(False, description="Force live Lead-Lag recomputation"),
):
    with db_session() as conn:
        return get_stock_anchors(conn, ts_code=ts_code, trade_date=trade_date, refresh=refresh)


@router.get("/{ts_code}/overlay")
def api_get_anchor_overlay(
    ts_code: str,
    anchor_code: str = Query(..., description="Anchor stock ts_code"),
    trade_date: str = Query(..., description="YYYY-MM-DD"),
):
    with db_session() as conn:
        return get_intraday_overlay(conn, ts_code=ts_code, anchor_code=anchor_code, trade_date=trade_date)


class AnchorOverridePayload(BaseModel):
    ts_code: str
    anchor_code: str
    action: str = "pin"  # 'pin' | 'mute' | 'clear'
    custom_role: str = ""
    remark: str = ""


@router.post("/override")
def api_anchor_override(payload: AnchorOverridePayload):
    tc = payload.ts_code.strip().upper()
    ac = payload.anchor_code.strip().upper()
    act = payload.action.strip().lower()
    if not tc or not ac or tc == ac:
        raise HTTPException(status_code=400, detail="无效的股票代码")
    with db_session() as conn:
        if act == "clear":
            conn.execute(
                "DELETE FROM user_anchor_overrides WHERE ts_code=? AND anchor_code=?",
                (tc, ac),
            )
        elif act in ("pin", "mute"):
            conn.execute(
                """
                INSERT INTO user_anchor_overrides (ts_code, anchor_code, action, custom_role, remark, updated_at)
                VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(ts_code, anchor_code) DO UPDATE SET
                    action=excluded.action,
                    custom_role=excluded.custom_role,
                    remark=excluded.remark,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (tc, ac, act, payload.custom_role.strip(), payload.remark.strip()),
            )
        else:
            raise HTTPException(status_code=400, detail=f"不支持的动作: {act}")
    return {"ok": True, "ts_code": tc, "anchor_code": ac, "action": act}


@router.post("/precompute")
def api_precompute_anchors(trade_date: Optional[str] = Query(None), limit: int = Query(200, ge=20, le=500)):
    with db_session() as conn:
        return precompute_active_anchors(conn, trade_date=trade_date, limit=limit)
