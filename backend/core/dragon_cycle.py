"""
AlphaReview V3.5 — Emotion Cycle Transition & Low-Position Dragon Discovery Engine
(`backend/core/dragon_cycle.py`).

Empirically calibrated on strictly post-2025H1 A-share data (2025-07-01 ~ 2026-12-28,
365 trading days, 395 cycle dragons, 10cm main-board non-ST PIT circ_mv >= 30亿, zero look-ahead):

1. 4-State Cycle Transition Signal Machine (`compute_cycle_transition_state`):
   - `SIGNAL_STRESS_DAY`: broken_rate >= 35% OR zt_count < 40 OR prev_zt_avg_pct < 0%
     -> 1B survivor seeds jump 1.52x–2.24x to become 4B+ dragons (never chase intraday; harvest survivors EOD!)
   - `SIGNAL_LEADER_NUCLEAR`: yesterday's traded >=4B top leader broke board & >=4B tier had broken/drop <=-5%
     -> 2B卡位龙 4B+ rate jumps 1.50x (12.87% vs 8.55%, positive across 25H2 / 26H1 / 26H2!)
   - `SIGNAL_ICE_REPAIR_DAY1`: yesterday stressed (zt<45 or dt>=20 or prev_zt<0%) & today zt>=prev+10 & zt>=45 & dt<20
     -> Avoid brand-new 1B laggards (0.71x); focus on yesterday's stress-day 1B promoting to 2B (seal 76.5%, T+1 +1.01%)!
   - `SIGNAL_CLIMAX_DILUTION`: zt_count >= 75
     -> Single-stock dragon probability drops to 0.65x–0.72x; avoid chasing low-tier clutter.

2. 1B / 2B Low-Position Dragon Radar (`scan_cycle_transition_dragons`):
   - Strictly 10cm main-board >=30亿 non-ST non-yizi buyable candidates.
   - Scores 1B Seeds (S>=65: 4B+ 4.00%, 3.67x vs C) and 2B Confirmed卡位龙 (S>=65, ~1.07/day: 4B+ 19.90%, T+1 +2.58%).
   - Explicitly flags #1 death trap: 2B turnover >= 25% (🚫爆量死筹), D1 yizi opening (🚫一字开板接力), afternoon rotten board.

3. `3B+` True Dragon Deep-Shrink Pullback Radar (`scan_dragon_deep_shrink_setups`):
   - Connects Dragon Warfare directly to tail low-buy: 3B+ dragons at D+2..D+6 post-break (strictly skipping D+1 knife!),
     vol <= 0.55x peak, |body| <= 4%, close >= MA10 (T+1 +0.87% / +1.23% when mild red, big-loss only 9.5–12%, all 3 half-years positive!).
"""
from __future__ import annotations

import sqlite3
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional

from backend.core.ai_hub import _resolve_target_date
from backend.core.pattern_special import _get_trading_dates_up_to
from backend.core.pattern_v32 import resolve_pit_circ_mv_map


