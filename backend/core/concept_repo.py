"""
Concept <-> Stock reverse-lookup repository (Tonghuashun concepts + Kaipanla hot themes + Industry).
Powers:
  1. "What concepts does this limit-up stock belong to?" (sorted by today's limit-up heat, deprioritizing generic index tags)
  2. "Click any concept -> list ALL member stocks (limit-up, surging, laggards, broken) with live or historical quotes!"
"""
import datetime
import re
import sqlite3
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.stock_utils import parse_board_info

# Generic market/index/margin labels that clutter real thematic concepts
NOISE_CONCEPTS: Set[str] = {
    "融资融券",
    "转融券标的",
    "沪股通",
    "深股通",
    "陆股通",
    "标普道琼斯A股",
    "富时罗素概念",
    "富时罗素概念股",
    "MSCI概念",
    "证金持股",
    "汇金持股",
    "同花顺漂亮100",
    "同花顺中特估100",
    "同花顺果指数",
    "专精特新",
    "高股息精选",
    "百元股",
    "昨日涨停",
    "昨日连板",
    "昨日炸板",
    "昨日跌停",
    "ST板块",
    "次新股",
    "核准制次新股",
    "注册制次新股",
}


def is_noise_concept(name: str) -> bool:
    s = name.strip()
    if not s or len(s) <= 1:
        return True
    if s in NOISE_CONCEPTS:
        return True
    if any(k in s for k in ("同花顺", "标普", "富时罗素", "MSCI", "股通", "融券", "沪深300", "中证500", "中证1000", "上证180")):
        return True
    return False


def split_concept_text(raw: str) -> List[str]:
    if not raw:
        return []
    parts = re.split(r"[;；、,，|+]+", str(raw))
    out: List[str] = []
    seen: Set[str] = set()
    for p in parts:
        t = p.strip()
        if not t or len(t) > 40 or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out


def rebuild_concept_index(conn: sqlite3.Connection, force: bool = False) -> int:
    """Populate `stock_concept_index` from `stock_basic.concepts`, `stock_basic.industry`, and `kpl_stock_logic`."""
    if not force:
        cnt = conn.execute("SELECT COUNT(*) FROM stock_concept_index").fetchone()[0]
        if cnt > 0:
            return int(cnt)

    rows_to_insert: List[Tuple[str, str, str]] = []
    seen: Set[Tuple[str, str, str]] = set()

    for r in conn.execute("SELECT ts_code, industry, concepts FROM stock_basic"):
        code = str(r["ts_code"] or "").strip().upper()
        if not code:
            continue
        ind = str(r["industry"] or "").strip()
        if ind:
            k = (ind, code, "industry")
            if k not in seen:
                seen.add(k)
                rows_to_insert.append(k)
        for c in split_concept_text(r["concepts"] or ""):
            k = (c, code, "ths")
            if k not in seen:
                seen.add(k)
                rows_to_insert.append(k)

    # Latest KPL stock logic concepts (keeps up-to-date hot short-term themes)
    for r in conn.execute(
        """
        SELECT DISTINCT concept_name, ts_code
        FROM kpl_stock_logic
        WHERE concept_name != ''
          AND trade_date >= COALESCE((
              SELECT MIN(d) FROM (
                  SELECT DISTINCT trade_date AS d FROM kpl_stock_logic ORDER BY trade_date DESC LIMIT 10
              )
          ), '2000-01-01')
        """
    ):
        cname = str(r["concept_name"] or "").strip()
        code = str(r["ts_code"] or "").strip().upper()
        if cname and code:
            k = (cname, code, "kpl")
            if k not in seen:
                seen.add(k)
                rows_to_insert.append(k)

    # Also include recent 90 days of KPL limit-up themes so niche KPL tags have full recent cohorts
    for r in conn.execute(
        """
        SELECT DISTINCT ts_code, kpl_theme
        FROM limit_up_records
        WHERE kpl_theme != ''
          AND trade_date >= COALESCE((
              SELECT MIN(d) FROM (
                  SELECT DISTINCT trade_date AS d FROM limit_up_records ORDER BY trade_date DESC LIMIT 90
              )
          ), '2000-01-01')
        """
    ):
        code = str(r["ts_code"] or "").strip().upper()
        for cname in split_concept_text(r["kpl_theme"] or ""):
            if cname and code:
                k = (cname, code, "kpl")
                if k not in seen:
                    seen.add(k)
                    rows_to_insert.append(k)

    conn.execute("DELETE FROM stock_concept_index")
    if rows_to_insert:
        conn.executemany(
            "INSERT OR IGNORE INTO stock_concept_index (concept_name, ts_code, source) VALUES (?, ?, ?)",
            rows_to_insert,
        )
    conn.commit()
    return len(rows_to_insert)


