"""Decision Verification Journal Router: /api/journal/*."""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.core.daily_replay import (
    get_daily_replay_day,
    get_daily_replay_overview,
)
from backend.core.decision_journal import (
    audit_special_batch,
    fetch_relevant_lhb,
    get_session_detail,
    list_journal_overview,
    update_hypothesis_verdict,
    upsert_decision_session,
)
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/journal", tags=["journal"])


@router.get("/sessions")
def api_list_sessions(live: bool = Query(True)):
    with db_session() as conn:
        return list_journal_overview(conn, include_live=live)


@router.get("/sessions/{session_id}")
def api_get_session(session_id: int, live: bool = Query(True)):
    with db_session() as conn:
        try:
            return get_session_detail(conn, session_id, include_live=live)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))


class SessionUpsertPayload(BaseModel):
    trade_date: str
    session_type: str = "switch"
    title: str = ""
    regime_summary: str = ""
    sold: Dict[str, Any] = {}
    bought: Dict[str, Any] = {}
    lhb_summary: Dict[str, Any] = {}
    discussion_md: str = ""
    verdict_summary: str = ""
    status: str = "open"
    items: Optional[List[Dict[str, Any]]] = None
    hypotheses: Optional[List[Dict[str, Any]]] = None


@router.post("/sessions")
def api_upsert_session(payload: SessionUpsertPayload):
    with db_session() as conn:
        try:
            return upsert_decision_session(conn, payload.dict())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))


@router.delete("/sessions/{session_id}")
def api_delete_session(session_id: int):
    with db_session() as conn:
        conn.execute("DELETE FROM decision_sessions WHERE id=?", (session_id,))
    return {"ok": True, "id": session_id}


class HypothesisVerdictPayload(BaseModel):
    status: str
    verdict_note: str = ""
    manual_override: bool = True


@router.patch("/hypotheses/{hyp_id}")
def api_update_hypothesis(hyp_id: int, payload: HypothesisVerdictPayload):
    with db_session() as conn:
        try:
            row = update_hypothesis_verdict(
                conn,
                hyp_id=hyp_id,
                status=payload.status,
                verdict_note=payload.verdict_note,
                manual_override=payload.manual_override,
            )
            return {"ok": True, "hypothesis": row}
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))


@router.get("/special-audit")
def api_special_audit(trade_date: str = Query(...)):
    with db_session() as conn:
        return audit_special_batch(conn, trade_date)


@router.get("/lhb-relevant")
def api_lhb_relevant(trade_date: str = Query(...), codes: str = Query("")):
    code_list = [c.strip() for c in codes.split(",") if c.strip()]
    with db_session() as conn:
        return fetch_relevant_lhb(conn, trade_date, focus_codes=code_list)


@router.get("/daily-replay")
def api_daily_replay_overview(
    start_date: str = Query("2026-08-01"),
    end_date: Optional[str] = Query(None),
    refresh: bool = Query(False),
):
    with db_session() as conn:
        return get_daily_replay_overview(conn, start_date=start_date, end_date=end_date, force_refresh=refresh)


@router.get("/daily-replay/{trade_date}")
def api_daily_replay_day(trade_date: str):
    with db_session() as conn:
        try:
            return get_daily_replay_day(conn, trade_date)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))
