"""V2 Intraday Real-Time Radar & WebSocket Streaming API."""
import datetime
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from backend.core.feed.hub import feed_hub
from backend.core.feed.live_zt_pool import fetch_live_zt_ladder
from backend.core.feed.tencent_feed import (
    fetch_live_market_movers,
    fetch_tencent_batch,
    fetch_tushare_auction_burst,
)
from backend.db.sqlite import db_session

router = APIRouter(tags=["radar"])

INDEX_CODES = ["000001.SH", "399001.SZ", "399006.SZ", "000688.SH", "899050.BJ", "000852.SH"]


def _build_core_watch_codes(conn) -> List[str]:
    """Auto-assemble high-priority intraday monitoring pool (watchlist + latest lianban + broken)."""
    codes: List[str] = []
    seen = set()

    def _add(rows):
        for r in rows:
            c = r[0]
            if c and c not in seen:
                seen.add(c)
                codes.append(c)

    _add(conn.execute("SELECT ts_code FROM active_positions WHERE status='holding' ORDER BY position_pct DESC").fetchall())
    # Automatically pull top 4 anchors of active holdings into real-time WebSocket radar!
    _add(
        conn.execute(
            """
            SELECT l.anchor_code
            FROM active_positions p
            JOIN stock_anchor_links l ON l.ts_code = p.ts_code
            WHERE p.status = 'holding'
            ORDER BY p.position_pct DESC, l.base_score DESC
            LIMIT 20
            """
        ).fetchall()
    )
    _add(conn.execute("SELECT DISTINCT ts_code FROM trade_plans WHERE status != 'archived' ORDER BY id DESC LIMIT 15").fetchall())
    _add(conn.execute("SELECT DISTINCT ts_code FROM watchlist_items").fetchall())
    latest = conn.execute("SELECT MAX(trade_date) FROM limit_up_records").fetchone()
    ld = latest[0] if (latest and latest[0]) else ""
    if ld:
        _add(
            conn.execute(
                "SELECT ts_code FROM limit_up_records WHERE trade_date=? AND is_st=0 ORDER BY lianban_days DESC, COALESCE(seal_amount,0) DESC LIMIT 35",
                (ld,),
            ).fetchall()
        )
        _add(
            conn.execute(
                "SELECT ts_code FROM broken_board_records WHERE trade_date=? ORDER BY prev_lianban_days DESC, COALESCE(amount_wan,0) DESC LIMIT 15",
                (ld,),
            ).fetchall()
        )
    return codes[:60]


@router.get("/api/radar/pool")
def api_radar_pool():
    with db_session() as conn:
        codes = _build_core_watch_codes(conn)
        ph = ",".join("?" for _ in codes) if codes else "''"
        name_map = (
            dict(conn.execute(f"SELECT ts_code, name FROM stock_basic WHERE ts_code IN ({ph})", codes).fetchall())
            if codes
            else {}
        )
    return {
        "codes": codes,
        "items": [{"ts_code": c, "name": name_map.get(c, c)} for c in codes],
    }


@router.get("/api/radar/snapshot")
def api_radar_snapshot(
    codes: Optional[str] = Query(None, description="Comma-separated ts_codes"),
    include_movers: bool = Query(True, description="Dynamically include market-wide fast movers & new boards"),
):
    with db_session() as conn:
        base_codes = (
            [c.strip().upper() for c in codes.split(",") if c.strip()]
            if codes
            else _build_core_watch_codes(conn)
        )
        lim_rows = conn.execute(
            "SELECT ts_code, up_limit, down_limit FROM stk_limit_daily WHERE trade_date = (SELECT MAX(trade_date) FROM stk_limit_daily)"
        ).fetchall()
        limit_map = {r["ts_code"]: {"up_limit": r["up_limit"], "down_limit": r["down_limit"]} for r in lim_rows}

    dynamic_movers = fetch_live_market_movers(limit=20) if (include_movers and not codes) else []
    mover_set = set(dynamic_movers)
    watch_codes = list(dict.fromkeys(base_codes + dynamic_movers))[:90]

    idx_snap = fetch_tencent_batch(INDEX_CODES)
    stk_snap = fetch_tencent_batch(watch_codes, limit_map=limit_map)
    for q in stk_snap["quotes"]:
        q["is_dynamic_mover"] = q["ts_code"] in mover_set and q["ts_code"] not in base_codes
    return {
        "source": "tencent",
        "timestamp": stk_snap["timestamp"],
        "latency_ms": stk_snap["latency_ms"],
        "dynamic_mover_count": len(mover_set - set(base_codes)),
        "indices": idx_snap["quotes"],
        "quotes": stk_snap["quotes"],
        # Snapshot reads market state only. Alert generation belongs to the WS loop.
        "alerts": [],
    }


@router.get("/api/radar/live-zt-ladder")
def api_live_zt_ladder(
    include_st: bool = Query(False),
    board_filter: str = Query("all", pattern="^(all|main|20cm|bse)$"),
    exclude_yizi: bool = Query(False),
    sort_by: str = Query("first_seal_time"),
):
    """Real-time market-wide limit-up pool & live lianban ladder (Eastmoney live + local concepts)."""
    with db_session() as conn:
        return fetch_live_zt_ladder(
            conn,
            include_st=include_st,
            board_filter=board_filter,
            exclude_yizi=exclude_yizi,
            sort_by=sort_by,
        )


@router.get("/api/radar/plans")
def api_radar_active_plans():
    """Return latest structured trade plans + latest nightly tomorrow_plan text for pinned combat execution."""
    with db_session() as conn:
        latest_plan_date = conn.execute("SELECT MAX(trade_date) FROM trade_plans").fetchone()
        p_date = latest_plan_date[0] if (latest_plan_date and latest_plan_date[0]) else ""
        plans = (
            [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM trade_plans WHERE trade_date = ? ORDER BY id ASC", (p_date,)
                ).fetchall()
            ]
            if p_date
            else []
        )
        rev = conn.execute(
            "SELECT trade_date, emotion_phase, tomorrow_plan, main_themes_note FROM daily_reviews WHERE tomorrow_plan != '' ORDER BY trade_date DESC LIMIT 1"
        ).fetchone()
    return {
        "plan_date": p_date,
        "plans": plans,
        "latest_diary_plan": dict(rev) if rev else None,
    }


class AuctionBurstPayload(BaseModel):
    trade_date: str = ""


@router.post("/api/radar/auction-burst")
def api_auction_burst(payload: AuctionBurstPayload):
    with db_session() as conn:
        d = payload.trade_date
        if not d:
            r = conn.execute("SELECT MAX(trade_date) FROM market_daily_stats").fetchone()
            d = r[0] if (r and r[0]) else datetime.date.today().isoformat()
        return fetch_tushare_auction_burst(conn, d)


@router.get("/api/radar/rules")
def api_list_alert_rules():
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM alert_rules ORDER BY id ASC").fetchall()
        items = []
        for r in rows:
            it = dict(r)
            try:
                it["params"] = json.loads(it.pop("params_json", "{}"))
            except Exception:
                it["params"] = {}
            items.append(it)
    return {"items": items}


class AlertRuleToggle(BaseModel):
    enabled: bool
    params: Optional[Dict[str, Any]] = None


@router.patch("/api/radar/rules/{rule_id}")
def api_update_alert_rule(rule_id: int, payload: AlertRuleToggle):
    with db_session() as conn:
        if payload.params is not None:
            conn.execute(
                "UPDATE alert_rules SET enabled=?, params_json=? WHERE id=?",
                (1 if payload.enabled else 0, json.dumps(payload.params, ensure_ascii=False), rule_id),
            )
        else:
            conn.execute("UPDATE alert_rules SET enabled=? WHERE id=?", (1 if payload.enabled else 0, rule_id))
    return {"ok": True}


@router.get("/api/radar/events")
def api_list_alert_events(
    trade_date: Optional[str] = Query(None, description="YYYY-MM-DD, defaults to today"),
    after_id: int = Query(0, ge=0),
    limit: int = Query(5000, ge=10, le=20000),
):
    target_date = trade_date or datetime.date.today().isoformat()
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT * FROM alert_events
            WHERE trade_date = ?
              AND trigger_time >= '09:15:00'
              AND trigger_time <= '15:05:00'
              AND id > ?
            ORDER BY id ASC
            LIMIT ?
            """,
            (target_date, after_id, limit),
        ).fetchall()
    return {"trade_date": target_date, "items": [dict(r) for r in rows]}


@router.websocket("/ws/feed")
async def ws_feed(websocket: WebSocket):
    await feed_hub.connect(websocket)
    try:
        while True:
            msg = await websocket.receive_json()
            action = msg.get("action")
            if action == "start_live":
                codes = msg.get("codes") or []
                if not codes:
                    with db_session() as conn:
                        codes = _build_core_watch_codes(conn)
                await feed_hub.start_live(codes, interval=float(msg.get("interval", 3.0)))
            elif action == "stop":
                await feed_hub.stop()
            elif action == "start_replay":
                await feed_hub.start_replay(
                    trade_date=msg.get("trade_date", ""),
                    codes=msg.get("codes") or [],
                    speed=int(msg.get("speed", 5)),
                )
            elif action == "pause_replay":
                feed_hub._replay_paused = True
                await websocket.send_json({"type": "status", "mode": feed_hub.mode, "paused": True})
            elif action == "resume_replay":
                feed_hub._replay_paused = False
                await websocket.send_json({"type": "status", "mode": feed_hub.mode, "paused": False})
            elif action == "set_speed":
                feed_hub._replay_speed = max(1, min(60, int(msg.get("speed", 5))))
    except WebSocketDisconnect:
        feed_hub.disconnect(websocket)
    except Exception:
        feed_hub.disconnect(websocket)
