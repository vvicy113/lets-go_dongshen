"""
AlphaReview V2.7 Real-Time Intraday Market Engine (LIVE-FIRST).
Combines ultra-fast, zero-token domestic feeds in parallel (< 300ms total with 4s TTL cache):
  - Tencent `qt.gtimg.cn`: 6 major indices, real-time two-market turnover, yesterday-ZT live premium
  - Cailianpress `x-quote.cls.cn`: real-time full-A up/down/flat breadth & >=6% / <=-6% distribution
  - Eastmoney `push2ex.eastmoney.com`: live ZT pool (~70ms), ZB broken pool (~20ms), DT pool (~20ms)
  - Eastmoney `datacenter-web.eastmoney.com`: instant post-market LHB fallback
Produces 100% schema-compatible `overview`, `ladder`, `broken`, and `themes` payloads for today's live session,
plus instant (<3s) post-market persistence of official ZT/ZB/DT/LHB records.
"""
import datetime
import json
import sqlite3
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

import requests

from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.market_repo import _cluster_theme_name, _pct
from backend.core.regulatory import calc_regulatory_status
from backend.core.stock_utils import classify_seal_style, extract_reason_themes, parse_board_info

INDEX_CODES = ["000001.SH", "399001.SZ", "399006.SZ", "000688.SH", "899050.BJ", "000852.SH"]

_CACHE_LOCK = threading.Lock()
_LIVE_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CACHE_TTL_SEC = 4.0


def _direct_get_json(url: str, params: Optional[dict] = None, timeout: float = 4.5) -> Optional[dict]:
    """Direct HTTP GET bypassing any local proxy env vars for domestic A-share endpoints."""
    hdr = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
        "Referer": "https://quote.eastmoney.com/",
        "Connection": "close",
    }
    for attempt in range(2):
        try:
            sess = requests.Session()
            sess.trust_env = False
            resp = sess.get(url, params=params, headers=hdr, timeout=timeout)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            if attempt == 0:
                time.sleep(0.12)
    return None


def _fmt_em_hhmmss(raw: Any) -> str:
    if raw is None:
        return ""
    s = str(raw).strip().split(".")[0]
    if not s or not s.isdigit():
        return ""
    s = s.zfill(6)
    return f"{s[:2]}:{s[2:4]}:{s[4:6]}"


def _em_ts_code(sym: str, mkt: Any) -> str:
    code = str(sym or "").strip().zfill(6)
    if code.startswith(("4", "8", "92")):
        return f"{code}.BJ"
    if str(mkt) == "1" or code.startswith("6"):
        return f"{code}.SH"
    return f"{code}.SZ"


def get_market_session_info(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Return authoritative session state for today (trading day detection + live vs archived status)."""
    now = datetime.datetime.now()
    today_iso = now.date().isoformat()
    hhmm = now.strftime("%H:%M")

    cal = conn.execute("SELECT is_open, pretrade_date FROM trade_calendar WHERE cal_date=?", (today_iso,)).fetchone()
    if cal is not None:
        is_trading_day = int(cal["is_open"]) == 1
        prev_trade_date = cal["pretrade_date"] or ""
    else:
        is_trading_day = now.weekday() < 5
        prev_trade_date = ""

    if not prev_trade_date:
        pr = conn.execute(
            "SELECT trade_date FROM market_daily_stats WHERE trade_date < ? ORDER BY trade_date DESC LIMIT 1",
            (today_iso,),
        ).fetchone()
        prev_trade_date = pr["trade_date"] if pr else ""

    if not is_trading_day:
        phase = "closed"
    elif hhmm < "09:00":
        phase = "pre_market"
    elif hhmm < "09:15":
        phase = "pre_open"
    elif hhmm < "09:30":
        phase = "auction"
    elif hhmm <= "11:30":
        phase = "trading"
    elif hhmm < "13:00":
        phase = "lunch_break"
    elif hhmm <= "15:02":
        phase = "trading"
    else:
        phase = "post_close"

    is_live_session = phase in ("auction", "trading", "lunch_break")

    # Check whether today already has archived full bars & official broken pool
    bar_cnt = conn.execute("SELECT COUNT(*) FROM daily_bars WHERE trade_date=?", (today_iso,)).fetchone()[0]
    zb_cnt = conn.execute("SELECT COUNT(*) FROM broken_board_records WHERE trade_date=?", (today_iso,)).fetchone()[0]
    zt_cnt = conn.execute("SELECT COUNT(*) FROM limit_up_records WHERE trade_date=?", (today_iso,)).fetchone()[0]
    today_archived = bool(bar_cnt >= 3000 and zt_cnt > 0)
    today_has_official_pools = bool(zb_cnt > 0 and zt_cnt > 0)

    # Active today date should be selectable as soon as 09:15 hits on any trading day
    today_active = bool(is_trading_day and hhmm >= "09:15")
    # Default to LIVE mode on today during trading hours, OR after close if today hasn't been archived yet
    should_use_live = bool(today_active and (is_live_session or not today_archived))

    return {
        "today": today_iso,
        "now_time": now.strftime("%H:%M:%S"),
        "is_trading_day": is_trading_day,
        "phase": phase,
        "is_live_session": is_live_session,
        "today_active": today_active,
        "today_archived": today_archived,
        "today_has_official_pools": today_has_official_pools,
        "should_use_live": should_use_live,
        "prev_trade_date": prev_trade_date,
    }


def _estimate_volume_progress_ratio() -> float:
    """
    A-share U-shaped intraday turnover completion ratio (09:30-15:00 = 240 trading mins)
    used to project full-day market turnover from current intraday turnover.
    """
    now = datetime.datetime.now()
    mins = now.hour * 60 + now.minute
    if mins <= 9 * 60 + 30:
        return 0.0
    if mins >= 15 * 60:
        return 1.0
    if mins <= 11 * 60 + 30:
        elapsed = mins - (9 * 60 + 30)
    elif mins < 13 * 60:
        elapsed = 120
    else:
        elapsed = 120 + (mins - 13 * 60)

    # Empirical A-share intraday cumulative volume checkpoints:
    # 15m: 15%, 30m: 26%, 60m: 41%, 120m(noon): 58%, 180m: 76%, 240m(close): 100%
    pts = [(0, 0.0), (15, 0.15), (30, 0.26), (60, 0.41), (120, 0.58), (180, 0.76), (240, 1.0)]
    for i in range(1, len(pts)):
        t0, r0 = pts[i - 1]
        t1, r1 = pts[i]
        if elapsed <= t1:
            return r0 + (r1 - r0) * ((elapsed - t0) / max(t1 - t0, 1))
    return 1.0


def _fetch_raw_live_feeds(ymd: str) -> Dict[str, Any]:
    """Fetch all 5 lightweight free domestic live endpoints concurrently (~200ms total)."""
    with ThreadPoolExecutor(max_workers=5) as ex:
        f_idx = ex.submit(fetch_tencent_batch, INDEX_CODES)
        f_cls = ex.submit(
            _direct_get_json,
            "https://x-quote.cls.cn/quote/index/home",
            {"app": "CailianpressWeb", "os": "web", "sv": "7.7.5"},
        )
        f_zt = ex.submit(
            _direct_get_json,
            "https://push2ex.eastmoney.com/getTopicZTPool",
            {
                "ut": "7eea3edcaed734bea9cbfc24409ed989",
                "dpt": "wz.ztzt",
                "Pageindex": 0,
                "pagesize": 300,
                "sort": "fbt:asc",
                "date": ymd,
            },
        )
        f_zb = ex.submit(
            _direct_get_json,
            "https://push2ex.eastmoney.com/getTopicZBPool",
            {
                "ut": "7eea3edcaed734bea9cbfc24409ed989",
                "dpt": "wz.ztzt",
                "Pageindex": 0,
                "pagesize": 300,
                "sort": "fbt:asc",
                "date": ymd,
            },
        )
        f_dt = ex.submit(
            _direct_get_json,
            "https://push2ex.eastmoney.com/getTopicDTPool",
            {
                "ut": "7eea3edcaed734bea9cbfc24409ed989",
                "dpt": "wz.ztzt",
                "Pageindex": 0,
                "pagesize": 300,
                "sort": "fund:asc",
                "date": ymd,
            },
        )

        idx_snap = f_idx.result() or {"quotes": []}
        cls_json = f_cls.result() or {}
        zt_json = f_zt.result() or {}
        zb_json = f_zb.result() or {}
        dt_json = f_dt.result() or {}

    return {
        "timestamp": datetime.datetime.now().strftime("%H:%M:%S"),
        "indices_quotes": idx_snap.get("quotes") or [],
        "cls_data": cls_json.get("data") or {},
        "zt_pool": (zt_json.get("data") or {}).get("pool") or [],
        "zb_pool": (zb_json.get("data") or {}).get("pool") or [],
        "dt_pool": (dt_json.get("data") or {}).get("pool") or [],
    }


def _build_live_bundle(conn: sqlite3.Connection, trade_date: str) -> Dict[str, Any]:
    ymd = trade_date.replace("-", "")
    session = get_market_session_info(conn)
    prev_date = session["prev_trade_date"]
    raw = _fetch_raw_live_feeds(ymd)

    # 1. Indices & live total market turnover (Yuan)
    indices = []
    total_amount_yuan = 0.0
    for q in raw["indices_quotes"]:
        amt_yuan = float(q.get("amount_wan") or 0.0) * 1e4
        indices.append(
            {
                "ts_code": q["ts_code"],
                "name": q["name"],
                "close": round(float(q.get("price") or 0.0), 2),
                "pct_chg": round(float(q.get("pct_chg") or 0.0), 2),
                "amount": round(amt_yuan, 2),
            }
        )
        if q["ts_code"] in ("000001.SH", "399001.SZ", "899050.BJ"):
            total_amount_yuan += amt_yuan

    # Projected full-day turnover during live trading hours
    prog = _estimate_volume_progress_ratio()
    projected_amount = round(total_amount_yuan / prog, 2) if (session["is_live_session"] and prog >= 0.06 and total_amount_yuan > 0) else None

    # 2. Full-A live breadth from Cailianpress `up_down_dis`
    ud = (raw["cls_data"] or {}).get("up_down_dis") or {}
    up_count = int(ud.get("rise_num") or 0)
    down_count = int(ud.get("fall_num") or 0)
    flat_count = int(ud.get("flat_num") or 0)
    up_5_count = int(ud.get("up_6") or 0) + int(ud.get("up_8") or 0) + int(ud.get("up_10") or 0)
    down_5_count = int(ud.get("down_6") or 0) + int(ud.get("down_8") or 0) + int(ud.get("down_10") or 0)
    total_stocks = up_count + down_count + flat_count

    # Load previous trading day's limit-up records & stats from SQLite for live promotion / premium calculations
    prev_amount = None
    prev_zt_count = 0
    prev_max_board = 0
    prev_zt_rows: List[dict] = []
    if prev_date:
        pr = conn.execute(
            "SELECT total_amount, zt_count, max_board FROM market_daily_stats WHERE trade_date=?",
            (prev_date,),
        ).fetchone()
        if pr:
            prev_amount = pr["total_amount"]
            prev_zt_count = pr["zt_count"] or 0
            prev_max_board = pr["max_board"] or 0
        prev_zt_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT ts_code, name, lianban_days, reason, industry, board_type, seal_style, circ_mv
                FROM limit_up_records
                WHERE trade_date=? AND is_st=0
                ORDER BY lianban_days DESC, COALESCE(seal_amount,0) DESC
                """,
                (prev_date,),
            ).fetchall()
        ]

    prev_lb_map = {r["ts_code"]: int(r["lianban_days"] or 1) for r in prev_zt_rows}
    prev_nat_lb_map = {r["ts_code"]: int(r["lianban_days"] or 1) for r in prev_zt_rows if r["seal_style"] != "yizi"}

    # Lookup latest known concepts/logic themes for today's ZT stocks so live theme heatmap is rich!
    zt_codes_raw = [_em_ts_code(it.get("c"), it.get("m")) for it in raw["zt_pool"]]
    all_lookup_codes = list(dict.fromkeys(zt_codes_raw + list(prev_lb_map.keys())))
    logic_map: Dict[str, List[str]] = defaultdict(list)
    basic_map: Dict[str, dict] = {}
    if all_lookup_codes:
        ph = ",".join("?" for _ in all_lookup_codes)
        for r in conn.execute(
            f"SELECT ts_code, name, industry, concepts, circ_mv, activity_score FROM stock_basic WHERE ts_code IN ({ph})",
            all_lookup_codes,
        ):
            basic_map[r["ts_code"]] = dict(r)
        # Latest KPL stock logic concept names per stock
        for r in conn.execute(
            f"""
            SELECT ts_code, concept_name
            FROM kpl_stock_logic
            WHERE ts_code IN ({ph})
              AND trade_date = (SELECT MAX(trade_date) FROM kpl_stock_logic)
            ORDER BY COALESCE(hot_num, 0) DESC
            """,
            all_lookup_codes,
        ):
            if len(logic_map[r["ts_code"]]) < 3:
                logic_map[r["ts_code"]].append(r["concept_name"])

    # 3. Parse LIVE ZT pool -> LimitUpStock[] (tracking intraday peak seal + DB board turnover!)
    from backend.core.zt_metrics import compute_zt_derived_metrics, record_live_peak_seals

    live_seal_map = {
        _em_ts_code(it.get("c"), it.get("m")): round(float(it.get("fund") or 0.0) / 1e4, 2)
        for it in raw["zt_pool"]
        if it.get("c")
    }
    peak_seal_map = record_live_peak_seals(conn, trade_date, live_seal_map)
    db_today_metrics: Dict[str, dict] = {}
    if zt_codes_raw:
        ph_zt = ",".join("?" for _ in zt_codes_raw)
        for r in conn.execute(
            f"SELECT ts_code, lu_limit_order, board_turnover_amount, post_seal_turnover_amount, free_float FROM limit_up_records WHERE trade_date=? AND ts_code IN ({ph_zt})",
            [trade_date, *zt_codes_raw],
        ).fetchall():
            db_today_metrics[r["ts_code"]] = dict(r)

    live_zt_items: List[Dict[str, Any]] = []
    today_non_st_zt_set = set()
    zt_st_count = 0
    zt_20cm_count = 0
    yizi_count = 0
    nat_zt_count = 0
    max_board = 0
    lianban_count = 0

    for it in raw["zt_pool"]:
        ts_code = _em_ts_code(it.get("c"), it.get("m"))
        name = str(it.get("n") or "").strip()
        _, board_type, is_st = parse_board_info(ts_code, name)
        lbc = max(1, int(it.get("lbc") or 1))
        fbt = _fmt_em_hhmmss(it.get("fbt"))
        lbt = _fmt_em_hhmmss(it.get("lbt"))
        zbc = int(it.get("zbc") or 0)
        fund_wan = round(float(it.get("fund") or 0.0) / 1e4, 2)
        amt_wan = round(float(it.get("amount") or 0.0) / 1e4, 2)
        close_p = round(float(it.get("p") or 0.0) / 1000.0, 2)
        pct_chg = round(float(it.get("zdp") or 0.0), 2)
        hs = round(float(it.get("hs") or 0.0), 2)
        circ_mv = round(float(it.get("ltsz") or 0.0) / 1e8, 2)
        industry = str(it.get("hybk") or basic_map.get(ts_code, {}).get("industry") or "").strip()
        zttj = it.get("zttj") or {}
        zt_days = int(zttj.get("days") or lbc)
        zt_ct = int(zttj.get("ct") or lbc)
        multi_tag = f"{zt_days}天{zt_ct}板" if (zt_days > zt_ct and zt_ct >= 2) else (f"{lbc}连板" if lbc >= 3 else "")

        # Compose informative reason from KPL latest logic + industry
        kpl_themes = logic_map.get(ts_code, [])
        reason = "+".join(dict.fromkeys([*kpl_themes, industry])) if (kpl_themes or industry) else industry

        # Classify seal_style (detect yizi cleanly via 09:25/09:30 seal + 0 open_times + low turnover)
        if fbt <= "09:30:05" and zbc == 0 and hs <= 3.0:
            seal_style = "yizi"
        else:
            seal_style = classify_seal_style(fbt, zbc, None, pct_chg)

        if is_st:
            zt_st_count += 1
        else:
            today_non_st_zt_set.add(ts_code)
            if board_type in ("chinext", "star"):
                zt_20cm_count += 1
            if seal_style == "yizi":
                yizi_count += 1
            else:
                nat_zt_count += 1
            if lbc > max_board:
                max_board = lbc
            if lbc >= 2:
                lianban_count += 1

        reg = None
        if not is_st and (lbc >= 2 or multi_tag):
            # Base regulatory calc on prev_date + live pct approximation
            reg = calc_regulatory_status(conn, ts_code, prev_date or trade_date, board_type)

        db_m = db_today_metrics.get(ts_code) or {}
        peak_cand = max(
            float(peak_seal_map.get(ts_code) or 0.0),
            float(db_m.get("lu_limit_order") or 0.0),
            fund_wan,
        )
        board_amt_cand = db_m.get("board_turnover_amount")
        if board_amt_cand is None and seal_style == "yizi" and amt_wan > 0:
            board_amt_cand = amt_wan
        derived_m = compute_zt_derived_metrics(
            seal_amount=fund_wan,
            max_seal_amount=peak_cand if peak_cand > 0 else None,
            turnover_amount=amt_wan,
            board_turnover_amount=board_amt_cand,
            post_seal_turnover_amount=db_m.get("post_seal_turnover_amount"),
            circ_mv=circ_mv,
            free_float=db_m.get("free_float"),
            open_times=zbc,
            seal_style=seal_style,
        )

        live_zt_items.append(
            {
                "trade_date": trade_date,
                "ts_code": ts_code,
                "name": name,
                "lianban_days": lbc,
                "popularity_rank": None,
                "industry": industry,
                "reason": reason,
                "first_seal_time": f"{trade_date} {fbt}" if fbt else "",
                "last_seal_time": f"{trade_date} {lbt}" if lbt else "",
                "first_seal_hhmm": fbt[:5] if fbt else "",
                "last_seal_hhmm": lbt[:5] if lbt else "",
                "open_times": zbc,
                "seal_amount": fund_wan,
                "main_net_flow": None,
                "close_price": close_p,
                "pct_chg": pct_chg,
                "turnover_amount": amt_wan,
                "turnover_rate": hs,
                "circ_mv": circ_mv,
                "free_float": db_m.get("free_float"),
                "auction_pct": None,
                "auction_amount": None,
                "activity_score": basic_map.get(ts_code, {}).get("activity_score"),
                "board_type": board_type,
                "seal_style": seal_style,
                "is_st": 1 if is_st else 0,
                "reason_themes": extract_reason_themes(reason),
                "kpl_status": multi_tag,
                "kpl_theme": "、".join(kpl_themes),
                "is_natural_zt": 0 if seal_style == "yizi" else 1,
                "multi_board_tag": multi_tag,
                "regulatory": reg,
                **derived_m,
            }
        )

    # 4. Parse LIVE ZB broken-board pool
    live_zb_items: List[Dict[str, Any]] = []
    for it in raw["zb_pool"]:
        ts_code = _em_ts_code(it.get("c"), it.get("m"))
        name = str(it.get("n") or "").strip()
        _, board_type, _ = parse_board_info(ts_code, name)
        close_p = round(float(it.get("p") or 0.0) / 1000.0, 2)
        ztp = round(float(it.get("ztp") or 0.0) / 1000.0, 2)
        pct_chg = round(float(it.get("zdp") or 0.0), 2)
        dd = round((close_p / ztp - 1.0) * 100.0, 2) if (ztp > 0 and close_p > 0) else 0.0
        amt_yi = round(float(it.get("amount") or 0.0) / 1e8, 2)
        fbt = _fmt_em_hhmmss(it.get("fbt"))
        zttj = it.get("zttj") or {}
        up_stat = f"{zttj.get('ct', 1)}/{zttj.get('days', 1)}" if zttj else ""
        live_zb_items.append(
            {
                "ts_code": ts_code,
                "name": name,
                "board_type": board_type,
                "industry": str(it.get("hybk") or "").strip(),
                "close": close_p,
                "limit_up_price": ztp,
                "pct_chg": pct_chg,
                "drawdown_from_high": dd,
                "amount_yi": amt_yi,
                "circ_mv": round(float(it.get("ltsz") or 0.0) / 1e8, 2),
                "turnover_rate": round(float(it.get("hs") or 0.0), 2),
                "amplitude": round(float(it.get("zf") or 0.0), 2),
                "first_seal_hhmm": fbt[:5] if fbt else "",
                "open_time": "",
                "open_hhmm": "",
                "kpl_theme": "、".join(logic_map.get(ts_code, [])),
                "net_change": None,
                "free_float": None,
                "open_times": int(it.get("zbc") or 1),
                "up_stat": up_stat,
                "prev_lianban_days": prev_lb_map.get(ts_code, 0),
                "source": "live_em",
            }
        )

    # 5. Parse LIVE DT limit-down pool
    live_dt_items: List[Dict[str, Any]] = []
    for it in raw["dt_pool"]:
        ts_code = _em_ts_code(it.get("c"), it.get("m"))
        name = str(it.get("n") or "").strip()
        _, board_type, _ = parse_board_info(ts_code, name)
        lbt = _fmt_em_hhmmss(it.get("lbt"))
        live_dt_items.append(
            {
                "ts_code": ts_code,
                "name": name,
                "board_type": board_type,
                "industry": str(it.get("hybk") or "").strip(),
                "close": round(float(it.get("p") or 0.0) / 1000.0, 2),
                "pct_chg": round(float(it.get("zdp") or 0.0), 2),
                "amount_yi": round(float(it.get("amount") or 0.0) / 1e8, 2),
                "seal_amount": round(float(it.get("fund") or 0.0) / 1e4, 2),
                "last_seal_hhmm": lbt[:5] if lbt else "",
                "continuous_days": int(it.get("days") or 1),
                "open_times": int(it.get("oc") or 0),
                "source": "live_em",
            }
        )

    # 6. Live next-day performance of yesterday's ZT stocks via one 100ms Tencent batch!
    prev_zt_codes = [r["ts_code"] for r in prev_zt_rows]
    prev_quotes_map: Dict[str, dict] = {}
    if prev_zt_codes:
        pq = fetch_tencent_batch(prev_zt_codes)
        for q in pq.get("quotes") or []:
            prev_quotes_map[q["ts_code"]] = q

    prev_zt_pcts: List[float] = []
    prev_zt_open_pcts: List[float] = []
    nat_prev_zt_pcts: List[float] = []
    nat_prev_zt_open_pcts: List[float] = []
    prev_lb_pcts: List[float] = []
    prev_zt_red = 0
    big_noodle_est = 0
    prev_lb_broken: List[Dict[str, Any]] = []
    prev_lb_promoted_count = 0

    for r in prev_zt_rows:
        code = r["ts_code"]
        q = prev_quotes_map.get(code)
        lb = int(r["lianban_days"] or 1)
        is_nat = r["seal_style"] != "yizi"
        if q and q.get("pre_close", 0) > 0:
            pct = float(q.get("pct_chg") or 0.0)
            o_p = float(q.get("open") or 0.0)
            pre_c = float(q["pre_close"])
            open_pct = round((o_p / pre_c - 1.0) * 100.0, 2) if o_p > 0 else pct
            prev_zt_pcts.append(pct)
            prev_zt_open_pcts.append(open_pct)
            if pct > 0:
                prev_zt_red += 1
            if pct <= -5.0:
                big_noodle_est += 1
            if is_nat:
                nat_prev_zt_pcts.append(pct)
                nat_prev_zt_open_pcts.append(open_pct)
            if lb >= 2:
                prev_lb_pcts.append(pct)
                if code in today_non_st_zt_set:
                    prev_lb_promoted_count += 1
                else:
                    prev_lb_broken.append(
                        {
                            "ts_code": code,
                            "name": r["name"],
                            "lianban_days": lb,
                            "reason": r["reason"],
                            "industry": r["industry"],
                            "board_type": r["board_type"],
                            "circ_mv": r["circ_mv"],
                            "open": o_p,
                            "close": q.get("price"),
                            "pct_chg": pct,
                            "open_pct": open_pct,
                            "amount_yi": round(float(q.get("amount_wan") or 0.0) / 1e4, 2),
                        }
                    )

    # Also add broken boards with deep drawdown to big_noodle_est
    big_noodle_est += sum(1 for zb in live_zb_items if zb["drawdown_from_high"] <= -7.0)

    # Promotion rates (all & natural-turnover)
    p1 = [c for c, lb in prev_lb_map.items() if lb == 1]
    p2 = [c for c, lb in prev_lb_map.items() if lb == 2]
    p3 = [c for c, lb in prev_lb_map.items() if lb >= 3]
    p1_num, p1_den = sum(1 for c in p1 if c in today_non_st_zt_set), len(p1)
    p2_num, p2_den = sum(1 for c in p2 if c in today_non_st_zt_set), len(p2)
    p3_num, p3_den = sum(1 for c in p3 if c in today_non_st_zt_set), len(p3)

    np1 = [c for c, lb in prev_nat_lb_map.items() if lb == 1]
    np2 = [c for c, lb in prev_nat_lb_map.items() if lb == 2]
    np1_num, np1_den = sum(1 for c in np1 if c in today_non_st_zt_set), len(np1)
    np2_num, np2_den = sum(1 for c in np2 if c in today_non_st_zt_set), len(np2)

    zt_count = len(today_non_st_zt_set)
    broken_count = len(live_zb_items)
    broken_rate = round(broken_count / (zt_count + broken_count) * 100.0, 2) if (zt_count + broken_count) > 0 else 0.0
    dt_count = len(live_dt_items)

    prev_zt_avg_pct = round(sum(prev_zt_pcts) / len(prev_zt_pcts), 2) if prev_zt_pcts else None
    prev_zt_open_avg_pct = round(sum(prev_zt_open_pcts) / len(prev_zt_open_pcts), 2) if prev_zt_open_pcts else None
    nat_prev_zt_avg_pct = round(sum(nat_prev_zt_pcts) / len(nat_prev_zt_pcts), 2) if nat_prev_zt_pcts else prev_zt_avg_pct
    nat_prev_zt_open_avg_pct = round(sum(nat_prev_zt_open_pcts) / len(nat_prev_zt_open_pcts), 2) if nat_prev_zt_open_pcts else prev_zt_open_avg_pct
    scissors = (
        round(nat_prev_zt_avg_pct - nat_prev_zt_open_avg_pct, 2)
        if (nat_prev_zt_avg_pct is not None and nat_prev_zt_open_avg_pct is not None)
        else None
    )
    prev_lb_avg_pct = round(sum(prev_lb_pcts) / len(prev_lb_pcts), 2) if prev_lb_pcts else None
    broken_avg_pct = round(sum(z["pct_chg"] for z in live_zb_items) / len(live_zb_items), 2) if live_zb_items else None
    broken_avg_dd = round(sum(z["drawdown_from_high"] for z in live_zb_items) / len(live_zb_items), 2) if live_zb_items else None

    non_st_zt = [x for x in live_zt_items if not x["is_st"]]
    max_board_stocks = [
        {"ts_code": x["ts_code"], "name": x["name"], "lianban_days": x["lianban_days"], "reason": x["reason"]}
        for x in non_st_zt
        if x["lianban_days"] == max_board and max_board > 0
    ][:5]

    rev = conn.execute("SELECT emotion_phase FROM daily_reviews WHERE trade_date=?", (trade_date,)).fetchone()
    emotion_phase = rev["emotion_phase"] if rev else ""

    overview = {
        "trade_date": trade_date,
        "prev_trade_date": prev_date or None,
        "next_trade_date": None,
        "is_live": True,
        "live_timestamp": raw["timestamp"],
        "market_phase": session["phase"],
        "projected_amount": projected_amount,
        "total_stocks": total_stocks,
        "up_count": up_count,
        "down_count": down_count,
        "flat_count": flat_count,
        "up_5_count": up_5_count,
        "down_5_count": down_5_count,
        "total_amount": round(total_amount_yuan, 2),
        "amount_delta": round((projected_amount or total_amount_yuan) - prev_amount, 2)
        if (prev_amount and prev_amount > 0 and total_amount_yuan > 0)
        else None,
        "zt_count": zt_count,
        "zt_st_count": zt_st_count,
        "zt_20cm_count": zt_20cm_count,
        "yizi_count": yizi_count,
        "nat_zt_count": nat_zt_count,
        "broken_count": broken_count,
        "broken_rate": broken_rate,
        "broken_source": "official",
        "broken_avg_pct": broken_avg_pct,
        "high_board_broken_count": sum(1 for x in live_zb_items if x["prev_lianban_days"] >= 2),
        "dt_count": dt_count,
        "big_noodle_count": big_noodle_est,
        "max_board": max_board,
        "max_board_stocks": max_board_stocks,
        "lianban_count": lianban_count,
        "p1to2_num": p1_num,
        "p1to2_den": p1_den,
        "p2to3_num": p2_num,
        "p2to3_den": p2_den,
        "p3plus_num": p3_num,
        "p3plus_den": p3_den,
        "nat_p1to2_num": np1_num,
        "nat_p1to2_den": np1_den,
        "nat_p2to3_num": np2_num,
        "nat_p2to3_den": np2_den,
        "promo_1to2_rate": _pct(p1_num, p1_den),
        "promo_2to3_rate": _pct(p2_num, p2_den),
        "promo_3plus_rate": _pct(p3_num, p3_den),
        "nat_promo_1to2_rate": _pct(np1_num, np1_den),
        "nat_promo_2to3_rate": _pct(np2_num, np2_den),
        "prev_zt_avg_pct": prev_zt_avg_pct,
        "prev_zt_open_avg_pct": prev_zt_open_avg_pct,
        "nat_prev_zt_avg_pct": nat_prev_zt_avg_pct,
        "nat_prev_zt_open_avg_pct": nat_prev_zt_open_avg_pct,
        "prev_zt_intraday_scissors": scissors,
        "prev_zt_red_rate": round(prev_zt_red / len(prev_zt_pcts) * 100.0, 1) if prev_zt_pcts else None,
        "prev_lb_avg_pct": prev_lb_avg_pct,
        "prev_lb_broken_count": len(prev_lb_broken),
        "prev_zt_count": prev_zt_count,
        "prev_max_board": prev_max_board,
        "emotion_phase": emotion_phase,
        "has_review": bool(rev),
        "indices": indices,
    }

    # Build trend_leaders from live multi_board_tag stocks
    trend_leaders = []
    for s in sorted(
        non_st_zt,
        key=lambda x: (-x["lianban_days"], -(x["seal_amount"] or 0)),
    ):
        if s["lianban_days"] >= 3 or (s["multi_board_tag"] and "天" in s["multi_board_tag"]):
            trend_leaders.append(
                {
                    "ts_code": s["ts_code"],
                    "name": s["name"],
                    "boards_15d": s["lianban_days"],
                    "span_days": s["lianban_days"],
                    "multi_board_tag": s["multi_board_tag"] or f"{s['lianban_days']}连板",
                    "lianban_days": s["lianban_days"],
                    "is_today_zt": True,
                    "reason": s["reason"],
                    "industry": s["industry"],
                    "board_type": s["board_type"],
                    "circ_mv": s["circ_mv"],
                    "pct_chg": s["pct_chg"],
                    "close": s["close_price"],
                    "amount_yi": round((s["turnover_amount"] or 0.0) / 1e4, 2),
                    "regulatory": s["regulatory"],
                }
            )

    broken_payload = {
        "trade_date": trade_date,
        "prev_trade_date": prev_date or None,
        "is_live": True,
        "live_timestamp": raw["timestamp"],
        "prev_lb_promoted_count": prev_lb_promoted_count,
        "prev_lb_broken": prev_lb_broken,
        "broken_source": "official",
        "broken_avg_pct": broken_avg_pct,
        "broken_avg_drawdown": broken_avg_dd,
        "intraday_broken": sorted(live_zb_items, key=lambda x: (-x["prev_lianban_days"], -x["amount_yi"])),
        "intraday_broken_total": len(live_zb_items),
        "dt_source": "official",
        "limit_down_stocks": sorted(live_dt_items, key=lambda x: (-x["continuous_days"], -x["amount_yi"])),
        "limit_down_total": len(live_dt_items),
    }

    return {
        "trade_date": trade_date,
        "timestamp": raw["timestamp"],
        "overview": overview,
        "zt_items": live_zt_items,
        "trend_leaders": trend_leaders[:12],
        "broken": broken_payload,
        "total_amount_yuan": total_amount_yuan,
    }


def get_live_market_bundle(conn: sqlite3.Connection, trade_date: str, force: bool = False) -> Dict[str, Any]:
    now = time.time()
    with _CACHE_LOCK:
        cached = _LIVE_CACHE.get(trade_date)
        if not force and cached and (now - cached[0]) < _CACHE_TTL_SEC:
            return cached[1]
    bundle = _build_live_bundle(conn, trade_date)
    with _CACHE_LOCK:
        _LIVE_CACHE[trade_date] = (time.time(), bundle)
    return bundle


def build_live_ladder(
    bundle: Dict[str, Any],
    include_st: bool = False,
    board_filter: str = "all",
    exclude_yizi: bool = False,
    natural_only: bool = False,
    sort_by: str = "first_seal_time",
) -> Dict[str, Any]:
    items = []
    for s in bundle["zt_items"]:
        if not include_st and s["is_st"]:
            continue
        if board_filter == "20cm" and s["board_type"] not in ("chinext", "star"):
            continue
        if board_filter == "main" and s["board_type"] != "main":
            continue
        if board_filter == "bse" and s["board_type"] != "bse":
            continue
        if exclude_yizi and s["seal_style"] == "yizi":
            continue
        if natural_only and not s["is_natural_zt"]:
            continue
        items.append(s)

    if sort_by == "seal_amount":
        items.sort(key=lambda x: (-x["lianban_days"], -(x["seal_amount"] or 0)))
    elif sort_by == "max_seal_amount":
        items.sort(key=lambda x: (-x["lianban_days"], -(x.get("lu_limit_order") or x["seal_amount"] or 0)))
    elif sort_by == "board_turnover":
        items.sort(key=lambda x: (-x["lianban_days"], -(x.get("board_turnover_amount") or 0), -(x["turnover_amount"] or 0)))
    elif sort_by == "turnover_amount":
        items.sort(key=lambda x: (-x["lianban_days"], -(x["turnover_amount"] or 0)))
    else:
        items.sort(key=lambda x: (-x["lianban_days"], x["first_seal_hhmm"] or "99:99", -(x["seal_amount"] or 0)))

    tiers_map: Dict[int, List[dict]] = defaultdict(list)
    for it in items:
        tiers_map[it["lianban_days"]].append(it)
    tiers = [
        {"lianban_days": lb, "count": len(tiers_map[lb]), "stocks": tiers_map[lb]}
        for lb in sorted(tiers_map.keys(), reverse=True)
    ]
    return {
        "trade_date": bundle["trade_date"],
        "is_live": True,
        "live_timestamp": bundle["timestamp"],
        "total": len(items),
        "tiers": tiers,
        "items": items,
        "trend_leaders": bundle["trend_leaders"],
    }


def build_live_themes(
    conn: sqlite3.Connection,
    bundle: Dict[str, Any],
    level: str = "reason",
    include_st: bool = False,
    cluster: bool = True,
    sort_by: str = "count",
    limit: int = 25,
) -> Dict[str, Any]:
    zt_items = [s for s in bundle["zt_items"] if (include_st or not s["is_st"])]
    zb_items = bundle["broken"]["intraday_broken"]
    dt_items = bundle["broken"]["limit_down_stocks"]
    mkt_total_yuan = bundle["total_amount_yuan"] or 0.0

    use_cluster = cluster and level == "reason"
    grouped: Dict[str, List[dict]] = defaultdict(list)
    sub_tags: Dict[str, set] = defaultdict(set)

    for s in zt_items:
        if level == "industry":
            tags = [s["industry"]] if s["industry"] else []
        else:
            tags = s["reason_themes"] or ([s["industry"]] if s["industry"] else [])
        for raw_t in tags:
            bname = _cluster_theme_name(raw_t) if use_cluster else raw_t
            grouped[bname].append(s)
            if bname != raw_t:
                sub_tags[bname].add(raw_t)

    zb_by_bucket: Dict[str, Tuple[int, float]] = defaultdict(lambda: (0, 0.0))
    for zr in zb_items:
        txt = f"{zr.get('kpl_theme') or ''} {zr.get('industry') or ''}".strip()
        if not txt:
            continue
        matched = set()
        if use_cluster:
            bn = _cluster_theme_name(txt)
            if bn in grouped:
                matched.add(bn)
        for k in grouped.keys():
            if k in txt or zr.get("industry") == k:
                matched.add(k)
        for m in matched:
            c0, a0 = zb_by_bucket[m]
            zb_by_bucket[m] = (c0 + 1, a0 + float(zr.get("amount_yi") or 0.0) * 1e8)

    dt_by_bucket: Dict[str, int] = defaultdict(int)
    for dr in dt_items:
        ind = dr.get("industry") or ""
        bn = _cluster_theme_name(ind) if use_cluster else ind
        if bn in grouped:
            dt_by_bucket[bn] += 1

    # Recent 4 archived dates + today for continuity sparkline
    prev_dates = [
        r["trade_date"]
        for r in reversed(
            conn.execute(
                "SELECT trade_date FROM market_daily_stats WHERE trade_date < ? ORDER BY trade_date DESC LIMIT 4",
                (bundle["trade_date"],),
            ).fetchall()
        )
    ]
    recent_dates = [*prev_dates, bundle["trade_date"]]

    ranked = []
    for tname, stocks_raw in grouped.items():
        uniq = {s["ts_code"]: s for s in stocks_raw}
        stocks = sorted(uniq.values(), key=lambda x: (-x["lianban_days"], -(x["seal_amount"] or 0)))
        cnt = len(stocks)
        max_lb = max(s["lianban_days"] for s in stocks)
        lb_cnt = sum(1 for s in stocks if s["lianban_days"] >= 2)
        total_seal = round(sum(s["seal_amount"] or 0.0 for s in stocks), 1)
        zt_amt_yuan = sum((s["turnover_amount"] or 0.0) * 1e4 for s in stocks)
        zb_cnt, zb_amt_yuan = zb_by_bucket.get(tname, (0, 0.0))
        dt_cnt = dt_by_bucket.get(tname, 0)
        tot_yi = round((zt_amt_yuan + zb_amt_yuan) / 1e8, 1)
        share_pct = round((zt_amt_yuan + zb_amt_yuan) / mkt_total_yuan * 100.0, 2) if mkt_total_yuan > 0 else 0.0

        zb_ratio = zb_cnt / max(cnt + zb_cnt, 1)
        if dt_cnt >= 2 or (zb_cnt >= 3 and zb_ratio >= 0.45):
            health_tag = "高炸分歧"
        elif tot_yi >= 80 and zb_ratio < 0.3:
            health_tag = "主线吸金"
        elif cnt >= 4 and zb_ratio < 0.25:
            health_tag = "强一致"
        else:
            health_tag = "轮动活跃"

        leader = stocks[0]
        ranked.append(
            {
                "theme_name": tname,
                "sub_themes": sorted(sub_tags.get(tname, set()))[:5],
                "count": cnt,
                "max_board": max_lb,
                "lianban_count": lb_cnt,
                "first_board_count": cnt - lb_cnt,
                "total_seal_wan": total_seal,
                "total_amount_yi": tot_yi,
                "market_share_pct": share_pct,
                "broken_count": zb_cnt,
                "dt_count": dt_cnt,
                "health_tag": health_tag,
                "leader": {"ts_code": leader["ts_code"], "name": leader["name"], "lianban_days": leader["lianban_days"]},
                "ts_codes": [s["ts_code"] for s in stocks],
                "history": [{"date": d, "count": cnt if d == bundle["trade_date"] else 0, "max_board": max_lb if d == bundle["trade_date"] else 0} for d in recent_dates],
                "active_days": 1,
            }
        )

    if sort_by == "amount":
        ranked.sort(key=lambda x: (-x["total_amount_yi"], -x["count"], -x["max_board"]))
    else:
        ranked.sort(key=lambda x: (-x["count"], -x["total_amount_yi"], -x["max_board"]))

    return {
        "trade_date": bundle["trade_date"],
        "is_live": True,
        "live_timestamp": bundle["timestamp"],
        "level": level,
        "cluster": use_cluster,
        "sort_by": sort_by,
        "recent_dates": recent_dates,
        "themes": ranked[:limit],
    }


