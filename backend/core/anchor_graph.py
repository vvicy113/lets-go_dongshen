"""
AlphaReview V3 P2 — Five-Role Stock Anchor Graph & Intraday Lead-Lag Linkage Engine.
Automatically discovers the 5 most actionable anchor peers for any A-share stock:
  1. space_leader    (👑 空间高标锚): highest recent lianban / theme ceiling leader
  2. intraday_pioneer(⚡ 日内先锋锚): earliest & strongest sealed ZT stock in same theme today
  3. trend_core      (🛡️ 趋势中军锚): high-turnover institutional trend anchor above MA10
  4. sibling_lead    (👯 亲兄弟/共振锚): highest entity/clan + intraday 1~3min lead-lag resonance
  5. risk_canary     (☠️ 负反馈警报锚): same-sector limit-down, heavy drop, or high-open-times rotten board
Scoring fuses 4 layers:
  - S_theme   (30%): weighted Jaccard on clean concepts + 2x KPL/ZT reason themes
  - S_entity  (20%): same industry + rare shared clan characters/prefixes + board match
  - S_daily   (20%): 20-day return correlation + 60-day co-limit-up resonance
  - S_leadlag (30%): recent 5-day intraday minute lead-lag cross-correlation (tau in 0..3 min)
"""
import datetime
import json
import math
import sqlite3
import threading
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.core.concept_repo import is_noise_concept, split_concept_text
from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.live_market import _build_live_bundle, _direct_get_json, get_market_session_info
from backend.core.stock_utils import extract_reason_themes
from backend.ingestion.minute_extractor import get_intraday_1min

_MINUTE_5D_CACHE_LOCK = threading.Lock()
_MINUTE_5D_CACHE: Dict[str, Tuple[float, Dict[str, List[Tuple[str, float]]]]] = {}
_MINUTE_5D_TTL = 300.0

GENERIC_NAME_CHARS = set("股份集团科技电子智能新材网络通控股实业发展产业投资国际能源医药生物化工机械设备电气汽车软件技术文化传媒商业贸易金融证券银行保险建设工程环保材料光电精密高科装备动力")

ROLE_META = {
    "space_leader": {"label": "空间高标锚", "short": "高标锚", "icon": "👑", "color": "amber"},
    "intraday_pioneer": {"label": "日内先锋锚", "short": "先锋锚", "icon": "⚡", "color": "red"},
    "trend_core": {"label": "趋势中军锚", "short": "中军锚", "icon": "🛡️", "color": "cyan"},
    "sibling_lead": {"label": "亲兄弟/共振锚", "short": "共振锚", "icon": "👯", "color": "purple"},
    "risk_canary": {"label": "负反馈警报锚", "short": "警报锚", "icon": "☠️", "color": "emerald"},
    "pinned": {"label": "人工钉选锚", "short": "钉选锚", "icon": "📌", "color": "blue"},
}


def _clean_concepts(raw: str) -> Set[str]:
    out = set()
    for c in split_concept_text(raw or ""):
        if not c or is_noise_concept(c):
            continue
        if any(k in c for k in ("预增", "预减", "中报", "年报", "季报", "扭亏", "分红", "转债", "百元股", "昨日", "连板")):
            continue
        out.add(c)
    return out


def _distinctive_name_chars(name: str) -> Set[str]:
    s = (name or "").replace("ST", "").replace("*ST", "").replace("Ａ", "").replace("A", "").strip()
    return {ch for ch in s if "\u4e00" <= ch <= "\u9fff" and ch not in GENERIC_NAME_CHARS}


def _pearson(xs: List[float], ys: List[float]) -> float:
    n = min(len(xs), len(ys))
    if n < 5:
        return 0.0
    mx = sum(xs[:n]) / n
    my = sum(ys[:n]) / n
    num = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    dx = math.sqrt(sum((xs[i] - mx) ** 2 for i in range(n)))
    dy = math.sqrt(sum((ys[i] - my) ** 2 for i in range(n)))
    if dx <= 1e-9 or dy <= 1e-9:
        return 0.0
    return num / (dx * dy)


def _ts_to_tencent_sym(ts_code: str) -> str:
    parts = ts_code.strip().upper().split(".")
    if len(parts) == 2:
        sym, ex = parts[0], parts[1].lower()
        return f"{ex}{sym}"
    return ts_code.lower()


def _get_recent_5d_min_returns(ts_code: str, allow_network: bool = True) -> Dict[str, List[Tuple[str, float]]]:
    """Return {date_iso: [(hhmm, ret_pct), ...]} for recent 5 days using 5-min TTL cache."""
    now_ts = time.time()
    with _MINUTE_5D_CACHE_LOCK:
        cached = _MINUTE_5D_CACHE.get(ts_code)
        if cached and (now_ts - cached[0]) < _MINUTE_5D_TTL:
            return cached[1]
    if not allow_network:
        return {}
    out: Dict[str, List[Tuple[str, float]]] = {}
    try:
        sym = _ts_to_tencent_sym(ts_code)
        data = _direct_get_json(
            "https://web.ifzq.gtimg.cn/appstock/app/day/query",
            {"code": sym},
            timeout=3.5,
        )
        days_list = ((data or {}).get("data") or {}).get(sym, {}).get("data") or []
        for dm in days_list:
            dt_raw = str(dm.get("date") or "")
            if len(dt_raw) == 8:
                td = f"{dt_raw[:4]}-{dt_raw[4:6]}-{dt_raw[6:8]}"
            else:
                continue
            pts = dm.get("data") or []
            prev_p = float(dm.get("prec") or 0.0)
            seq: List[Tuple[str, float]] = []
            for row in pts:
                sp = str(row).split(" ")
                if len(sp) < 2:
                    continue
                tm = f"{sp[0][:2]}:{sp[0][2:4]}" if len(sp[0]) >= 4 else sp[0]
                px = float(sp[1])
                if prev_p > 0 and px > 0:
                    seq.append((tm, (px / prev_p - 1.0) * 100.0))
                if px > 0:
                    prev_p = px
            if len(seq) >= 30:
                out[td] = seq
    except Exception:
        pass
    with _MINUTE_5D_CACHE_LOCK:
        if len(_MINUTE_5D_CACHE) > 250:
            oldest = sorted(_MINUTE_5D_CACHE.items(), key=lambda kv: kv[1][0])[:100]
            for k, _ in oldest:
                _MINUTE_5D_CACHE.pop(k, None)
        _MINUTE_5D_CACHE[ts_code] = (now_ts, out)
    return out


