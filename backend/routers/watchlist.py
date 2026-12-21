"""Short-term watchlist groups (manual + smart auto-groups with entry-price tracking) and per-stock notes API."""
import json
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.core.automation import run_post_market_automations
from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.live_market import get_market_session_info
from backend.db.sqlite import db_session

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


@router.get("/groups")
def api_get_watchlist_groups(
    trade_date: Optional[str] = Query(None),
    live: Optional[bool] = Query(None, description="Overlay live Tencent quotes for today"),
):
    with db_session() as conn:
        sess = get_market_session_info(conn)
        ref_date = trade_date
        if not ref_date:
            if sess["today_active"]:
                ref_date = sess["today"]
            else:
                r = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
                ref_date = r[0] if r and r[0] else ""

        use_live = bool(
            live is True
            or (live is None and ref_date == sess["today"] and sess["should_use_live"])
        )

        groups = [
            dict(r)
            for r in conn.execute("SELECT * FROM watchlist_groups ORDER BY sort_order ASC, id ASC").fetchall()
        ]
        items_raw = conn.execute(
            """
            SELECT wi.group_id, wi.ts_code, wi.added_date, wi.added_price, wi.tag, wi.remark, wi.sort_order,
                   COALESCE(NULLIF(sb.name, ''), wi.ts_code) AS name,
                   COALESCE(sb.industry, '') AS industry,
                   COALESCE(sb.board, 'main') AS board,
                   sb.circ_mv, sb.activity_score
            FROM watchlist_items wi
            LEFT JOIN stock_basic sb ON wi.ts_code = sb.ts_code
            ORDER BY wi.sort_order ASC, wi.added_date DESC
            """
        ).fetchall()

        codes = list({r["ts_code"] for r in items_raw})
        bar_map = {}
        zt_map = {}
        zb_map = {}
        ann_risk_map = {}
        if codes and ref_date:
            ph = ",".join("?" for _ in codes)
            bar_map = {
                r["ts_code"]: dict(r)
                for r in conn.execute(
                    f"SELECT ts_code, close, pct_chg, amount FROM daily_bars WHERE trade_date=? AND ts_code IN ({ph})",
                    [ref_date, *codes],
                )
            }
            zt_map = {
                r["ts_code"]: dict(r)
                for r in conn.execute(
                    f"SELECT ts_code, lianban_days, kpl_status, reason FROM limit_up_records WHERE trade_date=? AND ts_code IN ({ph})",
                    [ref_date, *codes],
                )
            }
            zb_map = {
                r["ts_code"]: dict(r)
                for r in conn.execute(
                    f"SELECT ts_code, open_time FROM broken_board_records WHERE trade_date=? AND ts_code IN ({ph})",
                    [ref_date, *codes],
                )
            }
            ann_risk_map = {
                r["ts_code"]: r["cnt"]
                for r in conn.execute(
                    f"SELECT ts_code, COUNT(*) AS cnt FROM stock_announcements WHERE sentiment='negative' AND trade_date >= date(?, '-7 days') AND ts_code IN ({ph}) GROUP BY ts_code",
                    [ref_date, *codes],
                )
            }

        live_map = {}
        live_ts = ""
        if use_live and codes:
            snap = fetch_tencent_batch(codes)
            live_ts = snap.get("timestamp") or ""
            live_map = {q["ts_code"]: q for q in snap.get("quotes") or []}

        by_group = {g["id"]: [] for g in groups}
        for r in items_raw:
            it = dict(r)
            bar = bar_map.get(it["ts_code"])
            zt = zt_map.get(it["ts_code"])
            zb = zb_map.get(it["ts_code"])
            lq = live_map.get(it["ts_code"]) if use_live else None

            if lq and lq.get("price"):
                curr_close = lq["price"]
                it["close"] = curr_close
                it["pct_chg"] = round(lq["pct_chg"], 2)
                it["amount_yi"] = round((lq.get("amount_wan") or 0.0) / 1e4, 2)
                live_badge = (
                    "涨停"
                    if lq.get("is_limit_up")
                    else ("炸板" if lq.get("is_broken") else ("跌停" if lq.get("is_limit_down") else ""))
                )
            else:
                curr_close = bar["close"] if bar else None
                it["close"] = curr_close
                it["pct_chg"] = round(bar["pct_chg"], 2) if bar else None
                it["amount_yi"] = round((bar["amount"] or 0.0) / 1e8, 2) if bar else None
                live_badge = ""

            it["gain_since_added"] = (
                round((curr_close / it["added_price"] - 1.0) * 100.0, 2)
                if (curr_close and it["added_price"] and it["added_price"] > 0)
                else None
            )
            it["status_badge"] = (
                live_badge
                if (use_live and live_badge)
                else (
                    (zt.get("kpl_status") or (f"{zt['lianban_days']}板" if zt["lianban_days"] > 1 else "首板"))
                    if zt
                    else ("炸板" if zb else "")
                )
            )
            it["risk_ann_count"] = ann_risk_map.get(it["ts_code"], 0)
            if it["group_id"] in by_group:
                by_group[it["group_id"]].append(it)

        for g in groups:
            g["items"] = by_group[g["id"]]
            g["count"] = len(g["items"])
            g["group_type"] = g.get("group_type") or "manual"
            g["ref_date"] = g.get("ref_date") or ""
            try:
                g["meta"] = json.loads(g.pop("meta_json", "{}") or "{}")
            except Exception:
                g["meta"] = {}
            gains = [x["gain_since_added"] for x in g["items"] if x.get("gain_since_added") is not None]
            g["avg_gain_since_added"] = round(sum(gains) / len(gains), 2) if gains else None
            g["red_ratio"] = round(sum(1 for v in gains if v > 0) / len(gains) * 100.0, 1) if gains else None
        return {
            "trade_date": ref_date,
            "is_live": use_live,
            "live_timestamp": live_ts,
            "groups": groups,
        }


