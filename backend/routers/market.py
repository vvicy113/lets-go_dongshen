"""Market overview, emotion cycle, limit-up ladder, broken boards, and theme strength APIs."""
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.core.market_repo import (
    get_available_dates,
    get_broken_board_tracker,
    get_daily_overview,
    get_kpl_auction_list,
    get_limit_up_ladder,
    get_sentiment_curve,
    get_theme_strength,
)
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/market", tags=["market"])


@router.get("/dates")
def api_dates():
    with db_session() as conn:
        return get_available_dates(conn)


@router.get("/overview")
def api_overview(trade_date: str = Query(..., description="YYYY-MM-DD")):
    with db_session() as conn:
        res = get_daily_overview(conn, trade_date)
        if not res:
            raise HTTPException(status_code=404, detail=f"未找到 {trade_date} 的盘后统计数据")
        return res


@router.get("/sentiment-curve")
def api_sentiment_curve(
    end_date: str = Query(..., description="YYYY-MM-DD"),
    days: int = Query(60, ge=5, le=250),
):
    with db_session() as conn:
        return {"end_date": end_date, "days": days, "items": get_sentiment_curve(conn, end_date, days)}


@router.get("/ladder")
def api_ladder(
    trade_date: str = Query(..., description="YYYY-MM-DD"),
    include_st: bool = Query(False),
    board_filter: str = Query("all", pattern="^(all|main|20cm|bse)$"),
    exclude_yizi: bool = Query(False),
    natural_only: bool = Query(False),
    sort_by: str = Query("first_seal_time"),
):
    with db_session() as conn:
        return get_limit_up_ladder(
            conn,
            trade_date=trade_date,
            include_st=include_st,
            board_filter=board_filter,
            exclude_yizi=exclude_yizi,
            natural_only=natural_only,
            sort_by=sort_by,
        )


@router.get("/broken")
def api_broken(trade_date: str = Query(..., description="YYYY-MM-DD")):
    with db_session() as conn:
        return get_broken_board_tracker(conn, trade_date)


@router.get("/kpl-auction")
def api_kpl_auction(
    trade_date: str = Query(..., description="YYYY-MM-DD"),
    limit: int = Query(80, ge=10, le=200),
):
    with db_session() as conn:
        return get_kpl_auction_list(conn, trade_date, limit=limit)


@router.get("/themes")
def api_themes(
    trade_date: str = Query(..., description="YYYY-MM-DD"),
    level: str = Query("reason", pattern="^(reason|industry|concept)$"),
    include_st: bool = Query(False),
    lookback_days: int = Query(5, ge=3, le=15),
    limit: int = Query(25, ge=5, le=60),
    cluster: bool = Query(True),
    sort_by: str = Query("count", pattern="^(count|amount)$"),
):
    with db_session() as conn:
        return get_theme_strength(
            conn,
            trade_date=trade_date,
            level=level,
            include_st=include_st,
            lookback_days=lookback_days,
            limit=limit,
            cluster=cluster,
            sort_by=sort_by,
        )


class EmotionTagPayload(BaseModel):
    trade_date: str
    emotion_phase: str


@router.post("/emotion-phase")
def api_set_emotion_phase(payload: EmotionTagPayload):
    """Quick tag today's emotion phase right from the dashboard KPI strip."""
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO daily_reviews (trade_date, emotion_phase)
            VALUES (?, ?)
            ON CONFLICT(trade_date) DO UPDATE SET
                emotion_phase = excluded.emotion_phase,
                updated_at = CURRENT_TIMESTAMP
            """,
            (payload.trade_date, payload.emotion_phase.strip()),
        )
    return {"ok": True, "trade_date": payload.trade_date, "emotion_phase": payload.emotion_phase.strip()}
