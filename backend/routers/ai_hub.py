"""AI-First Real-Time Intelligence Hub Router (`/api/ai-hub/*`)."""
from typing import List, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from backend.core.ai_hub import (
    fetch_live_sector_rankings,
    get_concept_5d_evolution,
    get_market_pulse_bundle,
    get_sector_anatomy,
    run_0925_auction_checkup,
    run_batch_stock_checkup,
    run_d1_zt_auction_scan,
)
from backend.core.ladder_cluster import get_multidim_ladder_clusters
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/ai-hub", tags=["ai-hub"])


@router.get("/sectors/live")
def api_ai_hub_live_sectors(
    limit: int = Query(15, ge=5, le=30),
    force: bool = Query(False),
):
    """Full-market live surging/inflow/declining concept & industry boards."""
    with db_session() as conn:
        return fetch_live_sector_rankings(conn, limit=limit, force=force)


@router.get("/sector/anatomy")
def api_ai_hub_sector_anatomy(
    name: str = Query(..., description="板块/概念/行业名称"),
    plate_code: Optional[str] = Query(None, description="可选财联社板块代码，如 cls80130"),
    trade_date: Optional[str] = Query(None),
    live: Optional[bool] = Query(None),
):
    """Deep dissection of stocks inside a sector and their ecological/lead-lag/bridge relationships."""
    with db_session() as conn:
        return get_sector_anatomy(conn, name=name, plate_code=plate_code, trade_date=trade_date, live=live)


@router.get("/concept/evolution")
def api_ai_hub_concept_evolution(
    name: str = Query(..., description="概念/行业名称"),
    days: int = Query(5, ge=3, le=10),
    trade_date: Optional[str] = Query(None),
    live: Optional[bool] = Query(None),
):
    """Multi-day (default 5d) ladder & lifecycle evolution for a concept/sector."""
    with db_session() as conn:
        return get_concept_5d_evolution(conn, name=name, days=days, trade_date=trade_date, live=live)


@router.get("/market-pulse")
def api_ai_hub_market_pulse(
    trade_date: Optional[str] = Query(None),
    live: Optional[bool] = Query(None),
    include_patterns: bool = Query(True),
):
    """One-call high-density market snapshot: regime, ladder, live sectors, sector ignition radar, holdings."""
    with db_session() as conn:
        return get_market_pulse_bundle(conn, trade_date=trade_date, live=live, include_patterns=include_patterns)


class StockCheckupPayload(BaseModel):
    stocks: List[str]
    trade_date: Optional[str] = None
    live: Optional[bool] = None


@router.post("/stock-checkup")
def api_ai_hub_stock_checkup(payload: StockCheckupPayload):
    """One-call 360-degree checkup for 1..20 stocks (codes or Chinese names)."""
    with db_session() as conn:
        return run_batch_stock_checkup(conn, codes_or_names=payload.stocks, trade_date=payload.trade_date, live=payload.live)


@router.get("/auction-checkup")
def api_ai_hub_auction_checkup(
    trade_date: Optional[str] = Query(None, description="可选交易日 YYYY-MM-DD"),
    live: Optional[bool] = Query(None),
    stocks: Optional[str] = Query(None, description="可选额外逗号分隔代码/中文名，如 中国软件,002152"),
    include_prev_zt: bool = Query(True, description="是否同时扫描昨日10cm≥30亿涨停次日竞价"),
):
    """09:25 Call-Auction Combat Checkup: active holdings hold/sell, SSP/SSN ignition alerts, and D+1 ZT radar."""
    extra = [s.strip() for s in (stocks or "").split(",") if s.strip()] if stocks else None
    with db_session() as conn:
        return run_0925_auction_checkup(
            conn,
            trade_date=trade_date,
            live=live,
            extra_stocks=extra,
            include_prev_zt=include_prev_zt,
        )


@router.get("/auction-scan")
def api_ai_hub_auction_scan(
    trade_date: Optional[str] = Query(None, description="可选交易日 YYYY-MM-DD"),
    live: Optional[bool] = Query(None),
    include_20cm: bool = Query(False, description="是否附带昨日20cm涨停作为主线参考"),
    include_small_cap: bool = Query(False, description="是否包含昨日<30亿小微盘涨停"),
    include_context: bool = Query(True, description="是否附带当前持仓与SSP/SSN早盘点火上下文"),
):
    """P1 Stratified D+1 Limit-Up 09:25 Call-Auction Monitor (Board Tier × 60d Height × Yizi vs Turnover)."""
    with db_session() as conn:
        return run_d1_zt_auction_scan(
            conn,
            trade_date=trade_date,
            live=live,
            include_20cm=include_20cm,
            include_small_cap=include_small_cap,
            include_context=include_context,
        )


@router.get("/ladder/clusters")
def api_ai_hub_ladder_clusters(
    trade_date: Optional[str] = Query(None, description="可选交易日 YYYY-MM-DD"),
    live: Optional[bool] = Query(None),
    include_st: bool = Query(False),
    lookback_lhb_days: int = Query(3, ge=1, le=5, description="游资同席关联回溯交易日数(默认3日)"),
):
    """V3.4.4 Multi-Dimensional Limit-Up Ladder Clustering (Theme × Hot-Money × Name-Meme × Event × Bridges)."""
    with db_session() as conn:
        return get_multidim_ladder_clusters(
            conn,
            trade_date=trade_date,
            live=live,
            include_st=include_st,
            lookback_lhb_days=lookback_lhb_days,
        )