class AutomationRunPayload(BaseModel):
    trade_date: Optional[str] = None
    lookback_days: int = 5
    backfill_recent_days: int = 5


@router.post("/automations/run")
def api_run_watchlist_automations(payload: AutomationRunPayload):
    """Manually trigger or reconfigure daily date groups, recent concept clusters, smart combat pools & review draft."""
    return run_post_market_automations(
        trade_date=payload.trade_date,
        lookback_days=max(2, min(15, int(payload.lookback_days))),
        backfill_recent_days=max(1, min(10, int(payload.backfill_recent_days))),
    )


class GroupCreatePayload(BaseModel):
    name: str
    color: str = "#F59E0B"


@router.post("/groups")
def api_create_group(payload: GroupCreatePayload):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="分组名称不能为空")
    with db_session() as conn:
        max_ord = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM watchlist_groups").fetchone()[0]
        cur = conn.execute(
            "INSERT INTO watchlist_groups (name, color, sort_order) VALUES (?, ?, ?)",
            (name, payload.color, max_ord + 1),
        )
        return {"id": cur.lastrowid, "name": name, "color": payload.color}


@router.delete("/groups/{group_id}")
def api_delete_group(group_id: int):
    with db_session() as conn:
        conn.execute("DELETE FROM watchlist_groups WHERE id = ?", (group_id,))
    return {"ok": True}


class WatchlistAddPayload(BaseModel):
    group_id: int
    ts_code: str
    added_date: str = ""
    added_price: Optional[float] = None
    tag: str = ""
    remark: str = ""


