"""
Real-time market-wide limit-up / broken-board / limit-down pool & live lianban ladder engine.
Uses free Eastmoney `push2ex.eastmoney.com/getTopic{ZT,ZB,DT}Pool` (~200ms) fused with local
DB concepts (`stock_concept_index`), KPL logic, and previous-day lianban history.
"""
import datetime
import sqlite3
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

import requests

from backend.core.concept_repo import is_noise_concept, rebuild_concept_index
from backend.core.regulatory import calc_regulatory_status
from backend.core.stock_utils import classify_seal_style, parse_board_info

EM_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Referer": "https://quote.eastmoney.com/",
}
EM_UT = "7eea3edcaed734bea9cbfc24409ed989"


def _is_trading_hours_now() -> bool:
    now = datetime.datetime.now()
    if now.weekday() >= 5:
        return False
    hhmm = now.strftime("%H:%M")
    return "09:20" <= hhmm <= "15:08"


def _fmt_em_hhmm(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    s = str(int(raw)).zfill(6) if isinstance(raw, (int, float)) else str(raw).strip().zfill(6)
    return f"{s[:2]}:{s[2:4]}" if len(s) >= 4 else ""


def _em_code_to_ts(code: str, mkt: Any) -> str:
    c = str(code or "").strip().zfill(6)
    if c.startswith(("8", "4", "92")):
        return f"{c}.BJ"
    if str(mkt) == "1" or c.startswith(("6", "9")):
        return f"{c}.SH"
    return f"{c}.SZ"


def _fetch_em_topic_pool(endpoint: str, ymd: str, sort_expr: str) -> Tuple[str, List[Dict[str, Any]]]:
    url = f"https://push2ex.eastmoney.com/{endpoint}"
    try:
        resp = requests.get(
            url,
            params={
                "ut": EM_UT,
                "dpt": "wz.ztzt",
                "Pageindex": 0,
                "pagesize": 300,
                "sort": sort_expr,
                "date": ymd,
            },
            headers=EM_HEADERS,
            timeout=6,
        )
        if resp.status_code != 200:
            return "", []
        data = (resp.json() or {}).get("data") or {}
        qdate = str(data.get("qdate") or "")
        pool = data.get("pool") or []
        return qdate, pool
    except Exception:
        return "", []


def _resolve_live_query_dates(conn: sqlite3.Connection) -> List[str]:
    """Candidate YYYYMMDD dates to query Eastmoney live pool (today first, then latest open trading day)."""
    today = datetime.date.today()
    cands = [today.strftime("%Y%m%d")]
    rows = conn.execute(
        "SELECT cal_date FROM trade_calendar WHERE is_open = 1 AND cal_date <= ? ORDER BY cal_date DESC LIMIT 3",
        (today.isoformat(),),
    ).fetchall()
    for r in rows:
        ymd = r["cal_date"].replace("-", "")
        if ymd not in cands:
            cands.append(ymd)
    return cands


def fetch_live_zt_ladder(
    conn: sqlite3.Connection,
    include_st: bool = False,
    board_filter: str = "all",
    exclude_yizi: bool = False,
    sort_by: str = "first_seal_time",
) -> Dict[str, Any]:
    """
    Fetch real-time full-market limit-up ladder + broken boards + limit-down pool from Eastmoney,
    annotated with local concepts, KPL themes, and regulatory deviation badges.
    """
    t0 = time.time()
    rebuild_concept_index(conn, force=False)

    qdate_raw = ""
    zt_raw: List[Dict[str, Any]] = []
    used_ymd = ""
    for ymd in _resolve_live_query_dates(conn):
        qd, pool = _fetch_em_topic_pool("getTopicZTPool", ymd, "fbt:asc")
        if pool:
            qdate_raw = qd or ymd
            zt_raw = pool
            used_ymd = ymd
            break

    if not used_ymd:
        return {
            "ok": False,
            "is_live": False,
            "is_trading_session": _is_trading_hours_now(),
            "trade_date": datetime.date.today().isoformat(),
            "timestamp": datetime.datetime.now().strftime("%H:%M:%S"),
            "latency_ms": round((time.time() - t0) * 1000, 1),
            "source": "eastmoney_live",
            "total": 0,
            "broken_total": 0,
            "dt_total": 0,
            "tiers": [],
            "items": [],
            "broken_items": [],
            "dt_items": [],
        }

    _, zb_raw = _fetch_em_topic_pool("getTopicZBPool", used_ymd, "fbt:asc")
    _, dt_raw = _fetch_em_topic_pool("getTopicDTPool", used_ymd, "fund:asc")

    qdate_iso = (
        f"{qdate_raw[:4]}-{qdate_raw[4:6]}-{qdate_raw[6:8]}"
        if len(qdate_raw) == 8
        else f"{used_ymd[:4]}-{used_ymd[4:6]}-{used_ymd[6:8]}"
    )

    all_codes = list(
        {
            _em_code_to_ts(r.get("c"), r.get("m"))
            for r in (zt_raw + zb_raw + dt_raw)
            if r.get("c")
        }
    )

    # Batch-fetch concepts & KPL themes for all stocks in the live pools
    concepts_by_code: Dict[str, List[str]] = defaultdict(list)
    kpl_themes_by_code: Dict[str, List[str]] = defaultdict(list)
    db_lu_map: Dict[str, Dict[str, Any]] = {}
    prev_lb_map: Dict[str, int] = {}

    if all_codes:
        ph = ",".join("?" for _ in all_codes)
        for r in conn.execute(
            f"SELECT ts_code, concept_name, source FROM stock_concept_index WHERE ts_code IN ({ph})",
            all_codes,
        ).fetchall():
            cn = r["concept_name"]
            if is_noise_concept(cn):
                continue
            if r["source"] == "kpl":
                if cn not in kpl_themes_by_code[r["ts_code"]]:
                    kpl_themes_by_code[r["ts_code"]].append(cn)
            elif r["source"] == "ths":
                if cn not in concepts_by_code[r["ts_code"]]:
                    concepts_by_code[r["ts_code"]].append(cn)

        # If DB already has records for `qdate_iso`, enrich reason/auction_pct/popularity_rank/max_seal/board_turnover
        for r in conn.execute(
            f"""
            SELECT ts_code, reason, auction_pct, popularity_rank, seal_style, kpl_theme,
                   lu_limit_order, board_turnover_amount, post_seal_turnover_amount, free_float
            FROM limit_up_records WHERE trade_date = ? AND ts_code IN ({ph})
            """,
            [qdate_iso, *all_codes],
        ).fetchall():
            db_lu_map[r["ts_code"]] = dict(r)

        # Previous trading day's lianban height for broken-board annotation
        prev_row = conn.execute(
            "SELECT MAX(trade_date) FROM limit_up_records WHERE trade_date < ?",
            (qdate_iso,),
        ).fetchone()
        if prev_row and prev_row[0]:
            for r in conn.execute(
                f"SELECT ts_code, lianban_days FROM limit_up_records WHERE trade_date = ? AND is_st = 0 AND ts_code IN ({ph})",
                [prev_row[0], *all_codes],
            ).fetchall():
                prev_lb_map[r["ts_code"]] = int(r["lianban_days"] or 1)

    # Count live concept heat so we put hottest concepts first on each stock card!
    zt_code_set = {_em_code_to_ts(r.get("c"), r.get("m")) for r in zt_raw if r.get("c")}
    concept_heat: Dict[str, int] = defaultdict(int)
    for code in zt_code_set:
        seen_c = set()
        for c in kpl_themes_by_code.get(code, []) + concepts_by_code.get(code, []):
            if c not in seen_c:
                seen_c.add(c)
                concept_heat[c] += 1

    # Transform ZT pool into Ladder items (tracking intraday peak seal)
    from backend.core.zt_metrics import compute_zt_derived_metrics, record_live_peak_seals

    peak_seal_map = record_live_peak_seals(
        conn,
        qdate_iso,
        {_em_code_to_ts(r.get("c"), r.get("m")): round(float(r.get("fund") or 0) / 1e4, 1) for r in zt_raw if r.get("c")},
    )
    tiers_map: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    flat_items: List[Dict[str, Any]] = []

    for r in zt_raw:
        ts_code = _em_code_to_ts(r.get("c"), r.get("m"))
        name = str(r.get("n") or "").strip()
        _, board_type, is_st = parse_board_info(ts_code, name)
        if not include_st and is_st:
            continue
        if board_filter == "main" and board_type != "main":
            continue
        if board_filter == "20cm" and board_type not in ("chinext", "star"):
            continue
        if board_filter == "bse" and board_type != "bse":
            continue

        lb = max(1, int(r.get("lbc") or 1))
        first_hhmm = _fmt_em_hhmm(r.get("fbt"))
        last_hhmm = _fmt_em_hhmm(r.get("lbt"))
        open_times = int(r.get("zbc") or 0)
        price = round(float(r.get("p") or 0) / 1000.0, 2) if r.get("p") else None
        pct_chg = round(float(r.get("zdp") or 0), 2)
        amt_wan = round(float(r.get("amount") or 0) / 1e4, 1)
        seal_wan = round(float(r.get("fund") or 0) / 1e4, 1)
        circ_mv = round(float(r.get("ltsz") or 0) / 1e8, 1) if r.get("ltsz") else None
        turnover = round(float(r.get("hs") or 0), 2) if r.get("hs") is not None else None
        industry = str(r.get("hybk") or "").strip()

        zttj = r.get("zttj") or {}
        mb_tag = ""
        if isinstance(zttj, dict):
            days_n = int(zttj.get("days") or 0)
            ct_m = int(zttj.get("ct") or 0)
            if days_n >= 3 and ct_m >= 2 and days_n > ct_m:
                mb_tag = f"{days_n}天{ct_m}板"

        db_lu = db_lu_map.get(ts_code) or {}
        seal_style = db_lu.get("seal_style") or classify_seal_style(first_hhmm, open_times, None, pct_chg)
        if exclude_yizi and seal_style == "yizi":
            continue

        # Build prioritized top concepts (KPL hot themes first, then hottest THS concepts)
        kpl_c = kpl_themes_by_code.get(ts_code, [])
        ths_c = concepts_by_code.get(ts_code, [])
        merged_c: List[str] = []
        for c in kpl_c + sorted(ths_c, key=lambda x: (-concept_heat.get(x, 0), x)):
            if c not in merged_c:
                merged_c.append(c)
        if industry and industry not in merged_c:
            merged_c.append(industry)

        reason = db_lu.get("reason") or ("+".join(kpl_c[:2]) if kpl_c else industry)
        reg = None
        if lb >= 2 or mb_tag:
            try:
                reg = calc_regulatory_status(conn, ts_code, qdate_iso, board_type)
            except Exception:
                reg = None

        peak_cand = max(
            float(peak_seal_map.get(ts_code) or 0.0),
            float(db_lu.get("lu_limit_order") or 0.0),
            seal_wan,
        )
        board_amt_cand = db_lu.get("board_turnover_amount")
        if board_amt_cand is None and seal_style == "yizi" and amt_wan > 0:
            board_amt_cand = amt_wan
        derived_m = compute_zt_derived_metrics(
            seal_amount=seal_wan,
            max_seal_amount=peak_cand if peak_cand > 0 else None,
            turnover_amount=amt_wan,
            board_turnover_amount=board_amt_cand,
            post_seal_turnover_amount=db_lu.get("post_seal_turnover_amount"),
            circ_mv=circ_mv,
            free_float=db_lu.get("free_float"),
            open_times=open_times,
            seal_style=seal_style,
        )

        item = {
            "ts_code": ts_code,
            "name": name,
            "lianban_days": lb,
            "popularity_rank": db_lu.get("popularity_rank"),
            "industry": industry,
            "reason": reason,
            "reason_themes": kpl_c[:3] or ([industry] if industry else []),
            "concepts_list": merged_c[:8],
            "first_seal_time": f"{qdate_iso} {first_hhmm}:00" if first_hhmm else "",
            "last_seal_time": f"{qdate_iso} {last_hhmm}:00" if last_hhmm else "",
            "first_seal_hhmm": first_hhmm,
            "last_seal_hhmm": last_hhmm,
            "open_times": open_times,
            "seal_amount": seal_wan,
            "main_net_flow": None,
            "close_price": price,
            "pct_chg": pct_chg,
            "turnover_amount": amt_wan,
            "turnover_rate": turnover,
            "circ_mv": circ_mv,
            "free_float": db_lu.get("free_float"),
            "auction_pct": db_lu.get("auction_pct"),
            "auction_amount": None,
            "activity_score": None,
            "board_type": board_type,
            "seal_style": seal_style,
            "is_st": 1 if is_st else 0,
            "multi_board_tag": mb_tag,
            "regulatory": reg,
            "kpl_status": f"{lb}连板" if lb >= 2 else "首板",
            "kpl_theme": "、".join(kpl_c[:3]),
            **derived_m,
        }
        flat_items.append(item)

    # Sort flat items within tiers
    def _sort_key(x: Dict[str, Any]):
        if sort_by == "seal_amount":
            return (-x["lianban_days"], -(x["seal_amount"] or 0.0))
        if sort_by == "max_seal_amount":
            return (-x["lianban_days"], -(x.get("lu_limit_order") or x["seal_amount"] or 0.0))
        if sort_by == "board_turnover":
            return (-x["lianban_days"], -(x.get("board_turnover_amount") or 0.0), -(x["turnover_amount"] or 0.0))
        if sort_by == "turnover_amount":
            return (-x["lianban_days"], -(x["turnover_amount"] or 0.0))
        if sort_by == "popularity_rank":
            return (-x["lianban_days"], x["popularity_rank"] or 99999, x["first_seal_hhmm"] or "99:99")
        if sort_by == "auction_pct":
            return (-x["lianban_days"], -(x["auction_pct"] if x["auction_pct"] is not None else -99.0))
        return (-x["lianban_days"], x["first_seal_hhmm"] or "99:99", -(x["seal_amount"] or 0.0))

    flat_items.sort(key=_sort_key)
    for it in flat_items:
        tiers_map[it["lianban_days"]].append(it)

    tiers = [
        {"lianban_days": lb, "count": len(tiers_map[lb]), "stocks": tiers_map[lb]}
        for lb in sorted(tiers_map.keys(), reverse=True)
    ]

    # Live broken boards
    broken_items: List[Dict[str, Any]] = []
    for r in zb_raw:
        ts_code = _em_code_to_ts(r.get("c"), r.get("m"))
        name = str(r.get("n") or "").strip()
        _, board_type, _ = parse_board_info(ts_code, name)
        price = round(float(r.get("p") or 0) / 1000.0, 2) if r.get("p") else 0.0
        ztp = round(float(r.get("ztp") or 0) / 1000.0, 2) if r.get("ztp") else None
        drawdown = round((price / ztp - 1.0) * 100.0, 2) if (price and ztp and ztp > 0) else 0.0
        kpl_c = kpl_themes_by_code.get(ts_code, [])
        ths_c = concepts_by_code.get(ts_code, [])
        broken_items.append(
            {
                "ts_code": ts_code,
                "name": name,
                "board_type": board_type,
                "industry": str(r.get("hybk") or "").strip(),
                "close": price,
                "limit_up_price": ztp,
                "pct_chg": round(float(r.get("zdp") or 0), 2),
                "drawdown_from_high": drawdown,
                "amount_yi": round(float(r.get("amount") or 0) / 1e8, 2),
                "circ_mv": round(float(r.get("ltsz") or 0) / 1e8, 1) if r.get("ltsz") else None,
                "turnover_rate": round(float(r.get("hs") or 0), 2) if r.get("hs") is not None else None,
                "first_seal_hhmm": _fmt_em_hhmm(r.get("fbt")),
                "open_times": int(r.get("zbc") or 1),
                "prev_lianban_days": prev_lb_map.get(ts_code, 0),
                "concepts_list": (kpl_c + ths_c)[:5],
            }
        )
    broken_items.sort(key=lambda x: (-x["prev_lianban_days"], -x["amount_yi"]))

    # Live limit-down pool
    dt_items: List[Dict[str, Any]] = []
    for r in dt_raw:
        ts_code = _em_code_to_ts(r.get("c"), r.get("m"))
        name = str(r.get("n") or "").strip()
        _, board_type, _ = parse_board_info(ts_code, name)
        dt_items.append(
            {
                "ts_code": ts_code,
                "name": name,
                "board_type": board_type,
                "industry": str(r.get("hybk") or "").strip(),
                "close": round(float(r.get("p") or 0) / 1000.0, 2) if r.get("p") else 0.0,
                "pct_chg": round(float(r.get("zdp") or 0), 2),
                "amount_yi": round(float(r.get("amount") or 0) / 1e8, 2),
                "seal_amount": round(float(r.get("fund") or 0) / 1e4, 1) if r.get("fund") else None,
                "last_seal_hhmm": _fmt_em_hhmm(r.get("lbt")),
                "continuous_days": int(r.get("days") or 1),
                "open_times": int(r.get("oc") or 0),
            }
        )

    is_today = qdate_iso == datetime.date.today().isoformat()
    return {
        "ok": True,
        "is_live": is_today,
        "is_trading_session": _is_trading_hours_now(),
        "trade_date": qdate_iso,
        "timestamp": datetime.datetime.now().strftime("%H:%M:%S"),
        "latency_ms": round((time.time() - t0) * 1000, 1),
        "source": "eastmoney_live",
        "total": len(flat_items),
        "max_board": tiers[0]["lianban_days"] if tiers else 0,
        "broken_total": len(broken_items),
        "dt_total": len(dt_items),
        "tiers": tiers,
        "items": flat_items,
        "broken_items": broken_items,
        "dt_items": dt_items,
    }
