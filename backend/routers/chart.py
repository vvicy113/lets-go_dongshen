"""Stock K-line, weekly, intraday (1min VWAP), multi-period minutes, live bar stitch, batch compare, and search APIs."""
import datetime
from typing import List, Optional
from fastapi import APIRouter, Query
from pydantic import BaseModel

from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.market_repo import get_stock_chart_bundle, search_stocks
from backend.db.sqlite import db_session
from backend.ingestion.minute_extractor import get_intraday_1min, get_minute_kline_bars

router = APIRouter(prefix="/api/chart", tags=["chart"])


@router.get("/kline/{ts_code}")
def api_stock_kline(
    ts_code: str,
    adj: str = Query("qfq", pattern="^(qfq|raw)$"),
    freq: str = Query("daily", pattern="^(daily|weekly)$"),
    end_date: Optional[str] = Query(None, description="Optional cutoff date for spoiler-free review mode"),
    limit: int = Query(320, ge=5, le=2000),
):
    with db_session() as conn:
        return get_stock_chart_bundle(
            conn, ts_code=ts_code.upper(), adj=adj, end_date=end_date, limit=limit, freq=freq
        )


@router.get("/intraday/{ts_code}")
def api_stock_intraday(
    ts_code: str,
    trade_date: str = Query(..., description="YYYY-MM-DD"),
    live: bool = Query(False, description="Force live 1min refresh for today"),
):
    with db_session() as conn:
        return get_intraday_1min(conn, ts_code=ts_code.upper(), trade_date=trade_date, force_live=live)


class BatchIntradayReq(BaseModel):
    ts_codes: List[str]
    trade_date: str
    live: bool = False


@router.post("/intraday/batch")
def api_batch_intraday(req: BatchIntradayReq):
    """Fetch 1min intraday data for up to 6 stocks for side-by-side 4/6-grid comparison."""
    codes = list(dict.fromkeys([c.strip().upper() for c in req.ts_codes if c.strip()]))[:6]
    with db_session() as conn:
        name_map = (
            dict(
                conn.execute(
                    f"SELECT ts_code, name FROM stock_basic WHERE ts_code IN ({','.join('?' for _ in codes)})",
                    codes,
                ).fetchall()
            )
            if codes
            else {}
        )
        items = []
        for c in codes:
            data = get_intraday_1min(conn, ts_code=c, trade_date=req.trade_date, force_live=req.live)
            data["name"] = name_map.get(c, c)
            items.append(data)
    return {"trade_date": req.trade_date, "items": items}


@router.get("/live-bar/{ts_code}")
def api_live_bar(ts_code: str):
    """Fetch today's live intraday OHLCV quote from Tencent to stitch onto the daily K-line chart."""
    code = ts_code.strip().upper()
    snap = fetch_tencent_batch([code])
    q = snap["quotes"][0] if snap["quotes"] else None
    if not q or not q.get("price"):
        return {"available": False, "ts_code": code, "bar": None}
    q_date = q.get("quote_date") or datetime.date.today().isoformat()
    eff_open = q.get("open") or q["price"]
    return {
        "available": True,
        "ts_code": code,
        "timestamp": snap["timestamp"],
        "bar": {
            "trade_date": q_date,
            "open": eff_open,
            "high": q["high"] or max(eff_open, q["price"]),
            "low": q["low"] or min(eff_open, q["price"]),
            "close": q["price"],
            "pre_close": q["pre_close"],
            "pct_chg": q["pct_chg"],
            "vol": q["vol"],
            "amount": q["amount_wan"] * 1e4,
        },
        "quote": q,
    }


@router.get("/minutes/{ts_code}")
def api_stock_minutes(
    ts_code: str,
    end_date: str = Query(..., description="YYYY-MM-DD"),
    period: str = Query("5min", pattern="^(5min|15min|30min|60min)$"),
    days: int = Query(8, ge=1, le=30),
):
    with db_session() as conn:
        return get_minute_kline_bars(
            conn, ts_code=ts_code.upper(), end_date=end_date, period=period, days=days
        )


@router.get("/search")
def api_search_stocks(
    q: str = Query("", max_length=32),
    limit: int = Query(20, ge=1, le=50),
):
    with db_session() as conn:
        return {"query": q, "items": search_stocks(conn, q=q, limit=limit)}
