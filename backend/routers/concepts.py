"""Concept <-> Stock reverse-lookup APIs (stock concepts + concept member stocks live/archive)."""
from typing import Optional

from fastapi import APIRouter, Query

from backend.core.concept_repo import (
    get_concept_members,
    get_concept_period_zt,
    get_stock_concepts_enriched,
    rebuild_concept_index,
    search_concepts,
)
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/concepts", tags=["concepts"])


@router.get("/search")
def api_search_concepts(
    q: str = Query("", max_length=40),
    trade_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    limit: int = Query(30, ge=5, le=100),
):
    with db_session() as conn:
        return search_concepts(conn, q=q, trade_date=trade_date, limit=limit)


@router.get("/stock/{ts_code}")
def api_stock_concepts(
    ts_code: str,
    trade_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
):
    with db_session() as conn:
        return get_stock_concepts_enriched(conn, ts_code=ts_code.upper(), trade_date=trade_date)


@router.get("/members")
def api_concept_members(
    name: str = Query(..., min_length=1, max_length=60, description="Concept or theme name"),
    trade_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    source: str = Query("all", pattern="^(all|kpl|ths|industry)$"),
    live: bool = Query(False, description="Fetch real-time Tencent batch quotes for member stocks"),
    limit: int = Query(240, ge=20, le=500),
):
    with db_session() as conn:
        return get_concept_members(
            conn,
            concept_name=name,
            trade_date=trade_date,
            source=source,
            live=live,
            limit=limit,
        )


@router.get("/period-zt")
def api_concept_period_zt(
    name: str = Query(..., min_length=1, max_length=60, description="Concept, clustered theme, or industry name"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    start_date: Optional[str] = Query(None, description="Optional YYYY-MM-DD override"),
    lookback_days: int = Query(10, ge=1, le=120),
    include_broken: bool = Query(False),
    include_st: bool = Query(False),
    min_lianban: int = Query(1, ge=1, le=15),
    match_mode: str = Query("focused", pattern="^(focused|broad)$"),
):
    """Query all limit-up (and optionally broken) stocks in a concept/sector over a date window, sorted by echelon."""
    with db_session() as conn:
        return get_concept_period_zt(
            conn,
            concept_name=name,
            end_date=end_date,
            start_date=start_date,
            lookback_days=lookback_days,
            include_broken=include_broken,
            include_st=include_st,
            min_lianban=min_lianban,
            match_mode=match_mode,
        )


@router.post("/rebuild-index")
def api_rebuild_concept_index():
    with db_session() as conn:
        cnt = rebuild_concept_index(conn, force=True)
    return {"ok": True, "indexed_rows": cnt}
