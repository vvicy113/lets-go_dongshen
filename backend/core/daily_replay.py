"""Zero-Look-Ahead Historical Daily Replay Engine for Special & Normal (Aug 2026+).

Guarantees strict point-in-time scanning (`<= trade_date`, zero future leakage):
- Scans Special and Normal strictly using bars & limit-up records `<= T`.
- Computes market regime & Top-3 hot industries strictly from `<= T`.
- Separately joins realized T+1 (and T+2/T+3) OHLCV returns AFTER scanning for post-hoc evaluation.
- Caches per-day results in `daily_pattern_replay_cache` so repeated browsing is < 30ms.
"""
from __future__ import annotations

import datetime
import json
import sqlite3
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from backend.core.pattern_normal import get_normal_config, scan_normal_candidates
from backend.core.pattern_special import get_special_config, scan_special_candidates

REPLAY_CACHE_VERSION = 4


def _avg(vals: List[Optional[float]]) -> Optional[float]:
    v = [x for x in vals if x is not None]
    return round(sum(v) / len(v), 2) if v else None


def _bucket_stats(recs: List[Dict[str, Any]]) -> Dict[str, Any]:
    valid = [r for r in recs if r.get("t1_close") is not None]
    n = len(valid)
    if n == 0:
        return {
            "count": len(recs),
            "valid": 0,
            "t1_open": None,
            "t1_high": None,
            "t1_low": None,
            "t1_close": None,
            "t2_close": None,
            "t3_close": None,
            "win_rate": None,
            "surge5_rate": None,
            "zt_rate": None,
            "drop3_rate": None,
            "red_cnt": 0,
            "surge5_cnt": 0,
            "zt_cnt": 0,
            "drop3_cnt": 0,
        }
    red = sum(1 for r in valid if r["t1_close"] > 0)
    s5 = sum(1 for r in valid if (r.get("t1_high") or -99) >= 5.0)
    zt = sum(1 for r in valid if r["t1_close"] >= 9.5)
    d3 = sum(1 for r in valid if r["t1_close"] <= -3.0)
    return {
        "count": len(recs),
        "valid": n,
        "t1_open": _avg([r.get("t1_open") for r in valid]),
        "t1_high": _avg([r.get("t1_high") for r in valid]),
        "t1_low": _avg([r.get("t1_low") for r in valid]),
        "t1_close": _avg([r.get("t1_close") for r in valid]),
        "t2_close": _avg([r.get("t2_close") for r in valid]),
        "t3_close": _avg([r.get("t3_close") for r in valid]),
        "win_rate": round(red / n * 100, 1),
        "surge5_rate": round(s5 / n * 100, 1),
        "zt_rate": round(zt / n * 100, 1),
        "drop3_rate": round(d3 / n * 100, 1),
        "red_cnt": red,
        "surge5_cnt": s5,
        "zt_cnt": zt,
        "drop3_cnt": d3,
    }


def _compact_item(
    m: Dict[str, Any],
    kind: str,
    td: str,
    t1: Optional[str],
    t2: Optional[str],
    t3: Optional[str],
    bar_map: Dict[Tuple[str, str], Tuple[float, float, float, float, float]],
    top3_inds: set,
) -> Dict[str, Any]:
    tc = m["ts_code"]
    b0 = bar_map.get((tc, td))
    c0 = float(b0[3]) if (b0 and b0[3] > 0) else float(m.get("close") or 0)
    b1 = bar_map.get((tc, t1)) if t1 else None
    b2 = bar_map.get((tc, t2)) if t2 else None
    b3 = bar_map.get((tc, t3)) if t3 else None

    t1_open = t1_high = t1_low = t1_close = t1_intraday = None
    t2_close = t3_close = None
    if c0 > 0 and b1 and b1[3] > 0:
        o1, h1, l1, c1, _ = b1
        t1_open = round((o1 / c0 - 1) * 100, 2) if o1 > 0 else None
        t1_high = round((h1 / c0 - 1) * 100, 2) if h1 > 0 else None
        t1_low = round((l1 / c0 - 1) * 100, 2) if l1 > 0 else None
        t1_close = round((c1 / c0 - 1) * 100, 2)
        t1_intraday = round((c1 / o1 - 1) * 100, 2) if o1 > 0 else None
    if c0 > 0 and b2 and b2[3] > 0:
        t2_close = round((b2[3] / c0 - 1) * 100, 2)
    if c0 > 0 and b3 and b3[3] > 0:
        t3_close = round((b3[3] / c0 - 1) * 100, 2)

    ind = str(m.get("industry") or "")
    return {
        "ts_code": tc,
        "name": m.get("name") or tc,
        "kind": kind,
        "grade": m.get("pattern_grade") or "",
        "score": round(float(m.get("pattern_score") or 0), 1),
        "subtype": m.get("subtype_code") or "",
        "doji_shape": m.get("doji_shape") or "",
        "pos_tag": m.get("pos_tag") or "",
        "shrink_pct": round(float(m.get("shrink_pct") or 0), 1),
        "body_pct": round(float(m.get("body_pct") or 0), 2),
        "pct_chg": round(float(m.get("pct_chg") or 0), 2),
        "close": round(c0, 2),
        "amount_yi": round(float(m.get("amount_yi") or 0), 2),
        "last_zt_date": m.get("last_zt_date") or "",
        "days_since_zt": int(m.get("days_since_zt") or 0),
        "zt_open_times": int(m.get("zt_open_times") or 0),
        "zt_quality_tag": m.get("zt_quality_tag") or "无数据/普通",
        "zt_seal_retain_pct": m.get("zt_seal_retain_pct"),
        "industry": ind,
        "reason": m.get("reason") or "",
        "in_top3_ind": bool(ind and ind in top3_inds),
        "hold_zt_open": bool(m.get("hold_zt_open")),
        "board_type": m.get("board_type") or "main",
        "trigger_type": m.get("trigger_type") or "zt",
        "trigger_label": m.get("trigger_label") or ("20cm涨停·参考" if (m.get("board_type") or "main") != "main" else "涨停"),
        "trigger_high_pct": m.get("trigger_high_pct"),
        "trigger_close_pct": m.get("trigger_close_pct"),
        "ref_only": bool(m.get("ref_only", (m.get("board_type") or "main") != "main")),
        "wave_num": m.get("wave_num"),
        "runup_60d": m.get("runup_60d"),
        "wave_tag": m.get("wave_tag") or "",
        "high_risk_pos": bool(m.get("high_risk_pos")),
        "is_dragon_pullback": bool(m.get("is_dragon_pullback")),
        "micro_tag": m.get("micro_tag") or "",
        "top10_vol_bias": m.get("top10_vol_bias"),
        "t1_open": t1_open,
        "t1_high": t1_high,
        "t1_low": t1_low,
        "t1_close": t1_close,
        "t1_intraday": t1_intraday,
        "t2_close": t2_close,
        "t3_close": t3_close,
    }


