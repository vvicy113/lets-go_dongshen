"""V3 P3 Router: Active Holding Risk Cockpit & Structured Scenario Combat Plans."""
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.core.combat_plan import (
    close_active_position,
    generate_scenario_plan,
    get_combat_cockpit,
    upsert_active_position,
)
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/combat", tags=["combat"])


@router.get("/cockpit")
def api_combat_cockpit(trade_date: Optional[str] = Query(None)):
    with db_session() as conn:
        return get_combat_cockpit(conn, trade_date=trade_date)


class PositionUpsertPayload(BaseModel):
    ts_code: str
    cost_price: float
    position_pct: float
    shares: int = 0
    buy_date: str = ""
    thesis: str = ""


@router.post("/positions")
def api_upsert_position(payload: PositionUpsertPayload):
    if not payload.ts_code.strip():
        raise HTTPException(status_code=400, detail="ts_code 不能为空")
    with db_session() as conn:
        pos = upsert_active_position(
            conn,
            ts_code=payload.ts_code,
            cost_price=payload.cost_price,
            position_pct=payload.position_pct,
            shares=payload.shares,
            buy_date=payload.buy_date,
            thesis=payload.thesis,
        )
    return {"ok": True, "position": pos}


@router.delete("/positions/{ts_code}")
def api_close_position(ts_code: str):
    with db_session() as conn:
        return close_active_position(conn, ts_code)


class PlanGeneratePayload(BaseModel):
    ts_code: str
    trade_date: Optional[str] = None
    role_type: str = "holding"
    use_llm: bool = True


@router.post("/plans/generate")
def api_generate_plan(payload: PlanGeneratePayload):
    if not payload.ts_code.strip():
        raise HTTPException(status_code=400, detail="ts_code 不能为空")
    with db_session() as conn:
        return generate_scenario_plan(
            conn,
            ts_code=payload.ts_code,
            trade_date=payload.trade_date,
            role_type=payload.role_type,
            use_llm=payload.use_llm,
        )


@router.delete("/plans/{plan_id}")
def api_archive_plan(plan_id: int):
    with db_session() as conn:
        conn.execute("UPDATE trade_plans SET status='archived' WHERE id=?", (plan_id,))
    return {"ok": True, "id": plan_id}