def _hhmm(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    part = s.split(" ")[-1]
    return part[:5]


def compute_cycle_transition_state(conn: sqlite3.Connection, trade_date: str) -> Dict[str, Any]:
    """Compute strictly zero-look-ahead (`<= trade_date`) 4-state emotion cycle transition signals."""
    dates = _get_trading_dates_up_to(conn, trade_date, limit=3)
    if not dates:
        return {"tag": "normal", "label": "常规震荡", "signals": [], "summary": "缺少市场情绪数据", "metrics": {}}

    td = dates[-1]
    prev_td = dates[-2] if len(dates) >= 2 else ""

    cur_row = conn.execute("SELECT * FROM market_daily_stats WHERE trade_date = ?", (td,)).fetchone()
    prev_row = conn.execute("SELECT * FROM market_daily_stats WHERE trade_date = ?", (prev_td,)).fetchone() if prev_td else None
    cur = dict(cur_row) if cur_row else {}
    prev = dict(prev_row) if prev_row else {}

    zt_cnt = int(cur.get("zt_count") or 0)
    broken_cnt = int(cur.get("broken_count") or 0)
    broken_rate = float(cur.get("broken_rate") or 0.0)
    dt_cnt = int(cur.get("dt_count") or 0)
    prev_zt_avg = cur.get("prev_zt_avg_pct")
    prev_zt_avg_val = float(prev_zt_avg) if prev_zt_avg is not None else None

    p_zt_cnt = int(prev.get("zt_count") or 0)
    p_dt_cnt = int(prev.get("dt_count") or 0)
    p_prev_zt_avg = prev.get("prev_zt_avg_pct")
    p_prev_zt_avg_val = float(p_prev_zt_avg) if p_prev_zt_avg is not None else None

    # 1. SIGNAL_STRESS_DAY
    sig_stress = bool(
        broken_rate >= 35.0
        or (zt_cnt > 0 and zt_cnt < 40)
        or (prev_zt_avg_val is not None and prev_zt_avg_val < 0.0)
    )

    # 2. SIGNAL_LEADER_NUCLEAR (exclude halted stocks — require actual trading bar today!)
    sig_leader_nuclear = False
    broken_leaders: List[Dict[str, Any]] = []
    if prev_td:
        prev_4b = [
            dict(r)
            for r in conn.execute(
                """
                SELECT ts_code, name, lianban_days, industry
                FROM limit_up_records
                WHERE trade_date = ? AND is_st = 0 AND lianban_days >= 4
                ORDER BY lianban_days DESC
                """,
                (prev_td,),
            ).fetchall()
        ]
        if prev_4b:
            p4_codes = [r["ts_code"] for r in prev_4b]
            ph = ",".join("?" for _ in p4_codes)
            today_zt_set = {
                r[0]
                for r in conn.execute(
                    f"SELECT ts_code FROM limit_up_records WHERE trade_date = ? AND ts_code IN ({ph})",
                    [td, *p4_codes],
                ).fetchall()
            }
            today_zb_set = {
                r[0]
                for r in conn.execute(
                    f"SELECT ts_code FROM broken_board_records WHERE trade_date = ? AND ts_code IN ({ph})",
                    [td, *p4_codes],
                ).fetchall()
            }
            today_bars = {
                r["ts_code"]: dict(r)
                for r in conn.execute(
                    f"SELECT ts_code, pct_chg, vol FROM daily_bars WHERE trade_date = ? AND ts_code IN ({ph})",
                    [td, *p4_codes],
                ).fetchall()
            }
            traded_4b = [r for r in prev_4b if r["ts_code"] in today_bars and float(today_bars[r["ts_code"]].get("vol") or 0) > 0]
            if traded_4b:
                top_lb = max(int(r["lianban_days"]) for r in traded_4b)
                top_failed = any(r["ts_code"] not in today_zt_set for r in traded_4b if int(r["lianban_days"]) == top_lb)
                any_harsh = False
                for r in traded_4b:
                    tc = r["ts_code"]
                    pct = float(today_bars[tc].get("pct_chg") or 0.0)
                    is_zb = tc in today_zb_set
                    if tc not in today_zt_set and (is_zb or pct <= -5.0):
                        any_harsh = True
                        broken_leaders.append(
                            {
                                "ts_code": tc,
                                "name": r["name"],
                                "prev_lb": r["lianban_days"],
                                "today_pct": round(pct, 2),
                                "is_broken": is_zb,
                            }
                        )
                if top_failed and any_harsh:
                    sig_leader_nuclear = True

    # 3. SIGNAL_ICE_REPAIR_DAY1
    prev_was_stressed = bool(
        (p_zt_cnt > 0 and p_zt_cnt < 45)
        or p_dt_cnt >= 20
        or (p_prev_zt_avg_val is not None and p_prev_zt_avg_val < 0.0)
    )
    sig_ice_repair_d1 = bool(
        prev_td
        and prev_was_stressed
        and zt_cnt >= max(45, p_zt_cnt + 10)
        and dt_cnt < 20
    )

    # 4. SIGNAL_CLIMAX_DILUTION
    sig_climax = bool(zt_cnt >= 75)

    signals: List[str] = []
    if sig_leader_nuclear:
        signals.append("SIGNAL_LEADER_NUCLEAR")
    if sig_stress:
        signals.append("SIGNAL_STRESS_DAY")
    if sig_ice_repair_d1:
        signals.append("SIGNAL_ICE_REPAIR_DAY1")
    if sig_climax:
        signals.append("SIGNAL_CLIMAX_DILUTION")

    # Priority headline
    if sig_ice_repair_d1:
        tag = "ice_repair_d1"
        label = "🌱 冰点修复首日（1进2核心进攻窗）"
        summary = "昨日压迫/冰点后今日放量修复：严禁追今日新首板跟风(0.71x)，聚焦昨日压迫活口晋级2B弱转强(封板率76.5%, T+1 +1.01%)。"
    elif sig_leader_nuclear and sig_stress:
        tag = "nuclear_stress"
        label = "⚡ 高标核杀 + 压迫分歧双切换日"
        summary = "老周期高标核杀叠加分歧压迫：严禁盘中盲打首板，盘后锁定1B活口种子(1.52~2.24x)与2B卡位真龙(1.50x)！"
    elif sig_leader_nuclear:
        tag = "leader_nuclear"
        label = "👑 高标核杀切换日（2B卡位黄金窗）"
        summary = "昨日4B+交易高标断板核杀：重点扫描当日低位2B卡位龙（历史4B+率跃升至12.87%, 1.50x三段全正）。"
    elif sig_stress:
        tag = "stress_seed"
        label = "🧊 压迫/炸板分歧播种日（盘后收活口）"
        summary = f"炸板率{broken_rate:.1f}% / 涨停{zt_cnt} / 昨溢价{prev_zt_avg_val}%：盘中忌打首板，盘后收割今日逆势封死的1B/2B活口入池。"
    elif sig_climax:
        tag = "climax_dilution"
        label = "🔴 普涨高潮稀释预警（≥75板）"
        summary = "全市场普涨高潮，单票1B/2B成龙率跌至0.65x~0.72x，禁追杂毛低位板，只做主线核心兑现或等次日分歧。"
    else:
        tag = "normal"
        label = "🟢 常规震荡日"
        summary = "无极端情绪切换信号，按常规 S 级 2B 卡位与 3B+ 真龙深度缩量企稳筛选。"

    return {
        "trade_date": td,
        "prev_trade_date": prev_td,
        "tag": tag,
        "label": label,
        "signals": signals,
        "summary": summary,
        "broken_leaders": broken_leaders,
        "metrics": {
            "zt_count": zt_cnt,
            "broken_count": broken_cnt,
            "broken_rate": round(broken_rate, 1),
            "dt_count": dt_cnt,
            "prev_zt_avg_pct": round(prev_zt_avg_val, 2) if prev_zt_avg_val is not None else None,
            "prev_day_zt_count": p_zt_cnt,
            "prev_day_dt_count": p_dt_cnt,
        },
    }


def _scan_3b_deep_shrink_setups(
    conn: sqlite3.Connection,
    td: str,
    limit: int = 10,
) -> List[Dict[str, Any]]:
    """
    Mode D2 (All 3 half-years positive!): 3B+ True Dragons at D+2..D+6 post-break
    (strictly skipping D+1 knife!), vol <= 0.55x peak, |body| <= 4%, close >= MA10.
    """
    cal = _get_trading_dates_up_to(conn, td, limit=25)
    if len(cal) < 12:
        return []
    win_dates = cal[-10:-1]  # Look back 2..9 trading days for 3B+ dragons strictly < td
    if not win_dates:
        return []
    ph = ",".join("?" for _ in win_dates)
    dragons = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT ts_code,
                   MAX(trade_date) AS last_zt_date,
                   MAX(lianban_days) AS max_lb,
                   MAX(name) AS name,
                   MAX(industry) AS industry,
                   MAX(board_type) AS board_type,
                   MAX(circ_mv) AS zt_circ_mv,
                   MAX(reason) AS reason
            FROM limit_up_records
            WHERE trade_date IN ({ph})
              AND is_st = 0
              AND COALESCE(board_type, 'main') = 'main'
              AND lianban_days >= 3
            GROUP BY ts_code
            """,
            win_dates,
        ).fetchall()
    ]
    if not dragons:
        return []

    codes = [d["ts_code"] for d in dragons]
    pit_mv = resolve_pit_circ_mv_map(conn, codes, td)
    c_ph = ",".join("?" for _ in codes)
    b_ph = ",".join("?" for _ in cal)
    bars_by_code: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date, open, high, low, close, pre_close, pct_chg, vol, amount
        FROM daily_bars
        WHERE trade_date IN ({b_ph}) AND ts_code IN ({c_ph})
        ORDER BY ts_code, trade_date ASC
        """,
        [*cal, *codes],
    ).fetchall():
        bars_by_code[r["ts_code"]].append(dict(r))

    # Exclude stocks still limit-up OR limit-down today (catches 2026 27% one-word limit-down poison!)
    zt_today = {
        r[0]
        for r in conn.execute(
            f"SELECT ts_code FROM limit_up_records WHERE trade_date = ? AND ts_code IN ({c_ph})",
            [td, *codes],
        ).fetchall()
    }
    dt_today = {
        r[0]
        for r in conn.execute(
            f"SELECT ts_code FROM limit_down_records WHERE trade_date = ? AND ts_code IN ({c_ph})",
            [td, *codes],
        ).fetchall()
    }

    setups: List[Dict[str, Any]] = []
    for d in dragons:
        tc = d["ts_code"]
        if tc in zt_today or tc in dt_today:
            continue
        mv = float(pit_mv.get(tc) or d.get("zt_circ_mv") or 0.0)
        if 0 < mv < 30.0:
            continue
        blist = bars_by_code.get(tc) or []
        if len(blist) < 10 or blist[-1]["trade_date"] != td:
            continue
        # Count trading days since last_zt_date
        last_zt_d = d["last_zt_date"]
        post_bars = [b for b in blist if b["trade_date"] > last_zt_d]
        days_post = len(post_bars)
        # Strictly D+2..D+6 (skip D+1 falling knife!)
        if not (2 <= days_post <= 6):
            continue
        today_b = blist[-1]
        o = float(today_b["open"] or 0)
        c = float(today_b["close"] or 0)
        pc = float(today_b["pre_close"] or o or 1)
        pct = float(today_b["pct_chg"] or 0)
        vol_t = float(today_b["vol"] or 0)
        if o <= 0 or c <= 0 or vol_t <= 0:
            continue
        # Hard guard: exclude locked/near limit-downs (一字跌停 has body_pct=0% and tiny volume,
        # which caused 82/302=27.2% poisoned 2026 signals with O1=-7.99%, C1=-5.83%, Nuke=92.7%!)
        if pct <= -8.5 or c <= round(pc * 0.908, 2):
            continue
        body_pct = abs(c - o) / pc * 100.0
        if body_pct > 4.0:
            continue

        # Peak volume from last_zt_date through yesterday
        peak_bars = [b for b in blist[:-1] if b["trade_date"] >= last_zt_d]
        peak_vol = max((float(b["vol"] or 0) for b in peak_bars), default=0.0)
        if peak_vol <= 0:
            continue
        shrink_ratio = vol_t / peak_vol
        if shrink_ratio > 0.55:
            continue

        closes = [float(b["close"] or 0) for b in blist if b.get("close")]
        ma10 = sum(closes[-10:]) / 10.0
        if c < ma10 * 0.995:
            continue

        is_mild_red = pct > 0.0
        tier = "🐉🐉真龙红盘深缩量企稳 (S+)" if is_mild_red else "🐉真龙深缩量守MA10 (S)"
        setups.append(
            {
                "ts_code": tc,
                "name": d["name"],
                "industry": d["industry"] or "",
                "max_lb": int(d["max_lb"]),
                "last_zt_date": last_zt_d,
                "days_post_break": days_post,
                "circ_mv": round(mv, 1),
                "close": round(c, 2),
                "pct_chg": round(pct, 2),
                "body_pct": round(body_pct, 2),
                "shrink_pct": round(shrink_ratio * 100.0, 1),
                "ma10": round(ma10, 2),
                "is_mild_red": is_mild_red,
                "setup_tag": tier,
                "reason": (d.get("reason") or "")[:50],
            }
        )

    setups.sort(key=lambda x: (0 if x["is_mild_red"] else 1, x["shrink_pct"], -x["max_lb"]))
    return setups[:limit]