@router.post("/items")
def api_add_watchlist_item(payload: WatchlistAddPayload):
    ts_code = payload.ts_code.strip().upper()
    with db_session() as conn:
        ad = payload.added_date
        if not ad:
            r = conn.execute("SELECT MAX(trade_date) FROM daily_bars WHERE ts_code=?", (ts_code,)).fetchone()
            ad = r[0] if r and r[0] else ""
        ap = payload.added_price
        if ap is None and ad:
            br = conn.execute(
                "SELECT close FROM daily_bars WHERE ts_code=? AND trade_date<=? ORDER BY trade_date DESC LIMIT 1",
                (ts_code, ad),
            ).fetchone()
            if br:
                ap = float(br["close"])
        conn.execute(
            """
            INSERT INTO watchlist_items (group_id, ts_code, added_date, added_price, tag, remark)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(group_id, ts_code) DO UPDATE SET
                tag=CASE WHEN excluded.tag != '' THEN excluded.tag ELSE watchlist_items.tag END,
                remark=CASE WHEN excluded.remark != '' THEN excluded.remark ELSE watchlist_items.remark END
            """,
            (payload.group_id, ts_code, ad, ap, payload.tag.strip(), payload.remark.strip()),
        )
    return {"ok": True, "group_id": payload.group_id, "ts_code": ts_code, "added_price": ap}


class WatchlistBatchAddPayload(BaseModel):
    group_id: int
    ts_codes: List[str]
    added_date: str = ""
    tag: str = ""


@router.post("/items/batch")
def api_batch_add_watchlist(payload: WatchlistBatchAddPayload):
    added = 0
    with db_session() as conn:
        for raw_c in payload.ts_codes:
            ts_code = raw_c.strip().upper()
            if not ts_code:
                continue
            ad = payload.added_date
            br = conn.execute(
                "SELECT trade_date, close FROM daily_bars WHERE ts_code=? AND (? = '' OR trade_date <= ?) ORDER BY trade_date DESC LIMIT 1",
                (ts_code, ad, ad),
            ).fetchone()
            ap = float(br["close"]) if br else None
            use_d = ad or (br["trade_date"] if br else "")
            conn.execute(
                """
                INSERT OR IGNORE INTO watchlist_items (group_id, ts_code, added_date, added_price, tag, remark)
                VALUES (?, ?, ?, ?, ?, '')
                """,
                (payload.group_id, ts_code, use_d, ap, payload.tag),
            )
            added += 1
    return {"ok": True, "added": added}


@router.delete("/items/{group_id}/{ts_code}")
def api_remove_watchlist_item(group_id: int, ts_code: str):
    with db_session() as conn:
        conn.execute(
            "DELETE FROM watchlist_items WHERE group_id = ? AND ts_code = ?",
            (group_id, ts_code.upper()),
        )
    return {"ok": True}


@router.get("/notes/{ts_code}")
def api_get_stock_notes(ts_code: str):
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM stock_notes WHERE ts_code = ? ORDER BY (trade_date = '') DESC, trade_date DESC, id DESC",
            (ts_code.upper(),),
        ).fetchall()
    return {"ts_code": ts_code.upper(), "items": [dict(r) for r in rows]}


class StockNotePayload(BaseModel):
    ts_code: str
    trade_date: str = ""
    content: str


@router.post("/notes")
def api_save_stock_note(payload: StockNotePayload):
    ts_code = payload.ts_code.strip().upper()
    td = payload.trade_date.strip()
    with db_session() as conn:
        existing = conn.execute(
            "SELECT id FROM stock_notes WHERE ts_code = ? AND trade_date = ?",
            (ts_code, td),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE stock_notes SET content = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (payload.content, existing["id"]),
            )
            note_id = existing["id"]
        else:
            cur = conn.execute(
                "INSERT INTO stock_notes (ts_code, trade_date, content) VALUES (?, ?, ?)",
                (ts_code, td, payload.content),
            )
            note_id = cur.lastrowid
    return {"ok": True, "id": note_id}


@router.delete("/notes/{note_id}")
def api_delete_stock_note(note_id: int):
    with db_session() as conn:
        conn.execute("DELETE FROM stock_notes WHERE id = ?", (note_id,))
    return {"ok": True}
