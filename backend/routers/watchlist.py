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
                    f"SELECT ts_code, lianban_days, kpl_status, reason, first_seal_time, seal_amount, open_times "
                    f"FROM limit_up_records WHERE trade_date=? AND ts_code IN ({ph})",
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
            # Group-level ladder metadata: lets the intraday radar show 身位/首封 within a theme group.
            it["limit_up_meta"] = (
                {
                    "lianban_days": int(zt.get("lianban_days") or 1),
                    "first_seal_time": zt.get("first_seal_time") or "",
                    "seal_amount": zt.get("seal_amount"),
                    "open_times": int(zt.get("open_times") or 0),
                }
                if zt
                else None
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


class ImportConceptZtPayload(BaseModel):
    concept_name: str
    end_date: Optional[str] = None
    start_date: Optional[str] = None
    lookback_days: int = 10
    include_broken: bool = False
    include_st: bool = False
    min_lianban: int = 1
    match_mode: str = "focused"
    ts_codes: Optional[List[str]] = None
    group_id: Optional[int] = None
    new_group_name: Optional[str] = None
    color: str = "#F97316"


@router.post("/import-concept-zt")
def api_import_concept_zt_to_watchlist(payload: ImportConceptZtPayload):
    """
    Create a dedicated watchlist group (or append to an existing one) with all limit-up stocks
    from a concept/sector across a chosen date range (`start_date..end_date` or `lookback_days`).
    """
    from backend.core.concept_repo import get_concept_period_zt

    cname = payload.concept_name.strip()
    if not cname:
        raise HTTPException(status_code=400, detail="概念或板块名称不能为空")

    with db_session() as conn:
        res = get_concept_period_zt(
            conn,
            concept_name=cname,
            end_date=payload.end_date,
            start_date=payload.start_date,
            lookback_days=payload.lookback_days,
            include_broken=payload.include_broken,
            include_st=payload.include_st,
            min_lianban=payload.min_lianban,
            match_mode=payload.match_mode,
        )
        items = res.get("items") or []
        if payload.ts_codes:
            allow = {c.strip().upper() for c in payload.ts_codes if c.strip()}
            items = [it for it in items if it["ts_code"] in allow]

        if not items:
            raise HTTPException(status_code=400, detail="所选周期与概念下暂无可导入的涨停股票")

        gid = payload.group_id
        gname = ""
        if gid:
            row = conn.execute("SELECT id, name FROM watchlist_groups WHERE id = ?", (gid,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="指定的自选分组不存在")
            gname = row["name"]
        else:
            range_tag = (
                f"{res['start_date'][5:]}~{res['end_date'][5:]}"
                if res["start_date"] != res["end_date"]
                else res["end_date"][5:]
            )
            gname = (payload.new_group_name or "").strip() or f"{res['matched_name']}·{range_tag}涨停"
            existing = conn.execute("SELECT id FROM watchlist_groups WHERE name = ?", (gname,)).fetchone()
            if existing:
                gid = int(existing["id"])
            else:
                max_ord = conn.execute(
                    "SELECT COALESCE(MAX(sort_order), 0) FROM watchlist_groups WHERE COALESCE(group_type, 'manual') = 'manual'"
                ).fetchone()[0]
                meta_json = json.dumps(
                    {
                        "concept_name": res["matched_name"],
                        "start_date": res["start_date"],
                        "end_date": res["end_date"],
                        "trading_days": res["trading_days"],
                        "desc": f"{res['matched_name']} ({res['start_date']}~{res['end_date']}) 周期涨停股梯队",
                    },
                    ensure_ascii=False,
                )
                cur = conn.execute(
                    """
                    INSERT INTO watchlist_groups (name, color, sort_order, group_type, ref_date, meta_json)
                    VALUES (?, ?, ?, 'manual', ?, ?)
                    """,
                    (gname, payload.color or "#F97316", max_ord + 1, res["end_date"], meta_json),
                )
                gid = int(cur.lastrowid)

        imported = 0
        for idx, it in enumerate(items):
            added_date = it.get("latest_zt_date") or (it["zb_dates"][0] if it.get("zb_dates") else res["end_date"])
            added_price = it.get("latest_close")
            tag = it.get("echelon_tag") or f"{it['zt_count']}板"
            dates_brief = ",".join(d[5:] for d in (it.get("zt_dates") or [])[:4])
            remark = f"[{dates_brief}] {it.get('latest_reason') or it.get('industry') or ''}".strip()[:160]
            conn.execute(
                """
                INSERT INTO watchlist_items (group_id, ts_code, added_date, added_price, tag, remark, sort_order)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(group_id, ts_code) DO UPDATE SET
                    added_date = excluded.added_date,
                    added_price = COALESCE(excluded.added_price, watchlist_items.added_price),
                    tag = excluded.tag,
                    remark = excluded.remark
                """,
                (gid, it["ts_code"], added_date, added_price, tag, remark, idx),
            )
            imported += 1

    return {
        "ok": True,
        "group_id": gid,
        "group_name": gname,
        "imported": imported,
        "concept_name": res["matched_name"],
        "start_date": res["start_date"],
        "end_date": res["end_date"],
    }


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