def scan_cycle_transition_dragons(
    conn: sqlite3.Connection,
    trade_date: Optional[str] = None,
    limit: int = 12,
) -> Dict[str, Any]:
    """
    Full Cycle-Transition & Low-Position Dragon Discovery Radar (strictly <= trade_date):
      - `cycle_state`: 4-state emotion cycle transition signals
      - `candidates_2b`: Confirmed 2B low-position卡位龙 (S >= 65: 4B+ 19.90%, T+1 +2.58%)
      - `candidates_1b`: Post-close 1B survivor seeds (S >= 65: 4B+ 4.00%)
      - `dragon_pullback_s_plus`: 3B+ true dragons in D+2..D+6 deep-shrink MA10 stabilization (T+1 +0.87%~+1.23%)
      - `candidates`: unified top priority list (2B S/A first, then 1B S)
    """
    t0 = time.time()
    td, _ = _resolve_target_date(conn, trade_date)
    cycle_state = compute_cycle_transition_state(conn, td)
    sigs = set(cycle_state.get("signals") or [])
    prev_td = cycle_state.get("prev_trade_date") or ""

    # Check whether yesterday was a stress day (for 2B D1-origin bonus!)
    prev_state = compute_cycle_transition_state(conn, prev_td) if prev_td else {}
    prev_was_stress = "SIGNAL_STRESS_DAY" in set(prev_state.get("signals") or [])

    # Load today's 10cm non-ST 1B & 2B buyable (non-yizi) limit-up records
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT ts_code, name, lianban_days, industry, reason, first_seal_time, open_times,
                   seal_amount, close_price, turnover_amount, turnover_rate, circ_mv,
                   board_type, seal_style, concepts
            FROM limit_up_records
            WHERE trade_date = ?
              AND is_st = 0
              AND COALESCE(board_type, 'main') = 'main'
              AND lianban_days IN (1, 2)
            """,
            (td,),
        ).fetchall()
    ]
    if not rows:
        return {
            "trade_date": td,
            "cycle_state": cycle_state,
            "candidates_2b": [],
            "candidates_1b": [],
            "candidates": [],
            "dragon_pullback_s_plus": _scan_3b_deep_shrink_setups(conn, td, limit=limit),
            "elapsed_ms": round((time.time() - t0) * 1000, 1),
        }

    codes = [r["ts_code"] for r in rows]
    pit_mv = resolve_pit_circ_mv_map(conn, codes, td)

    # Industry earliest seal map & counts (all non-ST ZTs today)
    ind_counts: Dict[str, int] = defaultdict(int)
    ind_earliest: Dict[str, str] = {}
    for zr in conn.execute(
        """
        SELECT ts_code, industry, first_seal_time
        FROM limit_up_records
        WHERE trade_date = ? AND is_st = 0
        """,
        (td,),
    ).fetchall():
        ind = str(zr["industry"] or "").strip()
        if not ind:
            continue
        ind_counts[ind] += 1
        hh = _hhmm(zr["first_seal_time"])
        if hh and (ind not in ind_earliest or hh < ind_earliest[ind]):
            ind_earliest[ind] = hh

    # 60d runup & D2/D1 volume ratio + D1 yizi check
    cal62 = _get_trading_dates_up_to(conn, td, limit=62)
    min_d60 = cal62[0] if cal62 else td
    c_ph = ",".join("?" for _ in codes)
    runup60_map: Dict[str, float] = {}
    vol_ratio_d2d1: Dict[str, float] = {}
    for tc in codes:
        pass
    bars60: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for br in conn.execute(
        f"""
        SELECT ts_code, trade_date, open, high, low, close, vol
        FROM daily_bars
        WHERE trade_date >= ? AND trade_date <= ? AND ts_code IN ({c_ph})
        ORDER BY ts_code, trade_date ASC
        """,
        [min_d60, td, *codes],
    ).fetchall():
        bars60[br["ts_code"]].append(dict(br))

    for tc, bl in bars60.items():
        if not bl:
            continue
        lows = [float(b["low"] or b["close"] or 0) for b in bl if (b["low"] or b["close"])]
        cur_c = float(bl[-1]["close"] or 0)
        if lows and min(lows) > 0 and cur_c > 0:
            runup60_map[tc] = round((cur_c / min(lows) - 1.0) * 100.0, 1)
        if len(bl) >= 2 and float(bl[-2]["vol"] or 0) > 0:
            vol_ratio_d2d1[tc] = round(float(bl[-1]["vol"] or 0) / float(bl[-2]["vol"]), 2)

    prev_yizi_set = set()
    if prev_td:
        for pr in conn.execute(
            f"""
            SELECT ts_code, seal_style, open_times, first_seal_time, turnover_amount
            FROM limit_up_records
            WHERE trade_date = ? AND ts_code IN ({c_ph})
            """,
            [prev_td, *codes],
        ).fetchall():
            if str(pr["seal_style"] or "") == "yizi" or (
                int(pr["open_times"] or 0) == 0 and _hhmm(pr["first_seal_time"]) <= "09:30" and float(pr["turnover_amount"] or 0) < 12000.0
            ):
                prev_yizi_set.add(pr["ts_code"])

    cands_1b: List[Dict[str, Any]] = []
    cands_2b: List[Dict[str, Any]] = []

    for r in rows:
        tc = r["ts_code"]
        mv = float(pit_mv.get(tc) or r.get("circ_mv") or 0.0)
        if 0 < mv < 30.0:
            continue
        seal_style = str(r.get("seal_style") or "")
        # Skip pure unbuyable yizi boards
        if seal_style == "yizi":
            continue

        lb = int(r["lianban_days"])
        price = float(r.get("close_price") or 0.0)
        tr = float(r.get("turnover_rate") or 0.0)
        ot = int(r.get("open_times") or 0)
        hh = _hhmm(r.get("first_seal_time") or "")
        ind = str(r.get("industry") or "").strip()
        r60 = float(runup60_map.get(tc, 0.0))
        vr21 = vol_ratio_d2d1.get(tc)
        is_ind_first = bool(ind and ind_counts.get(ind, 0) >= 2 and hh and hh == ind_earliest.get(ind))

        score = 0.0
        tags: List[str] = []
        red_flags: List[str] = []

        if lb == 1:
            if "SIGNAL_STRESS_DAY" in sigs:
                score += 25.0
                tags.append("压迫活口种子")
            elif "SIGNAL_LEADER_NUCLEAR" in sigs:
                score += 15.0
                tags.append("核杀切换种子")
            if "SIGNAL_CLIMAX_DILUTION" in sigs:
                score -= 15.0
                red_flags.append("高潮稀释日")
            if "SIGNAL_ICE_REPAIR_DAY1" in sigs:
                score -= 10.0
                red_flags.append("修复日新首板跟风(0.71x)")

            if hh and hh <= "09:35":
                score += 20.0
                tags.append("09:35早封抢筹")
            elif hh and hh <= "10:00":
                score += 10.0
                tags.append("早盘先手")
            elif hh and hh >= "13:00":
                score -= 15.0

            if is_ind_first:
                score += 10.0
                tags.append("👑同业龙一")
            if "SIGNAL_STRESS_DAY" in sigs and ind_counts.get(ind, 0) >= 4:
                tags.append("🔥逆势主线")

            if 0 < price < 10.0:
                score += 20.0
                tags.append("低价<10元")
            elif price < 20.0:
                score += 10.0
            elif price >= 20.0:
                score -= 20.0

            if 30.0 <= mv < 50.0:
                score += 15.0
                tags.append("30-50亿轻盘")
            elif mv < 100.0:
                score += 8.0
            elif mv >= 200.0:
                score -= 15.0

            if 0.0 <= r60 <= 30.0:
                score += 15.0
                tags.append("低位起爆")
            elif r60 >= 60.0:
                score -= 25.0
                red_flags.append(f"高位60日+{r60:.0f}%")

            if tr >= 25.0:
                score -= 15.0
                red_flags.append(f"高换手{tr:.1f}%")

            grade = "S" if score >= 65 else ("A" if score >= 50 else "B")
            item = {
                "ts_code": tc,
                "name": r["name"],
                "lianban_days": 1,
                "industry": ind,
                "first_seal_hhmm": hh,
                "open_times": ot,
                "close_price": round(price, 2),
                "circ_mv": round(mv, 1),
                "turnover_rate": round(tr, 1),
                "runup_60d": r60,
                "dragon_score": round(score, 1),
                "dragon_grade": grade,
                "tags": tags,
                "red_flags": red_flags,
                "reason": (r.get("reason") or "")[:50],
            }
            cands_1b.append(item)
        else:
            # 2B Confirmed 卡位龙
            if "SIGNAL_LEADER_NUCLEAR" in sigs or "SIGNAL_STRESS_DAY" in sigs:
                score += 20.0
                tags.append("切换日2B卡位")
            if prev_was_stress:
                score += 12.0
                tags.append("D1压迫活口晋级")
            if "SIGNAL_CLIMAX_DILUTION" in sigs:
                score -= 12.0
                red_flags.append("高潮稀释日")

            if hh and hh <= "09:35":
                score += 20.0
                tags.append("09:35秒封卡位")
            elif hh and hh >= "10:30":
                score -= 15.0

            if is_ind_first:
                tags.append("👑日内龙一")
            if ot <= 1 and 0 < tr < 15.0:
                score += 10.0
                tags.append("良性换手")
            if vr21 is not None and vr21 < 1.3:
                score += 10.0
                tags.append(f"缩量晋级({vr21:.2f}x)")

            if 0 < price < 10.0:
                score += 20.0
                tags.append("低价<10元")
            elif price < 20.0:
                score += 5.0
            elif price >= 20.0:
                score -= 20.0

            if 30.0 <= mv < 100.0:
                score += 10.0
            elif mv >= 200.0:
                score -= 15.0

            if 0.0 <= r60 <= 30.0:
                score += 15.0
                tags.append("低位2B")
            elif r60 >= 60.0:
                score -= 20.0
                red_flags.append(f"高位60日+{r60:.0f}%")

            # Hard anti-traps
            if tr >= 25.0:
                score -= 25.0
                red_flags.append(f"🚫爆量死筹({tr:.1f}%)")
            if tc in prev_yizi_set:
                score -= 15.0
                red_flags.append("🚫昨一字开板接力")
            if ot >= 2 and hh >= "13:00":
                red_flags.append("🚫午后烂板")

            grade = "S" if (score >= 65 and not any("🚫" in f for f in red_flags)) else ("A" if score >= 50 else "B")
            item = {
                "ts_code": tc,
                "name": r["name"],
                "lianban_days": 2,
                "industry": ind,
                "first_seal_hhmm": hh,
                "open_times": ot,
                "close_price": round(price, 2),
                "circ_mv": round(mv, 1),
                "turnover_rate": round(tr, 1),
                "vol_ratio_d2d1": vr21,
                "runup_60d": r60,
                "dragon_score": round(score, 1),
                "dragon_grade": grade,
                "tags": tags,
                "red_flags": red_flags,
                "reason": (r.get("reason") or "")[:50],
            }
            cands_2b.append(item)

    cands_2b.sort(key=lambda x: (-x["dragon_score"], x["first_seal_hhmm"] or "99:99"))
    cands_1b.sort(key=lambda x: (-x["dragon_score"], x["first_seal_hhmm"] or "99:99"))

    unified = [x for x in cands_2b if x["dragon_grade"] in ("S", "A")] + [x for x in cands_1b if x["dragon_grade"] == "S"]
    unified.sort(key=lambda x: (-x["lianban_days"], -x["dragon_score"]))

    pullback_s_plus = _scan_3b_deep_shrink_setups(conn, td, limit=limit)

    return {
        "trade_date": td,
        "cycle_state": cycle_state,
        "candidates_2b": cands_2b[:limit],
        "candidates_1b": cands_1b[:limit],
        "candidates": unified[:limit],
        "dragon_pullback_s_plus": pullback_s_plus,
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }
