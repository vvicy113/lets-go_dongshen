"""
V1.5 Official 121 Hot Money LHB, Convertible Bonds, and Free Announcement Risk/Catalyst Scanner.
- Tushare `hm_list` (121 official hot money seats) + `hm_detail` + `top_list` + `top_inst` + `cb_basic`
- Free Eastmoney CNINFO announcement scanner (bypasses Tushare `anns_d` 403 cleanly)
"""
import json
import sqlite3
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

import requests

from backend.ingestion.tushare_sync import TushareClient, _fmt_iso_date, _safe_float

RISK_KEYWORDS = [
    ("限售股上市", "限售解禁"),
    ("限售股份", "限售解禁"),
    ("解禁", "限售解禁"),
    ("减持", "股东减持"),
    ("问询函", "问询函"),
    ("关注函", "关注函"),
    ("监管函", "监管函"),
    ("停牌核查", "停牌核查"),
    ("严重异常波动", "异动核查"),
    ("立案", "立案调查"),
    ("行政处罚", "行政处罚"),
    ("警示函", "警示函"),
    ("预亏", "业绩预亏"),
    ("业绩下滑", "业绩变脸"),
    ("由盈转亏", "业绩变脸"),
    ("亏损", "业绩亏损"),
    ("退市风险", "退市风险"),
    ("ST", "ST警示"),
    ("质押", "股权质押"),
    ("冻结", "股份冻结"),
    ("诉讼", "重大诉讼"),
    ("终止重组", "重组终止"),
]

POSITIVE_KEYWORDS = [
    ("预增", "业绩预增"),
    ("扭亏", "扭亏为盈"),
    ("大幅增长", "业绩大增"),
    ("并购", "并购重组"),
    ("重大资产重组", "资产重组"),
    ("收购", "股权收购"),
    ("中标", "重大中标"),
    ("重大合同", "重大合同"),
    ("回购", "股份回购"),
    ("增持", "股东增持"),
    ("股权激励", "股权激励"),
    ("实控人变更", "实控变更"),
    ("临床试验", "医药突破"),
    ("获批", "产品获批"),
]


def classify_announcement(title: str) -> Tuple[str, List[str]]:
    t = title or ""
    risk_tags = [tag for kw, tag in RISK_KEYWORDS if kw in t]
    if risk_tags:
        return "negative", risk_tags[:4]
    pos_tags = [tag for kw, tag in POSITIVE_KEYWORDS if kw in t]
    if pos_tags:
        return "positive", pos_tags[:4]
    return "neutral", []


def sync_hm_list(conn: sqlite3.Connection, client: TushareClient) -> int:
    ok, rows, _, _ = client.query("hm_list", {})
    if not ok or not rows:
        return 0
    batch = []
    for r in rows:
        alias = str(r.get("name") or "").strip()
        desc = str(r.get("desc") or "").strip()
        orgs_raw = str(r.get("orgs") or "").strip()
        if not alias:
            continue
        orgs = [o.strip() for o in orgs_raw.replace("；", ";").replace("，", ",").replace(",", ";").split(";") if o.strip()]
        if not orgs:
            batch.append((alias, alias, "hot_money", desc))
        else:
            for org in orgs:
                batch.append((org, alias, "hot_money", desc))
    conn.executemany(
        """
        INSERT INTO hot_money_seats (seat_name, alias, category, remark)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(seat_name) DO UPDATE SET
            alias=excluded.alias, remark=excluded.remark, updated_at=CURRENT_TIMESTAMP
        """,
        batch,
    )
    conn.commit()
    return len(batch)


def sync_cb_basic(conn: sqlite3.Connection, client: TushareClient) -> int:
    ok, rows, _, _ = client.query("cb_basic", {}, fields="ts_code,bond_short_name,stk_code,stk_short_name,delist_date")
    if not ok or not rows:
        return 0
    batch = []
    for r in rows:
        if r.get("delist_date"):
            continue
        bcode = str(r.get("ts_code") or "").strip().upper()
        scode = str(r.get("stk_code") or "").strip().upper()
        if not bcode or not scode:
            continue
        batch.append(
            (
                bcode,
                str(r.get("bond_short_name") or "").strip(),
                scode,
                str(r.get("stk_short_name") or "").strip(),
                None,
            )
        )
    conn.executemany(
        """
        INSERT INTO convertible_bonds (bond_code, bond_name, stock_ts_code, stock_name, premium_rate)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(bond_code) DO UPDATE SET
            bond_name=excluded.bond_name,
            stock_ts_code=excluded.stock_ts_code,
            stock_name=excluded.stock_name,
            updated_at=CURRENT_TIMESTAMP
        """,
        batch,
    )
    conn.commit()
    return len(batch)


def sync_lhb_and_hot_money_day(
    conn: sqlite3.Connection, client: TushareClient, trade_date_iso: str
) -> Dict[str, int]:
    ymd = trade_date_iso.replace("-", "")
    counts = {"top_list": 0, "hm_trades": 0}

    seat_alias_map = dict(conn.execute("SELECT seat_name, alias FROM hot_money_seats").fetchall())

    # 1. top_inst (seat details per stock)
    seats_by_code: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    ok_inst, inst_rows, _, _ = client.query("top_inst", {"trade_date": ymd})
    if ok_inst and inst_rows:
        for r in inst_rows:
            code = str(r.get("ts_code") or "").strip().upper()
            exalter = str(r.get("exalter") or "").strip()
            if not code or not exalter:
                continue
            alias = seat_alias_map.get(exalter, "")
            if not alias:
                if "机构专用" in exalter:
                    alias = "机构专用"
                elif "深股通" in exalter or "沪股通" in exalter:
                    alias = "北向资金"
                elif "拉萨" in exalter:
                    alias = "拉萨散户"
            seats_by_code[code].append(
                {
                    "seat": exalter,
                    "alias": alias,
                    "side": "buy" if str(r.get("side") or "0") == "0" else "sell",
                    "buy_wan": round((_safe_float(r.get("buy")) or 0.0) / 1e4, 2),
                    "sell_wan": round((_safe_float(r.get("sell")) or 0.0) / 1e4, 2),
                    "net_wan": round((_safe_float(r.get("net_buy")) or 0.0) / 1e4, 2),
                }
            )

    # 2. top_list
    ok_tl, tl_rows, _, _ = client.query("top_list", {"trade_date": ymd})
    if ok_tl and tl_rows:
        batch = []
        for r in tl_rows:
            code = str(r.get("ts_code") or "").strip().upper()
            if not code:
                continue
            batch.append(
                (
                    trade_date_iso,
                    code,
                    str(r.get("name") or "").strip(),
                    str(r.get("reason") or "龙虎榜上榜").strip(),
                    round((_safe_float(r.get("net_amount")) or 0.0) / 1e4, 2),
                    round((_safe_float(r.get("l_buy")) or 0.0) / 1e4, 2),
                    round((_safe_float(r.get("l_sell")) or 0.0) / 1e4, 2),
                    json.dumps(seats_by_code.get(code, [])[:12], ensure_ascii=False),
                )
            )
        conn.executemany(
            """
            INSERT INTO dragon_tiger_records (
                trade_date, ts_code, name, reason, net_buy, buy_amount, sell_amount, seats_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code, reason) DO UPDATE SET
                net_buy=excluded.net_buy, buy_amount=excluded.buy_amount,
                sell_amount=excluded.sell_amount, seats_json=excluded.seats_json
            """,
            batch,
        )
        counts["top_list"] = len(batch)

    # 3. hm_detail (official Tushare hot money buy/sell明细)
    ok_hm, hm_rows, _, _ = client.query("hm_detail", {"trade_date": ymd})
    if ok_hm and hm_rows:
        # Aggregate if same hm_name appears multiple times on same stock/day
        agg: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for r in hm_rows:
            code = str(r.get("ts_code") or "").strip().upper()
            hm_name = str(r.get("hm_name") or "").strip()
            if not code or not hm_name:
                continue
            key = (code, hm_name)
            cur = agg.setdefault(
                key,
                {
                    "ts_name": str(r.get("ts_name") or "").strip(),
                    "buy": 0.0,
                    "sell": 0.0,
                    "net": 0.0,
                    "orgs": str(r.get("hm_orgs") or "").strip(),
                },
            )
            cur["buy"] += (_safe_float(r.get("buy_amount")) or 0.0) / 1e4
            cur["sell"] += (_safe_float(r.get("sell_amount")) or 0.0) / 1e4
            cur["net"] += (_safe_float(r.get("net_amount")) or 0.0) / 1e4

        hbatch = [
            (
                trade_date_iso,
                code,
                v["ts_name"],
                hm_name,
                round(v["buy"], 2),
                round(v["sell"], 2),
                round(v["net"], 2),
                v["orgs"],
            )
            for (code, hm_name), v in agg.items()
        ]
        conn.executemany(
            """
            INSERT INTO hot_money_trades (
                trade_date, ts_code, ts_name, hm_name, buy_amount, sell_amount, net_amount, hm_orgs
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code, hm_name) DO UPDATE SET
                ts_name=excluded.ts_name, buy_amount=excluded.buy_amount,
                sell_amount=excluded.sell_amount, net_amount=excluded.net_amount,
                hm_orgs=excluded.hm_orgs
            """,
            hbatch,
        )
        counts["hm_trades"] = len(hbatch)

    conn.commit()
    return counts


