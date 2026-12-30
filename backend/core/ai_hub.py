"""
AlphaReview AI-First Real-Time Intelligence Hub (`backend/core/ai_hub.py`).

Designed specifically for high-density AI combat conversations:
  1. `fetch_live_sector_rankings`: Full-market live surging/inflow/declining concept & industry boards
     via fast zero-token CLS (`x-quote.cls.cn`) with automatic Sina / SQLite fallback + 15s TTL cache.
  2. `get_sector_anatomy`: Deep dissection of any concept/industry board — constituent stocks,
     role stratification (space dragon / 20cm pioneer / capacity midcap / first board / stealth Special-Normal pullback / laggards),
     business logic descriptions, cross-theme bridge stocks, and lead-lag anchor relationships.
  3. `get_concept_5d_evolution`: Multi-day (default 5d) ladder & lifecycle evolution for any concept/sector,
     tracking daily ZT / 20cm / broken / >=9% surge counts, stock-by-stock promotion/break tracks,
     and stage diagnosis (ignition -> breakout -> climax -> divergence -> ebb).
  4. `get_market_pulse_bundle`: One-call combat snapshot combining market regime traffic light,
     live/archived ladder & afternoon new boards, live sector rankings, V3.3 sector pre-ignition radar,
     and active holding risk summary.
  5. `run_batch_stock_checkup`: One-call 360-degree checkup for 1..20 stocks (quotes/VWAP/5-level book,
     recent 6d bars, moneyflow, wave/60d stage, 1-min microstructure, announcements, LHB, anchors).
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from backend.core.concept_repo import is_noise_concept, split_concept_text
from backend.core.feed.live_zt_pool import fetch_live_zt_ladder
from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.live_market import get_market_session_info
from backend.core.pattern_normal import get_normal_config, scan_normal_candidates
from backend.core.pattern_special import (
    _get_trading_dates_up_to,
    get_point_in_time_market_regime,
    get_special_config,
    get_top3_hot_industries_3d,
    scan_special_candidates,
)
from backend.core.pattern_v32 import (
    compute_intraday_micro_batch,
    compute_wave_position_batch,
    detect_sector_ignition_signals,
    diagnose_call_auction_signal,
    fetch_call_auction_batch,
    resolve_pit_circ_mv_map,
)
from backend.core.regime_engine import get_market_regime_state

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_HDR = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "*/*",
}

_SECTOR_CACHE_LOCK = threading.Lock()
_SECTOR_CACHE: Tuple[float, Dict[str, Any]] = (0.0, {})
_SECTOR_TTL_SEC = 15.0

_PLATE_DIR_LOCK = threading.Lock()
_PLATE_DIR_CACHE: Tuple[float, List[Dict[str, Any]]] = (0.0, [])
_PLATE_DIR_TTL_SEC = 120.0


def _to_ts_code(secu_code: str) -> str:
    s = str(secu_code or "").strip().lower()
    if "." in s:
        return s.upper()
    if s.startswith("sh") and len(s) >= 8:
        return f"{s[2:8]}.SH"
    if s.startswith("sz") and len(s) >= 8:
        return f"{s[2:8]}.SZ"
    if s.startswith("bj") and len(s) >= 8:
        return f"{s[2:8]}.BJ"
    if len(s) == 6 and s.isdigit():
        if s.startswith(("6", "9")):
            return f"{s}.SH"
        if s.startswith(("8", "4", "92")):
            return f"{s}.BJ"
        return f"{s}.SZ"
    return s.upper()


def _cls_get_json(url: str, timeout: float = 5.0) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers=_HDR)
    raw = _OPENER.open(req, timeout=timeout).read().decode("utf-8", errors="ignore")
    return json.loads(raw)


def _fetch_cls_plate_list(plate_type: str, way: str = "change", rever: int = 1, page: int = 1) -> List[Dict[str, Any]]:
    url = (
        "https://x-quote.cls.cn/web_quote/plate/plate_list"
        f"?app=CailianpressWeb&os=web&page={page}&rever={rever}&sv=7.7.5&type={plate_type}&way={way}"
    )
    data = _cls_get_json(url, timeout=5.0)
    rows = (data.get("data") or {}).get("plate_data") or []
    out: List[Dict[str, Any]] = []
    for it in rows:
        fs = it.get("first_stock") or {}
        lead_code = _to_ts_code(fs.get("secu_code") or "") if fs.get("secu_code") else ""
        out.append(
            {
                "plate_code": str(it.get("secu_code") or ""),
                "name": str(it.get("secu_name") or "").strip(),
                "plate_type": plate_type,
                "pct_chg": round(float(it.get("change") or 0.0) * 100.0, 2),
                "main_net_yi": round(float(it.get("main_fund_diff") or 0.0) / 1e8, 2),
                "up_cnt": int(it.get("limit_up") or 0),
                "down_cnt": int(it.get("limit_down") or 0),
                "zt_cnt": int(it.get("limit_up_num") or 0),
                "dt_cnt": int(it.get("limit_down_num") or 0),
                "trade_status": str(it.get("trade_status") or ""),
                "lead_stock": {
                    "ts_code": lead_code,
                    "name": str(fs.get("secu_name") or "").replace(" ", ""),
                    "pct_chg": round(float(fs.get("change") or 0.0) * 100.0, 2) if fs.get("change") is not None else None,
                    "price": round(float(fs.get("last_px") or 0.0), 2) if fs.get("last_px") else None,
                }
                if lead_code
                else None,
            }
        )
    return out


def _fetch_cls_plate_directory() -> List[Dict[str, Any]]:
    """Fetch a broad directory of CLS concept & industry plate codes (cached 120s) for name -> cls_code lookup."""
    now = time.time()
    with _PLATE_DIR_LOCK:
        if _PLATE_DIR_CACHE[1] and (now - _PLATE_DIR_CACHE[0]) < _PLATE_DIR_TTL_SEC:
            return _PLATE_DIR_CACHE[1]

    tasks = [
        ("concept", "change", 1, 1),
        ("concept", "change", 1, 2),
        ("concept", "change", 1, 3),
        ("concept", "change", 0, 1),
        ("concept", "main_fund_diff", 1, 1),
        ("industry", "change", 1, 1),
        ("industry", "change", 1, 2),
        ("industry", "change", 0, 1),
    ]
    seen: Dict[str, Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(_fetch_cls_plate_list, t, w, r, p) for (t, w, r, p) in tasks]
        for fut in futs:
            try:
                for it in fut.result() or []:
                    if it["plate_code"] and it["plate_code"] not in seen:
                        seen[it["plate_code"]] = it
            except Exception:
                continue

    items = list(seen.values())
    if items:
        with _PLATE_DIR_LOCK:
            globals()["_PLATE_DIR_CACHE"] = (now, items)
    return items


def _fetch_cls_plate_stocks(plate_code: str) -> List[Dict[str, Any]]:
    url = (
        "https://x-quote.cls.cn/web_quote/plate/stocks"
        f"?app=CailianpressWeb&os=web&rever=1&secu_code={urllib.parse.quote(plate_code)}&sv=7.7.5&way=change"
    )
    data = _cls_get_json(url, timeout=5.0)
    raw_stocks = (data.get("data") or {}).get("stocks") or []
    out: List[Dict[str, Any]] = []
    for s in raw_stocks:
        tc = _to_ts_code(s.get("secu_code") or "")
        if not tc:
            continue
        out.append(
            {
                "ts_code": tc,
                "name": str(s.get("secu_name") or tc).replace(" ", ""),
                "assoc_desc": str(s.get("assoc_desc") or "").strip(),
                "is_core": bool(int(s.get("is_core") or 0) == 1),
                "weight": int(s.get("weight") or 0),
                "pct_chg": round(float(s.get("change") or 0.0) * 100.0, 2) if s.get("change") is not None else None,
                "price": round(float(s.get("last_px") or 0.0), 2) if s.get("last_px") else None,
                "circ_mv_yi": round(float(s.get("cmc") or 0.0) / 1e8, 1) if s.get("cmc") else None,
                "fundflow_wan": round(float(s.get("fundflow") or 0.0) / 1e4, 1) if s.get("fundflow") is not None else None,
            }
        )
    return out


def fetch_live_sector_rankings(
    conn: Optional[sqlite3.Connection] = None,
    limit: int = 15,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Full-market real-time surging/inflow/declining sector & concept leaderboards (CLS live, SQLite fallback).
    """
    now = time.time()
    if not force:
        with _SECTOR_CACHE_LOCK:
            if _SECTOR_CACHE[1] and (now - _SECTOR_CACHE[0]) < _SECTOR_TTL_SEC:
                cached = dict(_SECTOR_CACHE[1])
                for k in ("concept_gainers", "concept_inflow", "concept_losers", "industry_gainers", "industry_inflow", "industry_losers"):
                    cached[k] = (cached.get(k) or [])[:limit]
                return cached

    t0 = time.time()
    result: Dict[str, Any] = {
        "source": "cls_live",
        "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "concept_gainers": [],
        "concept_inflow": [],
        "concept_losers": [],
        "industry_gainers": [],
        "industry_inflow": [],
        "industry_losers": [],
    }

    fetch_specs = {
        "concept_gainers": ("concept", "change", 1),
        "concept_inflow": ("concept", "main_fund_diff", 1),
        "concept_losers": ("concept", "change", 0),
        "industry_gainers": ("industry", "change", 1),
        "industry_inflow": ("industry", "main_fund_diff", 1),
        "industry_losers": ("industry", "change", 0),
    }

    ok_any = False
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {k: ex.submit(_fetch_cls_plate_list, pt, w, rv, 1) for k, (pt, w, rv) in fetch_specs.items()}
        for k, fut in futs.items():
            try:
                arr = fut.result() or []
                if arr:
                    ok_any = True
                result[k] = arr
            except Exception:
                result[k] = []

    # Fallback to local SQLite moneyflow_ind_daily if network unavailable
    if not ok_any and conn is not None:
        result["source"] = "sqlite_fallback"
        r_dt = conn.execute("SELECT MAX(trade_date) FROM moneyflow_ind_daily").fetchone()
        latest_d = r_dt[0] if (r_dt and r_dt[0]) else ""
        if latest_d:
            result["trade_date"] = latest_d
            for ct, g_key, i_key, l_key in [
                ("概念", "concept_gainers", "concept_inflow", "concept_losers"),
                ("行业", "industry_gainers", "industry_inflow", "industry_losers"),
            ]:
                rows = [
                    {
                        "plate_code": r["ts_code"],
                        "name": r["name"],
                        "plate_type": "concept" if ct == "概念" else "industry",
                        "pct_chg": round(float(r["pct_chg"] or 0.0), 2),
                        "main_net_yi": round(float(r["net_amount"] or 0.0) / 1e8, 2),
                        "up_cnt": 0,
                        "down_cnt": 0,
                        "zt_cnt": 0,
                        "dt_cnt": 0,
                        "lead_stock": {"ts_code": "", "name": r["lead_stock"], "pct_chg": None} if r["lead_stock"] else None,
                    }
                    for r in conn.execute(
                        "SELECT ts_code, name, pct_chg, net_amount, lead_stock FROM moneyflow_ind_daily WHERE trade_date=? AND content_type=?",
                        (latest_d, ct),
                    ).fetchall()
                ]
                result[g_key] = sorted(rows, key=lambda x: -x["pct_chg"])
                result[i_key] = sorted(rows, key=lambda x: -x["main_net_yi"])
                result[l_key] = sorted(rows, key=lambda x: x["pct_chg"])

    result["elapsed_ms"] = round((time.time() - t0) * 1000, 1)
    if ok_any:
        with _SECTOR_CACHE_LOCK:
            globals()["_SECTOR_CACHE"] = (now, result)

    trimmed = dict(result)
    for k in fetch_specs:
        trimmed[k] = (result.get(k) or [])[:limit]
    return trimmed


def _resolve_target_date(conn: sqlite3.Connection, trade_date: Optional[str]) -> Tuple[str, bool]:
    sess = get_market_session_info(conn)
    if trade_date:
        td = trade_date.strip()
        is_live = bool(sess.get("today_active") and td == sess["today"] and sess.get("should_use_live"))
        return td, is_live
    if sess.get("today_active"):
        return sess["today"], bool(sess.get("should_use_live"))
    r = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
    return (r[0] if (r and r[0]) else sess["today"]), False


