"""V2.5 Backtest Engine & Experiment History API."""
import json
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.core.backtest.engine import BACKTEST_STRATEGIES, run_short_term_backtest
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/backtest", tags=["backtest"])


@router.get("/strategies")
def api_list_strategies():
    return {"strategies": BACKTEST_STRATEGIES}


class BacktestRunReq(BaseModel):
    strategy_id: str = "lianban_relay"
    start_date: str = "2026-01-05"
    end_date: str = "2026-12-11"
    params: Dict[str, Any] = {}


@router.post("/run")
def api_run_backtest(req: BacktestRunReq):
    try:
        with db_session() as conn:
            return run_short_term_backtest(
                conn,
                strategy_id=req.strategy_id,
                start_date=req.start_date,
                end_date=req.end_date,
                params=req.params,
            )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/runs")
def api_list_runs(limit: int = Query(20, ge=1, le=100)):
    with db_session() as conn:
        rows = conn.execute(
            "SELECT run_id, strategy_name, params_json, start_date, end_date, metrics_json, status, created_at FROM backtest_runs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        items = []
        for r in rows:
            it = dict(r)
            it["params"] = json.loads(it.pop("params_json", "{}"))
            it["metrics"] = json.loads(it.pop("metrics_json", "{}"))
            items.append(it)
    return {"items": items}


@router.get("/runs/{run_id}")
def api_get_run(run_id: str):
    with db_session() as conn:
        row = conn.execute("SELECT * FROM backtest_runs WHERE run_id=?", (run_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="未找到回测记录")
        it = dict(row)
        it["params"] = json.loads(it.pop("params_json", "{}"))
        it["metrics"] = json.loads(it.pop("metrics_json", "{}"))
        it["equity_curve"] = json.loads(it.pop("equity_curve_json", "[]"))
        trades = [
            dict(r)
            for r in conn.execute(
                """
                SELECT bt.*, COALESCE(NULLIF(s.name,''), bt.ts_code) AS name
                FROM backtest_trades bt
                LEFT JOIN stock_basic s ON bt.ts_code = s.ts_code
                WHERE bt.run_id = ?
                ORDER BY bt.buy_date DESC
                LIMIT 200
                """,
                (run_id,),
            ).fetchall()
        ]
        it["trades"] = trades
        return it