def _compute_intraday_leadlag(
    target_days: Dict[str, List[Tuple[str, float]]],
    anchor_days: Dict[str, List[Tuple[str, float]]],
) -> Tuple[float, int]:
    """
    Compute max positive intraday minute cross-correlation for lags tau in {0, 1, 2, 3} min
    where anchor leads target by tau minutes, plus pulse co-movement bonus.
    Returns (leadlag_score_0_100, best_lead_mins).
    """
    common_dates = sorted(set(target_days.keys()) & set(anchor_days.keys()))[-3:]
    if not common_dates:
        return 0.0, 0

    best_corr = 0.0
    best_lag = 0
    pulse_hits = 0
    pulse_total = 0

    for lag in (0, 1, 2, 3):
        ax_all: List[float] = []
        tx_all: List[float] = []
        for td in common_dates:
            t_seq = target_days[td]
            a_seq = anchor_days[td]
            t_map = {tm: r for tm, r in t_seq}
            # Align by index position (1-min bars are ordered identically)
            n = min(len(t_seq), len(a_seq))
            if n < 40:
                continue
            for i in range(0, n - lag):
                a_r = a_seq[i][1]
                t_r = t_seq[i + lag][1]
                ax_all.append(a_r)
                tx_all.append(t_r)
                if lag == 1 and a_r >= 0.7:
                    pulse_total += 1
                    # Check if target rose meaningfully within next 0..3 mins
                    fut = sum(t_seq[j][1] for j in range(i, min(n, i + 4)))
                    if fut >= 0.45:
                        pulse_hits += 1
        c = _pearson(ax_all, tx_all)
        # Prefer slight positive lag if nearly tied (captures leader -> follower)
        eff = c + (0.015 if lag in (1, 2) and c > 0.15 else 0.0)
        if eff > best_corr:
            best_corr = eff
            best_lag = lag

    corr_part = max(0.0, min(75.0, (best_corr / 0.55) * 75.0))
    pulse_part = (pulse_hits / pulse_total * 25.0) if pulse_total >= 2 else 0.0
    return round(min(100.0, corr_part + pulse_part), 1), best_lag


def _get_stock_theme_profile(conn: sqlite3.Connection, ts_codes: List[str]) -> Dict[str, Dict[str, Any]]:
    if not ts_codes:
        return {}
    ph = ",".join("?" for _ in ts_codes)
    prof: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute(
        f"SELECT ts_code, name, industry, board, concepts, circ_mv, is_st FROM stock_basic WHERE ts_code IN ({ph})",
        ts_codes,
    ).fetchall():
        prof[r["ts_code"]] = {
            "ts_code": r["ts_code"],
            "name": r["name"] or "",
            "industry": r["industry"] or "",
            "board": r["board"] or "main",
            "concepts": _clean_concepts(r["concepts"] or ""),
            "kpl_themes": set(),
            "circ_mv": float(r["circ_mv"] or 0.0),
            "is_st": int(r["is_st"] or 0),
        }

    # Add recent KPL themes & ZT reason themes (last 45 days)
    for r in conn.execute(
        f"""
        SELECT ts_code, reason, kpl_theme
        FROM limit_up_records
        WHERE ts_code IN ({ph})
          AND trade_date >= date((SELECT COALESCE(MAX(trade_date), date('now')) FROM limit_up_records), '-45 days')
        """,
        ts_codes,
    ).fetchall():
        p = prof.get(r["ts_code"])
        if not p:
            continue
        for t in extract_reason_themes(r["reason"] or ""):
            if t and not is_noise_concept(t):
                p["kpl_themes"].add(t)
        for t in split_concept_text(r["kpl_theme"] or ""):
            if t and not is_noise_concept(t):
                p["kpl_themes"].add(t)

    for r in conn.execute(
        f"""
        SELECT ts_code, concept_name
        FROM kpl_stock_logic
        WHERE ts_code IN ({ph})
          AND trade_date >= date((SELECT COALESCE(MAX(trade_date), date('now')) FROM kpl_stock_logic), '-20 days')
        """,
        ts_codes,
    ).fetchall():
        p = prof.get(r["ts_code"])
        if p and r["concept_name"] and not is_noise_concept(r["concept_name"]):
            p["kpl_themes"].add(r["concept_name"])

    return prof