def _find_matching_local_members(
    conn: sqlite3.Connection,
    name: str,
    recent_dates: List[str],
) -> Tuple[List[str], Dict[str, str], str]:
    """
    Match a sector/concept/industry name against local DB (`stock_concept_index`, `stock_basic.industry`,
    `limit_up_records.reason/kpl_theme`, `kpl_stock_logic`).
    Returns `(ts_codes, logic_desc_map, matched_source)`.
    """
    kw = name.strip()
    codes: List[str] = []
    seen = set()
    logic_map: Dict[str, str] = {}
    matched_source = "local"

    def _add(tc: str, desc: str = ""):
        if tc and tc not in seen:
            seen.add(tc)
            codes.append(tc)
        if tc and desc and tc not in logic_map:
            logic_map[tc] = desc

    # 1. Exact industry match
    ind_rows = conn.execute(
        "SELECT ts_code FROM stock_basic WHERE industry = ? AND is_st = 0",
        (kw,),
    ).fetchall()
    if ind_rows:
        matched_source = "local_industry"
        for r in ind_rows:
            _add(r["ts_code"])

    # 2. Exact concept match in stock_concept_index
    sci_rows = conn.execute(
        "SELECT ts_code FROM stock_concept_index WHERE concept_name = ?",
        (kw,),
    ).fetchall()
    if sci_rows:
        matched_source = "local_concept" if not ind_rows else "local_industry+concept"
        for r in sci_rows:
            _add(r["ts_code"])

    # 3. KPL stock logic exact/like match (brings rich business logic description!)
    if recent_dates:
        d_ph = ",".join("?" for _ in recent_dates)
        for r in conn.execute(
            f"""
            SELECT ts_code, logic_desc, concept_name
            FROM kpl_stock_logic
            WHERE trade_date IN ({d_ph}) AND (concept_name = ? OR concept_name LIKE ?)
            ORDER BY trade_date DESC
            """,
            [*recent_dates, kw, f"%{kw}%"],
        ).fetchall():
            _add(r["ts_code"], str(r["logic_desc"] or "").strip())

    # 4. Fallback fuzzy match if < 3 exact matches
    if len(codes) < 3:
        for r in conn.execute(
            "SELECT DISTINCT ts_code FROM stock_concept_index WHERE concept_name LIKE ? LIMIT 120",
            (f"%{kw}%",),
        ).fetchall():
            _add(r["ts_code"])
        for r in conn.execute(
            "SELECT ts_code FROM stock_basic WHERE (industry LIKE ? OR concepts LIKE ?) AND is_st = 0 LIMIT 120",
            (f"%{kw}%", f"%{kw}%"),
        ).fetchall():
            _add(r["ts_code"])
        if recent_dates:
            d_ph = ",".join("?" for _ in recent_dates)
            for r in conn.execute(
                f"""
                SELECT DISTINCT ts_code FROM limit_up_records
                WHERE trade_date IN ({d_ph}) AND is_st = 0 AND (reason LIKE ? OR kpl_theme LIKE ? OR industry LIKE ?)
                """,
                [*recent_dates, f"%{kw}%", f"%{kw}%", f"%{kw}%"],
            ).fetchall():
                _add(r["ts_code"])

    return codes, logic_map, matched_source


def get_sector_anatomy(
    conn: sqlite3.Connection,
    name: str,
    plate_code: Optional[str] = None,
    trade_date: Optional[str] = None,
    live: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Deep structural anatomy of a sector/concept:
      - Member list with real-time/EOD quotes, circ_mv, amount, ZT/broken status, business logic (`assoc_desc`)
      - Automatic ecological role stratification (space dragon / 20cm pioneer / capacity midcap / first board / stealth pullback / laggards)
      - Internal relationships: lead-lag anchor edges (`stock_anchor_links`), cross-concept bridge stocks, and lianban echelon gaps
    """
    t0 = time.time()
    kw = (name or "").strip()
    td, auto_live = _resolve_target_date(conn, trade_date)
    use_live = auto_live if live is None else bool(live)
    recent_5d = _get_trading_dates_up_to(conn, td, limit=5)

    # 1. Try CLS live plate matching to get authoritative constituents + assoc_desc + is_core + fundflow
    cls_plate: Optional[Dict[str, Any]] = None
    cls_stocks: List[Dict[str, Any]] = []
    target_code = (plate_code or "").strip()
    if not target_code and kw:
        try:
            directory = _fetch_cls_plate_directory()
            exact = [p for p in directory if p["name"] == kw]
            if exact:
                cls_plate = exact[0]
            else:
                partial = [p for p in directory if kw in p["name"] or p["name"] in kw]
                if partial:
                    partial.sort(key=lambda x: (abs(len(x["name"]) - len(kw)), -x["pct_chg"]))
                    cls_plate = partial[0]
            if cls_plate:
                target_code = cls_plate["plate_code"]
        except Exception:
            pass

    if target_code:
        try:
            cls_stocks = _fetch_cls_plate_stocks(target_code)
        except Exception:
            cls_stocks = []

    cls_map = {s["ts_code"]: s for s in cls_stocks}
    local_codes, kpl_logic_map, local_src = _find_matching_local_members(conn, kw or (cls_plate["name"] if cls_plate else ""), recent_5d)

    # Merge codes: CLS stocks first (up to 80), then local members (up to total 120)
    merged_codes: List[str] = []
    seen_c = set()
    for tc in [s["ts_code"] for s in cls_stocks] + local_codes:
        if tc and tc not in seen_c:
            seen_c.add(tc)
            merged_codes.append(tc)
        if len(merged_codes) >= 120:
            break

    if not merged_codes:
        return {
            "query": kw,
            "plate_code": target_code,
            "trade_date": td,
            "is_live": use_live,
            "member_count": 0,
            "message": f"未找到与「{kw}」匹配的行业/概念成分股",
        }

    c_ph = ",".join("?" for _ in merged_codes)
    sb_map = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"SELECT ts_code, name, industry, board, circ_mv, is_st, concepts FROM stock_basic WHERE ts_code IN ({c_ph})",
            merged_codes,
        ).fetchall()
    }
    # Filter out ST & BSE from clean short-term analysis unless explicitly matched
    clean_codes = [c for c in merged_codes if not (sb_map.get(c, {}).get("is_st") == 1)]
    if not clean_codes:
        clean_codes = merged_codes
    c_ph = ",".join("?" for _ in clean_codes)

    # Fetch EOD bars for td (or latest available <= td)
    bar_map: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date, open, high, low, close, pre_close, pct_chg, vol, amount
        FROM daily_bars
        WHERE trade_date = ? AND ts_code IN ({c_ph})
        """,
        [td, *clean_codes],
    ).fetchall():
        bar_map[r["ts_code"]] = dict(r)

    # Fetch ZT & Broken for td and recent 5d ZT count
    zt_today: Dict[str, Dict[str, Any]] = {}
    zt_5d_cnt: Dict[str, int] = defaultdict(int)
    zt_5d_maxlb: Dict[str, int] = defaultdict(int)
    if recent_5d:
        d5_ph = ",".join("?" for _ in recent_5d)
        for r in conn.execute(
            f"""
            SELECT ts_code, trade_date, lianban_days, first_seal_time, seal_style, seal_amount, reason
            FROM limit_up_records
            WHERE trade_date IN ({d5_ph}) AND ts_code IN ({c_ph}) AND is_st = 0
            """,
            [*recent_5d, *clean_codes],
        ).fetchall():
            zt_5d_cnt[r["ts_code"]] += 1
            zt_5d_maxlb[r["ts_code"]] = max(zt_5d_maxlb[r["ts_code"]], int(r["lianban_days"] or 1))
            if r["trade_date"] == td:
                zt_today[r["ts_code"]] = dict(r)

    zb_today: Dict[str, Dict[str, Any]] = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"SELECT ts_code, open_times, pct_chg, first_seal_time FROM broken_board_records WHERE trade_date=? AND ts_code IN ({c_ph})",
            [td, *clean_codes],
        ).fetchall()
    }

    # Fetch live Tencent quotes + live ZT ladder when live
    live_qmap: Dict[str, Dict[str, Any]] = {}
    if use_live or not bar_map:
        try:
            qres = fetch_tencent_batch(clean_codes[:100])
            live_qmap = {q["ts_code"]: q for q in (qres.get("quotes") or [])}
        except Exception:
            live_qmap = {}
    if use_live and not zt_today:
        try:
            lzt = fetch_live_zt_ladder(conn, include_st=False)
            for it in (lzt.get("items") or []):
                if it["ts_code"] in seen_c:
                    zt_today[it["ts_code"]] = {
                        "ts_code": it["ts_code"],
                        "lianban_days": it.get("lianban_days") or 1,
                        "first_seal_time": it.get("first_seal_time") or "",
                        "seal_style": it.get("seal_style") or "",
                        "seal_amount": it.get("seal_amount"),
                        "reason": it.get("reason") or "",
                    }
            for it in (lzt.get("broken_items") or []):
                if it["ts_code"] in seen_c:
                    zb_today[it["ts_code"]] = {
                        "ts_code": it["ts_code"],
                        "open_times": it.get("open_times") or 1,
                        "pct_chg": it.get("pct_chg"),
                        "first_seal_time": it.get("first_seal_time") or "",
                    }
        except Exception:
            pass

    # Moneyflow for td (`moneyflow_daily.net_amount` is already in 万元)
    mf_map: Dict[str, float] = {
        r["ts_code"]: round(float(r["net_amount"] or 0.0), 1)
        for r in conn.execute(
            f"SELECT ts_code, net_amount FROM moneyflow_daily WHERE trade_date=? AND ts_code IN ({c_ph})",
            [td, *clean_codes],
        ).fetchall()
    }

    # Active Special / Normal stealth pullback hits on td
    pullback_map: Dict[str, str] = {}
    for r in conn.execute(
        f"""
        SELECT ts_code, pool_type, pattern_grade, pattern_score, meta_json
        FROM special_pool_entries
        WHERE latest_special_date = ? AND pool_type IN ('special', 'normal') AND status = 'active' AND ts_code IN ({c_ph})
        """,
        [td, *clean_codes],
    ).fetchall():
        meta = {}
        try:
            meta = json.loads(r["meta_json"] or "{}")
        except Exception:
            pass
        kind_s = "Special" if r["pool_type"] == "special" else f"Normal-{meta.get('subtype_code', '')}"
        pullback_map[r["ts_code"]] = f"{kind_s}({r['pattern_grade']}级/{r['pattern_score']}分)"

    # All concepts per member (to discover cross-theme bridge stocks!)
    other_concepts: Dict[str, List[str]] = defaultdict(list)
    for r in conn.execute(
        f"SELECT ts_code, concept_name FROM stock_concept_index WHERE ts_code IN ({c_ph})",
        clean_codes,
    ).fetchall():
        cn = str(r["concept_name"] or "").strip()
        if cn and cn != kw and not is_noise_concept(cn) and cn not in other_concepts[r["ts_code"]]:
            other_concepts[r["ts_code"]].append(cn)

    # Assemble rich member profiles
    members: List[Dict[str, Any]] = []
    for tc in clean_codes:
        sb = sb_map.get(tc, {})
        cs = cls_map.get(tc, {})
        lq = live_qmap.get(tc, {})
        b = bar_map.get(tc, {})
        zt = zt_today.get(tc)
        zb = zb_today.get(tc)

        board = str(sb.get("board") or ("chinext" if tc.startswith("30") else ("star" if tc.startswith("68") else "main")))
        is_20 = board in ("chinext", "star")
        price = lq.get("price") or (b.get("close") if b else None) or cs.get("price")
        pct = lq.get("pct_chg") if lq.get("pct_chg") is not None else (b.get("pct_chg") if b else cs.get("pct_chg"))
        hi = lq.get("high") or (b.get("high") if b else None)
        pc = lq.get("pre_close") or (b.get("pre_close") if b else None)
        hi_pct = round((float(hi) / float(pc) - 1.0) * 100.0, 2) if (hi and pc and pc > 0) else pct
        amt_yi = (
            round(float(lq.get("amount_wan") or 0.0) / 1e4, 2)
            if lq.get("amount_wan")
            else (round(float(b.get("amount") or 0.0) / 1e8, 2) if b.get("amount") else None)
        )
        circ_mv = cs.get("circ_mv_yi") or (round(float(sb["circ_mv"]), 1) if sb.get("circ_mv") else None)
        mf_wan = cs.get("fundflow_wan") if cs.get("fundflow_wan") is not None else mf_map.get(tc)
        lb = int(zt.get("lianban_days") or 1) if zt else 0
        is_zt = bool(zt or (lq.get("is_limit_up")))
        is_zb = bool(zb and not is_zt)
        is_dt = bool(lq.get("is_limit_down") or (pct is not None and pct <= (-19.5 if is_20 else -9.6)))
        pb_tag = pullback_map.get(tc, "")

        # Determine primary ecological role
        role = "follow"
        role_label = "普通成员"
        if is_zt and lb >= 2:
            role, role_label = "space_dragon", f"👑 空间{lb}板龙"
        elif is_20 and ((pct is not None and pct >= 7.0) or (hi_pct is not None and hi_pct >= 12.0) or is_zt):
            role, role_label = "pioneer_20cm", "⚡ 20cm弹性先锋"
        elif is_zt:
            role, role_label = "first_board", "🔥 首板先锋"
        elif is_zb or is_dt or (pct is not None and pct <= -4.5):
            role, role_label = "laggard_risk", ("💀 炸板分歧" if is_zb else "🩸 掉队/大跌警示")
        elif pb_tag and not is_20:
            role, role_label = "stealth_pullback", f"🌱 缩量潜伏({pb_tag})"
        elif (circ_mv or 0) >= 100.0 and ((amt_yi or 0) >= 8.0 or (pct is not None and pct >= 2.0)):
            role, role_label = "core_midcap", "🏛️ 容量中军"
        elif hi_pct is not None and ((not is_20 and hi_pct >= 7.5) or (is_20 and hi_pct >= 10.0)):
            role, role_label = "surge_tester", "🚀 冲高试盘"

        desc = cs.get("assoc_desc") or kpl_logic_map.get(tc) or (zt.get("reason") if zt else "") or ""
        members.append(
            {
                "ts_code": tc,
                "name": sb.get("name") or cs.get("name") or lq.get("name") or tc,
                "board": board,
                "is_20cm": is_20,
                "industry": sb.get("industry") or "",
                "is_core": bool(cs.get("is_core")),
                "price": round(float(price), 2) if price else None,
                "pct_chg": round(float(pct), 2) if pct is not None else None,
                "high_pct": round(float(hi_pct), 2) if hi_pct is not None else None,
                "amount_yi": amt_yi,
                "circ_mv_yi": circ_mv,
                "main_net_wan": mf_wan,
                "is_zt": is_zt,
                "lianban_days": lb,
                "first_seal_hhmm": ((zt.get("first_seal_time") or "").split(" ")[-1][:5]) if zt else "",
                "is_broken": is_zb,
                "zt_5d_cnt": int(zt_5d_cnt.get(tc, 0)),
                "max_lb_5d": int(zt_5d_maxlb.get(tc, 0)),
                "pullback_signal": pb_tag,
                "role": role,
                "role_label": role_label,
                "logic_desc": desc[:140],
                "cross_concepts": other_concepts.get(tc, [])[:4],
            }
        )

    members.sort(key=lambda x: (-(1 if x["is_zt"] else 0), -x["lianban_days"], -(x["pct_chg"] if x["pct_chg"] is not None else -99.0)))

    # 2. Internal Stock-to-Stock Relationships
    # (a) Lead-Lag / Correlation edges inside the sector from `stock_anchor_links`
    name_map = {m["ts_code"]: m["name"] for m in members}
    lead_lag_edges: List[Dict[str, Any]] = []
    seen_pairs = set()
    for r in conn.execute(
        f"""
        SELECT ts_code, anchor_code, base_score, daily_corr, leadlag_score, lead_mins, shared_tags_json
        FROM stock_anchor_links
        WHERE ts_code IN ({c_ph}) AND anchor_code IN ({c_ph})
        ORDER BY base_score DESC
        LIMIT 30
        """,
        [*clean_codes, *clean_codes],
    ).fetchall():
        pair = tuple(sorted([r["ts_code"], r["anchor_code"]]))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        lm = int(r["lead_mins"] or 0)
        # Positive lead_mins means anchor leads ts_code
        leader_c = r["anchor_code"] if lm >= 0 else r["ts_code"]
        follower_c = r["ts_code"] if lm >= 0 else r["anchor_code"]
        shared = []
        try:
            shared = json.loads(r["shared_tags_json"] or "[]")
        except Exception:
            pass
        lead_lag_edges.append(
            {
                "leader_code": leader_c,
                "leader_name": name_map.get(leader_c, leader_c),
                "follower_code": follower_c,
                "follower_name": name_map.get(follower_c, follower_c),
                "lead_mins": abs(lm),
                "daily_corr": round(float(r["daily_corr"] or 0.0), 2),
                "link_score": round(float(r["base_score"] or 0.0), 1),
                "shared_tags": shared[:3],
                "relation_text": (
                    f"{name_map.get(leader_c, leader_c)} 领先 {name_map.get(follower_c, follower_c)} 约{abs(lm)}分钟 (相关度{float(r['daily_corr'] or 0):.2f})"
                    if abs(lm) >= 1
                    else f"{name_map.get(leader_c, leader_c)} ↔ {name_map.get(follower_c, follower_c)} 强联动 (相关度{float(r['daily_corr'] or 0):.2f})"
                ),
            }
        )

    # (b) Cross-theme resonance (which OTHER hot concepts overlap most with this sector's strong movers)
    strong_members = [m for m in members if (m["pct_chg"] or -99) >= 3.0 or m["is_zt"] or m["pullback_signal"]]
    co_concept_stocks: Dict[str, List[str]] = defaultdict(list)
    for m in strong_members:
        for cn in m["cross_concepts"]:
            co_concept_stocks[cn].append(m["name"])
    cross_bridges = [
        {"concept": cn, "overlap_count": len(nms), "stocks": nms[:5]}
        for cn, nms in sorted(co_concept_stocks.items(), key=lambda kv: -len(kv[1]))[:6]
        if len(nms) >= 2
    ]

    # (c) Lianban echelon summary
    lb_groups: Dict[int, List[str]] = defaultdict(list)
    for m in members:
        if m["is_zt"]:
            lb_groups[max(1, m["lianban_days"])].append(f"{m['name']}({'20cm' if m['is_20cm'] else str(max(1, m['lianban_days']))+'板'})")
    echelon = [{"board": b, "stocks": lb_groups[b]} for b in sorted(lb_groups.keys(), reverse=True)]

    # Summary stats
    valid_pcts = [m["pct_chg"] for m in members if m["pct_chg"] is not None]
    up_n = sum(1 for p in valid_pcts if p > 0)
    dn_n = sum(1 for p in valid_pcts if p < 0)
    zt_n = sum(1 for m in members if m["is_zt"])
    zb_n = sum(1 for m in members if m["is_broken"])
    surge_n = sum(1 for m in members if not m["is_zt"] and m["high_pct"] is not None and ((not m["is_20cm"] and m["high_pct"] >= 9.0) or (m["is_20cm"] and m["high_pct"] >= 17.0)))
    tot_amt = round(sum(m["amount_yi"] or 0.0 for m in members), 1)
    avg_pct = round(sum(valid_pcts) / len(valid_pcts), 2) if valid_pcts else 0.0

    roles_grouped = {
        "space_dragons": [m for m in members if m["role"] == "space_dragon"][:6],
        "pioneers_20cm": [m for m in members if m["role"] == "pioneer_20cm"][:8],
        "core_midcaps": sorted([m for m in members if (m["circ_mv_yi"] or 0) >= 100.0], key=lambda x: -(x["amount_yi"] or 0))[:6],
        "first_boards": [m for m in members if m["role"] == "first_board"][:10],
        "surge_testers": [m for m in members if m["role"] == "surge_tester"][:8],
        "stealth_pullbacks": [m for m in members if m["pullback_signal"]][:10],
        "laggards_risk": [m for m in members if m["role"] == "laggard_risk"][:8],
    }

    return {
        "query": kw,
        "resolved_name": cls_plate["name"] if cls_plate else kw,
        "plate_code": target_code,
        "source": "cls+local" if cls_stocks else local_src,
        "trade_date": td,
        "is_live": use_live,
        "summary": {
            "member_count": len(members),
            "avg_pct": avg_pct,
            "plate_pct_chg": cls_plate["pct_chg"] if cls_plate else avg_pct,
            "plate_main_net_yi": cls_plate["main_net_yi"] if cls_plate else None,
            "up_count": up_n,
            "down_count": dn_n,
            "zt_count": zt_n,
            "broken_count": zb_n,
            "surge_pulse_count": surge_n,
            "pullback_count": len(roles_grouped["stealth_pullbacks"]),
            "total_amount_yi": tot_amt,
        },
        "roles": roles_grouped,
        "relationships": {
            "echelon": echelon,
            "lead_lag_links": lead_lag_edges[:12],
            "cross_theme_bridges": cross_bridges,
        },
        "top_members": members[:25],
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }


def get_concept_5d_evolution(
    conn: sqlite3.Connection,
    name: str,
    days: int = 5,
    trade_date: Optional[str] = None,
    live: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Track a concept/sector's 5-day (configurable 3..10d) ladder & lifecycle evolution:
      - Daily counts of ZT (10cm / 20cm), broken boards, >=9%/17% unsealed surges, max lianban
      - Stock-by-stock multi-day trajectory (who promoted, who broke, who took over leadership)
      - Automated lifecycle diagnosis (ignition / breakout / climax / divergence / ebb)
    """
    t0 = time.time()
    kw = (name or "").strip()
    days = max(3, min(10, int(days)))
    td, auto_live = _resolve_target_date(conn, trade_date)
    use_live = auto_live if live is None else bool(live)

    win_dates = _get_trading_dates_up_to(conn, td, limit=days)
    if td not in win_dates:
        win_dates = (win_dates + [td])[-days:]

    # Collect universe of member stocks for this concept/industry (CLS + local)
    codes, _, src = _find_matching_local_members(conn, kw, win_dates)
    try:
        directory = _fetch_cls_plate_directory()
        hit = next((p for p in directory if p["name"] == kw), None) or next((p for p in directory if kw in p["name"]), None)
        if hit:
            for cs in _fetch_cls_plate_stocks(hit["plate_code"]):
                if cs["ts_code"] not in codes:
                    codes.append(cs["ts_code"])
    except Exception:
        pass

    if not codes:
        return {"query": kw, "trade_date": td, "days": days, "timeline": [], "stock_tracks": [], "message": f"未找到与「{kw}」相关的成分股"}

    c_ph = ",".join("?" for _ in codes)
    d_ph = ",".join("?" for _ in win_dates)

    sb_map = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"SELECT ts_code, name, board, industry, circ_mv, is_st FROM stock_basic WHERE ts_code IN ({c_ph})",
            codes,
        ).fetchall()
    }
    clean_codes = [c for c in codes if not (sb_map.get(c, {}).get("is_st") == 1) and sb_map.get(c, {}).get("board") != "bse"]
    if not clean_codes:
        clean_codes = codes
    c_ph = ",".join("?" for _ in clean_codes)

    zt_by_day: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    zt_lookup: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in conn.execute(
        f"""
        SELECT trade_date, ts_code, COALESCE(NULLIF(name,''), ts_code) AS name,
               lianban_days, first_seal_time, seal_style, board_type, pct_chg, turnover_amount
        FROM limit_up_records
        WHERE trade_date IN ({d_ph}) AND ts_code IN ({c_ph}) AND is_st = 0
        ORDER BY lianban_days DESC, first_seal_time ASC
        """,
        [*win_dates, *clean_codes],
    ).fetchall():
        d = dict(r)
        zt_by_day[r["trade_date"]].append(d)
        zt_lookup[(r["trade_date"], r["ts_code"])] = d

    zb_by_day: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    zb_lookup: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in conn.execute(
        f"""
        SELECT trade_date, ts_code, COALESCE(NULLIF(name,''), ts_code) AS name, pct_chg, open_times, board_type
        FROM broken_board_records
        WHERE trade_date IN ({d_ph}) AND ts_code IN ({c_ph})
        """,
        [*win_dates, *clean_codes],
    ).fetchall():
        d = dict(r)
        zb_by_day[r["trade_date"]].append(d)
        zb_lookup[(r["trade_date"], r["ts_code"])] = d

    bars_lookup: Dict[Tuple[str, str], Dict[str, Any]] = {}
    surge_by_day: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in conn.execute(
        f"""
        SELECT trade_date, ts_code, open, high, low, close, pre_close, pct_chg, amount
        FROM daily_bars
        WHERE trade_date IN ({d_ph}) AND ts_code IN ({c_ph})
        """,
        [*win_dates, *clean_codes],
    ).fetchall():
        d = dict(r)
        bars_lookup[(r["trade_date"], r["ts_code"])] = d
        bt = str(sb_map.get(r["ts_code"], {}).get("board") or "main")
        pc = float(r["pre_close"] or 0.0)
        if pc > 0 and (r["trade_date"], r["ts_code"]) not in zt_lookup and (r["trade_date"], r["ts_code"]) not in zb_lookup:
            hi_p = (float(r["high"] or 0.0) / pc - 1.0) * 100.0
            if (bt == "main" and hi_p >= 9.0) or (bt in ("chinext", "star") and hi_p >= 17.0):
                surge_by_day[r["trade_date"]].append(
                    {
                        "ts_code": r["ts_code"],
                        "name": sb_map.get(r["ts_code"], {}).get("name") or r["ts_code"],
                        "board_type": bt,
                        "high_pct": round(hi_p, 2),
                        "pct_chg": round(float(r["pct_chg"] or 0.0), 2),
                    }
                )

    # Overlay live quotes on last day `td` if live and DB lacks today's ZT/bars
    if use_live and td in win_dates and not zt_by_day.get(td):
        try:
            lzt = fetch_live_zt_ladder(conn, include_st=False)
            cset = set(clean_codes)
            for it in (lzt.get("items") or []):
                if it["ts_code"] in cset:
                    rec = {
                        "trade_date": td,
                        "ts_code": it["ts_code"],
                        "name": it.get("name") or it["ts_code"],
                        "lianban_days": it.get("lianban_days") or 1,
                        "first_seal_time": it.get("first_seal_time") or "",
                        "seal_style": it.get("seal_style") or "",
                        "board_type": it.get("board_type") or "main",
                        "pct_chg": it.get("pct_chg"),
                    }
                    zt_by_day[td].append(rec)
                    zt_lookup[(td, it["ts_code"])] = rec
            for it in (lzt.get("broken_items") or []):
                if it["ts_code"] in cset:
                    rec = {
                        "trade_date": td,
                        "ts_code": it["ts_code"],
                        "name": it.get("name") or it["ts_code"],
                        "pct_chg": it.get("pct_chg"),
                        "open_times": it.get("open_times") or 1,
                        "board_type": it.get("board_type") or "main",
                    }
                    zb_by_day[td].append(rec)
                    zb_lookup[(td, it["ts_code"])] = rec
            qres = fetch_tencent_batch(clean_codes[:100])
            for q in (qres.get("quotes") or []):
                tc = q["ts_code"]
                bars_lookup[(td, tc)] = {
                    "trade_date": td,
                    "ts_code": tc,
                    "close": q.get("price"),
                    "high": q.get("high"),
                    "pre_close": q.get("pre_close"),
                    "pct_chg": q.get("pct_chg"),
                    "amount": (q.get("amount_wan") or 0.0) * 1e4,
                }
                bt = str(sb_map.get(tc, {}).get("board") or "main")
                pc = float(q.get("pre_close") or 0.0)
                if pc > 0 and (td, tc) not in zt_lookup and (td, tc) not in zb_lookup:
                    hi_p = (float(q.get("high") or 0.0) / pc - 1.0) * 100.0
                    if (bt == "main" and hi_p >= 9.0) or (bt in ("chinext", "star") and hi_p >= 17.0):
                        surge_by_day[td].append(
                            {
                                "ts_code": tc,
                                "name": q.get("name") or tc,
                                "board_type": bt,
                                "high_pct": round(hi_p, 2),
                                "pct_chg": round(float(q.get("pct_chg") or 0.0), 2),
                            }
                        )
        except Exception:
            pass

    # Build daily timeline & collect active stock universe
    timeline: List[Dict[str, Any]] = []
    active_stocks: Dict[str, int] = defaultdict(int)
    for d in win_dates:
        zts = zt_by_day.get(d, [])
        zbs = zb_by_day.get(d, [])
        sgs = surge_by_day.get(d, [])
        for x in zts:
            active_stocks[x["ts_code"]] += 3 + int(x.get("lianban_days") or 1)
        for x in zbs:
            active_stocks[x["ts_code"]] += 2
        for x in sgs:
            active_stocks[x["ts_code"]] += 2

        zt_20 = [x for x in zts if x.get("board_type") in ("chinext", "star")]
        zt_10 = [x for x in zts if x.get("board_type") not in ("chinext", "star")]
        max_lb = max([int(x.get("lianban_days") or 1) for x in zts], default=0)
        tot_amt = round(sum(float(bars_lookup.get((d, tc), {}).get("amount") or 0.0) for tc in clean_codes) / 1e8, 1)

        timeline.append(
            {
                "trade_date": d,
                "zt_cnt": len(zts),
                "zt_10cm_cnt": len(zt_10),
                "zt_20cm_cnt": len(zt_20),
                "broken_cnt": len(zbs),
                "surge_cnt": len(sgs),
                "pulse_total": len(zts) + len(zbs) + len(sgs),
                "max_lb": max_lb,
                "sector_amount_yi": tot_amt,
                "zt_stocks": [
                    {
                        "ts_code": x["ts_code"],
                        "name": x["name"],
                        "lb": int(x.get("lianban_days") or 1),
                        "is_20cm": x.get("board_type") in ("chinext", "star"),
                        "seal_time": (x.get("first_seal_time") or "").split(" ")[-1][:5],
                        "seal_style": x.get("seal_style") or "",
                    }
                    for x in zts[:12]
                ],
                "broken_stocks": [
                    {"ts_code": x["ts_code"], "name": x["name"], "pct_chg": round(float(x.get("pct_chg") or 0.0), 2)}
                    for x in zbs[:6]
                ],
                "surge_stocks": sgs[:6],
            }
        )

    # Stock-by-stock trajectory matrix for Top 18 most active stocks in the window
    top_active_codes = [tc for tc, _ in sorted(active_stocks.items(), key=lambda kv: -kv[1])[:18]]
    stock_tracks: List[Dict[str, Any]] = []
    for tc in top_active_codes:
        sb = sb_map.get(tc, {})
        bt = str(sb.get("board") or "main")
        steps: List[Dict[str, Any]] = []
        max_lb_seen = 0
        last_zt_idx = -1
        for idx_d, d in enumerate(win_dates):
            zt = zt_lookup.get((d, tc))
            zb = zb_lookup.get((d, tc))
            b = bars_lookup.get((d, tc))
            pct = round(float(b["pct_chg"]), 2) if (b and b.get("pct_chg") is not None) else None
            if zt:
                lb = int(zt.get("lianban_days") or 1)
                max_lb_seen = max(max_lb_seen, lb)
                last_zt_idx = idx_d
                st = f"{lb}板" + ("(20cm)" if bt in ("chinext", "star") else "")
                kind = "zt"
            elif zb:
                st = f"炸板({pct:+.1f}%)" if pct is not None else "炸板"
                kind = "broken"
            elif b and b.get("pre_close") and float(b["pre_close"]) > 0 and ((float(b.get("high") or 0) / float(b["pre_close"]) - 1.0) * 100.0 >= (17.0 if bt in ("chinext", "star") else 9.0)):
                st = f"冲高试盘({pct:+.1f}%)" if pct is not None else "冲高试盘"
                kind = "surge"
            elif pct is not None:
                st = f"{pct:+.1f}%"
                kind = "up" if pct > 0 else "down"
            else:
                st = "—"
                kind = "none"
            steps.append({"date": d[5:], "state": st, "kind": kind, "pct_chg": pct})

        # Trajectory tag
        last_kind = steps[-1]["kind"] if steps else "none"
        if last_kind == "zt" and max_lb_seen >= 2:
            t_tag = "🔥 在位连板核心"
        elif last_kind == "zt":
            t_tag = "🚀 今日新晋/反包板" if last_zt_idx == len(win_dates) - 1 else "首板"
        elif max_lb_seen >= 2 and last_kind != "zt":
            t_tag = "⚠️ 老高标断板/分歧"
        elif last_kind == "broken":
            t_tag = "💀 今日炸板分歧"
        elif any(s["kind"] == "surge" for s in steps):
            t_tag = "🌱 冲高试盘潜伏"
        else:
            t_tag = "回调观察"

        stock_tracks.append(
            {
                "ts_code": tc,
                "name": sb.get("name") or tc,
                "board": bt,
                "is_20cm": bt in ("chinext", "star"),
                "circ_mv_yi": round(float(sb["circ_mv"]), 1) if sb.get("circ_mv") else None,
                "max_lb": max_lb_seen,
                "track_tag": t_tag,
                "steps": steps,
            }
        )

    # Lifecycle stage diagnosis based on daily zt_cnt & pulse_total curve
    z_seq = [x["zt_cnt"] for x in timeline]
    p_seq = [x["pulse_total"] for x in timeline]
    cur_z = z_seq[-1] if z_seq else 0
    prev_z = z_seq[-2] if len(z_seq) >= 2 else 0
    peak_z = max(z_seq) if z_seq else 0
    cur_p = p_seq[-1] if p_seq else 0
    if peak_z <= 2 and cur_p >= 3:
        stage, stage_tip = "🌱 萌芽试盘期", "尚未爆发涨停潮，但冲高试盘/炸板活跃，重点盯低位缩量先手"
    elif cur_z >= 5 and cur_z == peak_z and prev_z <= 2:
        stage, stage_tip = "🚀 首次爆发日", "板块由冷转热首次批量涨停，次日关注前排晋级与分歧承接"
    elif cur_z >= 6 and cur_z >= prev_z and prev_z >= 4:
        stage, stage_tip = "🔥 连续高潮期", "多日密集涨停，一致性高，防次日高潮转分歧，忌追后排杂毛"
    elif peak_z >= 4 and cur_z < peak_z and cur_z >= 2:
        stage, stage_tip = "⚡ 分歧换手/高低切", "高潮后退热但仍有活口，看老龙是否止跌、新首板/中军是否卡位接力"
    elif peak_z >= 3 and cur_z <= 1:
        stage, stage_tip = "🩸 退潮期", "梯队大幅萎缩，谨慎接飞刀，仅观察老龙地量企稳或新催化反抽"
    else:
        stage, stage_tip = "👀 震荡轮动", "板块零星活跃，结合全市场主线强度判断是否具备持续性"

    return {
        "query": kw,
        "trade_date": td,
        "is_live": use_live,
        "days": len(win_dates),
        "member_universe": len(clean_codes),
        "lifecycle_stage": stage,
        "lifecycle_tip": stage_tip,
        "timeline": timeline,
        "stock_tracks": stock_tracks,
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }


def get_market_pulse_bundle(
    conn: sqlite3.Connection,
    trade_date: Optional[str] = None,
    live: Optional[bool] = None,
    include_patterns: bool = True,
) -> Dict[str, Any]:
    """
    One-call high-density combat snapshot for AI sessions:
      - Market regime + V3.1 water-level traffic light
      - Live/EOD ZT ladder summary & afternoon (>=13:00) new limit-up cut-in list
      - Live full-market sector rankings (concept gainers/inflow/losers + industry gainers)
      - V3.3 Sector Pre-Ignition Radar (stealth surge/broken clustering + Special/Normal pullback counts)
      - Active holding risk cockpit summary
    """
    t0 = time.time()
    td, auto_live = _resolve_target_date(conn, trade_date)
    use_live = auto_live if live is None else bool(live)

    # 1. Regime & water-level light
    regime = {}
    try:
        regime = get_market_regime_state(conn, trade_date=td, is_live=use_live)
    except Exception:
        regime = {}
    water_light = get_point_in_time_market_regime(conn, td, use_live_quotes=use_live)

    # 2. Live/EOD sector rankings
    sectors = fetch_live_sector_rankings(conn, limit=12, force=False)

    # 3. Limit-up ladder & afternoon (>=13:00) new boards
    zt_items: List[Dict[str, Any]] = []
    zb_cnt = 0
    dt_cnt = 0
    if use_live:
        try:
            lzt = fetch_live_zt_ladder(conn, include_st=False)
            zt_items = lzt.get("items") or []
            zb_cnt = len(lzt.get("broken_items") or [])
            dt_cnt = int(lzt.get("dt_count") or 0)
        except Exception:
            zt_items = []
    if not zt_items:
        zt_items = [
            dict(r)
            for r in conn.execute(
                """
                SELECT ts_code, name, lianban_days, industry, reason, first_seal_time, seal_style, board_type, pct_chg
                FROM limit_up_records
                WHERE trade_date = ? AND is_st = 0
                ORDER BY lianban_days DESC, first_seal_time ASC
                """,
                (td,),
            ).fetchall()
        ]
        zb_cnt = conn.execute("SELECT COUNT(*) FROM broken_board_records WHERE trade_date=?", (td,)).fetchone()[0]
        dt_cnt = conn.execute("SELECT COUNT(*) FROM limit_down_records WHERE trade_date=?", (td,)).fetchone()[0]

    high_boards = [
        {
            "ts_code": x["ts_code"],
            "name": x.get("name"),
            "lb": int(x.get("lianban_days") or 1),
            "industry": x.get("industry") or "",
            "reason": (x.get("reason") or "")[:40],
            "seal_time": (x.get("first_seal_time") or "").split(" ")[-1][:5],
        }
        for x in zt_items
        if int(x.get("lianban_days") or 1) >= 2
    ][:15]

    afternoon_boards = [
        {
            "ts_code": x["ts_code"],
            "name": x.get("name"),
            "lb": int(x.get("lianban_days") or 1),
            "industry": x.get("industry") or "",
            "reason": (x.get("reason") or "")[:40],
            "seal_time": (x.get("first_seal_time") or "").split(" ")[-1][:5],
        }
        for x in zt_items
        if ((x.get("first_seal_time") or "").split(" ")[-1][:5]) >= "13:00"
    ][:15]

    # 4. V3.3 Pattern & Sector Ignition summary
    pattern_summary: Dict[str, Any] = {}
    sector_ignition: List[Dict[str, Any]] = []
    if include_patterns:
        scfg = get_special_config(conn)
        ncfg = get_normal_config(conn)
        sp = scan_special_candidates(conn, td, scfg, use_live_quotes=use_live)
        nm = scan_normal_candidates(conn, td, ncfg, use_live_quotes=use_live)
        top3 = get_top3_hot_industries_3d(conn, td)
        combined_matches = (sp.get("matches") or []) + (nm.get("matches") or [])
        sector_ignition = detect_sector_ignition_signals(conn, td, combined_matches, top3_industries=top3, days=3, limit=10)
        sp_10cm_all = [m for m in (sp.get("matches") or []) if not m.get("ref_only")]
        nm_10cm_all = [m for m in (nm.get("matches") or []) if not m.get("ref_only")]
        pattern_summary = {
            "special_total": len(sp.get("matches") or []),
            "special_10cm_total": len(sp_10cm_all),
            "special_10cm_top": [
                {
                    "ts_code": m["ts_code"],
                    "name": m["name"],
                    "industry": m["industry"],
                    "grade": m["pattern_grade"],
                    "close": m.get("close"),
                    "pct_chg": m.get("pct_chg"),
                    "above_ma5": bool(m.get("above_ma5", False)),
                    "theme_resonance": bool(m.get("theme_resonance", False)),
                    "pos_tag": m.get("pos_tag", ""),
                    "trigger_type": m.get("trigger_type", "zt"),
                    "trigger_label": m.get("trigger_label", "涨停"),
                    "doji_shape": m["doji_shape"],
                    "shrink_pct": m["shrink_pct"],
                    "circ_mv": m.get("circ_mv"),
                    "wave_tag": m.get("wave_tag", ""),
                    "micro_tag": m.get("micro_tag", ""),
                }
                for m in sp_10cm_all
            ][:20],
            "special_s_10cm": [
                {
                    "ts_code": m["ts_code"],
                    "name": m["name"],
                    "industry": m["industry"],
                    "score": m["pattern_score"],
                    "above_ma5": bool(m.get("above_ma5", False)),
                    "theme_resonance": bool(m.get("theme_resonance", False)),
                    "trigger_type": m.get("trigger_type", "zt"),
                    "trigger_label": m.get("trigger_label", "涨停"),
                    "doji_shape": m["doji_shape"],
                    "shrink_pct": m["shrink_pct"],
                    "price_cap_tag": m.get("price_cap_tag", ""),
                    "burst_tag": m.get("burst_tag", ""),
                    "ma5_trend_tag": m.get("ma5_trend_tag", ""),
                    "wave_tag": m.get("wave_tag", ""),
                    "micro_tag": m.get("micro_tag", ""),
                }
                for m in sp_10cm_all
                if m.get("pattern_grade") == "S"
            ][:20],
            "special_burst_picks": [
                {
                    "ts_code": m["ts_code"],
                    "name": m["name"],
                    "industry": m["industry"],
                    "grade": m["pattern_grade"],
                    "score": m["pattern_score"],
                    "burst_tag": m.get("burst_tag", ""),
                    "ma5_trend_tag": m.get("ma5_trend_tag", ""),
                    "max_lb_10d": m.get("max_lb_10d", 1),
                    "circ_mv": m.get("circ_mv"),
                    "zt_quality_tag": m.get("zt_quality_tag", ""),
                }
                for m in (sp.get("matches") or [])
                if m.get("burst_tag")
            ][:12],
            "special_ma5_picks": [
                {
                    "ts_code": m["ts_code"],
                    "name": m["name"],
                    "industry": m["industry"],
                    "grade": m["pattern_grade"],
                    "score": m["pattern_score"],
                    "ma5_trend_tag": m.get("ma5_trend_tag", ""),
                    "low_vs_ma5_pct": m.get("low_vs_ma5_pct"),
                    "close_vs_ma5_pct": m.get("close_vs_ma5_pct"),
                    "circ_mv": m.get("circ_mv"),
                }
                for m in (sp.get("matches") or [])
                if m.get("is_ma5_hover") or m.get("ma5_trend_level") == "danger"
            ][:12],
            "special_surge9_top": [
                {
                    "ts_code": m["ts_code"],
                    "name": m["name"],
                    "industry": m["industry"],
                    "grade": m["pattern_grade"],
                    "score": m["pattern_score"],
                    "trigger_high_pct": m.get("trigger_high_pct"),
                    "trigger_close_pct": m.get("trigger_close_pct"),
                    "doji_shape": m["doji_shape"],
                    "shrink_pct": m["shrink_pct"],
                }
                for m in sp_10cm_all
                if m.get("trigger_type") == "surge"
            ][:12],
            "normal_total": len(nm.get("matches") or []),
            "normal_10cm_total": len(nm_10cm_all),
            "normal_10cm_top": [
                {
                    "ts_code": m["ts_code"],
                    "name": m["name"],
                    "industry": m["industry"],
                    "grade": m["pattern_grade"],
                    "subtype": m["subtype_code"],
                    "close": m.get("close"),
                    "pct_chg": m.get("pct_chg"),
                    "above_ma5": bool(m.get("above_ma5", False)),
                    "theme_resonance": bool(m.get("theme_resonance", False)),
                    "pos_tag": m.get("pos_tag", ""),
                    "trigger_type": m.get("trigger_type", "zt"),
                    "trigger_label": m.get("trigger_label", "涨停"),
                    "shrink_pct": m["shrink_pct"],
                    "circ_mv": m.get("circ_mv"),
                    "wave_tag": m.get("wave_tag", ""),
                    "micro_tag": m.get("micro_tag", ""),
                }
                for m in nm_10cm_all
            ][:20],
            "normal_s_10cm": [
                {
                    "ts_code": m["ts_code"],
                    "name": m["name"],
                    "industry": m["industry"],
                    "score": m["pattern_score"],
                    "subtype": m["subtype_code"],
                    "above_ma5": bool(m.get("above_ma5", False)),
                    "theme_resonance": bool(m.get("theme_resonance", False)),
                    "trigger_type": m.get("trigger_type", "zt"),
                    "trigger_label": m.get("trigger_label", "涨停"),
                    "shrink_pct": m["shrink_pct"],
                    "price_cap_tag": m.get("price_cap_tag", ""),
                    "burst_tag": m.get("burst_tag", ""),
                    "ma5_trend_tag": m.get("ma5_trend_tag", ""),
                    "wave_tag": m.get("wave_tag", ""),
                    "micro_tag": m.get("micro_tag", ""),
                }
                for m in nm_10cm_all
                if m.get("pattern_grade") == "S"
            ][:20],
            "normal_burst_picks": [
                {
                    "ts_code": m["ts_code"],
                    "name": m["name"],
                    "industry": m["industry"],
                    "grade": m["pattern_grade"],
                    "score": m["pattern_score"],
                    "subtype": m["subtype_code"],
                    "burst_tag": m.get("burst_tag", ""),
                    "ma5_trend_tag": m.get("ma5_trend_tag", ""),
                    "max_lb_window": m.get("max_lb_window", 1),
                    "circ_mv": m.get("circ_mv"),
                    "wave_tag": m.get("wave_tag", ""),
                }
                for m in (nm.get("matches") or [])
                if m.get("burst_tag")
            ][:12],
            "normal_ma5_picks": [
                {
                    "ts_code": m["ts_code"],
                    "name": m["name"],
                    "industry": m["industry"],
                    "grade": m["pattern_grade"],
                    "score": m["pattern_score"],
                    "subtype": m["subtype_code"],
                    "ma5_trend_tag": m.get("ma5_trend_tag", ""),
                    "low_vs_ma5_pct": m.get("low_vs_ma5_pct"),
                    "close_vs_ma5_pct": m.get("close_vs_ma5_pct"),
                    "circ_mv": m.get("circ_mv"),
                }
                for m in (nm.get("matches") or [])
                if m.get("is_ma5_hover") or m.get("ma5_trend_level") == "danger"
            ][:12],
            "normal_surge9_top": [
                {
                    "ts_code": m["ts_code"],
                    "name": m["name"],
                    "industry": m["industry"],
                    "grade": m["pattern_grade"],
                    "score": m["pattern_score"],
                    "subtype": m["subtype_code"],
                    "trigger_high_pct": m.get("trigger_high_pct"),
                    "trigger_close_pct": m.get("trigger_close_pct"),
                    "shrink_pct": m["shrink_pct"],
                }
                for m in nm_10cm_all
                if m.get("trigger_type") == "surge"
            ][:12],
        }

    # 5. Active holdings
    holdings = [
        dict(r)
        for r in conn.execute("SELECT ts_code, name, cost_price, position_pct, shares, buy_date, thesis FROM active_positions WHERE status='holding'").fetchall()
    ]
    if holdings:
        hq = {q["ts_code"]: q for q in (fetch_tencent_batch([h["ts_code"] for h in holdings]).get("quotes") or [])}
        for h in holdings:
            q = hq.get(h["ts_code"])
            if q and q.get("price"):
                h["live_price"] = q["price"]
                h["live_pct_chg"] = q.get("pct_chg")
                if h.get("cost_price") and h["cost_price"] > 0:
                    h["pnl_pct"] = round((q["price"] / h["cost_price"] - 1.0) * 100.0, 2)

    return {
        "trade_date": td,
        "is_live": use_live,
        "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "water_light": water_light,
        "regime": {
            "phase": regime.get("regime_phase"),
            "label": regime.get("regime_label"),
            "score": regime.get("regime_score"),
            "stance": regime.get("action_stance"),
            "style_tags": regime.get("style_tags") or [],
            "indices": regime.get("indices") or [],
            "breadth": regime.get("breadth") or {},
        },
        "ladder_brief": {
            "zt_count": len(zt_items),
            "broken_count": zb_cnt,
            "dt_count": dt_cnt,
            "high_boards": high_boards,
            "afternoon_boards": afternoon_boards,
        },
        "live_sectors": {
            "source": sectors.get("source"),
            "concept_gainers": sectors.get("concept_gainers") or [],
            "concept_inflow": sectors.get("concept_inflow") or [],
            "concept_losers": (sectors.get("concept_losers") or [])[:8],
            "industry_gainers": sectors.get("industry_gainers") or [],
            "industry_losers": (sectors.get("industry_losers") or [])[:6],
        },
        "sector_ignition": sector_ignition,
        "patterns": pattern_summary,
        "active_holdings": holdings,
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }


def _resolve_stock_inputs(conn: sqlite3.Connection, raw_items: List[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for raw in raw_items:
        s = str(raw or "").strip()
        if not s:
            continue
        tc = ""
        if "." in s and len(s) >= 9:
            tc = s.upper()
        elif s.isdigit() and len(s) == 6:
            tc = _to_ts_code(s)
        else:
            r = conn.execute("SELECT ts_code FROM stock_basic WHERE name = ? LIMIT 1", (s,)).fetchone()
            if not r:
                r = conn.execute("SELECT ts_code FROM stock_basic WHERE name LIKE ? OR symbol = ? LIMIT 1", (f"%{s}%", s)).fetchone()
            if r:
                tc = r["ts_code"]
        if tc and tc not in seen:
            seen.add(tc)
            out.append(tc)
    return out[:20]


def run_batch_stock_checkup(
    conn: sqlite3.Connection,
    codes_or_names: List[str],
    trade_date: Optional[str] = None,
    live: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    One-call 360-degree stock checkup for AI combat sessions (up to 20 stocks):
      - Real-time Tencent quote + 5-level order book + VWAP + outer-ratio + volume ratio
      - Recent 6 trading days OHLCV + MA5/MA10
      - V3.2 Wave stage & 60d runup + 1-min intraday microstructure (wash vs fishing line)
      - Recent 3 days moneyflow_daily (main + super-large net flow)
      - Industry, core concepts & KPL business logic
      - Recent 7 days announcements (negative/positive risk scan)
      - Recent 5 days LHB / hot money trades
      - Top 3 anchor linkage stocks (`stock_anchor_links`)
    """
    t0 = time.time()
    td, auto_live = _resolve_target_date(conn, trade_date)
    use_live = auto_live if live is None else bool(live)
    codes = _resolve_stock_inputs(conn, codes_or_names)
    if not codes:
        return {"trade_date": td, "is_live": use_live, "items": [], "message": "未解析出有效股票代码"}

    c_ph = ",".join("?" for _ in codes)
    sb_map = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"SELECT ts_code, name, industry, board, circ_mv, is_st, concepts FROM stock_basic WHERE ts_code IN ({c_ph})",
            codes,
        ).fetchall()
    }

    # Live Tencent quote + 5-level book
    q_map: Dict[str, Dict[str, Any]] = {}
    try:
        qres = fetch_tencent_batch(codes)
        q_map = {q["ts_code"]: q for q in (qres.get("quotes") or [])}
    except Exception:
        q_map = {}

    # Recent 12 trading days bars (return latest 6, compute MA5/MA10)
    d12 = _get_trading_dates_up_to(conn, td, limit=12)
    d12_ph = ",".join("?" for _ in d12)
    bars_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if d12:
        for r in conn.execute(
            f"""
            SELECT ts_code, trade_date, open, high, low, close, pre_close, pct_chg, vol, amount
            FROM daily_bars
            WHERE trade_date IN ({d12_ph}) AND ts_code IN ({c_ph})
            ORDER BY ts_code, trade_date ASC
            """,
            [*d12, *codes],
        ).fetchall():
            bars_map[r["ts_code"]].append(dict(r))

    # Moneyflow last 3d
    d5 = d12[-5:] if len(d12) >= 5 else d12
    d5_ph = ",".join("?" for _ in d5)
    mf_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if d5:
        for r in conn.execute(
            f"""
            SELECT ts_code, trade_date, net_amount, net_amount_rate, buy_elg_amount, buy_lg_amount
            FROM moneyflow_daily
            WHERE trade_date IN ({d5_ph}) AND ts_code IN ({c_ph})
            ORDER BY trade_date DESC
            """,
            [*d5, *codes],
        ).fetchall():
            mf_map[r["ts_code"]].append(
                {
                    "date": r["trade_date"],
                    "net_wan": round(float(r["net_amount"] or 0.0), 1),
                    "net_rate": round(float(r["net_amount_rate"] or 0.0), 2),
                    "elg_wan": round(float(r["buy_elg_amount"] or 0.0), 1),
                }
            )

    # Concepts & KPL logic
    conc_map: Dict[str, List[str]] = defaultdict(list)
    for r in conn.execute(f"SELECT ts_code, concept_name FROM stock_concept_index WHERE ts_code IN ({c_ph})", codes).fetchall():
        cn = str(r["concept_name"] or "").strip()
        if cn and not is_noise_concept(cn) and cn not in conc_map[r["ts_code"]]:
            conc_map[r["ts_code"]].append(cn)

    kpl_map: Dict[str, str] = {}
    for r in conn.execute(
        f"SELECT ts_code, concept_name, logic_desc FROM kpl_stock_logic WHERE ts_code IN ({c_ph}) ORDER BY trade_date DESC",
        codes,
    ).fetchall():
        if r["ts_code"] not in kpl_map and r["logic_desc"]:
            kpl_map[r["ts_code"]] = f"[{r['concept_name']}] {r['logic_desc']}"

    # Recent announcements (last 7 calendar days)
    d7_cut = (datetime.date.fromisoformat(td) - datetime.timedelta(days=10)).isoformat()
    ann_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date, title, sentiment
        FROM stock_announcements
        WHERE ts_code IN ({c_ph}) AND trade_date >= ? AND trade_date <= ?
        ORDER BY trade_date DESC
        """,
        [*codes, d7_cut, td],
    ).fetchall():
        if len(ann_map[r["ts_code"]]) < 4:
            ann_map[r["ts_code"]].append({"date": r["trade_date"], "title": r["title"], "sentiment": r["sentiment"]})

    # Recent 5d LHB
    lhb_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if d5:
        for r in conn.execute(
            f"""
            SELECT ts_code, trade_date, reason, net_buy, buy_amount, sell_amount
            FROM dragon_tiger_records
            WHERE trade_date IN ({d5_ph}) AND ts_code IN ({c_ph})
            ORDER BY trade_date DESC
            """,
            [*d5, *codes],
        ).fetchall():
            lhb_map[r["ts_code"]].append(
                {
                    "date": r["trade_date"],
                    "reason": r["reason"],
                    "net_buy_wan": round(float(r["net_buy"] or 0.0) / 1e4, 1) if abs(float(r["net_buy"] or 0.0)) > 1e5 else round(float(r["net_buy"] or 0.0), 1),
                }
            )

    # Anchors top 3 per stock
    anchor_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in conn.execute(
        f"""
        SELECT l.ts_code, l.anchor_code, sb.name AS anchor_name, l.daily_corr, l.lead_mins, l.base_score
        FROM stock_anchor_links l
        LEFT JOIN stock_basic sb ON l.anchor_code = sb.ts_code
        WHERE l.ts_code IN ({c_ph})
        ORDER BY l.ts_code, l.base_score DESC
        """,
        codes,
    ).fetchall():
        if len(anchor_map[r["ts_code"]]) < 3:
            anchor_map[r["ts_code"]].append(
                {
                    "ts_code": r["anchor_code"],
                    "name": r["anchor_name"] or r["anchor_code"],
                    "corr": round(float(r["daily_corr"] or 0.0), 2),
                    "lead_mins": int(r["lead_mins"] or 0),
                }
            )

    # Wave stage + 1-min microstructure + 09:25 call auction
    wave_map = compute_wave_position_batch(conn, codes, td, live_quote_map=q_map if use_live else None)
    micro_map = compute_intraday_micro_batch(codes, target_date=td, use_live=use_live)
    auction_map = fetch_call_auction_batch(conn, codes, target_date=td, use_live=use_live)

    items: List[Dict[str, Any]] = []
    for tc in codes:
        sb = sb_map.get(tc, {})
        q = q_map.get(tc, {})
        blist = bars_map.get(tc, [])
        closes = [float(b["close"]) for b in blist if b.get("close")]
        lows_b = [float(b["low"]) for b in blist if b.get("low")]
        ma5 = round(sum(closes[-5:]) / min(5, len(closes)), 2) if closes else None
        prev_ma5 = round(sum(closes[-6:-1]) / 5.0, 2) if len(closes) >= 6 else None
        ma10 = round(sum(closes[-10:]) / min(10, len(closes)), 2) if len(closes) >= 5 else None

        price = q.get("price") or (closes[-1] if closes else None)
        low_cur = q.get("low") or (lows_b[-1] if lows_b else None)
        ma5_rising = bool(ma5 and prev_ma5 and ma10 and ma5 > prev_ma5 and ma5 > ma10)
        low_vs_ma5 = round((float(low_cur) / ma5 - 1.0) * 100.0, 2) if (low_cur and ma5 and ma5 > 0) else None
        close_vs_ma5 = round((float(price) / ma5 - 1.0) * 100.0, 2) if (price and ma5 and ma5 > 0) else None
        if ma5_rising and low_vs_ma5 is not None and low_vs_ma5 >= 0.0 and close_vs_ma5 is not None and close_vs_ma5 <= 4.0:
            ma5_state = "沿MA5上方悬空"
        elif ma5_rising and close_vs_ma5 is not None and close_vs_ma5 > 4.0:
            ma5_state = "强离MA5上方(>+4%)"
        elif ma5_rising and low_vs_ma5 is not None and low_vs_ma5 < 0.0 and close_vs_ma5 is not None and close_vs_ma5 >= -0.2:
            ma5_state = "踩MA5站回"
        elif price and ma10 and float(price) >= ma10 * 0.995 and close_vs_ma5 is not None and close_vs_ma5 < -0.2:
            ma5_state = "破MA5守MA10"
        else:
            ma5_state = "破MA10/弱势"
        vwap = None
        if q.get("amount_wan") and q.get("vol") and float(q["vol"]) > 0:
            # Tencent vol is in lots (100 shares), amount_wan is in 10,000 yuan -> price = (amount_wan * 10000) / (vol * 100)
            vwap = round((float(q["amount_wan"]) * 100.0) / float(q["vol"]), 2)
        vs_vwap = round((float(price) / vwap - 1.0) * 100.0, 2) if (price and vwap and vwap > 0) else None

        bids = q.get("bids") or []
        asks = q.get("asks") or []
        bid_sum_wan = round(sum(float(x.get("price", 0)) * float(x.get("vol", 0)) * 100 / 1e4 for x in bids[:5]), 1)
        ask_sum_wan = round(sum(float(x.get("price", 0)) * float(x.get("vol", 0)) * 100 / 1e4 for x in asks[:5]), 1)

        items.append(
            {
                "ts_code": tc,
                "name": sb.get("name") or q.get("name") or tc,
                "industry": sb.get("industry") or "",
                "board": sb.get("board") or "main",
                "circ_mv_yi": round(float(sb["circ_mv"]), 1) if sb.get("circ_mv") else None,
                "concepts": conc_map.get(tc, [])[:6],
                "kpl_logic": kpl_map.get(tc, "")[:160],
                "live_quote": {
                    "price": price,
                    "pct_chg": q.get("pct_chg"),
                    "open": q.get("open"),
                    "high": q.get("high"),
                    "low": q.get("low"),
                    "amount_yi": round(float(q.get("amount_wan") or 0.0) / 1e4, 2) if q.get("amount_wan") else None,
                    "turnover_rate": q.get("turnover_rate"),
                    "volume_ratio": q.get("volume_ratio"),
                    "vwap": vwap,
                    "vs_vwap_pct": vs_vwap,
                    "bid5_wan": bid_sum_wan,
                    "ask5_wan": ask_sum_wan,
                    "bid1_wan": q.get("bid1_amount_wan"),
                    "is_limit_up": bool(q.get("is_limit_up")),
                },
                "technicals": {
                    "ma5": ma5,
                    "prev_ma5": prev_ma5,
                    "ma10": ma10,
                    "ma5_position": {
                        "ma5_rising": ma5_rising,
                        "low_vs_ma5_pct": low_vs_ma5,
                        "close_vs_ma5_pct": close_vs_ma5,
                        "ma5_state": ma5_state,
                    },
                    "wave": wave_map.get(tc) or {},
                    "micro": micro_map.get(tc) or {},
                    "call_auction": {
                        **(auction_map.get(tc) or {}),
                        **diagnose_call_auction_signal(
                            "holding",
                            open_pct=(auction_map.get(tc) or {}).get("open_pct"),
                            auc_ratio_pct=(auction_map.get(tc) or {}).get("auc_ratio_pct"),
                            auc_mult=(auction_map.get(tc) or {}).get("auc_mult"),
                        ),
                    },
                },
                "recent_bars_6d": [
                    {
                        "date": b["trade_date"],
                        "open": round(float(b["open"]), 2),
                        "high": round(float(b["high"]), 2),
                        "low": round(float(b["low"]), 2),
                        "close": round(float(b["close"]), 2),
                        "pct_chg": round(float(b["pct_chg"]), 2),
                        "amount_yi": round(float(b["amount"] or 0.0) / 1e8, 2),
                    }
                    for b in blist[-6:]
                ],
                "moneyflow_recent": mf_map.get(tc, [])[:3],
                "announcements": ann_map.get(tc, []),
                "lhb_recent": lhb_map.get(tc, [])[:3],
                "anchors": anchor_map.get(tc, []),
            }
        )

    return {
        "trade_date": td,
        "is_live": use_live,
        "count": len(items),
        "items": items,
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }


def run_0925_auction_checkup(
    conn: sqlite3.Connection,
    trade_date: Optional[str] = None,
    live: Optional[bool] = None,
    extra_stocks: Optional[List[str]] = None,
    include_prev_zt: bool = True,
) -> Dict[str, Any]:
    """
    P0-2 Unified 09:25 Call-Auction Combat Radar (`/api/ai-hub/auction-checkup`):
      1. `holdings`: Active positions (`active_positions`) hold-vs-sell decision matrix
         (detects 🚨滞涨出货 / 💰高开爆量兑现 / 🛡️恐慌出清别地板割 / ✅缩量稳开看冲高)
      2. `pullback_ignition`: Active SSP & SSN pullback pools morning ignition & trap monitor
         (detects 🔥反包点火 on D+2~5, ⚡抢筹博板, 🚨滞涨出货, ⚠️后期爆量)
      3. `prev_zt_radar`: Yesterday's 10cm >=30亿 limit-up stocks D+1 continuation auction check
         stratified by board count (1B/2B/3B+), 60d height (<60% vs >=60%), and yizi vs turnover.
    """
    t0 = time.time()
    td, auto_live = _resolve_target_date(conn, trade_date)
    use_live = auto_live if live is None else bool(live)

    # Previous trading date strictly < td
    cal2 = _get_trading_dates_up_to(conn, td, limit=2)
    prev_td = cal2[-2] if (len(cal2) >= 2 and cal2[-1] == td) else (cal2[-1] if cal2 and cal2[-1] < td else "")

    # 1. Active holdings
    holdings_raw = [
        dict(r)
        for r in conn.execute(
            "SELECT ts_code, name, cost_price, position_pct, shares, buy_date, thesis FROM active_positions WHERE status='holding'"
        ).fetchall()
    ]

    # 2. Active SSP & SSN pools (10cm main non-ST)
    pool_raw = [
        dict(r)
        for r in conn.execute(
            """
            SELECT pool_type, ts_code, name, industry, board_type, latest_special_date, last_zt_date,
                   trigger_close, pattern_grade, pattern_score, status, meta_json
            FROM special_pool_entries
            WHERE pool_type IN ('ssp', 'ssn') AND status IN ('active', 'breakout')
              AND board_type = 'main'
            ORDER BY pattern_score DESC
            """
        ).fetchall()
    ]

    # 3. Extra user-specified stocks
    extra_codes = _resolve_stock_inputs(conn, extra_stocks or []) if extra_stocks else []

    # 4. Yesterday's 10cm >=30亿 ZT stocks (top 30 by lianban & seal)
    prev_zt_raw: List[Dict[str, Any]] = []
    if include_prev_zt and prev_td:
        prev_zt_raw = [
            dict(r)
            for r in conn.execute(
                """
                SELECT r.ts_code, COALESCE(NULLIF(r.name, ''), sb.name, r.ts_code) AS name,
                       COALESCE(NULLIF(r.industry, ''), sb.industry, '') AS industry,
                       r.lianban_days, r.seal_style, r.open_times, r.seal_amount,
                       COALESCE(r.circ_mv, sb.circ_mv) AS circ_mv
                FROM limit_up_records r
                LEFT JOIN stock_basic sb ON r.ts_code = sb.ts_code
                WHERE r.trade_date = ? AND r.is_st = 0
                  AND COALESCE(NULLIF(r.board_type, ''), sb.board, 'main') = 'main'
                  AND COALESCE(r.circ_mv, sb.circ_mv, 0) >= 30.0
                ORDER BY r.lianban_days DESC, COALESCE(r.seal_amount, 0) DESC
                LIMIT 30
                """,
                (prev_td,),
            ).fetchall()
        ]

    # Collect unique codes for ONE batch auction fetch & wave lookup
    all_codes = list(
        dict.fromkeys(
            [h["ts_code"] for h in holdings_raw]
            + [p["ts_code"] for p in pool_raw]
            + extra_codes
            + [z["ts_code"] for z in prev_zt_raw]
        )
    )
    auc_map = fetch_call_auction_batch(conn, all_codes, target_date=td, use_live=use_live, max_live_minute_fetch=48)
    wave_map = compute_wave_position_batch(conn, all_codes, prev_td or td) if all_codes else {}

    # Also resolve names/industries for extra codes
    sb_lookup: Dict[str, Dict[str, Any]] = {}
    if all_codes:
        c_ph = ",".join("?" for _ in all_codes)
        for r in conn.execute(
            f"SELECT ts_code, name, industry, circ_mv FROM stock_basic WHERE ts_code IN ({c_ph})",
            all_codes,
        ).fetchall():
            sb_lookup[r["ts_code"]] = dict(r)

    # Helper for days since last ZT strictly < td
    def _days_since(zt_d: str) -> Optional[int]:
        if not zt_d or zt_d >= td:
            return None
        r = conn.execute(
            "SELECT COUNT(*) FROM trade_calendar WHERE is_open = 1 AND cal_date > ? AND cal_date <= ?",
            (zt_d, td),
        ).fetchone()
        return int(r[0]) if r else None

    # Build Group 1: Holdings
    holdings_out: List[Dict[str, Any]] = []
    for h in holdings_raw:
        tc = h["ts_code"]
        ai = auc_map.get(tc) or {}
        diag = diagnose_call_auction_signal(
            "holding",
            open_pct=ai.get("open_pct"),
            auc_ratio_pct=ai.get("auc_ratio_pct"),
            auc_mult=ai.get("auc_mult"),
        )
        cost = float(h.get("cost_price") or 0.0)
        op = ai.get("open_price")
        open_pnl = round((op / cost - 1.0) * 100.0, 2) if (cost > 0 and op) else None
        holdings_out.append(
            {
                "ts_code": tc,
                "name": h.get("name") or (sb_lookup.get(tc) or {}).get("name") or tc,
                "industry": (sb_lookup.get(tc) or {}).get("industry") or "",
                "cost_price": cost,
                "buy_date": h.get("buy_date") or "",
                "open_price": op,
                "open_pct": ai.get("open_pct"),
                "open_pnl_pct": open_pnl,
                "auc_amt_wan": ai.get("auc_amt_wan"),
                "prev_day_amt_wan": ai.get("prev_day_amt_wan"),
                "auc_ratio_pct": ai.get("auc_ratio_pct"),
                "auc_mult": ai.get("auc_mult"),
                "auc_source": ai.get("auc_source") or "",
                **diag,
            }
        )

    # Build Group 2: Pullback Ignition (SSP + SSN + extra)
    pullback_seen = set()
    pullback_out: List[Dict[str, Any]] = []
    for p in pool_raw:
        tc = p["ts_code"]
        if tc in pullback_seen:
            continue
        pullback_seen.add(tc)
        meta = {}
        try:
            meta = json.loads(p.get("meta_json") or "{}")
        except Exception:
            pass
        mv = float(meta.get("circ_mv") or (sb_lookup.get(tc) or {}).get("circ_mv") or 0.0)
        if 0 < mv < 30.0:
            continue
        ai = auc_map.get(tc) or {}
        dsz = _days_since(p.get("last_zt_date") or "")
        diag = diagnose_call_auction_signal(
            "pullback",
            open_pct=ai.get("open_pct"),
            auc_ratio_pct=ai.get("auc_ratio_pct"),
            auc_mult=ai.get("auc_mult"),
            days_since_zt=dsz,
        )
        pullback_out.append(
            {
                "pool": p["pool_type"].upper(),
                "ts_code": tc,
                "name": p["name"],
                "industry": p["industry"],
                "circ_mv": round(mv, 1) if mv else None,
                "pattern_grade": p["pattern_grade"],
                "pattern_score": p["pattern_score"],
                "days_since_zt": dsz,
                "burst_tag": meta.get("burst_tag") or "",
                "open_price": ai.get("open_price"),
                "open_pct": ai.get("open_pct"),
                "auc_amt_wan": ai.get("auc_amt_wan"),
                "auc_ratio_pct": ai.get("auc_ratio_pct"),
                "auc_mult": ai.get("auc_mult"),
                "auc_source": ai.get("auc_source") or "",
                **diag,
            }
        )

    for tc in extra_codes:
        if tc in pullback_seen:
            continue
        ai = auc_map.get(tc) or {}
        diag = diagnose_call_auction_signal(
            "holding",
            open_pct=ai.get("open_pct"),
            auc_ratio_pct=ai.get("auc_ratio_pct"),
            auc_mult=ai.get("auc_mult"),
        )
        sb = sb_lookup.get(tc) or {}
        pullback_out.append(
            {
                "pool": "WATCH",
                "ts_code": tc,
                "name": sb.get("name") or tc,
                "industry": sb.get("industry") or "",
                "circ_mv": round(float(sb["circ_mv"]), 1) if sb.get("circ_mv") else None,
                "pattern_grade": "-",
                "pattern_score": None,
                "days_since_zt": None,
                "burst_tag": "",
                "open_price": ai.get("open_price"),
                "open_pct": ai.get("open_pct"),
                "auc_amt_wan": ai.get("auc_amt_wan"),
                "auc_ratio_pct": ai.get("auc_ratio_pct"),
                "auc_mult": ai.get("auc_mult"),
                "auc_source": ai.get("auc_source") or "",
                **diag,
            }
        )

    lvl_ord = {"ignite": 0, "danger": 1, "warn": 2, "good": 3, "neutral": 4}
    pullback_out.sort(key=lambda x: (lvl_ord.get(x["auction_level"], 9), -(x.get("auc_ratio_pct") or 0.0)))

    # Build Group 3: Yesterday's 10cm >=30亿 ZT D+1 Auction Radar
    prev_zt_out: List[Dict[str, Any]] = []
    for z in prev_zt_raw:
        tc = z["ts_code"]
        ai = auc_map.get(tc) or {}
        wi = wave_map.get(tc) or {}
        runup60 = float(wi.get("runup_60d") or 0.0)
        is_yizi = str(z.get("seal_style") or "") in ("yizi", "t_board")
        diag = diagnose_call_auction_signal(
            "prev_zt",
            open_pct=ai.get("open_pct"),
            auc_ratio_pct=ai.get("auc_ratio_pct"),
            auc_mult=ai.get("auc_mult"),
            prev_lb=int(z.get("lianban_days") or 1),
            is_yizi_prev=is_yizi,
            runup_60d=runup60,
        )
        prev_zt_out.append(
            {
                "ts_code": tc,
                "name": z["name"],
                "industry": z["industry"],
                "prev_lb": int(z.get("lianban_days") or 1),
                "is_yizi_prev": is_yizi,
                "runup_60d": runup60,
                "circ_mv": round(float(z["circ_mv"]), 1) if z.get("circ_mv") else None,
                "open_price": ai.get("open_price"),
                "open_pct": ai.get("open_pct"),
                "auc_amt_wan": ai.get("auc_amt_wan"),
                "auc_ratio_pct": ai.get("auc_ratio_pct"),
                "auc_source": ai.get("auc_source") or "",
                **diag,
            }
        )
    prev_zt_out.sort(key=lambda x: (lvl_ord.get(x["auction_level"], 9), -x["prev_lb"], -(x.get("auc_ratio_pct") or 0.0)))

    return {
        "trade_date": td,
        "prev_trade_date": prev_td,
        "is_live": use_live,
        "summary": {
            "holdings_count": len(holdings_out),
            "holdings_danger_count": sum(1 for x in holdings_out if x["auction_level"] == "danger"),
            "pullback_total": len(pullback_out),
            "pullback_ignite_count": sum(1 for x in pullback_out if x["auction_level"] == "ignite"),
            "pullback_danger_count": sum(1 for x in pullback_out if x["auction_level"] == "danger"),
            "prev_zt_checked": len(prev_zt_out),
            "prev_zt_golden_count": sum(1 for x in prev_zt_out if x["auction_tag"] in ("✨黄金锁仓接力", "👑高位承接转强")),
            "prev_zt_nuclear_count": sum(1 for x in prev_zt_out if x["auction_tag"] == "💣天量兑现核雷"),
        },
        "holdings": holdings_out,
        "pullback_ignites": [x for x in pullback_out if x["auction_level"] == "ignite"][:12],
        "pullback_alerts": [x for x in pullback_out if x["auction_level"] in ("danger", "warn")][:12],
        "pullback_all": pullback_out[:30],
        "prev_zt_radar": prev_zt_out[:25],
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }


def run_d1_zt_auction_scan(
    conn: sqlite3.Connection,
    trade_date: Optional[str] = None,
    live: Optional[bool] = None,
    include_20cm: bool = False,
    include_small_cap: bool = False,
    include_context: bool = True,
) -> Dict[str, Any]:
    """
    P1 Full-Coverage D+1 Limit-Up Stratified 09:25 Call-Auction Monitor (`/api/ai-hub/auction-scan`):
      - Covers ALL yesterday's non-ST 10cm >=30亿 limit-up stocks (optional 20cm ref_only & <30亿 toggle).
      - Stratifies strictly along 3 empirical axes:
          1) Board count: 1B / 2B / 3B+
          2) 60d Height:  low_mid (<60% & <3B) vs high (>=60% or >=3B -> volume logic REVERSES!)
          3) Seal style:  turnover vs yizi/T-board (3x auction ratio thresholds!)
      - Computes 09:25 D+1 Auction Sentiment Thermometer, 5-Tier Summary Matrix,
        Sector Auction Strength Ranking, and optional live/EOD intraday promotion tracking.
      - Optionally embeds `context` (holdings + SSP/SSN pullback ignites/alerts) for unified morning UI.
    """
    t0 = time.time()
    td, auto_live = _resolve_target_date(conn, trade_date)
    use_live = auto_live if live is None else bool(live)

    cal2 = _get_trading_dates_up_to(conn, td, limit=2)
    prev_td = cal2[-2] if (len(cal2) >= 2 and cal2[-1] == td) else (cal2[-1] if cal2 and cal2[-1] < td else "")

    raw_rows: List[Dict[str, Any]] = []
    if prev_td:
        raw_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT r.ts_code,
                       COALESCE(NULLIF(r.name, ''), sb.name, r.ts_code) AS name,
                       COALESCE(NULLIF(r.industry, ''), sb.industry, '') AS industry,
                       COALESCE(r.reason, '') AS reason,
                       COALESCE(NULLIF(r.board_type, ''), sb.board, 'main') AS board_type,
                       r.lianban_days, r.seal_style, r.open_times, r.first_seal_time,
                       r.seal_amount, r.lu_limit_order,
                       COALESCE(NULLIF(r.turnover_amount, 0), ROUND(b.amount / 10000.0, 2)) AS turnover_amount,
                       COALESCE(r.circ_mv, sb.circ_mv, 0) AS fallback_mv
                FROM limit_up_records r
                LEFT JOIN stock_basic sb ON r.ts_code = sb.ts_code
                LEFT JOIN daily_bars b ON r.ts_code = b.ts_code AND r.trade_date = b.trade_date
                WHERE r.trade_date = ? AND r.is_st = 0
                ORDER BY r.lianban_days DESC, COALESCE(r.seal_amount, 0) DESC
                """,
                (prev_td,),
            ).fetchall()
        ]

    # Point-in-time circulating MV strictly <= prev_td
    pit_mv = resolve_pit_circ_mv_map(conn, [r["ts_code"] for r in raw_rows], prev_td) if (raw_rows and prev_td) else {}

    kept_rows: List[Dict[str, Any]] = []
    excluded_star_bse = 0
    excluded_20cm = 0
    excluded_small_cap = 0

    for r in raw_rows:
        tc = r["ts_code"]
        bt = str(r.get("board_type") or "main")
        if bt in ("star", "bse"):
            excluded_star_bse += 1
            continue
        is_20 = bt == "chinext"
        if is_20 and not include_20cm:
            excluded_20cm += 1
            continue
        mv = float(pit_mv.get(tc) or r.get("fallback_mv") or 0.0)
        if not include_small_cap and mv > 0 and mv < 30.0:
            excluded_small_cap += 1
            continue
        r["_circ_mv"] = round(mv, 1) if mv > 0 else None
        r["_is_20cm"] = is_20
        kept_rows.append(r)

    kept_codes = [r["ts_code"] for r in kept_rows]
    auc_map = fetch_call_auction_batch(conn, kept_codes, target_date=td, use_live=use_live, max_live_minute_fetch=80) if kept_codes else {}
    wave_map = compute_wave_position_batch(conn, kept_codes, prev_td) if (kept_codes and prev_td) else {}

    # Intraday / EOD outcome tracking on td (strictly display-only, never used inside auction diagnosis!)
    cur_bars: Dict[str, Dict[str, Any]] = {}
    zt_today_set = set()
    broken_today_set = set()
    live_q_map: Dict[str, Dict[str, Any]] = {}
    if kept_codes:
        c_ph = ",".join("?" for _ in kept_codes)
        for b in conn.execute(
            f"SELECT ts_code, open, high, low, close, pct_chg, amount FROM daily_bars WHERE trade_date = ? AND ts_code IN ({c_ph})",
            [td, *kept_codes],
        ).fetchall():
            cur_bars[b["ts_code"]] = dict(b)
        for z in conn.execute(
            f"SELECT ts_code FROM limit_up_records WHERE trade_date = ? AND ts_code IN ({c_ph})",
            [td, *kept_codes],
        ).fetchall():
            zt_today_set.add(z["ts_code"])
        for br in conn.execute(
            f"SELECT ts_code FROM broken_board_records WHERE trade_date = ? AND ts_code IN ({c_ph})",
            [td, *kept_codes],
        ).fetchall():
            broken_today_set.add(br["ts_code"])
        if use_live:
            try:
                snap = fetch_tencent_batch(kept_codes)
                live_q_map = {q["ts_code"]: q for q in (snap.get("quotes") or []) if q.get("ts_code")}
            except Exception:
                live_q_map = {}

    now_hhmm = datetime.datetime.now().strftime("%H:%M")
    today_iso = datetime.date.today().isoformat()
    is_preopen_now = bool(use_live and td == today_iso and now_hhmm < "09:30")

    items: List[Dict[str, Any]] = []
    for r in kept_rows:
        tc = r["ts_code"]
        ai = auc_map.get(tc) or {}
        wi = wave_map.get(tc) or {}
        prev_lb = int(r.get("lianban_days") or 1)
        runup60 = float(wi.get("runup_60d") or 0.0)
        seal_style = str(r.get("seal_style") or "")
        open_times = int(r.get("open_times") or 0)
        first_hhmm = str(r.get("first_seal_time") or "").split(" ")[-1][:5]
        t_wan = float(r.get("turnover_amount") or 0.0)
        is_yizi_prev = bool(
            seal_style in ("yizi", "t_board")
            or (open_times == 0 and 0 < t_wan < 12000.0 and first_hhmm and first_hhmm <= "09:30")
        )
        is_20 = bool(r["_is_20cm"])
        height_tier = "high" if (runup60 >= 60.0 or prev_lb >= 3) else "low_mid"
        board_tier = "3B+" if prev_lb >= 3 else ("2B" if prev_lb == 2 else "1B")
        seal_tier = "yizi" if is_yizi_prev else "turnover"

        diag = diagnose_call_auction_signal(
            "prev_zt",
            open_pct=ai.get("open_pct"),
            auc_ratio_pct=ai.get("auc_ratio_pct"),
            auc_mult=ai.get("auc_mult"),
            prev_lb=prev_lb,
            is_yizi_prev=is_yizi_prev,
            runup_60d=runup60,
            is_20cm=is_20,
        )

        # Current / EOD tracking
        lq = live_q_map.get(tc) or {}
        cb = cur_bars.get(tc) or {}
        cur_price = float(lq.get("price") or cb.get("close") or 0.0) or None
        cur_pct = lq.get("pct_chg") if lq.get("pct_chg") is not None else cb.get("pct_chg")
        cur_pct_val = round(float(cur_pct), 2) if cur_pct is not None else None
        op_px = ai.get("open_price")
        open_to_close = (
            round((cur_price / op_px - 1.0) * 100.0, 2)
            if (cur_price and op_px and op_px > 0 and not is_preopen_now)
            else None
        )
        is_zt_today = bool(tc in zt_today_set or (lq and lq.get("is_limit_up")))
        is_broken_today = bool(tc in broken_today_set) and not is_zt_today
        if is_preopen_now or cur_pct_val is None:
            intraday_status = "竞价中"
        elif is_zt_today:
            intraday_status = "晋级涨停"
        elif is_broken_today:
            intraday_status = "炸板"
        elif cur_pct_val >= 0:
            intraday_status = "红盘"
        else:
            intraday_status = "绿盘"

        items.append(
            {
                "ts_code": tc,
                "name": r["name"],
                "industry": r["industry"] or "未分类",
                "reason": (r.get("reason") or "")[:60],
                "board_type": r["board_type"],
                "ref_only": is_20,
                "circ_mv": r["_circ_mv"],
                "prev_lb": prev_lb,
                "board_tier": board_tier,
                "seal_tier": seal_tier,
                "is_yizi_prev": is_yizi_prev,
                "prev_open_times": open_times,
                "prev_seal_wan": round(float(r["seal_amount"]), 0) if r.get("seal_amount") else None,
                "prev_turnover_yi": round(t_wan / 1e4, 2) if t_wan > 0 else None,
                "runup_60d": round(runup60, 1),
                "wave_tag": wi.get("wave_tag") or "",
                "height_tier": height_tier,
                "open_price": op_px,
                "open_pct": ai.get("open_pct"),
                "auc_amt_wan": ai.get("auc_amt_wan"),
                "prev_day_amt_wan": ai.get("prev_day_amt_wan"),
                "auc_ratio_pct": ai.get("auc_ratio_pct"),
                "auc_mult": ai.get("auc_mult"),
                "auc_source": ai.get("auc_source") or "",
                "auction_tag": diag["auction_tag"],
                "auction_level": diag["auction_level"],
                "auction_action": diag["auction_action"],
                "threshold_rule": diag.get("threshold_rule") or "",
                "cur_price": round(cur_price, 2) if cur_price else None,
                "cur_pct_chg": cur_pct_val,
                "open_to_close_pct": open_to_close,
                "is_zt_today": is_zt_today,
                "is_broken_today": is_broken_today,
                "intraday_status": intraday_status,
            }
        )

    # Sort: 10cm core first -> signal priority -> higher prev_lb -> higher auc_ratio_pct
    tag_pri = {
        "👑高位承接转强": 0,
        "✨黄金锁仓接力": 1,
        "🔒一字顶死": 2,
        "🔥温和放量冲板": 3,
        "⚡缩量强高开": 4,
        "💣天量兑现核雷": 5,
        "❄️高位缩量失血": 6,
        "⚠️高位低开核杀": 7,
        "⚡高位换手观察": 8,
        "⚠️低开分歧": 9,
        "👀平开常态": 10,
    }
    items.sort(
        key=lambda x: (
            1 if x["ref_only"] else 0,
            tag_pri.get(x["auction_tag"], 15),
            -x["prev_lb"],
            -(x["auc_ratio_pct"] if x["auc_ratio_pct"] is not None else -1.0),
        )
    )

    # 10cm core pool metrics (Thermometer)
    core_10 = [x for x in items if not x["ref_only"]]
    with_open = [x for x in core_10 if x["open_pct"] is not None]
    opens_sorted = sorted(float(x["open_pct"]) for x in with_open)
    avg_open = round(sum(opens_sorted) / len(opens_sorted), 2) if opens_sorted else None
    med_open = round(opens_sorted[len(opens_sorted) // 2], 2) if opens_sorted else None
    red_rate = round(sum(1 for v in opens_sorted if v > 0) / len(opens_sorted) * 100.0, 1) if opens_sorted else None

    yizi_cnt = sum(1 for x in core_10 if x["auction_tag"] == "🔒一字顶死")
    golden_cnt = sum(1 for x in core_10 if x["auction_tag"] == "✨黄金锁仓接力")
    high_strong_cnt = sum(1 for x in core_10 if x["auction_tag"] == "👑高位承接转强")
    sweet_cnt = sum(1 for x in core_10 if x["auction_tag"] in ("🔥温和放量冲板", "⚡缩量强高开"))
    nuclear_cnt = sum(1 for x in core_10 if x["auction_tag"] == "💣天量兑现核雷")
    high_bleed_cnt = sum(1 for x in core_10 if x["auction_tag"] in ("❄️高位缩量失血", "⚠️高位低开核杀"))
    promoted_cnt = sum(1 for x in core_10 if x["is_zt_today"])
    has_outcome = any(x["intraday_status"] != "竞价中" for x in core_10)
    promo_rate = round(promoted_cnt / len(core_10) * 100.0, 1) if (core_10 and has_outcome) else None

    if avg_open is None:
        s_verdict, s_level = "等待竞价", "neutral"
    elif avg_open >= 2.5 and (red_rate or 0) >= 68 and nuclear_cnt <= max(3, len(core_10) // 6):
        s_verdict, s_level = "🔥 竞价强接力（高开普涨）", "ignite"
    elif avg_open < 0.3 or (red_rate or 0) < 42 or (nuclear_cnt + high_bleed_cnt) >= max(6, len(core_10) // 3):
        s_verdict, s_level = "❄️ 竞价遇冷/核雷偏多（谨防接力大面）", "danger"
    elif high_strong_cnt >= 2 or golden_cnt >= 3:
        s_verdict, s_level = "⚡ 结构分化（前排有强承接）", "good"
    else:
        s_verdict, s_level = "👀 震荡温和（精选黄金锁仓/甜点区）", "neutral"

    thermometer = {
        "total_10cm": len(core_10),
        "checked_cnt": len(with_open),
        "excluded_small_cap": excluded_small_cap,
        "excluded_20cm": excluded_20cm,
        "excluded_star_bse": excluded_star_bse,
        "avg_open_pct": avg_open,
        "median_open_pct": med_open,
        "red_open_rate": red_rate,
        "yizi_lock_cnt": yizi_cnt,
        "golden_lock_cnt": golden_cnt,
        "high_strong_cnt": high_strong_cnt,
        "sweet_cnt": sweet_cnt,
        "nuclear_cnt": nuclear_cnt,
        "high_bleed_cnt": high_bleed_cnt,
        "danger_rate": round((nuclear_cnt + high_bleed_cnt) / len(core_10) * 100.0, 1) if core_10 else None,
        "promoted_cnt": promoted_cnt if has_outcome else None,
        "promotion_rate": promo_rate,
        "sentiment_verdict": s_verdict,
        "sentiment_level": s_level,
    }

    # 5-Tier Stratified Matrix (core 10cm)
    tier_defs = [
        ("1B_turnover", "首板·换手 (低中位)", "甜点 3~10% / 黄金锁仓 2~5%×<3% / 核雷 ≥10%", lambda x: x["board_tier"] == "1B" and x["height_tier"] == "low_mid" and not x["is_yizi_prev"]),
        ("1B_yizi", "首板·一字/T (×3阈值)", "阈值×3: 甜点 5~15% / 核雷 ≥15%", lambda x: x["board_tier"] == "1B" and x["height_tier"] == "low_mid" and x["is_yizi_prev"]),
        ("2B_low_mid", "二板晋三 (低中位)", "甜点 3~10% / 核雷 ≥10%(一字≥15%)", lambda x: x["board_tier"] == "2B" and x["height_tier"] == "low_mid"),
        ("3B_plus", "3板+高标 (量能反转)", "≥5%强承接(32~38%板) / <2%缩量失血(-1.46%)", lambda x: x["board_tier"] == "3B+"),
        ("high_60d", "高位1~2板 (60日≥60%)", "高位反转: ≥5%强承接 / <2%冷清死亡", lambda x: x["board_tier"] != "3B+" and x["height_tier"] == "high"),
    ]
    tier_matrix: List[Dict[str, Any]] = []
    for tkey, tlabel, trule, pred in tier_defs:
        sub = [x for x in core_10 if pred(x)]
        sub_op = [float(x["open_pct"]) for x in sub if x["open_pct"] is not None]
        sub_ar = [float(x["auc_ratio_pct"]) for x in sub if x["auc_ratio_pct"] is not None]
        sub_prom = sum(1 for x in sub if x["is_zt_today"])
        tier_matrix.append(
            {
                "key": tkey,
                "label": tlabel,
                "rule_tip": trule,
                "count": len(sub),
                "avg_open_pct": round(sum(sub_op) / len(sub_op), 2) if sub_op else None,
                "avg_auc_ratio": round(sum(sub_ar) / len(sub_ar), 2) if sub_ar else None,
                "golden_cnt": sum(1 for x in sub if x["auction_level"] == "ignite"),
                "good_cnt": sum(1 for x in sub if x["auction_level"] == "good"),
                "danger_cnt": sum(1 for x in sub if x["auction_level"] == "danger"),
                "promoted_cnt": sub_prom if has_outcome else None,
                "promotion_rate": round(sub_prom / len(sub) * 100.0, 1) if (sub and has_outcome) else None,
            }
        )

    # Sector Auction Strength Ranking (which industry won the 09:25 auction across yesterday's ZT pool)
    sec_buckets: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for x in core_10:
        ind = x["industry"] or "未分类"
        sec_buckets[ind].append(x)
    sector_auction_rank: List[Dict[str, Any]] = []
    for ind, slist in sec_buckets.items():
        s_ops = [float(x["open_pct"]) for x in slist if x["open_pct"] is not None]
        s_ars = [float(x["auc_ratio_pct"]) for x in slist if x["auc_ratio_pct"] is not None]
        strong_cnt = sum(1 for x in slist if x["auction_level"] in ("ignite", "good"))
        nuc_cnt = sum(1 for x in slist if x["auction_level"] == "danger")
        prom_cnt = sum(1 for x in slist if x["is_zt_today"])
        leaders = sorted(slist, key=lambda x: (-(x["open_pct"] or -99.0), -x["prev_lb"]))[:3]
        sector_auction_rank.append(
            {
                "industry": ind,
                "count": len(slist),
                "avg_open_pct": round(sum(s_ops) / len(s_ops), 2) if s_ops else None,
                "avg_auc_ratio": round(sum(s_ars) / len(s_ars), 2) if s_ars else None,
                "strong_cnt": strong_cnt,
                "nuclear_cnt": nuc_cnt,
                "promoted_cnt": prom_cnt if has_outcome else None,
                "leaders": [
                    {
                        "ts_code": l["ts_code"],
                        "name": l["name"],
                        "prev_lb": l["prev_lb"],
                        "open_pct": l["open_pct"],
                        "auction_tag": l["auction_tag"],
                    }
                    for l in leaders
                ],
            }
        )
    sector_auction_rank.sort(
        key=lambda s: (
            -s["strong_cnt"],
            -s["count"],
            -(s["avg_open_pct"] if s["avg_open_pct"] is not None else -99.0),
        )
    )

    context_block: Optional[Dict[str, Any]] = None
    if include_context:
        ctx = run_0925_auction_checkup(conn, trade_date=td, live=use_live, include_prev_zt=False)
        context_block = {
            "summary": ctx.get("summary") or {},
            "holdings": ctx.get("holdings") or [],
            "pullback_ignites": ctx.get("pullback_ignites") or [],
            "pullback_alerts": ctx.get("pullback_alerts") or [],
        }

    return {
        "trade_date": td,
        "prev_trade_date": prev_td,
        "is_live": use_live,
        "has_outcome": has_outcome,
        "thermometer": thermometer,
        "tier_matrix": tier_matrix,
        "sector_auction_rank": sector_auction_rank[:12],
        "items": items,
        "context": context_block,
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }
