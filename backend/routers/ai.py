"""V2 AI Review Playbook & Read-Only SQL Sandbox API."""
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.core.ai.service import execute_readonly_sql, generate_daily_playbook, nl_query_stocks
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/ai", tags=["ai"])


class PlaybookReq(BaseModel):
    trade_date: str


@router.post("/playbook")
def api_generate_playbook(req: PlaybookReq):
    with db_session() as conn:
        return generate_daily_playbook(conn, req.trade_date)


class NLQueryReq(BaseModel):
    question: str
    trade_date: str


@router.post("/nl-query")
def api_nl_query(req: NLQueryReq):
    try:
        with db_session() as conn:
            return nl_query_stocks(conn, req.question, req.trade_date)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"查询执行失败: {exc}")


class RawSqlReq(BaseModel):
    sql: str


@router.post("/readonly-sql")
def api_readonly_sql(req: RawSqlReq):
    try:
        return execute_readonly_sql(req.sql, max_rows=100)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"只读SQL校验/执行失败: {exc}")


@router.get("/history")
def api_ai_history(limit: int = Query(30, ge=5, le=100)):
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM ai_reports ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return {"items": [dict(r) for r in rows]}
