"""Short-term multi-factor screener API."""
from typing import Any, Dict

from fastapi import APIRouter
from pydantic import BaseModel

from backend.core.screener import PRESET_DEFINITIONS, run_screener
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/screener", tags=["screener"])


@router.get("/presets")
def api_screener_presets():
    return {"presets": PRESET_DEFINITIONS}


class ScreenerRequest(BaseModel):
    trade_date: str
    preset: str = "zt_first_pullback"
    params: Dict[str, Any] = {}
    limit: int = 80


@router.post("/run")
def api_run_screener(req: ScreenerRequest):
    with db_session() as conn:
        return run_screener(conn, trade_date=req.trade_date, preset=req.preset, params=req.params, limit=req.limit)