def compute_anchor_links_for_stock(
    conn: sqlite3.Connection,
    ts_code: str,
    trade_date: Optional[str] = None,
    use_intraday_leadlag: bool = True,
    persist: bool = True,
) -> List[Dict[str, Any]]:
    """Compute and optionally persist top 24 anchor linkage edges for `ts_code`."""
    ts_code = ts_code.strip().upper()
    if not trade_date:
        r = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
        trade_date = r[0] if (r and r[0]) else datetime.date.today().isoformat()

    t_prof_map = _get_stock_theme_profile(conn, [ts_code])
    t_prof = t_prof_map.get(ts_code)
    if not t_prof:
        return []

    # 1. Gather candidate codes sharing industry, KPL theme, or clean concepts
    cand_set: Set[str] = set()
    if t_prof["industry"]:
        for r in conn.execute(
            "SELECT ts_code FROM stock_basic WHERE industry=? AND is_st=0 AND ts_code != ? ORDER BY COALESCE(activity_score, 0) DESC LIMIT 60",
            (t_prof["industry"], ts_code),
        ).fetchall():
            cand_set.add(r["ts_code"])

    # Also match stocks sharing rare distinctive name characters (e.g., 东信/东方) in similar sectors
    t_chars = _distinctive_name_chars(t_prof["name"])
    if len(t_prof["name"]) >= 2:
        prefix2 = t_prof["name"][:2]
        if not any(ch in GENERIC_NAME_CHARS for ch in prefix2):
            for r in conn.execute(
                "SELECT ts_code FROM stock_basic WHERE name LIKE ? AND is_st=0 AND ts_code != ? LIMIT 15",
                (f"{prefix2}%", ts_code),
            ).fetchall():
                cand_set.add(r["ts_code"])

    # Shared recent ZT reason themes (strongest short-term sympathy candidates!)
    all_themes = list(t_prof["kpl_themes"])[:8] + list(t_prof["concepts"])[:6]
    if all_themes:
        ph_t = ",".join("?" for _ in all_themes)
        for r in conn.execute(
            f"""
            SELECT ts_code, COUNT(*) AS hit
            FROM limit_up_themes
            WHERE theme_name IN ({ph_t})
              AND ts_code != ?
              AND trade_date >= date(?, '-45 days')
            GROUP BY ts_code
            ORDER BY hit DESC
            LIMIT 60
            """,
            [*all_themes, ts_code, trade_date],
        ).fetchall():
            cand_set.add(r["ts_code"])

        # Shared concepts in stock_concept_index
        for r in conn.execute(
            f"""
            SELECT sci.ts_code, COUNT(*) AS hit
            FROM stock_concept_index sci
            JOIN stock_basic sb ON sb.ts_code = sci.ts_code AND sb.is_st = 0
            WHERE sci.concept_name IN ({ph_t}) AND sci.ts_code != ?
            GROUP BY sci.ts_code
            ORDER BY hit DESC, COALESCE(sb.activity_score, 0) DESC
            LIMIT 60
            """,
            [*all_themes, ts_code],
        ).fetchall():
            cand_set.add(r["ts_code"])

    cand_list = list(cand_set)[:120]
    if not cand_list:
        return []

    c_profs = _get_stock_theme_profile(conn, cand_list)

    # 2. Load recent 20-day daily returns for target + candidates in ONE query
    dates_20 = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date <= ? ORDER BY trade_date DESC LIMIT 20",
            (trade_date,),
        ).fetchall()
    ]
    dates_20.reverse()
    all_codes = [ts_code] + cand_list
    ph_c = ",".join("?" for _ in all_codes)
    ret_map: Dict[str, Dict[str, float]] = defaultdict(dict)
    amt_map: Dict[str, List[float]] = defaultdict(list)
    if dates_20:
        for r in conn.execute(
            f"""
            SELECT ts_code, trade_date, pct_chg, amount
            FROM daily_bars
            WHERE ts_code IN ({ph_c}) AND trade_date >= ? AND trade_date <= ?
            """,
            [*all_codes, dates_20[0], dates_20[-1]],
        ).fetchall():
            ret_map[r["ts_code"]][r["trade_date"]] = float(r["pct_chg"] or 0.0)
            amt_map[r["ts_code"]].append(float(r["amount"] or 0.0))

    # 3. Co-limit-up count in last 60 days
    t_zt_dates = {
        r[0]
        for r in conn.execute(
            "SELECT trade_date FROM limit_up_records WHERE ts_code=? AND trade_date >= date(?, '-60 days')",
            (ts_code, trade_date),
        ).fetchall()
    }
    co_zt_counts: Dict[str, int] = defaultdict(int)
    if t_zt_dates:
        ph_d = ",".join("?" for _ in t_zt_dates)
        for r in conn.execute(
            f"SELECT ts_code, COUNT(*) AS cnt FROM limit_up_records WHERE trade_date IN ({ph_d}) AND ts_code IN ({ph_c}) GROUP BY ts_code",
            [*t_zt_dates, *all_codes],
        ).fetchall():
            co_zt_counts[r["ts_code"]] = int(r["cnt"] or 0)

    # Score Layers 1-3 for all candidates
    t_rets = ret_map.get(ts_code, {})
    t_all_tags = t_prof["concepts"] | t_prof["kpl_themes"]
    scored: List[Dict[str, Any]] = []

    for c_code in cand_list:
        cp = c_profs.get(c_code)
        if not cp or cp["is_st"]:
            continue
        # Liquidity filter: skip ultra-illiquid micro caps (< 40M avg daily turnover) unless same industry
        avg_amt = (sum(amt_map[c_code]) / len(amt_map[c_code])) if amt_map[c_code] else 0.0
        if avg_amt > 0 and avg_amt < 3.5e7 and cp["industry"] != t_prof["industry"]:
            continue

        # Layer 1: Theme score (0..100)
        c_all_tags = cp["concepts"] | cp["kpl_themes"]
        shared_kpl = t_prof["kpl_themes"] & cp["kpl_themes"]
        shared_con = t_all_tags & c_all_tags
        union_con = t_all_tags | c_all_tags
        jacc = (len(shared_con) / max(1, len(union_con))) if union_con else 0.0
        theme_score = min(100.0, jacc * 130.0 + len(shared_kpl) * 26.0 + min(30.0, len(shared_con) * 8.0))

        # Layer 2: Entity / industry / clan score (0..100)
        same_ind = bool(t_prof["industry"] and cp["industry"] == t_prof["industry"])
        entity_score = 45.0 if same_ind else 0.0
        c_chars = _distinctive_name_chars(cp["name"])
        shared_chars = t_chars & c_chars
        if len(shared_chars) >= 2:
            entity_score += 48.0 if same_ind else 32.0
        elif len(shared_chars) == 1 and same_ind:
            entity_score += 22.0
        if t_prof["name"][:2] == cp["name"][:2] and len(t_prof["name"]) >= 2:
            entity_score += 30.0
        if cp["board"] == t_prof["board"]:
            entity_score += 7.0
        entity_score = min(100.0, entity_score)

        # Layer 3: Daily return correlation + co-limit-up (0..100)
        c_rets = ret_map.get(c_code, {})
        common_d = [d for d in dates_20 if d in t_rets and d in c_rets]
        r_corr = _pearson([t_rets[d] for d in common_d], [c_rets[d] for d in common_d]) if len(common_d) >= 6 else 0.0
        co_zt = co_zt_counts.get(c_code, 0)
        daily_score = min(100.0, max(0.0, r_corr) * 78.0 + min(30.0, co_zt * 15.0))

        pre_score = theme_score * 0.42 + entity_score * 0.28 + daily_score * 0.30
        if pre_score < 12.0 and not same_ind:
            continue

        shared_tags_list = sorted(shared_kpl) + [x for x in sorted(shared_con) if x not in shared_kpl]
        if same_ind and t_prof["industry"] not in shared_tags_list:
            shared_tags_list.append(t_prof["industry"])

        scored.append(
            {
                "anchor_code": c_code,
                "name": cp["name"],
                "industry": cp["industry"],
                "theme_score": round(theme_score, 1),
                "entity_score": round(entity_score, 1),
                "daily_corr": round(r_corr, 3),
                "daily_score": round(daily_score, 1),
                "leadlag_score": 0.0,
                "lead_mins": 0,
                "pre_score": round(pre_score, 1),
                "shared_tags": shared_tags_list[:5],
            }
        )

    scored.sort(key=lambda x: -x["pre_score"])
    top_cands = scored[:24]

    # 4. Layer 4: Intraday 1-min Lead-Lag resonance on top 10 candidates
    if use_intraday_leadlag and top_cands:
        t_min = _get_recent_5d_min_returns(ts_code, allow_network=True)
        if t_min:
            for item in top_cands[:10]:
                a_min = _get_recent_5d_min_returns(item["anchor_code"], allow_network=True)
                ll_score, lag = _compute_intraday_leadlag(t_min, a_min)
                item["leadlag_score"] = ll_score
                item["lead_mins"] = lag

    # Final 4-layer weighted composite score
    for item in top_cands:
        if item["leadlag_score"] > 0:
            base = (
                item["theme_score"] * 0.30
                + item["entity_score"] * 0.20
                + item["daily_score"] * 0.20
                + item["leadlag_score"] * 0.30
            )
        else:
            base = item["theme_score"] * 0.42 + item["entity_score"] * 0.28 + item["daily_score"] * 0.30
        item["base_score"] = round(min(99.0, base), 1)

    top_cands.sort(key=lambda x: -x["base_score"])

    if persist and top_cands:
        conn.execute("DELETE FROM stock_anchor_links WHERE ts_code = ?", (ts_code,))
        conn.executemany(
            """
            INSERT INTO stock_anchor_links (
                ts_code, anchor_code, base_score, theme_score, entity_score,
                daily_corr, leadlag_score, lead_mins, shared_tags_json, updated_date
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    ts_code,
                    x["anchor_code"],
                    x["base_score"],
                    x["theme_score"],
                    x["entity_score"],
                    x["daily_corr"],
                    x["leadlag_score"],
                    x["lead_mins"],
                    json.dumps(x["shared_tags"], ensure_ascii=False),
                    trade_date,
                )
                for x in top_cands
            ],
        )
    return top_cands


def precompute_active_anchors(conn: sqlite3.Connection, trade_date: Optional[str] = None, limit: int = 260) -> Dict[str, Any]:
    """Nightly incremental anchor graph build for active pool (holdings + plans + Special/Normal/SSP/SSN + recent ZT)."""
    t0 = time.time()
    if not trade_date:
        r = conn.execute("SELECT MAX(trade_date) FROM limit_up_records").fetchone()
        trade_date = r[0] if (r and r[0]) else datetime.date.today().isoformat()

    codes: List[str] = []
    seen: Set[str] = set()

    def _add(rows):
        for r in rows:
            c = r[0]
            if c and c not in seen:
                seen.add(c)
                codes.append(c)

    _add(conn.execute("SELECT ts_code FROM active_positions WHERE status='holding'").fetchall())
    _add(conn.execute("SELECT DISTINCT ts_code FROM trade_plans ORDER BY id DESC LIMIT 30").fetchall())
    _add(conn.execute("SELECT DISTINCT ts_code FROM special_pool_entries WHERE status IN ('active','breakout')").fetchall())
    _add(conn.execute("SELECT DISTINCT ts_code FROM watchlist_items").fetchall())
    _add(
        conn.execute(
            "SELECT DISTINCT ts_code FROM limit_up_records WHERE trade_date >= date(?, '-10 days') AND is_st=0 ORDER BY lianban_days DESC LIMIT 200",
            (trade_date,),
        ).fetchall()
    )

    processed = 0
    links_written = 0
    for code in codes[:limit]:
        # Skip intraday network calls in batch mode so 250 stocks finish in <6s!
        res = compute_anchor_links_for_stock(conn, code, trade_date=trade_date, use_intraday_leadlag=False, persist=True)
        processed += 1
        links_written += len(res)
    conn.commit()
    return {
        "trade_date": trade_date,
        "stocks_processed": processed,
        "links_written": links_written,
        "elapsed_seconds": round(time.time() - t0, 2),
    }


def get_stock_anchors(
    conn: sqlite3.Connection,
    ts_code: str,
    trade_date: Optional[str] = None,
    refresh: bool = False,
) -> Dict[str, Any]:
    """Return 5-role dynamic anchor peers + live quotes/ZT/ZB/DT status + user overrides for `ts_code`."""
    t0 = time.time()
    ts_code = ts_code.strip().upper()
    session = get_market_session_info(conn)
    today_iso = session["today"]
    if not trade_date:
        trade_date = today_iso if session["today_active"] else (
            (conn.execute("SELECT MAX(trade_date) FROM limit_up_records").fetchone() or [today_iso])[0] or today_iso
        )
    is_live = bool(trade_date == today_iso and session["should_use_live"])

    # Load cached edges or compute on-demand (with live 5-day intraday Lead-Lag!)
    cached = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM stock_anchor_links WHERE ts_code=? ORDER BY base_score DESC LIMIT 24",
            (ts_code,),
        ).fetchall()
    ]
    need_recompute = refresh or (len(cached) < 5) or (cached and cached[0]["leadlag_score"] == 0 and cached[0]["updated_date"] < trade_date)
    if need_recompute:
        compute_anchor_links_for_stock(conn, ts_code, trade_date=trade_date, use_intraday_leadlag=True, persist=True)
        conn.commit()
        cached = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM stock_anchor_links WHERE ts_code=? ORDER BY base_score DESC LIMIT 24",
                (ts_code,),
            ).fetchall()
        ]

    # Load user overrides (pins & mutes)
    overrides = {
        r["anchor_code"]: dict(r)
        for r in conn.execute("SELECT * FROM user_anchor_overrides WHERE ts_code=?", (ts_code,)).fetchall()
    }
    muted_codes = {k for k, v in overrides.items() if v["action"] == "mute"}
    pinned_codes = [k for k, v in overrides.items() if v["action"] == "pin"]

    cand_map: Dict[str, Dict[str, Any]] = {}
    for row in cached:
        ac = row["anchor_code"]
        if ac in muted_codes:
            continue
        try:
            tags = json.loads(row["shared_tags_json"] or "[]")
        except Exception:
            tags = []
        cand_map[ac] = {
            "ts_code": ac,
            "base_score": float(row["base_score"] or 0.0),
            "theme_score": float(row["theme_score"] or 0.0),
            "entity_score": float(row["entity_score"] or 0.0),
            "daily_corr": float(row["daily_corr"] or 0.0),
            "leadlag_score": float(row["leadlag_score"] or 0.0),
            "lead_mins": int(row["lead_mins"] or 0),
            "shared_tags": tags,
        }

    # Ensure pinned codes are always included
    for pc in pinned_codes:
        if pc not in cand_map:
            cand_map[pc] = {
                "ts_code": pc,
                "base_score": 95.0,
                "theme_score": 0.0,
                "entity_score": 0.0,
                "daily_corr": 0.0,
                "leadlag_score": 0.0,
                "lead_mins": 0,
                "shared_tags": ["人工钉选"],
            }

    # Dynamically inject today's same-industry / same-theme ZT, ZB, DT & strong movers so
    # intraday_pioneer, sibling_lead, and risk_canary ALWAYS see live movers even if outside static top-24!
    t_prof = _get_stock_theme_profile(conn, [ts_code]).get(ts_code) or {"name": "", "industry": "", "concepts": set(), "kpl_themes": set()}
    t_ind = t_prof.get("industry") or ""
    t_tags = (t_prof.get("kpl_themes") or set()) | (t_prof.get("concepts") or set())
    t_dchars = _distinctive_name_chars(t_prof.get("name") or "")

    def _inject_dynamic_peer(peer_code: str, peer_name: str, peer_ind: str, peer_tags: Set[str], bonus_tag: str) -> None:
        if not peer_code or peer_code == ts_code or peer_code in muted_codes:
            return
        same_ind = bool(t_ind and peer_ind and (peer_ind == t_ind or peer_ind in t_ind or t_ind in peer_ind))
        shared = sorted(t_tags & peer_tags)
        if not same_ind and len(shared) < 1:
            return
        d_chars = _distinctive_name_chars(peer_name) & t_dchars
        ent = (45.0 if same_ind else 0.0) + (48.0 if len(d_chars) >= 2 else (22.0 if len(d_chars) == 1 and same_ind else 0.0))
        thm = min(100.0, len(shared) * 25.0 + (20.0 if same_ind else 0.0))
        if peer_code in cand_map:
            cand_map[peer_code]["entity_score"] = max(cand_map[peer_code]["entity_score"], min(100.0, ent))
            cand_map[peer_code]["theme_score"] = max(cand_map[peer_code]["theme_score"], thm)
        else:
            cand_map[peer_code] = {
                "ts_code": peer_code,
                "base_score": round(min(92.0, thm * 0.45 + ent * 0.45 + 10.0), 1),
                "theme_score": round(thm, 1),
                "entity_score": round(min(100.0, ent), 1),
                "daily_corr": 0.0,
                "leadlag_score": 0.0,
                "lead_mins": 0,
                "shared_tags": (shared[:3] + ([t_ind] if same_ind else []) + [bonus_tag])[:5],
            }

    if is_live:
        live_b = _build_live_bundle(conn, trade_date)
        for it in live_b.get("zt_items") or []:
            ptags = _clean_concepts(it.get("reason") or "") | set(it.get("reason_themes") or [])
            _inject_dynamic_peer(it["ts_code"], it.get("name", ""), it.get("industry", ""), ptags, "当日涨停")
        for it in (live_b.get("broken") or {}).get("limit_down_stocks") or []:
            _inject_dynamic_peer(it["ts_code"], it.get("name", ""), it.get("industry", ""), set(), "同业跌停")
        for it in (live_b.get("broken") or {}).get("intraday_broken") or []:
            _inject_dynamic_peer(it["ts_code"], it.get("name", ""), it.get("industry", ""), set(), "同业炸板")
    else:
        for r in conn.execute(
            "SELECT ts_code, name, industry, reason, concepts FROM limit_up_records WHERE trade_date=? AND is_st=0",
            (trade_date,),
        ).fetchall():
            ptags = set(extract_reason_themes(r["reason"] or "")) | _clean_concepts(r["concepts"] or "")
            _inject_dynamic_peer(r["ts_code"], r["name"], r["industry"] or "", ptags, "当日涨停")
        for r in conn.execute(
            "SELECT ts_code, name, industry FROM limit_down_records WHERE trade_date=?",
            (trade_date,),
        ).fetchall():
            _inject_dynamic_peer(r["ts_code"], r["name"], r["industry"] or "", set(), "同业跌停")
        for r in conn.execute(
            "SELECT ts_code, name, industry, kpl_theme FROM broken_board_records WHERE trade_date=?",
            (trade_date,),
        ).fetchall():
            _inject_dynamic_peer(r["ts_code"], r["name"], r["industry"] or "", _clean_concepts(r["kpl_theme"] or ""), "同业炸板")

    cand_codes = list(cand_map.keys())
    if not cand_codes:
        return {"ts_code": ts_code, "trade_date": trade_date, "is_live": is_live, "anchors": [], "elapsed_ms": 0}

    ph = ",".join("?" for _ in cand_codes)
    basic_map = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"SELECT ts_code, name, industry, board, circ_mv FROM stock_basic WHERE ts_code IN ({ph})",
            cand_codes,
        ).fetchall()
    }

    # Recent 5-day max lianban & ZT stats
    lb5_map: Dict[str, int] = {}
    for r in conn.execute(
        f"""
        SELECT ts_code, MAX(lianban_days) AS max_lb
        FROM limit_up_records
        WHERE ts_code IN ({ph}) AND trade_date <= ? AND trade_date >= date(?, '-10 days')
        GROUP BY ts_code
        """,
        [*cand_codes, trade_date, trade_date],
    ).fetchall():
        lb5_map[r["ts_code"]] = int(r["max_lb"] or 0)

    # Today's (or trade_date's) ZT / ZB / DT status
    zt_today: Dict[str, dict] = {}
    zb_today: Dict[str, dict] = {}
    dt_today: Dict[str, dict] = {}
    if is_live:
        bundle = _build_live_bundle(conn, trade_date)
        for it in bundle.get("zt_items") or []:
            zt_today[it["ts_code"]] = it
        for it in (bundle.get("broken") or {}).get("intraday_broken") or []:
            zb_today[it["ts_code"]] = it
        for it in (bundle.get("broken") or {}).get("limit_down_stocks") or []:
            dt_today[it["ts_code"]] = it
    else:
        for r in conn.execute(
            f"SELECT * FROM limit_up_records WHERE trade_date=? AND ts_code IN ({ph})",
            [trade_date, *cand_codes],
        ).fetchall():
            zt_today[r["ts_code"]] = dict(r)
        for r in conn.execute(
            f"SELECT * FROM broken_board_records WHERE trade_date=? AND ts_code IN ({ph})",
            [trade_date, *cand_codes],
        ).fetchall():
            zb_today[r["ts_code"]] = dict(r)
        for r in conn.execute(
            f"SELECT * FROM limit_down_records WHERE trade_date=? AND ts_code IN ({ph})",
            [trade_date, *cand_codes],
        ).fetchall():
            dt_today[r["ts_code"]] = dict(r)

    # Recent 5-day trend & avg turnover for trend_core identification + price/pct
    bar_recent: Dict[str, List[dict]] = defaultdict(list)
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date, close, pct_chg, amount
        FROM daily_bars
        WHERE ts_code IN ({ph}) AND trade_date <= ? AND trade_date >= date(?, '-22 days')
        ORDER BY trade_date ASC
        """,
        [*cand_codes, trade_date, trade_date],
    ).fetchall():
        bar_recent[r["ts_code"]].append(dict(r))

    # Fetch live/latest quotes via Tencent when viewing today or recent trading day
    live_q: Dict[str, dict] = {}
    if is_live or trade_date >= today_iso or not bar_recent.get(cand_codes[0]):
        try:
            qres = fetch_tencent_batch(cand_codes)
            live_q = {q["ts_code"]: q for q in (qres.get("quotes") or [])}
        except Exception:
            live_q = {}

    enriched: List[Dict[str, Any]] = []
    for ac in cand_codes:
        item = dict(cand_map[ac])
        bm = basic_map.get(ac) or {}
        bars = bar_recent.get(ac) or []
        q = live_q.get(ac) or {}
        zt = zt_today.get(ac)
        zb = zb_today.get(ac)
        dt = dt_today.get(ac)

        price = float(q.get("price") or (bars[-1]["close"] if bars else 0.0) or 0.0)
        pct_chg = float(
            q.get("pct_chg")
            if (is_live and q.get("pct_chg") is not None)
            else (
                zt.get("pct_chg")
                if zt and zt.get("pct_chg") is not None
                else (
                    dt.get("pct_chg")
                    if dt and dt.get("pct_chg") is not None
                    else (
                        zb.get("pct_chg")
                        if zb and zb.get("pct_chg") is not None
                        else (bars[-1]["pct_chg"] if bars else q.get("pct_chg") or 0.0)
                    )
                )
            )
        )
        avg_amt_5d_yi = (
            round(sum(b["amount"] for b in bars[-5:]) / max(1, len(bars[-5:])) / 1e8, 2)
            if bars
            else round(float(q.get("amount_wan") or 0.0) / 1e4, 2)
        )
        ma10 = (sum(b["close"] for b in bars[-10:]) / len(bars[-10:])) if len(bars) >= 5 else 0.0
        ret_5d = ((bars[-1]["close"] / bars[-5]["close"] - 1.0) * 100.0) if len(bars) >= 5 and bars[-5]["close"] > 0 else pct_chg

        status_tag = "normal"
        if zt:
            lb_t = int(zt.get("lianban_days") or 1)
            ot = int(zt.get("open_times") or 0)
            status_tag = f"{lb_t}板" + (f"(烂{ot}炸)" if ot >= 5 else "")
        elif dt:
            status_tag = "跌停"
        elif zb:
            status_tag = "炸板"
        elif pct_chg <= -6.0:
            status_tag = "大跌"
        elif pct_chg >= 5.0:
            status_tag = "强势"

        ov = overrides.get(ac)
        enriched.append(
            {
                **item,
                "name": bm.get("name") or q.get("name") or ac,
                "industry": bm.get("industry") or "",
                "board": bm.get("board") or "main",
                "circ_mv": round(float(bm.get("circ_mv") or 0.0), 1),
                "price": round(price, 2),
                "pct_chg": round(pct_chg, 2),
                "avg_amt_5d_yi": avg_amt_5d_yi,
                "ret_5d": round(ret_5d, 2),
                "above_ma10": bool(ma10 > 0 and price >= ma10 * 0.99),
                "max_lb_5d": max(lb5_map.get(ac, 0), int(zt.get("lianban_days") or 0) if zt else 0),
                "is_zt": bool(zt),
                "is_zb": bool(zb),
                "is_dt": bool(dt),
                "first_seal_time": str((zt or {}).get("first_seal_time") or "")[-8:] if zt else "",
                "seal_amount_wan": round(float((zt or {}).get("seal_amount") or q.get("bid1_amount_wan") or 0.0), 1)
                if zt
                else None,
                "open_times": int((zt or zb or {}).get("open_times") or 0),
                "status_tag": status_tag,
                "is_pinned": bool(ov and ov["action"] == "pin"),
                "remark": (ov or {}).get("remark") or "",
                "custom_role": (ov or {}).get("custom_role") or "",
            }
        )

    # Dynamic 5-role assignment
    selected: List[Dict[str, Any]] = []
    used: Set[str] = set()

    def _pick(role: str, pool: List[Dict[str, Any]], key_fn) -> None:
        cands = [x for x in pool if x["ts_code"] not in used]
        if not cands:
            return
        best = sorted(cands, key=key_fn)[0]
        used.add(best["ts_code"])
        rm = ROLE_META[role]
        selected.append(
            {
                **best,
                "role": role,
                "role_label": rm["label"],
                "role_short": rm["short"],
                "role_icon": rm["icon"],
                "role_color": rm["color"],
            }
        )

    # 0. Pinned anchors first
    for x in enriched:
        if x["is_pinned"]:
            role = x["custom_role"] if x["custom_role"] in ROLE_META else "pinned"
            rm = ROLE_META[role]
            used.add(x["ts_code"])
            selected.append(
                {
                    **x,
                    "role": role,
                    "role_label": rm["label"],
                    "role_short": rm["short"],
                    "role_icon": rm["icon"],
                    "role_color": rm["color"],
                }
            )

    # 1. sibling_lead (亲兄弟/分时共振锚 — prioritize strong entity/clan match + intraday lead-lag + active momentum!)
    sib_pool = [x for x in enriched if x["entity_score"] >= 45 or x["leadlag_score"] >= 30]
    _pick(
        "sibling_lead",
        sib_pool or enriched,
        lambda x: -(
            x["entity_score"] * 0.55
            + x["leadlag_score"] * 0.30
            + x["theme_score"] * 0.15
            + (18.0 if x["is_zt"] else (6.0 if x["pct_chg"] >= 3.0 else 0.0))
        ),
    )

    # 2. intraday_pioneer (日内先锋锚 — earliest & strongest sealed ZT today with real theme/industry relevance)
    pio_pool = [x for x in enriched if x["is_zt"] and (x["entity_score"] >= 40 or x["theme_score"] >= 45 or x["base_score"] >= 45)]
    _pick(
        "intraday_pioneer",
        pio_pool,
        lambda x: (x["open_times"] >= 4, x["first_seal_time"] or "15:00:00", -(x["seal_amount_wan"] or 0.0)),
    )

    # 3. space_leader (空间高标锚 — highest recent lianban / theme height leader)
    sp_pool = [x for x in enriched if x["max_lb_5d"] >= 2 and not x["is_dt"]]
    _pick(
        "space_leader",
        sp_pool or [x for x in enriched if x["max_lb_5d"] >= 1 and not x["is_dt"]],
        lambda x: (-x["max_lb_5d"], -x["ret_5d"], -x["base_score"]),
    )

    # 4. trend_core (趋势中军锚 — high turnover / big circ_mv institutional trend leader, MUST NOT be crashing!)
    tr_pool = [
        x
        for x in enriched
        if (x["circ_mv"] >= 80 or x["avg_amt_5d_yi"] >= 6.0)
        and x["above_ma10"]
        and x["pct_chg"] > -2.5
        and not x["is_dt"]
    ]
    _pick(
        "trend_core",
        tr_pool or [x for x in enriched if x["circ_mv"] >= 60 and x["pct_chg"] > -3.5 and not x["is_dt"]],
        lambda x: (-(max(0.0, x["ret_5d"]) * 1.4 + max(0.0, x["pct_chg"]) * 1.2 + x["avg_amt_5d_yi"] * 1.2 + x["base_score"] * 0.15)),
    )

    # 5. risk_canary (负反馈警报锚 — prioritize same-sector limit-down / heavy crash / rotten board!)
    rk_pool = [x for x in enriched if x["is_dt"] or x["pct_chg"] <= -5.0 or (x["is_zb"] and x["pct_chg"] < 4.0) or (x["is_zt"] and x["open_times"] >= 6)]
    _pick(
        "risk_canary",
        rk_pool,
        lambda x: (not x["is_dt"], x["pct_chg"], -x["open_times"]),
    )

    # Top up to 6 total anchors if fewer than 5 found
    for x in sorted(enriched, key=lambda r: -r["base_score"]):
        if len(selected) >= 6:
            break
        if x["ts_code"] in used:
            continue
        used.add(x["ts_code"])
        rm = ROLE_META["sibling_lead"]
        selected.append(
            {
                **x,
                "role": "sibling_lead",
                "role_label": "高相关联动股",
                "role_short": "联动股",
                "role_icon": "🔗",
                "role_color": "slate",
            }
        )

    # Target stock metadata
    tb = conn.execute("SELECT name, industry FROM stock_basic WHERE ts_code=?", (ts_code,)).fetchone()
    return {
        "ts_code": ts_code,
        "name": tb["name"] if tb else ts_code,
        "industry": tb["industry"] if tb else "",
        "trade_date": trade_date,
        "is_live": is_live,
        "anchors": selected,
        "elapsed_ms": round((time.time() - t0) * 1000.0, 1),
    }


