"""Market overview, emotion cycle, limit-up ladder, broken boards, and theme strength APIs (LIVE + Post-Market Unified)."""
from typing import Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.core.live_market import (
    build_live_ladder,
    build_live_themes,
    get_live_market_bundle,
    get_market_session_info,
)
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


def _should_serve_live(conn, trade_date: str, live: Optional[bool]) -> bool:
    if live is True:
        return True
    if live is False:
        return False
    sess = get_market_session_info(conn)
    return bool(trade_date == sess["today"] and sess["should_use_live"])


@router.get("/session")
def api_session():
    with db_session() as conn:
        return get_market_session_info(conn)


@router.get("/dates")
def api_dates():
    with db_session() as conn:
        res = get_available_dates(conn)
        sess = get_market_session_info(conn)
        # Ensure today (when trading day >= 09:15) is ALWAYS a first-class selectable date & default latest_date!
        if sess["today_active"]:
            today = sess["today"]
            if today not in res["dates"]:
                res["dates"].append(today)
                res["total_days"] = len(res["dates"])
            res["latest_date"] = today
            res["latest_any_date"] = today
        res["session"] = sess
        return res


@router.get("/overview")
def api_overview(
    trade_date: str = Query(..., description="YYYY-MM-DD"),
    live: Optional[bool] = Query(None, description="Force live intraday feeds (auto-detected on today if omitted)"),
    refresh: bool = Query(False, description="Force bypass 4s live cache"),
):
    with db_session() as conn:
        if _should_serve_live(conn, trade_date, live):
            bundle = get_live_market_bundle(conn, trade_date, force=refresh)
            return bundle["overview"]
        res = get_daily_overview(conn, trade_date)
        if not res:
            # Fallback to live bundle if user picks today before post-market archive completes
            sess = get_market_session_info(conn)
            if trade_date == sess["today"] and sess["is_trading_day"]:
                return get_live_market_bundle(conn, trade_date)["overview"]
            raise HTTPException(status_code=404, detail=f"未找到 {trade_date} 的盘后统计数据")
        res["is_live"] = False
        return res


@router.get("/sentiment-curve")
def api_sentiment_curve(
    end_date: str = Query(..., description="YYYY-MM-DD"),
    days: int = Query(60, ge=5, le=250),
    live: Optional[bool] = Query(None),
):
    with db_session() as conn:
        items = get_sentiment_curve(conn, end_date, days)
        if _should_serve_live(conn, end_date, live):
            ov = get_live_market_bundle(conn, end_date)["overview"]
            live_pt = {
                "trade_date": end_date,
                "amount_yi": round((ov["total_amount"] or 0.0) / 1e8, 1),
                "up_count": ov["up_count"],
                "down_count": ov["down_count"],
                "zt_count": ov["zt_count"],
                "zt_20cm_count": ov["zt_20cm_count"],
                "broken_count": ov["broken_count"],
                "broken_rate": ov["broken_rate"],
                "dt_count": ov["dt_count"],
                "big_noodle_count": ov["big_noodle_count"],
                "max_board": ov["max_board"],
                "lianban_count": ov["lianban_count"],
                "promo_1to2_rate": ov["promo_1to2_rate"],
                "promo_2to3_rate": ov["promo_2to3_rate"],
                "prev_zt_avg_pct": ov["prev_zt_avg_pct"],
                "nat_prev_zt_avg_pct": ov["nat_prev_zt_avg_pct"],
                "prev_zt_intraday_scissors": ov["prev_zt_intraday_scissors"],
                "prev_lb_avg_pct": ov["prev_lb_avg_pct"],
                "emotion_phase": ov["emotion_phase"],
            }
            if items and items[-1]["trade_date"] == end_date:
                items[-1] = live_pt
            else:
                items.append(live_pt)
        return {"end_date": end_date, "days": days, "items": items}


@router.get("/ladder")
def api_ladder(
    trade_date: str = Query(..., description="YYYY-MM-DD"),
    include_st: bool = Query(False),
    board_filter: str = Query("all", pattern="^(all|main|20cm|bse)$"),
    exclude_yizi: bool = Query(False),
    natural_only: bool = Query(False),
    sort_by: str = Query("first_seal_time"),
    live: Optional[bool] = Query(None),
):
    with db_session() as conn:
        if _should_serve_live(conn, trade_date, live):
            bundle = get_live_market_bundle(conn, trade_date)
            return build_live_ladder(
                bundle,
                include_st=include_st,
                board_filter=board_filter,
                exclude_yizi=exclude_yizi,
                natural_only=natural_only,
                sort_by=sort_by,
            )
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
def api_broken(
    trade_date: str = Query(..., description="YYYY-MM-DD"),
    live: Optional[bool] = Query(None),
):
    with db_session() as conn:
        if _should_serve_live(conn, trade_date, live):
            return get_live_market_bundle(conn, trade_date)["broken"]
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
    live: Optional[bool] = Query(None),
):
    with db_session() as conn:
        if _should_serve_live(conn, trade_date, live):
            bundle = get_live_market_bundle(conn, trade_date)
            return build_live_themes(
                conn,
                bundle,
                level=level,
                include_st=include_st,
                cluster=cluster,
                sort_by=sort_by,
                limit=limit,
            )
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