def _resolve_trade_date(conn: sqlite3.Connection, trade_date: Optional[str]) -> str:
    if trade_date:
        return trade_date
    row = conn.execute("SELECT MAX(trade_date) FROM limit_up_records").fetchone()
    if row and row[0]:
        return str(row[0])
    row2 = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
    return str(row2[0]) if (row2 and row2[0]) else datetime.date.today().isoformat()


def get_stock_concepts_enriched(
    conn: sqlite3.Connection,
    ts_code: str,
    trade_date: Optional[str] = None,
    live_zt_codes: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """Return all concepts for `ts_code` annotated with member count and today's limit-up count."""
    rebuild_concept_index(conn, force=False)
    code = ts_code.strip().upper()
    td = _resolve_trade_date(conn, trade_date)

    # Active limit-up set for heat badges
    if live_zt_codes is not None:
        zt_set = live_zt_codes
    else:
        zt_set = {
            r[0]
            for r in conn.execute(
                "SELECT ts_code FROM limit_up_records WHERE trade_date = ? AND is_st = 0", (td,)
            ).fetchall()
        }

    # Fetch concepts belonging to this stock
    my_rows = conn.execute(
        "SELECT concept_name, source FROM stock_concept_index WHERE ts_code = ?",
        (code,),
    ).fetchall()

    # Also pull any reason-level tags from today's/latest limit_up_records if missing
    lu_row = conn.execute(
        "SELECT reason, kpl_theme, industry, concepts FROM limit_up_records WHERE ts_code = ? AND trade_date <= ? ORDER BY trade_date DESC LIMIT 1",
        (code, td),
    ).fetchone()

    concept_sources: Dict[str, Set[str]] = defaultdict(set)
    for r in my_rows:
        concept_sources[r["concept_name"]].add(r["source"])
    if lu_row:
        for k_t in split_concept_text(lu_row["kpl_theme"] or ""):
            concept_sources[k_t].add("kpl")
        for c_t in split_concept_text(lu_row["concepts"] or ""):
            concept_sources[c_t].add("ths")

    if not concept_sources:
        return {"ts_code": code, "trade_date": td, "items": []}

    # Fetch KPL logic descriptions for this stock
    logic_map: Dict[str, str] = {}
    for r in conn.execute(
        """
        SELECT concept_name, logic_desc
        FROM kpl_stock_logic
        WHERE ts_code = ?
        ORDER BY trade_date DESC
        """,
        (code,),
    ).fetchall():
        if r["concept_name"] not in logic_map and r["logic_desc"]:
            logic_map[r["concept_name"]] = r["logic_desc"]

    names = list(concept_sources.keys())
    ph = ",".join("?" for _ in names)
    member_map: Dict[str, Set[str]] = defaultdict(set)
    for r in conn.execute(
        f"SELECT concept_name, ts_code FROM stock_concept_index WHERE concept_name IN ({ph})",
        names,
    ).fetchall():
        member_map[r["concept_name"]].add(r["ts_code"])

    items: List[Dict[str, Any]] = []
    for cname, srcs in concept_sources.items():
        members = member_map.get(cname, {code})
        zt_cnt = sum(1 for m in members if m in zt_set)
        is_noise = is_noise_concept(cname)
        primary_src = "kpl" if "kpl" in srcs else ("ths" if "ths" in srcs else "industry")
        items.append(
            {
                "concept_name": cname,
                "source": primary_src,
                "sources": sorted(srcs),
                "member_count": len(members),
                "zt_count": zt_cnt,
                "is_noise": is_noise,
                "logic_desc": logic_map.get(cname, ""),
            }
        )

    # Sort: non-noise first -> KPL hot themes & highest zt_count -> focused concepts (fewer members)
    items.sort(
        key=lambda x: (
            1 if x["is_noise"] else 0,
            0 if x["source"] == "kpl" else 1,
            -x["zt_count"],
            x["member_count"],
            x["concept_name"],
        )
    )
    return {"ts_code": code, "trade_date": td, "items": items}


def search_concepts(
    conn: sqlite3.Connection,
    q: str = "",
    trade_date: Optional[str] = None,
    limit: int = 30,
) -> Dict[str, Any]:
    """Search concepts by keyword or return hottest concepts on `trade_date`."""
    rebuild_concept_index(conn, force=False)
    td = _resolve_trade_date(conn, trade_date)
    zt_set = {
        r[0]
        for r in conn.execute(
            "SELECT ts_code FROM limit_up_records WHERE trade_date = ? AND is_st = 0", (td,)
        ).fetchall()
    }

    q_clean = q.strip()
    if q_clean:
        rows = conn.execute(
            "SELECT concept_name, ts_code, source FROM stock_concept_index WHERE concept_name LIKE ?",
            (f"%{q_clean}%",),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT concept_name, ts_code, source FROM stock_concept_index"
        ).fetchall()

    by_name: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        cn = r["concept_name"]
        if not q_clean and is_noise_concept(cn):
            continue
        entry = by_name.get(cn)
        if not entry:
            entry = {"members": set(), "sources": set()}
            by_name[cn] = entry
        entry["members"].add(r["ts_code"])
        entry["sources"].add(r["source"])

    ranked = []
    for cn, info in by_name.items():
        members = info["members"]
        zt_cnt = sum(1 for m in members if m in zt_set)
        if not q_clean and zt_cnt == 0 and "kpl" not in info["sources"]:
            continue
        primary_src = "kpl" if "kpl" in info["sources"] else ("ths" if "ths" in info["sources"] else "industry")
        ranked.append(
            {
                "concept_name": cn,
                "source": primary_src,
                "sources": sorted(info["sources"]),
                "member_count": len(members),
                "zt_count": zt_cnt,
                "is_noise": is_noise_concept(cn),
            }
        )

    ranked.sort(
        key=lambda x: (
            0 if (q_clean and x["concept_name"] == q_clean) else 1,
            1 if x["is_noise"] else 0,
            -x["zt_count"],
            0 if x["source"] == "kpl" else 1,
            x["member_count"],
        )
    )
    return {"query": q_clean, "trade_date": td, "items": ranked[:limit]}


def get_concept_members(
    conn: sqlite3.Connection,
    concept_name: str,
    trade_date: Optional[str] = None,
    source: str = "all",
    live: bool = False,
    limit: int = 240,
) -> Dict[str, Any]:
    """
    List ALL stocks in a given concept (limit-up, broken, surging, laggards),
    enriched with either real-time Tencent batch quotes (`live=True`) or `trade_date` archive quotes.
    """
    rebuild_concept_index(conn, force=False)
    cname = concept_name.strip()
    td = _resolve_trade_date(conn, trade_date)

    # Find matching rows in index (exact match first, then fuzzy fallback)
    src_clause = ""
    params: List[Any] = [cname]
    if source in ("kpl", "ths", "industry"):
        src_clause = " AND source = ?"
        params.append(source)

    idx_rows = conn.execute(
        f"SELECT ts_code, source FROM stock_concept_index WHERE concept_name = ?{src_clause}",
        params,
    ).fetchall()

    matched_name = cname
    if not idx_rows and source != "all":
        # Fallback across all sources before fuzzy matching
        idx_rows = conn.execute(
            "SELECT ts_code, source FROM stock_concept_index WHERE concept_name = ?",
            (cname,),
        ).fetchall()

    if not idx_rows:
        # Check limit_up_themes or partial LIKE match
        like_row = conn.execute(
            """
            SELECT concept_name, COUNT(DISTINCT ts_code) AS cnt
            FROM stock_concept_index
            WHERE concept_name LIKE ?
            GROUP BY concept_name
            ORDER BY CASE WHEN concept_name LIKE ? THEN 0 ELSE 1 END, cnt DESC
            LIMIT 1
            """,
            (f"%{cname}%", f"{cname}%"),
        ).fetchone()
        if like_row:
            matched_name = like_row["concept_name"]
            idx_rows = conn.execute(
                "SELECT ts_code, source FROM stock_concept_index WHERE concept_name = ?",
                (matched_name,),
            ).fetchall()

    # Collect available sources for this matched_name so UI can show toggle pills
    avail_sources = sorted(
        {
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT source FROM stock_concept_index WHERE concept_name = ?",
                (matched_name,),
            ).fetchall()
        }
    )

    codes_set: Set[str] = {r["ts_code"] for r in idx_rows}
    # Also union any stocks tagged with this concept in limit_up_themes on `td`
    for r in conn.execute(
        "SELECT DISTINCT ts_code FROM limit_up_themes WHERE trade_date = ? AND theme_name = ?",
        (td, matched_name),
    ).fetchall():
        codes_set.add(r[0])

    if not codes_set:
        return {
            "concept_name": cname,
            "matched_name": matched_name,
            "trade_date": td,
            "source": source,
            "available_sources": avail_sources,
            "is_live": live,
            "quote_time": "",
            "summary": {
                "total_members": 0,
                "shown_members": 0,
                "zt_count": 0,
                "broken_count": 0,
                "dt_count": 0,
                "up_count": 0,
                "down_count": 0,
                "avg_pct_chg": 0.0,
                "total_amount_yi": 0.0,
            },
            "items": [],
        }

    codes = sorted(codes_set)
    ph = ",".join("?" for _ in codes)

    # Stock metadata
    basic_map = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"SELECT ts_code, name, board, industry, circ_mv, activity_score, is_st FROM stock_basic WHERE ts_code IN ({ph})",
            codes,
        ).fetchall()
    }

    # Latest daily_bars & daily_basic_ext on `td`
    bar_map = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"SELECT ts_code, open, high, low, close, pre_close, pct_chg, vol, amount FROM daily_bars WHERE trade_date = ? AND ts_code IN ({ph})",
            [td, *codes],
        ).fetchall()
    }
    ext_map = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"SELECT ts_code, turnover_rate, volume_ratio, pe_ttm, pb, total_mv, circ_mv FROM daily_basic_ext WHERE trade_date = ? AND ts_code IN ({ph})",
            [td, *codes],
        ).fetchall()
    }
    zt_map = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"""
            SELECT ts_code, lianban_days, first_seal_time, open_times, seal_amount,
                   seal_style, reason, turnover_rate, circ_mv, popularity_rank, multi_board_tag
            FROM limit_up_records WHERE trade_date = ? AND ts_code IN ({ph})
            """,
            [td, *codes],
        ).fetchall()
    }
    zb_map = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"SELECT ts_code, drawdown_from_high, open_times, prev_lianban_days FROM broken_board_records WHERE trade_date = ? AND ts_code IN ({ph})",
            [td, *codes],
        ).fetchall()
    }
    dt_set = {
        r[0]
        for r in conn.execute(
            f"SELECT ts_code FROM limit_down_records WHERE trade_date = ? AND ts_code IN ({ph})",
            [td, *codes],
        ).fetchall()
    }

    # Previous day's lianban height for real-time projection
    prev_lb_map = {
        r["ts_code"]: int(r["lianban_days"] or 1)
        for r in conn.execute(
            f"SELECT ts_code, lianban_days FROM limit_up_records WHERE trade_date = (SELECT MAX(trade_date) FROM limit_up_records WHERE trade_date <= ?) AND ts_code IN ({ph})",
            [td, *codes],
        ).fetchall()
    }

    # Latest KPL logic essay for stocks in this concept
    logic_map: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute(
        f"""
        SELECT ts_code, logic_desc, hot_num, trade_date
        FROM kpl_stock_logic
        WHERE concept_name = ? AND ts_code IN ({ph})
        ORDER BY trade_date DESC
        """,
        [matched_name, *codes],
    ).fetchall():
        if r["ts_code"] not in logic_map:
            logic_map[r["ts_code"]] = {"logic_desc": r["logic_desc"] or "", "hot_num": r["hot_num"]}

    # Live Tencent batch quotes (fast: ~185ms per 60 stocks)
    live_map: Dict[str, Dict[str, Any]] = {}
    quote_time = ""
    if live:
        # Prioritize limit-up, KPL logic, high-turnover, non-ST stocks if concept exceeds `limit`
        ordered_for_live = sorted(
            codes,
            key=lambda c: (
                0 if c in zt_map else (1 if c in zb_map else 2),
                0 if c in logic_map else 1,
                1 if (basic_map.get(c, {}).get("is_st")) else 0,
                -(float((bar_map.get(c) or {}).get("amount") or 0.0)),
            ),
        )[: min(limit, 240)]
        lim_rows = conn.execute(
            "SELECT ts_code, up_limit, down_limit FROM stk_limit_daily WHERE trade_date = (SELECT MAX(trade_date) FROM stk_limit_daily)"
        ).fetchall()
        limit_lookup = {r["ts_code"]: {"up_limit": r["up_limit"], "down_limit": r["down_limit"]} for r in lim_rows}
        snap = fetch_tencent_batch(ordered_for_live, limit_map=limit_lookup)
        quote_time = snap.get("timestamp", "")
        for q in snap.get("quotes", []):
            live_map[q["ts_code"]] = q

    items: List[Dict[str, Any]] = []
    for code in codes:
        b = basic_map.get(code) or {}
        name = b.get("name") or code
        _, board_type, is_st = parse_board_info(code, name)
        board = b.get("board") or board_type
        is_st_flag = bool(b.get("is_st")) or is_st

        bar = bar_map.get(code) or {}
        ext = ext_map.get(code) or {}
        zt = zt_map.get(code)
        zb = zb_map.get(code)
        lg = logic_map.get(code) or {}

        if live and code in live_map:
            q = live_map[code]
            price = q["price"]
            pct_chg = q["pct_chg"]
            amount_yi = round((q.get("amount_wan") or 0.0) / 1e4, 2)
            turnover_rate = q.get("turnover_rate")
            circ_mv = q.get("circ_mv") or ext.get("circ_mv") or b.get("circ_mv")
            is_zt = bool(q.get("is_limit_up"))
            is_zb = bool(q.get("is_broken"))
            is_dt = bool(q.get("is_limit_down"))
            # Check if live quote date matches db's `td`: if same date, reuse DB lianban; if newer date, project prev_lb + 1
            q_date = q.get("quote_date") or ""
            if is_zt:
                if q_date == td and zt:
                    lianban_days = int(zt.get("lianban_days") or 1)
                else:
                    lianban_days = (prev_lb_map.get(code, 0) + 1) if q_date > td else int((zt or {}).get("lianban_days") or 1)
            else:
                lianban_days = 0
            seal_amount = q.get("bid1_amount_wan") if is_zt else None
            first_seal_hhmm = (zt.get("first_seal_time") or "").split(" ")[-1][:5] if (zt and q_date == td) else ""
        else:
            price = bar.get("close")
            pct_chg = bar.get("pct_chg")
            if pct_chg is None and zt:
                pct_chg = 20.0 if board in ("chinext", "star") else 10.0
            amount_yi = round(float(bar.get("amount") or 0.0) / 1e8, 2)
            turnover_rate = ext.get("turnover_rate") if ext.get("turnover_rate") is not None else (zt.get("turnover_rate") if zt else None)
            circ_mv = ext.get("circ_mv") or (zt.get("circ_mv") if zt else None) or b.get("circ_mv")
            is_zt = zt is not None
            is_zb = (zb is not None) and not is_zt
            is_dt = (code in dt_set) and not is_zt
            lianban_days = int(zt.get("lianban_days") or 1) if zt else 0
            seal_amount = zt.get("seal_amount") if zt else None
            first_seal_hhmm = (zt.get("first_seal_time") or "").split(" ")[-1][:5] if zt else ""

        items.append(
            {
                "ts_code": code,
                "name": name,
                "board": board,
                "is_st": is_st_flag,
                "industry": b.get("industry") or "",
                "price": round(float(price), 2) if price is not None else None,
                "pct_chg": round(float(pct_chg), 2) if pct_chg is not None else None,
                "amount_yi": amount_yi,
                "turnover_rate": round(float(turnover_rate), 2) if turnover_rate is not None else None,
                "circ_mv": round(float(circ_mv), 1) if circ_mv is not None else None,
                "pe_ttm": round(float(ext["pe_ttm"]), 1) if ext.get("pe_ttm") is not None else None,
                "is_zt": is_zt,
                "is_broken": is_zb,
                "is_dt": is_dt,
                "lianban_days": lianban_days,
                "seal_amount": round(float(seal_amount), 1) if seal_amount is not None else None,
                "first_seal_hhmm": first_seal_hhmm,
                "reason": (zt.get("reason") if zt else "") or "",
                "multi_board_tag": (zt.get("multi_board_tag") if zt else "") or "",
                "logic_desc": lg.get("logic_desc", ""),
                "activity_score": b.get("activity_score"),
            }
        )

    # Sort: limit-up (highest lianban first, earliest seal) -> broken -> highest pct_chg descending
    items.sort(
        key=lambda x: (
            0 if x["is_zt"] else (1 if x["is_broken"] else 2),
            -x["lianban_days"],
            -(x["pct_chg"] if x["pct_chg"] is not None else -999.0),
            -(x["amount_yi"] or 0.0),
        )
    )

    valid_pcts = [x["pct_chg"] for x in items if x["pct_chg"] is not None]
    zt_cnt = sum(1 for x in items if x["is_zt"] and not x["is_st"])
    zb_cnt = sum(1 for x in items if x["is_broken"])
    dt_cnt = sum(1 for x in items if x["is_dt"])
    up_cnt = sum(1 for p in valid_pcts if p > 0)
    dn_cnt = sum(1 for p in valid_pcts if p < 0)
    avg_pct = round(sum(valid_pcts) / len(valid_pcts), 2) if valid_pcts else 0.0
    total_amt_yi = round(sum(x["amount_yi"] or 0.0 for x in items), 1)

    return {
        "concept_name": cname,
        "matched_name": matched_name,
        "trade_date": td,
        "source": source,
        "available_sources": avail_sources,
        "is_live": live and bool(live_map),
        "quote_time": quote_time,
        "summary": {
            "total_members": len(items),
            "shown_members": min(len(items), limit),
            "zt_count": zt_cnt,
            "broken_count": zb_cnt,
            "dt_count": dt_cnt,
            "up_count": up_cnt,
            "down_count": dn_cnt,
            "avg_pct_chg": avg_pct,
            "total_amount_yi": total_amt_yi,
        },
        "items": items[:limit],
    }
