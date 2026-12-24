"""Decision Verification Journal core service.

Hybrid combat workflow backbone:
- Stores structured daily switch decisions, candidate vs avoided comparison groups,
  user-vs-AI hypotheses, LHB relevance findings, and archived Markdown discussion notes.
- Automatically computes T+1 / T+2 / T+3 realized returns (supporting both EOD daily_bars
  and live Tencent quotes during trading hours) and auto-evaluates hypothesis outcomes.
- Provides fast Skill-ready endpoints for historical Special batch T+1 auditing and
  cross-stock LHB seat-linkage relevance extraction.
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import urllib.parse
import urllib.request
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from backend.core.pattern_special import get_special_config, scan_special_candidates


def _jload(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _jdumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _fetch_tencent_live_map(ts_codes: List[str]) -> Dict[str, Dict[str, Any]]:
    """Lightweight live quote fetch via Tencent for real-time T+1..T+3 verification."""
    clean = sorted({c.strip().upper() for c in ts_codes if c and "." in c})
    if not clean:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for i in range(0, len(clean), 50):
        batch = clean[i : i + 50]
        syms = [("sh" if c.endswith(".SH") else "sz") + c.split(".")[0] for c in batch]
        url = "http://qt.gtimg.cn/q=" + ",".join(syms)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            raw = urllib.request.urlopen(req, timeout=5).read().decode("gbk", errors="ignore")
        except Exception:
            continue
        for line in raw.strip().splitlines():
            if '="' not in line:
                continue
            k, v = line.split('="', 1)
            p = v.rstrip('";').split("~")
            if len(p) < 46:
                continue
            ex = "SH" if "v_sh" in k else "SZ"
            ts = f"{p[2]}.{ex}"
            try:
                price = float(p[3] or 0)
                pre = float(p[4] or 0)
                op = float(p[5] or 0)
                hi = float(p[33] or 0)
                lo = float(p[34] or 0)
                pct = float(p[32] or 0)
                tstr = str(p[30] or "")
                qdate = f"{tstr[:4]}-{tstr[4:6]}-{tstr[6:8]}" if len(tstr) >= 8 else ""
            except Exception:
                continue
            if price > 0:
                out[ts] = {
                    "trade_date": qdate,
                    "open": op,
                    "high": hi,
                    "low": lo,
                    "close": price,
                    "pre_close": pre,
                    "pct_chg": pct,
                    "is_live": True,
                }
    return out


def _get_future_dates(conn: sqlite3.Connection, base_date: str, limit: int = 3) -> List[str]:
    rows = conn.execute(
        "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date > ? ORDER BY trade_date ASC LIMIT ?",
        (base_date, limit),
    ).fetchall()
    return [r["trade_date"] for r in rows]


def _get_bars_matrix(
    conn: sqlite3.Connection,
    ts_codes: List[str],
    base_date: str,
    include_live: bool = False,
) -> Tuple[List[str], Dict[str, Dict[str, Dict[str, Any]]], bool]:
    """Return (future_dates[:3], {ts_code: {trade_date: bar}}, has_live_bar)."""
    clean = sorted({c for c in ts_codes if c})
    future_dates = _get_future_dates(conn, base_date, limit=3)
    matrix: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)
    has_live = False

    query_dates = [base_date] + future_dates
    if clean and query_dates:
        ph_c = ",".join("?" * len(clean))
        ph_d = ",".join("?" * len(query_dates))
        rows = conn.execute(
            f"""
            SELECT ts_code, trade_date, open, high, low, close, pct_chg, vol, amount
            FROM daily_bars
            WHERE ts_code IN ({ph_c}) AND trade_date IN ({ph_d})
            """,
            clean + query_dates,
        ).fetchall()
        for r in rows:
            matrix[r["ts_code"]][r["trade_date"]] = {
                "trade_date": r["trade_date"],
                "open": float(r["open"] or 0),
                "high": float(r["high"] or 0),
                "low": float(r["low"] or 0),
                "close": float(r["close"] or 0),
                "pct_chg": float(r["pct_chg"] or 0),
                "vol": float(r["vol"] or 0),
                "amount": float(r["amount"] or 0),
                "is_live": False,
            }

    if include_live and len(future_dates) < 3 and clean:
        today_iso = datetime.date.today().isoformat()
        if today_iso > base_date and today_iso not in future_dates:
            live_map = _fetch_tencent_live_map(clean)
            live_dates = {v["trade_date"] for v in live_map.values() if v.get("trade_date")}
            if today_iso in live_dates:
                future_dates = future_dates + [today_iso]
                has_live = True
                for tc, bar in live_map.items():
                    if bar.get("trade_date") == today_iso:
                        matrix[tc][today_iso] = bar

    return future_dates[:3], matrix, has_live


def _calc_item_perf(
    item: Dict[str, Any],
    base_date: str,
    future_dates: List[str],
    matrix: Dict[str, Dict[str, Dict[str, Any]]],
) -> Dict[str, Any]:
    tc = item["ts_code"]
    bars = matrix.get(tc, {})
    base_bar = bars.get(base_date)
    base_close = float(item.get("close_price") or (base_bar["close"] if base_bar else 0) or 0)
    ref_price = float(item.get("ref_price") or base_close or 0)
    if base_close <= 0 and ref_price > 0:
        base_close = ref_price

    perf: Dict[str, Any] = {
        "base_close": round(base_close, 3) if base_close else None,
        "ref_price": round(ref_price, 3) if ref_price else None,
        "day0_from_ref_pct": round((base_close / ref_price - 1) * 100, 2) if ref_price > 0 and base_close > 0 else None,
        "t1_date": future_dates[0] if len(future_dates) >= 1 else None,
        "t2_date": future_dates[1] if len(future_dates) >= 2 else None,
        "t3_date": future_dates[2] if len(future_dates) >= 3 else None,
        "t1_open_pct": None,
        "t1_high_pct": None,
        "t1_low_pct": None,
        "t1_close_pct": None,
        "t1_day_pct": None,
        "t1_is_live": False,
        "t2_close_pct": None,
        "t3_close_pct": None,
        "max_3d_pct": None,
        "min_3d_pct": None,
        "latest_price": None,
        "latest_cum_pct": None,
    }
    if ref_price <= 0 or not future_dates:
        return perf

    max_hi = None
    min_lo = None
    for idx, dt in enumerate(future_dates[:3]):
        b = bars.get(dt)
        if not b or b["close"] <= 0:
            continue
        c_pct = round((b["close"] / ref_price - 1) * 100, 2)
        h_pct = round((b["high"] / ref_price - 1) * 100, 2) if b["high"] > 0 else c_pct
        l_pct = round((b["low"] / ref_price - 1) * 100, 2) if b["low"] > 0 else c_pct
        o_pct = round((b["open"] / ref_price - 1) * 100, 2) if b["open"] > 0 else c_pct
        max_hi = h_pct if max_hi is None else max(max_hi, h_pct)
        min_lo = l_pct if min_lo is None else min(min_lo, l_pct)
        perf["latest_price"] = round(b["close"], 3)
        perf["latest_cum_pct"] = c_pct

        if idx == 0:
            perf["t1_open_pct"] = o_pct
            perf["t1_high_pct"] = h_pct
            perf["t1_low_pct"] = l_pct
            perf["t1_close_pct"] = c_pct
            perf["t1_day_pct"] = round(b["pct_chg"], 2)
            perf["t1_is_live"] = bool(b.get("is_live"))
        elif idx == 1:
            perf["t2_close_pct"] = c_pct
        elif idx == 2:
            perf["t3_close_pct"] = c_pct

    perf["max_3d_pct"] = max_hi
    perf["min_3d_pct"] = min_lo
    return perf


def _avg(vals: List[Optional[float]]) -> Optional[float]:
    valid = [v for v in vals if v is not None]
    if not valid:
        return None
    return round(sum(valid) / len(valid), 2)


def _evaluate_hypothesis(
    hyp: Dict[str, Any],
    base_date: str,
    future_dates: List[str],
    matrix: Dict[str, Dict[str, Dict[str, Any]]],
    items_by_code: Dict[str, Dict[str, Any]],
) -> Tuple[str, Dict[str, Any]]:
    """Auto-evaluate a hypothesis using T+1..T+3 realized data."""
    direction = hyp.get("direction") or "bullish"
    watch_raw = _jload(hyp.get("watch_codes_json"), [])

    def _code_t1(code: str) -> Tuple[Optional[float], Optional[float], Optional[float]]:
        if not future_dates:
            return None, None, None
        dt1 = future_dates[0]
        bars = matrix.get(code, {})
        b1 = bars.get(dt1)
        if not b1 or b1["close"] <= 0:
            return None, None, None
        it = items_by_code.get(code)
        base_bar = bars.get(base_date)
        ref = float((it or {}).get("ref_price") or (base_bar["close"] if base_bar else 0) or 0)
        if ref <= 0:
            return round(b1["pct_chg"], 2), round(b1["pct_chg"], 2), None
        c1 = round((b1["close"] / ref - 1) * 100, 2)
        h1 = round((b1["high"] / ref - 1) * 100, 2) if b1["high"] > 0 else c1
        # Latest cumulative
        cum = c1
        for dt in reversed(future_dates):
            bx = bars.get(dt)
            if bx and bx["close"] > 0:
                cum = round((bx["close"] / ref - 1) * 100, 2)
                break
        return c1, h1, cum

    if not future_dates:
        return hyp.get("status") or "pending", {"t1_ready": False, "details": []}

    if direction == "compare" and isinstance(watch_raw, dict):
        a_codes = watch_raw.get("a") or []
        b_codes = watch_raw.get("b") or []
        a_stats = [(c, *_code_t1(c)) for c in a_codes]
        b_stats = [(c, *_code_t1(c)) for c in b_codes]
        a_t1 = _avg([x[1] for x in a_stats])
        b_t1 = _avg([x[1] for x in b_stats])
        a_cum = _avg([x[3] for x in a_stats])
        b_cum = _avg([x[3] for x in b_stats])
        metrics = {
            "t1_ready": a_t1 is not None and b_t1 is not None,
            "a_label": watch_raw.get("a_label", "A组"),
            "b_label": watch_raw.get("b_label", "B组"),
            "a_t1_pct": a_t1,
            "b_t1_pct": b_t1,
            "delta_t1_pct": round(a_t1 - b_t1, 2) if (a_t1 is not None and b_t1 is not None) else None,
            "a_cum_pct": a_cum,
            "b_cum_pct": b_cum,
        }
        if a_t1 is None or b_t1 is None:
            return "pending", metrics
        diff = a_t1 - b_t1
        if diff >= 1.0:
            st = "hit"
        elif diff <= -1.0:
            st = "miss"
        else:
            st = "partial"
        return st, metrics

    codes = watch_raw if isinstance(watch_raw, list) else []
    details = []
    for c in codes:
        c1, h1, cum = _code_t1(c)
        nm = (items_by_code.get(c) or {}).get("name") or c
        details.append({"ts_code": c, "name": nm, "t1_pct": c1, "t1_high_pct": h1, "cum_pct": cum})

    avg_t1 = _avg([d["t1_pct"] for d in details])
    avg_h1 = _avg([d["t1_high_pct"] for d in details])
    avg_cum = _avg([d["cum_pct"] for d in details])
    red_cnt = sum(1 for d in details if d["t1_pct"] is not None and d["t1_pct"] > 0)
    valid_cnt = sum(1 for d in details if d["t1_pct"] is not None)
    metrics = {
        "t1_ready": valid_cnt > 0,
        "avg_t1_pct": avg_t1,
        "avg_t1_high_pct": avg_h1,
        "avg_cum_pct": avg_cum,
        "red_cnt": red_cnt,
        "valid_cnt": valid_cnt,
        "details": details,
    }
    if valid_cnt == 0 or avg_t1 is None:
        return "pending", metrics

    if direction == "bearish":
        if avg_t1 <= -0.8:
            st = "hit"
        elif avg_t1 <= 1.2:
            st = "partial"
        else:
            st = "miss"
    else:
        if avg_t1 >= 1.5 or (avg_h1 is not None and avg_h1 >= 4.0 and avg_t1 >= 0):
            st = "hit"
        elif avg_t1 >= -0.8:
            st = "partial"
        else:
            st = "miss"
    return st, metrics


def _collect_hyp_codes(hyp_rows: List[sqlite3.Row]) -> List[str]:
    codes: List[str] = []
    for r in hyp_rows:
        raw = _jload(r["watch_codes_json"], [])
        if isinstance(raw, list):
            codes.extend([str(c) for c in raw if c])
        elif isinstance(raw, dict):
            codes.extend([str(c) for c in (raw.get("a") or []) if c])
            codes.extend([str(c) for c in (raw.get("b") or []) if c])
    return codes


def upsert_decision_session(conn: sqlite3.Connection, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Create or update a full decision session atomically (session + items + hypotheses)."""
    trade_date = str(payload.get("trade_date") or "").strip()
    if not trade_date:
        raise ValueError("trade_date 不能为空")
    session_type = str(payload.get("session_type") or "switch").strip()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    existing = conn.execute(
        "SELECT id FROM decision_sessions WHERE trade_date=? AND session_type=?",
        (trade_date, session_type),
    ).fetchone()

    if existing:
        sid = int(existing["id"])
        conn.execute(
            """
            UPDATE decision_sessions
            SET title=?, regime_summary=?, sold_json=?, bought_json=?,
                lhb_summary_json=?, discussion_md=?, verdict_summary=?, status=?, updated_at=?
            WHERE id=?
            """,
            (
                str(payload.get("title") or ""),
                str(payload.get("regime_summary") or ""),
                _jdumps(payload.get("sold") or {}),
                _jdumps(payload.get("bought") or {}),
                _jdumps(payload.get("lhb_summary") or {}),
                str(payload.get("discussion_md") or ""),
                str(payload.get("verdict_summary") or ""),
                str(payload.get("status") or "open"),
                now_str,
                sid,
            ),
        )
    else:
        cur = conn.execute(
            """
            INSERT INTO decision_sessions (
                trade_date, session_type, title, regime_summary,
                sold_json, bought_json, lhb_summary_json, discussion_md,
                verdict_summary, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trade_date,
                session_type,
                str(payload.get("title") or f"{trade_date} 实战换仓决策"),
                str(payload.get("regime_summary") or ""),
                _jdumps(payload.get("sold") or {}),
                _jdumps(payload.get("bought") or {}),
                _jdumps(payload.get("lhb_summary") or {}),
                str(payload.get("discussion_md") or ""),
                str(payload.get("verdict_summary") or ""),
                str(payload.get("status") or "open"),
                now_str,
                now_str,
            ),
        )
        sid = int(cur.lastrowid)

    # Replace items if provided
    if "items" in payload and payload["items"] is not None:
        conn.execute("DELETE FROM decision_items WHERE session_id=?", (sid,))
        for idx, it in enumerate(payload["items"]):
            tc = str(it.get("ts_code") or "").strip().upper()
            if not tc:
                continue
            name = str(it.get("name") or "").strip()
            if not name:
                row = conn.execute("SELECT name FROM stock_basic WHERE ts_code=?", (tc,)).fetchone()
                name = row["name"] if row else tc
            close_p = float(it.get("close_price") or 0)
            if close_p <= 0:
                b0 = conn.execute(
                    "SELECT close FROM daily_bars WHERE ts_code=? AND trade_date=?",
                    (tc, trade_date),
                ).fetchone()
                if b0 and b0["close"]:
                    close_p = float(b0["close"])
            ref_p = float(it.get("ref_price") or close_p or 0)
            conn.execute(
                """
                INSERT OR REPLACE INTO decision_items (
                    session_id, ts_code, name, role, source_pool, grade,
                    sector_tag, zt_quality_tag, ref_price, close_price,
                    stop_price, reason, snapshots_json, sort_order
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    tc,
                    name,
                    str(it.get("role") or "candidate"),
                    str(it.get("source_pool") or ""),
                    str(it.get("grade") or ""),
                    str(it.get("sector_tag") or ""),
                    str(it.get("zt_quality_tag") or ""),
                    ref_p,
                    close_p,
                    it.get("stop_price"),
                    str(it.get("reason") or ""),
                    _jdumps(it.get("snapshots") or []),
                    int(it.get("sort_order", idx)),
                ),
            )

    # Replace hypotheses if provided
    if "hypotheses" in payload and payload["hypotheses"] is not None:
        conn.execute("DELETE FROM decision_hypotheses WHERE session_id=?", (sid,))
        for h in payload["hypotheses"]:
            claim = str(h.get("claim") or "").strip()
            if not claim:
                continue
            conn.execute(
                """
                INSERT INTO decision_hypotheses (
                    session_id, trade_date, owner, category, claim, direction,
                    watch_codes_json, expected_rule, status, manual_override,
                    auto_metrics_json, verdict_note, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    trade_date,
                    str(h.get("owner") or "consensus"),
                    str(h.get("category") or "theme"),
                    claim,
                    str(h.get("direction") or "bullish"),
                    _jdumps(h.get("watch_codes") if "watch_codes" in h else []),
                    str(h.get("expected_rule") or ""),
                    str(h.get("status") or "pending"),
                    int(bool(h.get("manual_override", False))),
                    _jdumps(h.get("auto_metrics") or {}),
                    str(h.get("verdict_note") or ""),
                    now_str,
                ),
            )

    return get_session_detail(conn, sid, include_live=False)


def get_session_detail(
    conn: sqlite3.Connection,
    session_id: int,
    include_live: bool = True,
) -> Dict[str, Any]:
    srow = conn.execute("SELECT * FROM decision_sessions WHERE id=?", (session_id,)).fetchone()
    if not srow:
        raise KeyError(f"Session {session_id} not found")

    item_rows = conn.execute(
        "SELECT * FROM decision_items WHERE session_id=? ORDER BY sort_order ASC, id ASC",
        (session_id,),
    ).fetchall()
    hyp_rows = conn.execute(
        "SELECT * FROM decision_hypotheses WHERE session_id=? ORDER BY id ASC",
        (session_id,),
    ).fetchall()

    base_date = srow["trade_date"]
    all_codes = [r["ts_code"] for r in item_rows] + _collect_hyp_codes(hyp_rows)
    future_dates, matrix, has_live = _get_bars_matrix(conn, all_codes, base_date, include_live=include_live)

    # Enrich items
    items: List[Dict[str, Any]] = []
    items_by_code: Dict[str, Dict[str, Any]] = {}
    for r in item_rows:
        d = dict(r)
        d["snapshots"] = _jload(d.pop("snapshots_json", "[]"), [])
        d["perf"] = _calc_item_perf(d, base_date, future_dates, matrix)
        items.append(d)
        # Prefer bought/candidate over anchor if duplicate code
        if d["ts_code"] not in items_by_code or d["role"] in ("bought", "candidate"):
            items_by_code[d["ts_code"]] = d

    # Also resolve names for watch_codes not in decision_items
    extra_codes = [c for c in set(all_codes) if c not in items_by_code]
    if extra_codes:
        ph = ",".join("?" * len(extra_codes))
        for r in conn.execute(f"SELECT ts_code, name FROM stock_basic WHERE ts_code IN ({ph})", extra_codes).fetchall():
            items_by_code[r["ts_code"]] = {"ts_code": r["ts_code"], "name": r["name"], "ref_price": 0}

    # Group rollups
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for it in items:
        groups[it["role"]].append(it)

    def _grp_stat(role: str) -> Dict[str, Any]:
        lst = groups.get(role, [])
        t1s = [x["perf"]["t1_close_pct"] for x in lst]
        h1s = [x["perf"]["t1_high_pct"] for x in lst]
        cums = [x["perf"]["latest_cum_pct"] for x in lst]
        valid = [v for v in t1s if v is not None]
        return {
            "count": len(lst),
            "avg_t1_pct": _avg(t1s),
            "avg_t1_high_pct": _avg(h1s),
            "avg_cum_pct": _avg(cums),
            "red_cnt": sum(1 for v in valid if v > 0),
            "valid_cnt": len(valid),
        }

    group_summary = {
        role: _grp_stat(role)
        for role in ("bought", "sold", "candidate", "avoided", "anchor", "special_batch")
        if groups.get(role)
    }

    bought_t1 = group_summary.get("bought", {}).get("avg_t1_pct")
    cand_t1 = group_summary.get("candidate", {}).get("avg_t1_pct")
    avoid_t1 = group_summary.get("avoided", {}).get("avg_t1_pct")
    sold_t1 = group_summary.get("sold", {}).get("avg_t1_pct")

    alpha_summary = {
        "has_t1": len(future_dates) >= 1,
        "has_live": has_live,
        "future_dates": future_dates,
        "bought_vs_candidates_t1": round(bought_t1 - cand_t1, 2)
        if (bought_t1 is not None and cand_t1 is not None)
        else None,
        "bought_vs_avoided_t1": round(bought_t1 - avoid_t1, 2)
        if (bought_t1 is not None and avoid_t1 is not None)
        else None,
        "sold_avoid_drop_t1": round(-sold_t1, 2) if sold_t1 is not None else None,
        "bought_t1_pct": bought_t1,
        "candidate_avg_t1_pct": cand_t1,
        "avoided_avg_t1_pct": avoid_t1,
        "sold_after_t1_pct": sold_t1,
    }

    # Evaluate hypotheses
    hypotheses: List[Dict[str, Any]] = []
    for hr in hyp_rows:
        hd = dict(hr)
        auto_st, metrics = _evaluate_hypothesis(hd, base_date, future_dates, matrix, items_by_code)
        eff_status = hd["status"] if hd["manual_override"] else (auto_st if metrics.get("t1_ready") else hd["status"])
        hd["watch_codes"] = _jload(hd.pop("watch_codes_json", "[]"), [])
        hd["auto_metrics"] = metrics
        hd["effective_status"] = eff_status
        hd["status"] = eff_status
        hypotheses.append(hd)

    # Effective session status
    eff_session_status = srow["status"]
    if len(future_dates) >= 3:
        eff_session_status = "verified"
    elif len(future_dates) >= 1:
        eff_session_status = "partial"

    return {
        "id": srow["id"],
        "trade_date": base_date,
        "session_type": srow["session_type"],
        "title": srow["title"],
        "regime_summary": srow["regime_summary"],
        "sold": _jload(srow["sold_json"], {}),
        "bought": _jload(srow["bought_json"], {}),
        "lhb_summary": _jload(srow["lhb_summary_json"], {}),
        "discussion_md": srow["discussion_md"],
        "verdict_summary": srow["verdict_summary"],
        "status": eff_session_status,
        "created_at": srow["created_at"],
        "updated_at": srow["updated_at"],
        "future_dates": future_dates,
        "has_live": has_live,
        "alpha": alpha_summary,
        "group_summary": group_summary,
        "items": items,
        "hypotheses": hypotheses,
    }


def list_journal_overview(conn: sqlite3.Connection, include_live: bool = True) -> Dict[str, Any]:
    """List all sessions + aggregated User-vs-AI hypothesis scorecard."""
    srows = conn.execute(
        "SELECT id FROM decision_sessions ORDER BY trade_date DESC, id DESC LIMIT 40"
    ).fetchall()

    sessions = []
    scorecard = {
        "user": {"hit": 0, "partial": 0, "miss": 0, "pending": 0},
        "ai": {"hit": 0, "partial": 0, "miss": 0, "pending": 0},
        "consensus": {"hit": 0, "partial": 0, "miss": 0, "pending": 0},
    }
    bought_t1_all: List[float] = []
    avoided_t1_all: List[float] = []

    for r in srows:
        det = get_session_detail(conn, int(r["id"]), include_live=include_live)
        for h in det["hypotheses"]:
            ow = h["owner"] if h["owner"] in scorecard else "consensus"
            st = h["status"] if h["status"] in ("hit", "partial", "miss", "pending") else "pending"
            scorecard[ow][st] += 1
        if det["alpha"]["bought_t1_pct"] is not None:
            bought_t1_all.append(det["alpha"]["bought_t1_pct"])
        if det["alpha"]["avoided_avg_t1_pct"] is not None:
            avoided_t1_all.append(det["alpha"]["avoided_avg_t1_pct"])
        sessions.append({
            "id": det["id"],
            "trade_date": det["trade_date"],
            "session_type": det["session_type"],
            "title": det["title"],
            "regime_summary": det["regime_summary"],
            "sold": det["sold"],
            "bought": det["bought"],
            "status": det["status"],
            "future_dates": det["future_dates"],
            "has_live": det["has_live"],
            "alpha": det["alpha"],
            "group_summary": det["group_summary"],
            "item_count": len(det["items"]),
            "hypothesis_count": len(det["hypotheses"]),
            "hit_count": sum(1 for h in det["hypotheses"] if h["status"] == "hit"),
            "miss_count": sum(1 for h in det["hypotheses"] if h["status"] == "miss"),
        })

    def _hit_rate(bucket: Dict[str, int]) -> Optional[float]:
        decided = bucket["hit"] + bucket["partial"] + bucket["miss"]
        if decided == 0:
            return None
        return round((bucket["hit"] + 0.5 * bucket["partial"]) / decided * 100, 1)

    for k in scorecard:
        scorecard[k]["hit_rate_pct"] = _hit_rate(scorecard[k])

    return {
        "sessions": sessions,
        "scorecard": scorecard,
        "avg_bought_t1_pct": _avg(bought_t1_all),
        "avg_avoided_t1_pct": _avg(avoided_t1_all),
        "total_sessions": len(sessions),
    }


def update_hypothesis_verdict(
    conn: sqlite3.Connection,
    hyp_id: int,
    status: str,
    verdict_note: str = "",
    manual_override: bool = True,
) -> Dict[str, Any]:
    if status not in ("pending", "hit", "miss", "partial"):
        raise ValueError("status must be pending|hit|miss|partial")
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        """
        UPDATE decision_hypotheses
        SET status=?, verdict_note=?, manual_override=?, updated_at=?
        WHERE id=?
        """,
        (status, verdict_note, int(bool(manual_override)), now_str, hyp_id),
    )
    row = conn.execute("SELECT * FROM decision_hypotheses WHERE id=?", (hyp_id,)).fetchone()
    if not row:
        raise KeyError(f"Hypothesis {hyp_id} not found")
    return dict(row)


def audit_special_batch(conn: sqlite3.Connection, trade_date: str) -> Dict[str, Any]:
    """Empirical T+1..T+3 audit of a historical Special scan batch grouped by grade & ZT quality."""
    scfg = get_special_config(conn)
    sres = scan_special_candidates(conn, trade_date, scfg, use_live_quotes=False)
    matches = sres.get("matches") or []
    codes = [m["ts_code"] for m in matches]
    future_dates, matrix, _ = _get_bars_matrix(conn, codes, trade_date, include_live=False)

    items = []
    for m in matches:
        perf = _calc_item_perf(
            {"ts_code": m["ts_code"], "ref_price": m.get("close"), "close_price": m.get("close")},
            trade_date,
            future_dates,
            matrix,
        )
        items.append({
            "ts_code": m["ts_code"],
            "name": m["name"],
            "grade": m.get("pattern_grade", ""),
            "score": m.get("pattern_score", 0),
            "doji_shape": m.get("doji_shape", ""),
            "shrink_pct": m.get("shrink_pct", 0),
            "pos_tag": m.get("pos_tag", ""),
            "zt_quality_tag": m.get("zt_quality_tag") or "普通",
            "zt_seal_retain_pct": m.get("zt_seal_retain_pct"),
            "zt_open_times": m.get("zt_open_times"),
            "industry": m.get("industry", ""),
            "reason": m.get("reason", ""),
            "close": m.get("close", 0),
            "perf": perf,
        })

    items.sort(key=lambda x: x["perf"]["t1_close_pct"] if x["perf"]["t1_close_pct"] is not None else -999, reverse=True)

    def _bucket(lst: List[Dict[str, Any]]) -> Dict[str, Any]:
        t1s = [x["perf"]["t1_close_pct"] for x in lst if x["perf"]["t1_close_pct"] is not None]
        h1s = [x["perf"]["t1_high_pct"] for x in lst if x["perf"]["t1_high_pct"] is not None]
        return {
            "count": len(lst),
            "avg_t1_close": _avg(t1s),
            "avg_t1_high": _avg(h1s),
            "red_cnt": sum(1 for v in t1s if v > 0),
            "win_rate_pct": round(sum(1 for v in t1s if v > 0) / len(t1s) * 100, 1) if t1s else None,
            "surge5_cnt": sum(1 for v in h1s if v >= 5.0),
            "zt_cnt": sum(1 for v in t1s if v >= 9.5),
            "drop3_cnt": sum(1 for v in t1s if v <= -3.0),
        }

    by_grade = {g: _bucket([x for x in items if x["grade"] == g]) for g in ("S", "A", "B")}
    qtags = sorted({x["zt_quality_tag"] for x in items})
    by_quality = {q: _bucket([x for x in items if x["zt_quality_tag"] == q]) for q in qtags}

    return {
        "trade_date": trade_date,
        "future_dates": future_dates,
        "summary": _bucket(items),
        "by_grade": by_grade,
        "by_quality": by_quality,
        "items": items,
    }


def fetch_relevant_lhb(
    conn: sqlite3.Connection,
    trade_date: str,
    focus_codes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Fetch official Eastmoney LHB for trade_date and extract focus-related seat linkages."""
    params = urllib.parse.urlencode({
        "sortColumns": "SECURITY_CODE,TRADE_DATE",
        "sortTypes": "1,-1",
        "pageSize": 200,
        "pageNumber": 1,
        "reportName": "RPT_DAILYBILLBOARD_DETAILSNEW",
        "columns": "ALL",
        "filter": f"(TRADE_DATE='{trade_date}')",
    })
    url = f"https://datacenter-web.eastmoney.com/api/data/v1/get?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"})
    raw = json.loads(urllib.request.urlopen(req, timeout=10).read().decode("utf-8"))
    rows = (raw.get("result") or {}).get("data") or []

    dedup: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        code = str(r.get("SECURITY_CODE") or "")
        if not code:
            continue
        if code not in dedup:
            dedup[code] = {
                "code": code,
                "ts_code": f"{code}.{'SH' if code.startswith(('6', '9')) else 'SZ'}",
                "name": r.get("SECURITY_NAME_ABBR") or "",
                "close": r.get("CLOSE_PRICE"),
                "pct_chg": r.get("CHANGE_RATE"),
                "net_wan": round((r.get("BILLBOARD_NET_AMT") or 0) / 1e4, 1),
                "buy_wan": round((r.get("BILLBOARD_BUY_AMT") or 0) / 1e4, 1),
                "sell_wan": round((r.get("BILLBOARD_SELL_AMT") or 0) / 1e4, 1),
                "reason": r.get("EXPLANATION") or "",
            }

    all_items = sorted(dedup.values(), key=lambda x: -(x["net_wan"] or 0))
    focus_set = {c.split(".")[0] for c in (focus_codes or []) if c}
    matched = [x for x in all_items if x["code"] in focus_set] if focus_set else []

    return {
        "trade_date": trade_date,
        "total_stocks": len(all_items),
        "matched_focus": matched,
        "top_net_buy": all_items[:12],
        "top_net_sell": sorted(all_items, key=lambda x: x["net_wan"] or 0)[:10],
    }
