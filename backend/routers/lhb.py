"""V1.5 Official 121 Hot Money LHB, Sector Moneyflow, Convertible Bonds, and Announcement Radar API."""
import json
from collections import defaultdict
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Query
from pydantic import BaseModel

from backend.db.sqlite import db_session, get_connection
from backend.ingestion.lhb_ann_sync import scan_announcements_free, sync_lhb_and_hot_money_day
from backend.ingestion.tushare_sync import DEFAULT_TUSHARE_URL, TushareClient

router = APIRouter(prefix="/api/lhb", tags=["lhb"])


@router.get("/daily")
def api_lhb_daily(trade_date: str = Query(..., description="YYYY-MM-DD")):
    with db_session() as conn:
        # 1. Dragon-tiger list
        dt_rows = conn.execute(
            """
            SELECT d.*, COALESCE(b.pct_chg, 0) AS pct_chg, COALESCE(b.close, 0) AS close
            FROM dragon_tiger_records d
            LEFT JOIN daily_bars b ON d.ts_code = b.ts_code AND d.trade_date = b.trade_date
            WHERE d.trade_date = ?
            ORDER BY ABS(COALESCE(d.net_buy, 0)) DESC
            """,
            (trade_date,),
        ).fetchall()
        dragon_tiger = []
        for r in dt_rows:
            it = dict(r)
            try:
                it["seats"] = json.loads(it.pop("seats_json", "[]"))
            except Exception:
                it["seats"] = []
            dragon_tiger.append(it)

        # 2. Hot money trades
        hm_rows = conn.execute(
            """
            SELECT h.*, COALESCE(b.pct_chg, 0) AS pct_chg, COALESCE(b.close, 0) AS close,
                   z.lianban_days, z.kpl_status
            FROM hot_money_trades h
            LEFT JOIN daily_bars b ON h.ts_code = b.ts_code AND h.trade_date = b.trade_date
            LEFT JOIN limit_up_records z ON h.ts_code = z.ts_code AND h.trade_date = z.trade_date
            WHERE h.trade_date = ?
            ORDER BY ABS(h.net_amount) DESC
            """,
            (trade_date,),
        ).fetchall()
        hm_trades = [dict(r) for r in hm_rows]

        # Group hot money activity by hm_name
        by_hm = defaultdict(lambda: {"hm_name": "", "total_net": 0.0, "total_buy": 0.0, "stocks": []})
        for t in hm_trades:
            g = by_hm[t["hm_name"]]
            g["hm_name"] = t["hm_name"]
            g["total_net"] = round(g["total_net"] + (t["net_amount"] or 0.0), 2)
            g["total_buy"] = round(g["total_buy"] + (t["buy_amount"] or 0.0), 2)
            g["stocks"].append(t)
        hm_ranking = sorted(by_hm.values(), key=lambda x: -abs(x["total_net"]))

        # 3. Sector moneyflow
        mf_rows = conn.execute(
            """
            SELECT * FROM moneyflow_ind_daily
            WHERE trade_date = ?
            ORDER BY COALESCE(net_amount, 0) DESC
            LIMIT 40
            """,
            (trade_date,),
        ).fetchall()

        # 4. Convertible bonds linked to today's limit-up or broken stocks
        cb_rows = conn.execute(
            """
            SELECT cb.bond_code, cb.bond_name, cb.stock_ts_code, cb.stock_name,
                   z.lianban_days, z.reason, b.pct_chg AS stock_pct_chg
            FROM convertible_bonds cb
            LEFT JOIN limit_up_records z ON cb.stock_ts_code = z.ts_code AND z.trade_date = ?
            LEFT JOIN broken_board_records zb ON cb.stock_ts_code = zb.ts_code AND zb.trade_date = ?
            LEFT JOIN daily_bars b ON cb.stock_ts_code = b.ts_code AND b.trade_date = ?
            WHERE z.ts_code IS NOT NULL OR zb.ts_code IS NOT NULL
            ORDER BY COALESCE(z.lianban_days, 0) DESC, COALESCE(b.pct_chg, 0) DESC
            LIMIT 30
            """,
            (trade_date, trade_date, trade_date),
        ).fetchall()

        return {
            "trade_date": trade_date,
            "dragon_tiger": dragon_tiger,
            "hot_money_trades": hm_trades,
            "hot_money_ranking": hm_ranking,
            "sector_moneyflow": [dict(r) for r in mf_rows],
            "linked_bonds": [dict(r) for r in cb_rows],
        }


@router.get("/stock/{ts_code}")
def api_stock_lhb_history(
    ts_code: str,
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    limit: int = Query(12, ge=1, le=50),
):
    """Return a single stock's historical Dragon-Tiger list (buy-5/sell-5 seats) and hot-money trades."""
    code = ts_code.strip().upper()
    with db_session() as conn:
        dt_rows = conn.execute(
            """
            SELECT d.*, COALESCE(b.pct_chg, 0) AS pct_chg, COALESCE(b.close, 0) AS close
            FROM dragon_tiger_records d
            LEFT JOIN daily_bars b ON d.ts_code = b.ts_code AND d.trade_date = b.trade_date
            WHERE d.ts_code = ? AND (? IS NULL OR d.trade_date <= ?)
            ORDER BY d.trade_date DESC
            LIMIT ?
            """,
            (code, end_date, end_date, limit),
        ).fetchall()
        dragon_tiger = []
        for r in dt_rows:
            it = dict(r)
            try:
                it["seats"] = json.loads(it.pop("seats_json", "[]"))
            except Exception:
                it["seats"] = []
            dragon_tiger.append(it)

        hm_rows = conn.execute(
            """
            SELECT trade_date, hm_name, buy_amount, sell_amount, net_amount, hm_orgs
            FROM hot_money_trades
            WHERE ts_code = ? AND (? IS NULL OR trade_date <= ?)
            ORDER BY trade_date DESC, ABS(net_amount) DESC
            LIMIT 30
            """,
            (code, end_date, end_date),
        ).fetchall()
    return {
        "ts_code": code,
        "dragon_tiger": dragon_tiger,
        "hot_money": [dict(r) for r in hm_rows],
    }