def scan_announcements_free(
    conn: sqlite3.Connection,
    trade_date_iso: str,
    extra_codes: Optional[List[str]] = None,
    max_stocks: int = 65,
) -> Dict[str, int]:
    """
    Free post-market announcement scanner via Eastmoney open announcement API
    (bypasses Tushare `anns_d` 403 cleanly). Scans watchlist + trade plans + limit-up + broken + limit-down stocks.
    """
    codes_ordered: List[str] = []
    seen = set()

    def _add(rows):
        for r in rows:
            c = r[0] if isinstance(r, (tuple, sqlite3.Row)) else r
            if c and c not in seen:
                seen.add(c)
                codes_ordered.append(c)

    if extra_codes:
        _add(extra_codes)
    _add(conn.execute("SELECT DISTINCT ts_code FROM watchlist_items").fetchall())
    _add(conn.execute("SELECT DISTINCT ts_code FROM trade_plans WHERE trade_date >= ?", (trade_date_iso,)).fetchall())
    _add(
        conn.execute(
            "SELECT ts_code FROM limit_up_records WHERE trade_date=? AND is_st=0 ORDER BY lianban_days DESC, COALESCE(seal_amount,0) DESC LIMIT 35",
            (trade_date_iso,),
        ).fetchall()
    )
    _add(
        conn.execute(
            "SELECT ts_code FROM broken_board_records WHERE trade_date=? ORDER BY prev_lianban_days DESC, COALESCE(amount_wan,0) DESC LIMIT 20",
            (trade_date_iso,),
        ).fetchall()
    )
    _add(
        conn.execute(
            "SELECT ts_code FROM limit_down_records WHERE trade_date=? ORDER BY continuous_days DESC, COALESCE(amount_wan,0) DESC LIMIT 10",
            (trade_date_iso,),
        ).fetchall()
    )

    target_codes = codes_ordered[:max_stocks]
    inserted = 0
    neg_cnt = 0
    pos_cnt = 0
    sess = requests.Session()
    sess.headers.update({"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"})

    batch = []
    for ts_code in target_codes:
        sym = ts_code.split(".")[0]
        try:
            resp = sess.get(
                "https://np-anotice-stock.eastmoney.com/api/security/ann",
                params={
                    "sr": -1,
                    "page_size": 5,
                    "page_index": 1,
                    "ann_type": "A",
                    "stock_list": sym,
                },
                timeout=5,
            )
            if resp.status_code != 200:
                continue
            items = ((resp.json() or {}).get("data") or {}).get("list") or []
            for it in items:
                title = str(it.get("title") or "").strip()
                notice_date = str(it.get("notice_date") or "")[:10]
                art_code = str(it.get("art_code") or "")
                if not title or not notice_date:
                    continue
                sent, tags = classify_announcement(title)
                if sent == "negative":
                    neg_cnt += 1
                elif sent == "positive":
                    pos_cnt += 1
                url = f"https://data.eastmoney.com/notices/detail/{sym}/{art_code}.html" if art_code else ""
                batch.append(
                    (
                        notice_date,
                        ts_code,
                        title,
                        sent,
                        json.dumps(tags, ensure_ascii=False),
                        url,
                        str(it.get("display_time") or notice_date),
                    )
                )
        except Exception:
            continue

    if batch:
        conn.executemany(
            """
            INSERT OR IGNORE INTO stock_announcements (
                trade_date, ts_code, title, sentiment, tags_json, url, published_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            batch,
        )
        conn.commit()
        inserted = len(batch)

    return {"scanned_stocks": len(target_codes), "records": inserted, "negative": neg_cnt, "positive": pos_cnt}
