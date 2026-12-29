"""FastAPI entrypoint for AlphaReview (V1 -> V2.6 Full Suite + V3 Execution Hook)."""
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.config import PROJECT_ROOT
from backend.core.scheduler import auto_scheduler
from backend.db.sqlite import init_db
from backend.routers import (
    ai,
    ai_hub,
    anchors,
    backtest,
    chart,
    combat,
    concepts,
    execution,
    journal,
    ledger,
    lhb,
    market,
    normal,
    radar,
    regime,
    review,
    screener,
    special,
    system,
    watchlist,
)

app = FastAPI(title="AlphaReview A股短线复盘与全链路作战平台", version="3.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def on_startup() -> None:
    init_db()
    try:
        from backend.core.concept_repo import rebuild_concept_index
        from backend.db.sqlite import db_session

        with db_session() as conn:
            rebuild_concept_index(conn, force=False)
    except Exception:
        pass
    if os.environ.get("ALPHAREVIEW_DISABLE_SCHEDULER", "0") != "1":
        auto_scheduler.start()
        try:
            from backend.core.feed.super_l2_stream import super_l2_stream

            super_l2_stream.start()
        except Exception:
            pass


@app.on_event("shutdown")
async def on_shutdown() -> None:
    try:
        from backend.core.feed.super_l2_stream import super_l2_stream

        await super_l2_stream.stop()
    except Exception:
        pass
    try:
        from backend.core.feed.super_l2 import shutdown_super_l2_gateway

        shutdown_super_l2_gateway()
    except Exception:
        pass
    await auto_scheduler.stop()


app.include_router(market.router)
app.include_router(chart.router)
app.include_router(concepts.router)
app.include_router(review.router)
app.include_router(watchlist.router)
app.include_router(screener.router)
app.include_router(ledger.router)
app.include_router(lhb.router)
app.include_router(radar.router)
app.include_router(ai.router)
app.include_router(ai_hub.router)
app.include_router(backtest.router)
app.include_router(special.router)
app.include_router(normal.router)
app.include_router(regime.router)
app.include_router(anchors.router)
app.include_router(combat.router)
app.include_router(journal.router)
app.include_router(execution.router)
app.include_router(system.router)

# Serve built frontend dist in single-server mode
frontend_dist = PROJECT_ROOT / "frontend" / "dist"
if frontend_dist.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="static")
