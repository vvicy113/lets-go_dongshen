"""V2.5 Paper Trading Execution & V3 Reserved Live Execution/RiskGuard API."""
import uuid
from typing import Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from backend.core.execution.base import OrderRequest
from backend.core.execution.paper import paper_broker
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/execution", tags=["execution"])


@router.get("/paper/summary")
async def api_paper_summary(current_date: str = Query("")):
    summary = await paper_broker.get_account_summary("default_paper")
    positions = await paper_broker.get_positions("default_paper", current_date=current_date)
    orders = await paper_broker.get_orders("default_paper")
    return {
        "summary": summary.model_dump(),
        "positions": [p.model_dump() for p in positions],
        "orders": [o.model_dump() for o in orders[:40]],
    }


class PaperOrderPayload(BaseModel):
    ts_code: str
    side: str
    price: float
    qty: int
    trade_date: str
    pattern_tag: str = "回放演练"
    note: str = ""
    client_order_id: Optional[str] = None


@router.post("/paper/order")
async def api_paper_order(payload: PaperOrderPayload):
    req = OrderRequest(
        client_order_id=payload.client_order_id or f"cli_{uuid.uuid4().hex[:12]}",
        account_id="default_paper",
        ts_code=payload.ts_code.strip().upper(),
        side="buy" if payload.side.lower() == "buy" else "sell",
        price_type="limit",
        limit_price=payload.price,
        qty=payload.qty,
        trade_date=payload.trade_date,
        pattern_tag=payload.pattern_tag,
        note=payload.note,
    )
    res = await paper_broker.place_order(req)
    return res.model_dump()


class PaperResetPayload(BaseModel):
    initial_cash: float = 1000000.0


@router.post("/paper/reset")
def api_paper_reset(payload: PaperResetPayload):
    with db_session() as conn:
        conn.execute("UPDATE accounts SET initial_cash=?, current_cash=? WHERE account_id='default_paper'", (payload.initial_cash, payload.initial_cash))
        conn.execute("DELETE FROM paper_positions WHERE account_id='default_paper'")
        conn.execute("DELETE FROM orders WHERE account_id='default_paper'")
        conn.execute("DELETE FROM trade_executions WHERE account_id='default_paper'")
    return {"ok": True, "initial_cash": payload.initial_cash}
