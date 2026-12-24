"""V3 P1 Router: Real-Time Market Regime, Sentiment Cycle State Machine & AI Market Brief."""
from typing import Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from backend.core.regime_engine import (
    generate_regime_brief,
    get_market_regime_state,
    get_regime_history,
    get_regime_intraday_curve,
)
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/regime", tags=["regime"])


@router.get("/live")
def api_regime_live(
    trade_date: Optional[str] = Query(None, description="Optional YYYY-MM-DD for historical replay"),
    live: Optional[bool] = Query(None, description="Override live vs archive mode"),
):
    with db_session() as conn:
        return get_market_regime_state(conn, trade_date=trade_date, force_live=live, persist_snapshot=True)


@router.get("/history")
def api_regime_history(days: int = Query(20, ge=5, le=60)):
    with db_session() as conn:
        return get_regime_history(conn, days=days)


@router.get("/intraday-curve")
def api_regime_intraday_curve(trade_date: str = Query(..., description="YYYY-MM-DD")):
    with db_session() as conn:
        return get_regime_intraday_curve(conn, trade_date=trade_date)


class RegimeBriefRequest(BaseModel):
    trade_date: Optional[str] = None
    checkpoint: str = "instant"  # auction | morning | noon | tail | post_close | instant
    use_llm: bool = True


@router.post("/brief")
def api_regime_brief(req: RegimeBriefRequest):
    with db_session() as conn:
        return generate_regime_brief(
            conn,
            trade_date=req.trade_date,
            checkpoint=req.checkpoint,
            use_llm=req.use_llm,
        )