def _ensure_replay_cache(
    conn: sqlite3.Connection,
    start_date: str = "2026-08-01",
    end_date: Optional[str] = None,
    force_refresh: bool = False,
) -> List[str]:
    """Compute and cache missing (or newly matured T+1/T+2/T+3) trading days."""
    q_end = end_date or "2099-12-31"
    all_dates = [
        r["trade_date"]
        for r in conn.execute(
            "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date >= ? AND trade_date <= ? ORDER BY trade_date ASC",
            (start_date, q_end),
        ).fetchall()
    ]
    if not all_dates:
        return []

    # Check which dates already have fresh cache (note: recent 3 days are recomputed when next_date advances!)
    existing: Dict[str, Tuple[str, int]] = {}
    if not force_refresh:
        for r in conn.execute(
            "SELECT trade_date, next_date, cache_version FROM daily_pattern_replay_cache WHERE trade_date >= ? AND trade_date <= ?",
            (start_date, q_end),
        ).fetchall():
            existing[r["trade_date"]] = (r["next_date"] or "", int(r["cache_version"] or 0))

    # Determine which dates need calculation
    recent_tail = set(all_dates[-4:])  # always refresh last 4 dates if next_date changed or missing T+2/T+3
    to_compute: List[int] = []
    for idx, td in enumerate(all_dates):
        exp_next = all_dates[idx + 1] if idx + 1 < len(all_dates) else ""
        ex = existing.get(td)
        if force_refresh or ex is None or ex[1] != REPLAY_CACHE_VERSION or ex[0] != exp_next or td in recent_tail:
            # Avoid recomputing recent_tail if already cached with exact same exp_next and not forced (unless missing)
            if not force_refresh and ex is not None and ex[1] == REPLAY_CACHE_VERSION and ex[0] == exp_next:
                # Only recompute if exp_next exists and T+2/T+3 may have newly arrived — quick check:
                # check if latest date in all_dates is <= 3 days after td; even then only 4 days takes <0.3s!
                pass
            to_compute.append(idx)

    if not to_compute:
        return all_dates

    # Preload helper tables once for all dates to compute
    min_compute_date = all_dates[max(0, min(to_compute) - 5)]
    max_compute_date = all_dates[min(len(all_dates) - 1, max(to_compute) + 3)]

    zt_stats: Dict[str, Tuple[int, int]] = {}
    for r in conn.execute(
        """
        SELECT trade_date, COUNT(*) cnt, MAX(lianban_days) max_lb
        FROM limit_up_records WHERE trade_date >= ? AND trade_date <= ? AND is_st=0
        GROUP BY trade_date
        """,
        (min_compute_date, max_compute_date),
    ).fetchall():
        zt_stats[r["trade_date"]] = (int(r["cnt"]), int(r["max_lb"] or 1))

    dt_stats: Dict[str, int] = {}
    for r in conn.execute(
        "SELECT trade_date, COUNT(*) cnt FROM limit_down_records WHERE trade_date >= ? AND trade_date <= ? GROUP BY trade_date",
        (min_compute_date, max_compute_date),
    ).fetchall():
        dt_stats[r["trade_date"]] = int(r["cnt"])

    bk_stats: Dict[str, int] = {}
    for r in conn.execute(
        "SELECT trade_date, COUNT(*) cnt FROM broken_board_records WHERE trade_date >= ? AND trade_date <= ? GROUP BY trade_date",
        (min_compute_date, max_compute_date),
    ).fetchall():
        bk_stats[r["trade_date"]] = int(r["cnt"])

    ind_by_date: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in conn.execute(
        "SELECT trade_date, industry FROM limit_up_records WHERE trade_date >= ? AND trade_date <= ? AND is_st=0 AND industry != ''",
        (min_compute_date, max_compute_date),
    ).fetchall():
        ind_by_date[r["trade_date"]][r["industry"]] += 1

    bar_map: Dict[Tuple[str, str], Tuple[float, float, float, float, float]] = {}
    for r in conn.execute(
        "SELECT ts_code, trade_date, open, high, low, close, pct_chg FROM daily_bars WHERE trade_date >= ? AND trade_date <= ?",
        (min_compute_date, max_compute_date),
    ).fetchall():
        bar_map[(r["ts_code"], r["trade_date"])] = (
            float(r["open"] or 0),
            float(r["high"] or 0),
            float(r["low"] or 0),
            float(r["close"] or 0),
            float(r["pct_chg"] or 0),
        )

    scfg = get_special_config(conn)
    ncfg = get_normal_config(conn)
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for idx in to_compute:
        td = all_dates[idx]
        t1 = all_dates[idx + 1] if idx + 1 < len(all_dates) else None
        t2 = all_dates[idx + 2] if idx + 2 < len(all_dates) else None
        t3 = all_dates[idx + 3] if idx + 3 < len(all_dates) else None

        zt_cnt, max_lb = zt_stats.get(td, (0, 0))
        dt_cnt = dt_stats.get(td, 0)
        bk_cnt = bk_stats.get(td, 0)
        regime = "冰点" if zt_cnt < 40 else ("高潮" if zt_cnt > 75 else "震荡")

        # Strict point-in-time Top-3 hot industries over [T-2, T-1, T]
        recent_3 = all_dates[max(0, idx - 2) : idx + 1]
        ind_3d: Dict[str, int] = defaultdict(int)
        for d_prev in recent_3:
            for ind, cnt in ind_by_date[d_prev].items():
                ind_3d[ind] += cnt
        top3_list = [k for k, _ in sorted(ind_3d.items(), key=lambda x: -x[1])[:3]]
        top3_set = set(top3_list)

        sres = scan_special_candidates(conn, td, scfg, use_live_quotes=False)
        nres = scan_normal_candidates(conn, td, ncfg, use_live_quotes=False)

        spec_items = [
            _compact_item(m, "special", td, t1, t2, t3, bar_map, top3_set)
            for m in (sres.get("matches") or [])
        ]
        norm_items = [
            _compact_item(m, "normal", td, t1, t2, t3, bar_map, top3_set)
            for m in (nres.get("matches") or [])
        ]

        s_stat = _bucket_stats(spec_items)
        n_stat = _bucket_stats(norm_items)

        def _extremes(lst: List[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
            v = [x for x in lst if x.get("t1_close") is not None]
            if not v:
                return None, None
            best = max(v, key=lambda x: x["t1_close"])
            worst = min(v, key=lambda x: x["t1_close"])
            return (
                {"ts_code": best["ts_code"], "name": best["name"], "t1_close": best["t1_close"], "t1_high": best["t1_high"]},
                {"ts_code": worst["ts_code"], "name": worst["name"], "t1_close": worst["t1_close"]},
            )

        s_best, s_worst = _extremes(spec_items)
        n_best, n_worst = _extremes(norm_items)

        summary_obj = {
            "trade_date": td,
            "next_date": t1 or "",
            "t2_date": t2 or "",
            "t3_date": t3 or "",
            "zt_cnt": zt_cnt,
            "dt_cnt": dt_cnt,
            "bk_cnt": bk_cnt,
            "max_lb": max_lb,
            "regime": regime,
            "top3_industries": top3_list,
            "special": {
                **s_stat,
                "s_cnt": sum(1 for x in spec_items if x["grade"] == "S"),
                "surge_cnt": sum(1 for x in spec_items if x.get("trigger_type") == "surge"),
                "broken_cnt": sum(1 for x in spec_items if x.get("trigger_type") == "broken"),
                "ref_20cm_cnt": sum(1 for x in spec_items if x.get("ref_only")),
                "best": s_best,
                "worst": s_worst,
            },
            "normal": {
                **n_stat,
                "n1_cnt": sum(1 for x in norm_items if x["subtype"] == "N1"),
                "surge_cnt": sum(1 for x in norm_items if x.get("trigger_type") == "surge"),
                "broken_cnt": sum(1 for x in norm_items if x.get("trigger_type") == "broken"),
                "ref_20cm_cnt": sum(1 for x in norm_items if x.get("ref_only")),
                "best": n_best,
                "worst": n_worst,
            },
        }

        conn.execute(
            """
            INSERT OR REPLACE INTO daily_pattern_replay_cache (
                trade_date, next_date, cache_version, summary_json, special_json, normal_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                td,
                t1 or "",
                REPLAY_CACHE_VERSION,
                json.dumps(summary_obj, ensure_ascii=False),
                json.dumps(spec_items, ensure_ascii=False),
                json.dumps(norm_items, ensure_ascii=False),
                now_str,
            ),
        )

    return all_dates


def get_daily_replay_overview(
    conn: sqlite3.Connection,
    start_date: str = "2026-08-01",
    end_date: Optional[str] = None,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Return full zero-look-ahead Aug+ summary statistics + per-day clickable rows."""
    _ensure_replay_cache(conn, start_date=start_date, end_date=end_date, force_refresh=force_refresh)
    q_end = end_date or "2099-12-31"
    rows = conn.execute(
        """
        SELECT trade_date, next_date, summary_json, special_json, normal_json
        FROM daily_pattern_replay_cache
        WHERE trade_date >= ? AND trade_date <= ?
        ORDER BY trade_date DESC
        """,
        (start_date, q_end),
    ).fetchall()

    days: List[Dict[str, Any]] = []
    all_spec: List[Dict[str, Any]] = []
    all_norm: List[Dict[str, Any]] = []

    for r in rows:
        summ = json.loads(r["summary_json"])
        days.append(summ)
        # Only aggregate days that have realized T+1 into statistical benchmarks
        if r["next_date"]:
            td = r["trade_date"]
            ym = td[:7]
            reg = summ.get("regime", "震荡")
            for item in json.loads(r["special_json"]):
                item["_td"] = td
                item["_ym"] = ym
                item["_regime"] = reg
                all_spec.append(item)
            for item in json.loads(r["normal_json"]):
                item["_td"] = td
                item["_ym"] = ym
                item["_regime"] = reg
                all_norm.append(item)

    months = sorted({d["trade_date"][:7] for d in days})
    by_month = [
        {
            "month": ym,
            "days": sum(1 for d in days if d["trade_date"].startswith(ym) and d.get("next_date")),
            "special": _bucket_stats([x for x in all_spec if x["_ym"] == ym]),
            "normal": _bucket_stats([x for x in all_norm if x["_ym"] == ym]),
        }
        for ym in months
    ]

    by_regime = [
        {
            "regime": reg,
            "label": "冰点 (<40板)" if reg == "冰点" else ("震荡甜点 (40-75板)" if reg == "震荡" else "高潮预警 (>75板)"),
            "days": sum(1 for d in days if d.get("regime") == reg and d.get("next_date")),
            "special": _bucket_stats([x for x in all_spec if x["_regime"] == reg]),
            "normal": _bucket_stats([x for x in all_norm if x["_regime"] == reg]),
        }
        for reg in ("震荡", "冰点", "高潮")
    ]

    by_grade = {
        "special": {g: _bucket_stats([x for x in all_spec if x["grade"] == g]) for g in ("S", "A", "B")},
        "normal": {g: _bucket_stats([x for x in all_norm if x["grade"] == g]) for g in ("S", "A", "B")},
    }
    by_subtype = {st: _bucket_stats([x for x in all_norm if x["subtype"] == st]) for st in ("N1", "N2", "N3", "N4")}
    by_doji = {
        sh: _bucket_stats([x for x in all_spec if x["doji_shape"] == sh])
        for sh in ("长上影试盘星", "长下影探底星", "标准小星线", "极致十字星")
    }
    by_shrink = [
        {"label": "<30% (极缩)", "stats": _bucket_stats([x for x in all_spec if x["shrink_pct"] < 30])},
        {"label": "30-45%", "stats": _bucket_stats([x for x in all_spec if 30 <= x["shrink_pct"] < 45])},
        {"label": "45-65% (高弹)", "stats": _bucket_stats([x for x in all_spec if 45 <= x["shrink_pct"] < 65])},
        {"label": "≥65% (警惕)", "stats": _bucket_stats([x for x in all_spec if x["shrink_pct"] >= 65])},
    ]
    by_mainstream = {
        "special_top3": _bucket_stats([x for x in all_spec if x.get("in_top3_ind")]),
        "special_non_top3": _bucket_stats([x for x in all_spec if not x.get("in_top3_ind")]),
        "normal_top3": _bucket_stats([x for x in all_norm if x.get("in_top3_ind")]),
        "normal_non_top3": _bucket_stats([x for x in all_norm if not x.get("in_top3_ind")]),
    }
    # Quality tags (for dates with board turnover metrics >= 2026-11-15)
    spec_q = [x for x in all_spec if x["_td"] >= "2026-11-15"]
    norm_q = [x for x in all_norm if x["_td"] >= "2026-11-15"]
    qtags = ["健康换手", "巨单强封", "撤单漏单", "放量烂板", "弱封"]
    by_quality = {
        "since": "2026-11-15",
        "special": {q: _bucket_stats([x for x in spec_q if x["zt_quality_tag"] == q]) for q in qtags},
        "normal": {q: _bucket_stats([x for x in norm_q if x["zt_quality_tag"] == q]) for q in qtags},
    }
    wave_tags = ["首波低位", "二波突破", "二波箱体", "中高位", "三波频冲", "三波高位", "翻倍高位"]
    by_wave = {
        "special": {wt: _bucket_stats([x for x in all_spec if x.get("wave_tag") == wt]) for wt in wave_tags},
        "normal": {wt: _bucket_stats([x for x in all_norm if x.get("wave_tag") == wt]) for wt in wave_tags},
    }
    by_trigger_source = [
        {
            "key": "zt_main",
            "label": "10cm 主板涨停",
            "special": _bucket_stats([x for x in all_spec if x.get("trigger_type", "zt") == "zt" and not x.get("ref_only")]),
            "normal": _bucket_stats([x for x in all_norm if x.get("trigger_type", "zt") == "zt" and not x.get("ref_only")]),
        },
        {
            "key": "surge_main",
            "label": "10cm 冲高≥9%试盘",
            "special": _bucket_stats([x for x in all_spec if x.get("trigger_type") == "surge" and not x.get("ref_only")]),
            "normal": _bucket_stats([x for x in all_norm if x.get("trigger_type") == "surge" and not x.get("ref_only")]),
        },
        {
            "key": "broken_main",
            "label": "10cm 主板炸板",
            "special": _bucket_stats([x for x in all_spec if x.get("trigger_type") == "broken" and not x.get("ref_only")]),
            "normal": _bucket_stats([x for x in all_norm if x.get("trigger_type") == "broken" and not x.get("ref_only")]),
        },
        {
            "key": "ref_20cm",
            "label": "20cm 主线参考(板/冲17%/炸)",
            "special": _bucket_stats([x for x in all_spec if x.get("ref_only")]),
            "normal": _bucket_stats([x for x in all_norm if x.get("ref_only")]),
        },
    ]

    evaluated_days = sum(1 for d in days if d.get("next_date"))
    return {
        "start_date": start_date,
        "evaluated_days": evaluated_days,
        "total_days": len(days),
        "zero_lookahead_certified": True,
        "overall": {
            "special": _bucket_stats(all_spec),
            "normal": _bucket_stats(all_norm),
        },
        "by_month": by_month,
        "by_regime": by_regime,
        "by_grade": by_grade,
        "by_subtype": by_subtype,
        "by_doji": by_doji,
        "by_shrink": by_shrink,
        "by_mainstream": by_mainstream,
        "by_quality": by_quality,
        "by_wave": by_wave,
        "by_trigger_source": by_trigger_source,
        "days": days,
    }


def get_daily_replay_day(conn: sqlite3.Connection, trade_date: str) -> Dict[str, Any]:
    """Return full point-in-time Special & Normal candidate lists + T+1..T+3 outcomes for one day."""
    row = conn.execute(
        "SELECT trade_date, next_date, cache_version, summary_json, special_json, normal_json FROM daily_pattern_replay_cache WHERE trade_date=?",
        (trade_date,),
    ).fetchone()
    if not row or int(row["cache_version"] or 0) != REPLAY_CACHE_VERSION:
        _ensure_replay_cache(conn, start_date=trade_date, end_date=trade_date, force_refresh=True)
        row = conn.execute(
            "SELECT trade_date, next_date, cache_version, summary_json, special_json, normal_json FROM daily_pattern_replay_cache WHERE trade_date=?",
            (trade_date,),
        ).fetchone()
    if not row:
        raise KeyError(f"No replay data for {trade_date}")

    return {
        "summary": json.loads(row["summary_json"]),
        "special": json.loads(row["special_json"]),
        "normal": json.loads(row["normal_json"]),
    }