def sync_today_fast_from_eastmoney(conn: sqlite3.Connection, trade_date: str) -> Dict[str, Any]:
    """
    Instant (<3s) free post-market archiver via Eastmoney official ZT/ZB/DT pools + LHB.
    Ensures broken_board_records, limit_down_records, limit_up_records, and dragon_tiger_records
    are populated right after 15:05 without waiting for delayed evening Tushare publishes!
    """
    t0 = time.time()
    ymd = trade_date.replace("-", "")
    bundle = _build_live_bundle(conn, trade_date)
    counts = {"zt_rows": 0, "zb_rows": 0, "dt_rows": 0, "lhb_rows": 0, "indices": 0}

    # 1. Indices
    idx_batch = []
    for idx in bundle["overview"]["indices"]:
        if idx["close"] > 0:
            idx_batch.append(
                (idx["ts_code"], idx["name"], trade_date, idx["close"], idx["close"], idx["close"], idx["close"], idx["pct_chg"], idx["amount"])
            )
    if idx_batch:
        conn.executemany(
            """
            INSERT INTO index_daily (ts_code, name, trade_date, open, high, low, close, pct_chg, amount)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ts_code, trade_date) DO UPDATE SET
                close=excluded.close, pct_chg=excluded.pct_chg, amount=excluded.amount
            """,
            idx_batch,
        )
        counts["indices"] = len(idx_batch)

    # 2. Official broken_board_records
    zb_batch = []
    for z in bundle["broken"]["intraday_broken"]:
        zb_batch.append(
            (
                trade_date,
                z["ts_code"],
                z["name"],
                z["close"],
                z["limit_up_price"],
                z["pct_chg"],
                z["drawdown_from_high"],
                round(z["amount_yi"] * 1e4, 2),
                z["circ_mv"],
                z["turnover_rate"],
                z["amplitude"],
                z["first_seal_hhmm"],
                z["open_times"],
                z["up_stat"],
                z["industry"],
                z["board_type"],
                z["prev_lianban_days"],
                "em_live_fast",
            )
        )
    if zb_batch:
        conn.executemany(
            """
            INSERT INTO broken_board_records (
                trade_date, ts_code, name, close_price, limit_up_price, pct_chg,
                drawdown_from_high, amount_wan, circ_mv, turnover_rate, amplitude,
                first_seal_time, open_times, up_stat, industry, board_type, prev_lianban_days, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                close_price=excluded.close_price, pct_chg=excluded.pct_chg,
                drawdown_from_high=excluded.drawdown_from_high, amount_wan=excluded.amount_wan,
                open_times=excluded.open_times, first_seal_time=CASE WHEN broken_board_records.first_seal_time='' THEN excluded.first_seal_time ELSE broken_board_records.first_seal_time END
            """,
            zb_batch,
        )
        counts["zb_rows"] = len(zb_batch)

    # 3. Official limit_down_records
    dt_batch = []
    for d_it in bundle["broken"]["limit_down_stocks"]:
        dt_batch.append(
            (
                trade_date,
                d_it["ts_code"],
                d_it["name"],
                d_it["close"],
                d_it["pct_chg"],
                round(d_it["amount_yi"] * 1e4, 2),
                d_it["seal_amount"],
                d_it["last_seal_hhmm"],
                d_it["continuous_days"],
                d_it["open_times"],
                d_it["industry"],
                d_it["board_type"],
                "em_live_fast",
            )
        )
    if dt_batch:
        conn.executemany(
            """
            INSERT INTO limit_down_records (
                trade_date, ts_code, name, close_price, pct_chg, amount_wan,
                seal_amount, last_seal_time, continuous_days, open_times, industry, board_type, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                close_price=excluded.close_price, pct_chg=excluded.pct_chg,
                seal_amount=COALESCE(excluded.seal_amount, limit_down_records.seal_amount),
                continuous_days=excluded.continuous_days
            """,
            dt_batch,
        )
        counts["dt_rows"] = len(dt_batch)

    # 4. Limit-up records (insert only if missing, or update seal/lianban/time)
    zt_existing = conn.execute("SELECT COUNT(*) FROM limit_up_records WHERE trade_date=?", (trade_date,)).fetchone()[0]
    if zt_existing == 0 and bundle["zt_items"]:
        zt_batch = []
        theme_batch = []
        for s in bundle["zt_items"]:
            zt_batch.append(
                (
                    trade_date,
                    s["ts_code"],
                    s["name"],
                    s["lianban_days"],
                    s["industry"],
                    s["reason"],
                    s["first_seal_time"],
                    s["last_seal_time"],
                    s["open_times"],
                    s["seal_amount"],
                    s["close_price"],
                    s["pct_chg"],
                    s["turnover_amount"],
                    s["turnover_rate"],
                    s["circ_mv"],
                    s["board_type"],
                    s["seal_style"],
                    s["is_st"],
                    "em_live_fast",
                    s["kpl_status"],
                    s["kpl_theme"],
                    s["is_natural_zt"],
                    s.get("lu_limit_order"),
                    s.get("board_turnover_amount"),
                    s.get("post_seal_turnover_amount"),
                    s.get("seal_retain_ratio"),
                )
            )
            for t in s["reason_themes"]:
                theme_batch.append((trade_date, t, s["ts_code"], "reason", s["lianban_days"]))
            if s["industry"]:
                theme_batch.append((trade_date, s["industry"], s["ts_code"], "industry", s["lianban_days"]))
        conn.executemany(
            """
            INSERT OR IGNORE INTO limit_up_records (
                trade_date, ts_code, name, lianban_days, industry, reason,
                first_seal_time, last_seal_time, open_times, seal_amount,
                close_price, pct_chg, turnover_amount, turnover_rate, circ_mv,
                board_type, seal_style, is_st, source, kpl_status, kpl_theme, is_natural_zt,
                lu_limit_order, board_turnover_amount, post_seal_turnover_amount, seal_retain_ratio
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            zt_batch,
        )
        if theme_batch:
            conn.executemany(
                "INSERT OR IGNORE INTO limit_up_themes (trade_date, theme_name, ts_code, theme_level, lianban_days) VALUES (?, ?, ?, ?, ?)",
                theme_batch,
            )
        counts["zt_rows"] = len(zt_batch)

    # 4b. Backfill live peak seal / retain ratio into existing limit_up_records if missing
    if zt_existing > 0 and bundle["zt_items"]:
        seal_updates = []
        for s in bundle["zt_items"]:
            mx = s.get("lu_limit_order")
            ret = s.get("seal_retain_ratio")
            if mx is not None or ret is not None:
                seal_updates.append((mx, ret, s.get("seal_amount"), trade_date, s["ts_code"]))
        if seal_updates:
            conn.executemany(
                """
                UPDATE limit_up_records
                SET lu_limit_order = COALESCE(lu_limit_order, ?),
                    seal_retain_ratio = COALESCE(seal_retain_ratio, ?),
                    seal_amount = COALESCE(seal_amount, ?)
                WHERE trade_date = ? AND ts_code = ?
                """,
                seal_updates,
            )

    # 5. Free Eastmoney today's LHB (available right after 17:00)
    lhb_json = _direct_get_json(
        "https://datacenter-web.eastmoney.com/api/data/v1/get",
        {
            "sortColumns": "BILLBOARD_NET_AMT",
            "sortTypes": "-1",
            "pageSize": 100,
            "pageNumber": 1,
            "reportName": "RPT_DAILYBILLBOARD_DETAILSNEW",
            "columns": "SECURITY_CODE,SECURITY_NAME_ABBR,TRADE_DATE,EXPLANATION,BILLBOARD_NET_AMT,BILLBOARD_BUY_AMT,BILLBOARD_SELL_AMT",
            "filter": f"(TRADE_DATE='{trade_date}')",
        },
        timeout=5.0,
    )
    lhb_data = ((lhb_json or {}).get("result") or {}).get("data") or []
    if lhb_data:
        lhb_batch = []
        for r in lhb_data:
            sym = str(r.get("SECURITY_CODE") or "").strip().zfill(6)
            ts_code = _em_ts_code(sym, "1" if sym.startswith("6") else "0")
            lhb_batch.append(
                (
                    trade_date,
                    ts_code,
                    str(r.get("SECURITY_NAME_ABBR") or "").strip(),
                    str(r.get("EXPLANATION") or "龙虎榜上榜").strip(),
                    round(float(r.get("BILLBOARD_NET_AMT") or 0.0) / 1e4, 2),
                    round(float(r.get("BILLBOARD_BUY_AMT") or 0.0) / 1e4, 2),
                    round(float(r.get("BILLBOARD_SELL_AMT") or 0.0) / 1e4, 2),
                    "[]",
                )
            )
        conn.executemany(
            """
            INSERT INTO dragon_tiger_records (
                trade_date, ts_code, name, reason, net_buy, buy_amount, sell_amount, seats_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code, reason) DO UPDATE SET
                net_buy=excluded.net_buy, buy_amount=excluded.buy_amount, sell_amount=excluded.sell_amount
            """,
            lhb_batch,
        )
        counts["lhb_rows"] = len(lhb_batch)

    # 6. Persist full market_daily_stats fallback (breadth, turnover, ZT/ZB/DT, prev ZT premium)
    #    so market_daily_stats is NEVER left with zeroed breadth/turnover even before Tushare daily_bars arrives!
    ov = bundle.get("overview") or {}
    br_ov = ov.get("breadth") or {}
    st_ov = ov.get("sentiment") or {}
    pm_ov = ov.get("promotion") or {}
    pr_ov = ov.get("prev_zt_performance") or {}

    tot_stk = int(br_ov.get("total_stocks") or 0)
    up_c = int(br_ov.get("up_count") or 0)
    dn_c = int(br_ov.get("down_count") or 0)
    fl_c = int(br_ov.get("flat_count") or 0)
    up5_c = int(br_ov.get("up_5_count") or 0)
    dn5_c = int(br_ov.get("down_5_count") or 0)
    tot_amt = float(ov.get("total_amount_yuan") or 0.0)
    if tot_amt <= 0:
        tot_amt = sum(
            float(idx.get("amount") or 0.0)
            for idx in (ov.get("indices") or [])
            if idx.get("ts_code") in ("000001.SH", "399001.SZ", "899050.BJ")
        )

    zt_c = int(st_ov.get("zt_count") or len(bundle.get("zt_items") or []))
    nat_zt_c = int(st_ov.get("nat_zt_count") or zt_c)
    zt_st_c = int(st_ov.get("zt_st_count") or 0)
    zt_20_c = int(st_ov.get("zt_20cm_count") or 0)
    yizi_c = int(st_ov.get("yizi_count") or 0)
    zb_c = counts["zb_rows"] or int(st_ov.get("broken_count") or 0)
    dt_c = counts["dt_rows"] or int(st_ov.get("dt_count") or 0)
    br_rate = round(zb_c / (zt_c + zb_c) * 100.0, 2) if (zt_c + zb_c) > 0 else 0.0
    max_lb = int(st_ov.get("max_board") or 0)
    lb_cnt = int(st_ov.get("lianban_count") or 0)
    max_lb_json = json.dumps(st_ov.get("max_board_stocks") or [], ensure_ascii=False)

    p12 = pm_ov.get("p1to2") or {}
    p23 = pm_ov.get("p2to3") or {}
    p3p = pm_ov.get("p3plus") or {}
    np12 = pm_ov.get("nat_p1to2") or {}
    np23 = pm_ov.get("nat_p2to3") or {}

    if zt_c > 0 or zb_c > 0 or tot_amt > 0:
        conn.execute(
            """
            INSERT INTO market_daily_stats (
                trade_date, total_stocks, up_count, down_count, flat_count, up_5_count, down_5_count,
                total_amount, zt_count, zt_st_count, zt_20cm_count, yizi_count,
                broken_count, broken_rate, dt_count, max_board, max_board_stocks_json, lianban_count,
                p1to2_num, p1to2_den, p2to3_num, p2to3_den, p3plus_num, p3plus_den,
                prev_zt_avg_pct, prev_zt_open_avg_pct, prev_zt_red_rate, prev_lb_avg_pct,
                nat_zt_count, prev_zt_intraday_scissors, nat_p1to2_num, nat_p1to2_den, nat_p2to3_num, nat_p2to3_den,
                stats_source, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'official_pool', CURRENT_TIMESTAMP)
            ON CONFLICT(trade_date) DO UPDATE SET
                total_stocks = CASE WHEN market_daily_stats.total_stocks = 0 THEN excluded.total_stocks ELSE market_daily_stats.total_stocks END,
                up_count = CASE WHEN market_daily_stats.up_count = 0 AND market_daily_stats.down_count = 0 THEN excluded.up_count ELSE market_daily_stats.up_count END,
                down_count = CASE WHEN market_daily_stats.up_count = 0 AND market_daily_stats.down_count = 0 THEN excluded.down_count ELSE market_daily_stats.down_count END,
                flat_count = CASE WHEN market_daily_stats.total_stocks = 0 THEN excluded.flat_count ELSE market_daily_stats.flat_count END,
                up_5_count = CASE WHEN market_daily_stats.up_5_count = 0 THEN excluded.up_5_count ELSE market_daily_stats.up_5_count END,
                down_5_count = CASE WHEN market_daily_stats.down_5_count = 0 THEN excluded.down_5_count ELSE market_daily_stats.down_5_count END,
                total_amount = CASE WHEN market_daily_stats.total_amount <= 0 THEN excluded.total_amount ELSE market_daily_stats.total_amount END,
                zt_count = CASE WHEN excluded.zt_count > 0 THEN excluded.zt_count ELSE market_daily_stats.zt_count END,
                nat_zt_count = CASE WHEN excluded.nat_zt_count > 0 THEN excluded.nat_zt_count ELSE market_daily_stats.nat_zt_count END,
                broken_count = CASE WHEN excluded.broken_count > 0 THEN excluded.broken_count ELSE market_daily_stats.broken_count END,
                broken_rate = CASE WHEN excluded.broken_count > 0 THEN excluded.broken_rate ELSE market_daily_stats.broken_rate END,
                dt_count = CASE WHEN excluded.dt_count > 0 THEN excluded.dt_count ELSE market_daily_stats.dt_count END,
                max_board = CASE WHEN excluded.max_board > 0 THEN excluded.max_board ELSE market_daily_stats.max_board END,
                max_board_stocks_json = CASE WHEN excluded.max_board > 0 THEN excluded.max_board_stocks_json ELSE market_daily_stats.max_board_stocks_json END,
                lianban_count = CASE WHEN excluded.lianban_count > 0 THEN excluded.lianban_count ELSE market_daily_stats.lianban_count END,
                prev_zt_avg_pct = COALESCE(market_daily_stats.prev_zt_avg_pct, excluded.prev_zt_avg_pct),
                prev_zt_open_avg_pct = COALESCE(market_daily_stats.prev_zt_open_avg_pct, excluded.prev_zt_open_avg_pct),
                prev_zt_red_rate = COALESCE(market_daily_stats.prev_zt_red_rate, excluded.prev_zt_red_rate),
                prev_lb_avg_pct = COALESCE(market_daily_stats.prev_lb_avg_pct, excluded.prev_lb_avg_pct),
                prev_zt_intraday_scissors = COALESCE(market_daily_stats.prev_zt_intraday_scissors, excluded.prev_zt_intraday_scissors),
                stats_source = 'official_pool',
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                trade_date, tot_stk, up_c, dn_c, fl_c, up5_c, dn5_c,
                tot_amt, zt_c, zt_st_c, zt_20_c, yizi_c,
                zb_c, br_rate, dt_c, max_lb, max_lb_json, lb_cnt,
                int(p12.get("num") or 0), int(p12.get("den") or 0),
                int(p23.get("num") or 0), int(p23.get("den") or 0),
                int(p3p.get("num") or 0), int(p3p.get("den") or 0),
                pr_ov.get("avg_pct"), pr_ov.get("open_avg_pct"), pr_ov.get("red_rate"), pr_ov.get("lb_avg_pct"),
                nat_zt_c, pr_ov.get("scissors"),
                int(np12.get("num") or 0), int(np12.get("den") or 0),
                int(np23.get("num") or 0), int(np23.get("den") or 0),
            ),
        )

    conn.commit()
    counts["elapsed_seconds"] = round(time.time() - t0, 2)
    return counts