@router.get("/hot-money/{hm_name}")
def api_hot_money_profile(hm_name: str, limit: int = Query(50, ge=5, le=200)):
    """Trace a famous hot money's recent trades and next-day stock premium."""
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT h.trade_date, h.ts_code, h.ts_name, h.buy_amount, h.sell_amount, h.net_amount, h.hm_orgs,
                   b.pct_chg AS day_pct
            FROM hot_money_trades h
            LEFT JOIN daily_bars b ON h.ts_code = b.ts_code AND h.trade_date = b.trade_date
            WHERE h.hm_name = ?
            ORDER BY h.trade_date DESC
            LIMIT ?
            """,
            (hm_name, limit),
        ).fetchall()
        items = []
        next_pcts = []
        for r in rows:
            it = dict(r)
            nxt = conn.execute(
                "SELECT pct_chg FROM daily_bars WHERE ts_code=? AND trade_date > ? ORDER BY trade_date ASC LIMIT 1",
                (it["ts_code"], it["trade_date"]),
            ).fetchone()
            it["next_day_pct"] = round(nxt["pct_chg"], 2) if nxt else None
            if nxt and (it["net_amount"] or 0) > 0:
                next_pcts.append(float(nxt["pct_chg"]))
            items.append(it)
        avg_next = round(sum(next_pcts) / len(next_pcts), 2) if next_pcts else None
        win_next = round(sum(1 for x in next_pcts if x > 0) / len(next_pcts) * 100.0, 1) if next_pcts else None
        return {
            "hm_name": hm_name,
            "count": len(items),
            "buy_next_day_avg_pct": avg_next,
            "buy_next_day_red_rate": win_next,
            "items": items,
        }


@router.get("/seats")
def api_list_hot_money_seats(q: str = Query("")):
    with db_session() as conn:
        if q.strip():
            like = f"%{q.strip()}%"
            rows = conn.execute(
                "SELECT * FROM hot_money_seats WHERE seat_name LIKE ? OR alias LIKE ? ORDER BY alias ASC LIMIT 200",
                (like, like),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM hot_money_seats ORDER BY alias ASC LIMIT 300").fetchall()
    return {"items": [dict(r) for r in rows]}


class SeatUpsertPayload(BaseModel):
    seat_name: str
    alias: str
    category: str = "hot_money"
    remark: str = ""


@router.post("/seats")
def api_upsert_seat(payload: SeatUpsertPayload):
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO hot_money_seats (seat_name, alias, category, remark)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(seat_name) DO UPDATE SET
                alias=excluded.alias, category=excluded.category, remark=excluded.remark, updated_at=CURRENT_TIMESTAMP
            """,
            (payload.seat_name.strip(), payload.alias.strip(), payload.category, payload.remark.strip()),
        )
    return {"ok": True}


@router.get("/announcements")
def api_list_announcements(
    sentiment: str = Query("all", pattern="^(all|negative|positive|neutral)$"),
    days: int = Query(10, ge=1, le=90),
    limit: int = Query(100, ge=10, le=300),
):
    with db_session() as conn:
        clauses = ["1=1"]
        params = []
        if sentiment != "all":
            clauses.append("a.sentiment = ?")
            params.append(sentiment)
        rows = conn.execute(
            f"""
            SELECT a.id, a.trade_date, a.ts_code, COALESCE(NULLIF(s.name,''), a.ts_code) AS name,
                   a.title, a.sentiment, a.tags_json, a.url, a.published_at
            FROM stock_announcements a
            LEFT JOIN stock_basic s ON a.ts_code = s.ts_code
            WHERE {' AND '.join(clauses)}
            ORDER BY a.trade_date DESC, (a.sentiment='negative') DESC, a.id DESC
            LIMIT ?
            """,
            [*params, limit],
        ).fetchall()
        items = []
        for r in rows:
            it = dict(r)
            try:
                it["tags"] = json.loads(it.pop("tags_json", "[]"))
            except Exception:
                it["tags"] = []
            items.append(it)
    return {"items": items}


class ScanAnnPayload(BaseModel):
    trade_date: str


@router.post("/announcements/scan")
def api_trigger_ann_scan(payload: ScanAnnPayload):
    with db_session() as conn:
        res = scan_announcements_free(conn, payload.trade_date)
    return {"ok": True, **res}


@router.post("/sync-day")
def api_sync_lhb_day(payload: ScanAnnPayload):
    with db_session() as conn:
        cfg = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
        token = cfg.get("tushare_token", "").strip()
        http_url = cfg.get("tushare_http_url", DEFAULT_TUSHARE_URL).strip()
        client = TushareClient(token=token, http_url=http_url)
        res = sync_lhb_and_hot_money_day(conn, client, payload.trade_date)
    return {"ok": True, **res}