def get_intraday_overlay(
    conn: sqlite3.Connection,
    ts_code: str,
    anchor_code: str,
    trade_date: str,
) -> Dict[str, Any]:
    """Return time-aligned percentage intraday curves for main stock & anchor stock for side-by-side overlay."""
    ts_code = ts_code.strip().upper()
    anchor_code = anchor_code.strip().upper()
    main_m = get_intraday_1min(conn, ts_code, trade_date)
    anch_m = get_intraday_1min(conn, anchor_code, trade_date)

    def _to_pct_map(m: Dict[str, Any]) -> Tuple[Dict[str, float], float]:
        pts = m.get("points") or []
        pc = float(m.get("pre_close") or 0.0)
        if pc <= 0 and pts:
            pc = float(pts[0].get("price") or 0.0)
        out: Dict[str, float] = {}
        for p in pts:
            tm = str(p.get("time") or "")
            px = float(p.get("price") or 0.0)
            if tm and pc > 0 and px > 0:
                out[tm] = round((px / pc - 1.0) * 100.0, 2)
        return out, pc

    m_map, _ = _to_pct_map(main_m)
    a_map, _ = _to_pct_map(anch_m)
    times = sorted(set(m_map.keys()) | set(a_map.keys()))

    # Check if anchor sealed on trade_date
    zt_row = conn.execute(
        "SELECT name, first_seal_time, open_times FROM limit_up_records WHERE trade_date=? AND ts_code=?",
        (trade_date, anchor_code),
    ).fetchone()
    ab = conn.execute("SELECT name FROM stock_basic WHERE ts_code=?", (anchor_code,)).fetchone()
    return {
        "ts_code": ts_code,
        "anchor_code": anchor_code,
        "anchor_name": (zt_row["name"] if zt_row else (ab["name"] if ab else anchor_code)),
        "trade_date": trade_date,
        "anchor_first_seal": str(zt_row["first_seal_time"])[-8:-3] if (zt_row and zt_row["first_seal_time"]) else "",
        "anchor_open_times": int(zt_row["open_times"] or 0) if zt_row else 0,
        "points": [
            {
                "time": tm,
                "main_pct": m_map.get(tm),
                "anchor_pct": a_map.get(tm),
            }
            for tm in times
        ],
    }
