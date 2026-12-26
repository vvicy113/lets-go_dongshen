"""AlphaReview V3.2 Pattern Enhancements (strictly zero-look-ahead <= target_date):

1. Wave Stage & 60-Day Position Factor (`compute_wave_position_batch`):
   - Measures price swing wave count (>=18% rally / >=12% pullback in past 75 bars)
     and 60-day runup from trough strictly <= target_date.
   - Light bonus for Wave 0-1 low start (+3), strong penalty for Wave 3+ (-9) &
     doubled >=100% distribution zone (-12), blocking high-risk late waves from S grade.

2. 1-Minute Intraday Microstructure Fingerprint (`compute_intraday_micro_batch`):
   - Cross-year verified (2025 Q4 + 2026 Q4, 3,375 real 1-min charts):
     Morning panic-wash (Top10 sell-wash bias <= -0.35) beats intraday surge-distribution
     by +1.03%/day with 63% fewer big losses!
   - Used conservatively as visual tie-breaker badges (`早盘洗筹` / `脉冲偏拉` / `钓鱼线警报`)
     with a light -4 penalty only for extreme mid-day fishing-line spikes (10:30-14:00),
     preventing mechanical rank distortion of true mainstream leaders.

3. Lightweight High-Board Popularity Radar (`scan_dragon_pullback_watchlist`):
   - Tracks 10cm main-board 3B-5B leaders from the past 15 trading days without assigning
     automated S/A/B buy grades (per 296-day empirical survivor-bias audit), surfacing
     sector continuity (5-day ZT count), multi-concept overlap, and pullback stage.
"""
from __future__ import annotations

import csv
import datetime
import json
import sqlite3
import time
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.config import DEFAULT_DATAS_DIR, MINUTES_LAKE_DIR
from backend.core.concept_repo import is_noise_concept, split_concept_text
from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.stock_utils import extract_reason_themes

# Lightweight in-memory TTL cache for live Tencent 1-min microstructure fetches (60s)
_LIVE_MICRO_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
_LIVE_MICRO_TTL_SEC = 60.0


def _count_swing_waves(bars_asc: List[Dict[str, Any]]) -> int:
    """Count price impulse waves (>=18% rally followed by >=12% correction) strictly <= target_date."""
    if not bars_asc:
        return 0
    waves = 0
    state = "seek_low"
    ref_lo = float(bars_asc[0].get("low") or bars_asc[0].get("close") or 0.0)
    ref_hi = float(bars_asc[0].get("high") or bars_asc[0].get("close") or 0.0)
    for b in bars_asc:
        lo = float(b.get("low") or 0.0)
        hi = float(b.get("high") or 0.0)
        if lo <= 0 or hi <= 0:
            continue
        if state == "seek_low":
            if ref_lo <= 0 or lo < ref_lo:
                ref_lo = lo
            if ref_lo > 0 and hi >= ref_lo * 1.18:
                waves += 1
                state = "seek_high"
                ref_hi = hi
        else:
            if hi > ref_hi:
                ref_hi = hi
            if ref_hi > 0 and lo <= ref_hi * 0.88:
                state = "seek_low"
                ref_lo = lo
    return waves


def compute_wave_position_batch(
    conn: sqlite3.Connection,
    codes: List[str],
    target_date: str,
    last_zt_map: Optional[Dict[str, str]] = None,
    live_quote_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Batch-compute strictly zero-look-ahead (`<= target_date`) wave stage & 60-day runup
    for a list of candidate stock codes in a single SQLite query.
    """
    clean = sorted({c for c in codes if c})
    if not clean:
        return {}

    # Find exact 76-bar trading-date lower bound <= target_date
    d_rows = conn.execute(
        """
        SELECT cal_date FROM trade_calendar
        WHERE is_open = 1 AND cal_date <= ?
        ORDER BY cal_date DESC LIMIT 76
        """,
        (target_date,),
    ).fetchall()
    if d_rows:
        min_date = d_rows[-1]["cal_date"]
    else:
        min_date = (datetime.date.fromisoformat(target_date) - datetime.timedelta(days=120)).isoformat()

    c_ph = ",".join("?" for _ in clean)
    by_code: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date, open, high, low, close
        FROM daily_bars
        WHERE trade_date >= ? AND trade_date <= ? AND ts_code IN ({c_ph})
        ORDER BY ts_code, trade_date ASC
        """,
        [min_date, target_date, *clean],
    ).fetchall():
        by_code[r["ts_code"]].append(dict(r))

    # Overlay today's live candle if provided
    if live_quote_map:
        for tc, q in live_quote_map.items():
            if tc not in by_code and tc not in clean:
                continue
            price = float(q.get("price") or 0.0)
            if price <= 0:
                continue
            live_b = {
                "ts_code": tc,
                "trade_date": target_date,
                "open": float(q.get("open") or price),
                "high": float(q.get("high") or price),
                "low": float(q.get("low") or price),
                "close": price,
            }
            bl = by_code[tc]
            if bl and bl[-1]["trade_date"] == target_date:
                bl[-1] = live_b
            else:
                bl.append(live_b)

    out: Dict[str, Dict[str, Any]] = {}
    for tc in clean:
        bl = by_code.get(tc) or []
        if len(bl) < 5:
            out[tc] = {
                "wave_num": 1,
                "runup_60d": 0.0,
                "wave_tag": "首波低位",
                "wave_level": "good",
                "high_risk_pos": False,
                "wave_delta": 0.0,
            }
            continue

        w75 = bl[-75:]
        w60 = bl[-61:]
        lows = [float(b["low"]) for b in w60 if float(b.get("low") or 0) > 0]
        lo60 = min(lows) if lows else 0.0

        # Anchor runup on the latest ZT bar close if available, else today's close
        lzd = (last_zt_map or {}).get(tc) or ""
        ref_close = float(bl[-1]["close"] or 0.0)
        if lzd:
            for b in reversed(bl):
                if b["trade_date"] == lzd and float(b.get("close") or 0) > 0:
                    ref_close = float(b["close"])
                    break

        runup60 = round((ref_close / lo60 - 1.0) * 100.0, 1) if (lo60 > 0 and ref_close > 0) else 0.0
        wave_num = _count_swing_waves(w75)

        # Calibrated V3.2 wave & position score delta (light bonus + strong late-wave filter)
        delta = 0.0
        if wave_num <= 1 and runup60 < 45.0:
            delta += 3.0
        elif wave_num == 2:
            delta -= 3.0
        elif wave_num >= 3:
            delta -= 9.0

        if runup60 >= 100.0:
            delta -= 12.0
        elif runup60 >= 60.0:
            delta -= 5.0

        high_risk_pos = bool(runup60 >= 100.0 or (wave_num >= 3 and runup60 >= 45.0))
        if runup60 >= 100.0:
            wave_tag, wave_level = "翻倍高位", "danger"
        elif wave_num >= 3 and runup60 >= 45.0:
            wave_tag, wave_level = "三波高位", "danger"
        elif wave_num >= 3:
            wave_tag, wave_level = "三波震荡", "warn"
        elif runup60 >= 60.0:
            wave_tag, wave_level = "中高位", "warn"
        elif wave_num == 2:
            wave_tag, wave_level = "二波中位", "neutral"
        else:
            wave_tag, wave_level = "首波低位", "good"

        out[tc] = {
            "wave_num": wave_num,
            "runup_60d": runup60,
            "wave_tag": wave_tag,
            "wave_level": wave_level,
            "high_risk_pos": high_risk_pos,
            "wave_delta": round(delta, 1),
        }
    return out


def _analyze_1min_points(pts: List[Tuple[str, float, float, float]]) -> Optional[Dict[str, Any]]:
    """
    Analyze continuous intraday 1-min bars (09:35..14:56): (hhmm, open, close, vol).
    Computes Top-10 highest-volume minutes signed bias & peak 3-min volume batch move.
    """
    if len(pts) < 25:
        return None
    best_i = max(range(len(pts) - 2), key=lambda i: pts[i][3] + pts[i + 1][3] + pts[i + 2][3])
    p_start = pts[best_i - 1][2] if best_i > 0 else pts[best_i][1]
    p_end = pts[best_i + 2][2]
    peak_ret = (p_end / p_start - 1.0) * 100.0 if p_start > 0 else 0.0
    peak_time = pts[best_i][0]
    day_close = pts[-1][2]

    # Extreme mid-day fishing-line surge (10:30-14:00) that fails to hold midpoint
    fishing_line = bool("10:30" <= peak_time <= "14:00" and peak_ret >= 0.8 and day_close < (p_start + p_end) / 2.0)

    # Top-10 highest-volume minutes net signed bias (proven out-of-sample in 2025Q4 & 2026Q4)
    br = sorted(
        (
            (pts[i][3], (pts[i][2] / pts[i - 1][2] - 1.0) * 100.0)
            for i in range(1, len(pts))
            if pts[i - 1][2] > 0
        ),
        reverse=True,
    )[:10]
    up_v = sum(v for v, r in br if r > 0.05)
    dn_v = sum(v for v, r in br if r < -0.05)
    top10_bias = (up_v - dn_v) / (up_v + dn_v) if (up_v + dn_v) > 0 else 0.0

    # Conservative badge + light penalty only for confirmed fishing-line distribution
    micro_delta = 0.0
    if fishing_line:
        micro_tag, micro_level, micro_delta = "钓鱼线警报", "danger", -4.0
    elif top10_bias <= -0.35 or (peak_time < "10:30" and peak_ret <= -0.8):
        micro_tag, micro_level = "早盘洗筹", "good"
    elif top10_bias >= 0.35 or peak_ret >= 1.0:
        micro_tag, micro_level = "脉冲偏拉", "warn"
    else:
        micro_tag, micro_level = "均衡换手", "neutral"

    return {
        "micro_tag": micro_tag,
        "micro_level": micro_level,
        "micro_delta": micro_delta,
        "top10_vol_bias": round(top10_bias, 2),
        "peak_3m_ret": round(peak_ret, 2),
        "peak_3m_time": peak_time,
        "fishing_line": fishing_line,
    }


def _load_local_1min_pts(ts_code: str, trade_date: str) -> Optional[List[Tuple[str, float, float, float]]]:
    """Fast local CSV reader (unzipped daily folder or lake cache) — never invokes slow 7zz."""
    ymd = trade_date.replace("-", "")
    year = ymd[:4]
    sym, _, ex = ts_code.upper().partition(".")
    pref = ("sh" if ex == "SH" else ("bj" if ex == "BJ" else "sz")) + sym

    candidates = [
        Path(DEFAULT_DATAS_DIR) / year / "每日数据" / ymd / "1min" / f"{pref}.csv",
        Path(MINUTES_LAKE_DIR) / "1min" / year / f"{ts_code.upper()}_{ymd}.csv",
    ]
    fp = next((p for p in candidates if p.exists()), None)
    if fp is None:
        return None

    pts: List[Tuple[str, float, float, float]] = []
    try:
        with open(fp, "r", encoding="utf-8", errors="ignore") as fh:
            rdr = csv.reader(fh)
            hdr = next(rdr, None)
            if not hdr:
                return None
            cols = [c.strip().lstrip("\ufeff") for c in hdr]
            idx = {n: i for i, n in enumerate(cols)}
            ti = idx.get("时间", idx.get("time", idx.get("datetime")))
            oi = idx.get("开盘", idx.get("开盘价", idx.get("open")))
            ci = idx.get("收盘", idx.get("收盘价", idx.get("close")))
            vi = idx.get("成交量", idx.get("vol", idx.get("volume")))
            if ti is None or ci is None or vi is None:
                return None
            for r in rdr:
                if len(r) <= max(ti, ci, vi):
                    continue
                raw_t = r[ti].strip()
                hhmm = raw_t.split()[-1][:5] if " " in raw_t else raw_t[:5]
                if "09:35" <= hhmm <= "14:56":
                    try:
                        c = float(r[ci])
                        o = float(r[oi]) if (oi is not None and oi < len(r) and r[oi]) else c
                        v = float(r[vi])
                        pts.append((hhmm, o, c, v))
                    except Exception:
                        continue
    except Exception:
        return None
    return pts


def _fetch_tencent_1min_pts(ts_code: str, target_date: str) -> Optional[List[Tuple[str, float, float, float]]]:
    """Fetch today's live 1-min curve from Tencent minute endpoint (free, ~150ms)."""
    sym, _, ex = ts_code.upper().partition(".")
    qcode = ("sh" if ex == "SH" else "sz") + sym
    url = f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={qcode}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        raw = urllib.request.urlopen(req, timeout=2.5).read().decode("utf-8", errors="ignore")
        payload = json.loads(raw)
        node = (payload.get("data") or {}).get(qcode) or {}
        d_obj = node.get("data") or {}
        qdate_raw = str(d_obj.get("date") or "")
        if len(qdate_raw) == 8:
            qdate = f"{qdate_raw[:4]}-{qdate_raw[4:6]}-{qdate_raw[6:8]}"
            if qdate != target_date:
                return None
        arr = d_obj.get("data") or []
        pts: List[Tuple[str, float, float, float]] = []
        prev_cv = 0.0
        for row in arr:
            parts = str(row).split()
            if len(parts) < 3:
                continue
            hhmm = f"{parts[0][:2]}:{parts[0][2:4]}"
            pr = float(parts[1])
            cv = float(parts[2])
            dv = max(0.0, cv - prev_cv)
            prev_cv = cv
            if "09:35" <= hhmm <= "14:56":
                pts.append((hhmm, pr, pr, dv))
        return pts
    except Exception:
        return None


def compute_intraday_micro_batch(
    codes: List[str],
    target_date: str,
    use_live: bool = False,
    max_live_fetch: int = 45,
) -> Dict[str, Dict[str, Any]]:
    """
    Compute 1-minute intraday microstructure fingerprints for matched candidates.
    - Uses fast local CSVs when available (instant for historical/cached days).
    - For today's live/post-market scan (when local CSV isn't archived yet), fetches
      Tencent 1-min concurrently (capped at `max_live_fetch` top candidates, 60s TTL cache).
    """
    clean = list(dict.fromkeys(c.upper() for c in codes if c))
    if not clean:
        return {}

    now_ts = time.time()
    today_iso = datetime.date.today().isoformat()
    allow_live_api = bool(use_live or target_date == today_iso)
    out: Dict[str, Dict[str, Any]] = {}
    need_live: List[str] = []

    for tc in clean:
        # 1. Local disk fast path
        pts = _load_local_1min_pts(tc, target_date)
        if pts:
            res = _analyze_1min_points(pts)
            if res:
                out[tc] = res
                continue
        # 2. Check in-memory live TTL cache
        ck = (tc, target_date)
        cached = _LIVE_MICRO_CACHE.get(ck)
        if cached and (now_ts - cached[0]) < _LIVE_MICRO_TTL_SEC:
            out[tc] = cached[1]
            continue
        if allow_live_api and len(need_live) < max_live_fetch:
            need_live.append(tc)

    if need_live:
        def _worker(tc: str) -> Tuple[str, Optional[Dict[str, Any]]]:
            pts_l = _fetch_tencent_1min_pts(tc, target_date)
            return tc, (_analyze_1min_points(pts_l) if pts_l else None)

        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(_worker, tc) for tc in need_live]
            for fut in as_completed(futs):
                try:
                    tc, res = fut.result()
                    if res:
                        _LIVE_MICRO_CACHE[(tc, target_date)] = (now_ts, res)
                        out[tc] = res
                except Exception:
                    continue

    return out


def scan_dragon_pullback_watchlist(
    conn: sqlite3.Connection,
    target_date: Optional[str] = None,
    use_live_quotes: bool = False,
    lookback_days: int = 15,
) -> Dict[str, Any]:
    """
    Lightweight High-Board Popularity & Sector-Life Radar (近15日 10cm 3~5板高标观察表).
    Intentionally does NOT assign S/A/B automated buy grades — pure catalyst & washout monitor.
    """
    t0 = time.time()
    if not target_date:
        r_max = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
        today_iso = datetime.date.today().isoformat()
        cal_today = conn.execute(
            "SELECT is_open FROM trade_calendar WHERE cal_date = ?", (today_iso,)
        ).fetchone()
        if use_live_quotes and cal_today and int(cal_today["is_open"]) == 1:
            target_date = today_iso
        else:
            target_date = (r_max[0] if r_max and r_max[0] else today_iso)

    cal_rows = conn.execute(
        """
        SELECT cal_date FROM trade_calendar
        WHERE is_open = 1 AND cal_date <= ?
        ORDER BY cal_date DESC LIMIT ?
        """,
        (target_date, max(lookback_days + 5, 22)),
    ).fetchall()
    cal_asc = [r["cal_date"] for r in reversed(cal_rows)]
    if not cal_asc:
        return {"trade_date": target_date, "items": [], "summary": {}, "elapsed_ms": 0.0}
    if target_date not in cal_asc:
        cal_asc.append(target_date)

    win_dates = cal_asc[-lookback_days:]
    last5_dates = cal_asc[-5:]
    w_ph = ",".join("?" for _ in win_dates)

    # 1. Sector life (5-day industry ZT count strictly <= target_date, using canonical stock_basic.industry)
    d5_ph = ",".join("?" for _ in last5_dates)
    ind_5d: Dict[str, int] = {}
    for r in conn.execute(
        f"""
        SELECT COALESCE(NULLIF(sb.industry, ''), r.industry, '') AS ind, COUNT(*) AS cnt
        FROM limit_up_records r
        LEFT JOIN stock_basic sb ON r.ts_code = sb.ts_code
        WHERE r.trade_date IN ({d5_ph}) AND r.is_st = 0
        GROUP BY ind
        """,
        last5_dates,
    ).fetchall():
        if r["ind"]:
            ind_5d[r["ind"]] = int(r["cnt"])

    # 2. All 10cm main-board stocks reaching 3B-5B within past `lookback_days`
    hi_rows = conn.execute(
        f"""
        SELECT r.ts_code, r.trade_date, r.lianban_days, r.open_times, r.seal_style,
               r.reason, r.kpl_theme,
               COALESCE(NULLIF(r.name, ''), sb.name, r.ts_code) AS name,
               COALESCE(NULLIF(sb.industry, ''), r.industry, '') AS industry,
               COALESCE(NULLIF(r.board_type, ''), sb.board, 'main') AS board_type,
               COALESCE(r.circ_mv, sb.circ_mv) AS circ_mv
        FROM limit_up_records r
        LEFT JOIN stock_basic sb ON r.ts_code = sb.ts_code
        WHERE r.trade_date IN ({w_ph})
          AND r.is_st = 0
          AND r.lianban_days >= 3 AND r.lianban_days <= 5
        ORDER BY r.ts_code, r.trade_date DESC, r.lianban_days DESC
        """,
        win_dates,
    ).fetchall()

    peak_map: Dict[str, Dict[str, Any]] = {}
    for r in hi_rows:
        if r["board_type"] != "main":
            continue
        tc = r["ts_code"]
        cur = peak_map.get(tc)
        if cur is None or int(r["lianban_days"]) > int(cur["lianban_days"]) or (
            int(r["lianban_days"]) == int(cur["lianban_days"]) and r["trade_date"] > cur["trade_date"]
        ):
            peak_map[tc] = dict(r)

    if not peak_map:
        return {"trade_date": target_date, "items": [], "summary": {"total": 0}, "elapsed_ms": round((time.time() - t0) * 1000, 1)}

    codes = list(peak_map.keys())
    c_ph = ",".join("?" for _ in codes)
    # Pull 75 trading days of bars for pre-runup, first-board open, peak vol & current price
    cal75 = conn.execute(
        "SELECT cal_date FROM trade_calendar WHERE is_open = 1 AND cal_date <= ? ORDER BY cal_date DESC LIMIT 75",
        (target_date,),
    ).fetchall()
    min_bar_d = cal75[-1]["cal_date"] if cal75 else win_dates[0]

    by_code: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for b in conn.execute(
        f"""
        SELECT ts_code, trade_date, open, high, low, close, pre_close, pct_chg, vol, amount
        FROM daily_bars
        WHERE trade_date >= ? AND trade_date <= ? AND ts_code IN ({c_ph})
        ORDER BY ts_code, trade_date ASC
        """,
        [min_bar_d, target_date, *codes],
    ).fetchall():
        by_code[b["ts_code"]].append(dict(b))

    # Overlay live Tencent quotes if live trading or today lacks daily_bars
    bar_cnt_td = conn.execute("SELECT COUNT(*) FROM daily_bars WHERE trade_date = ?", (target_date,)).fetchone()[0]
    today_iso = datetime.date.today().isoformat()
    need_live = bool(use_live_quotes or (target_date == today_iso and bar_cnt_td < 3000))
    live_map: Dict[str, Dict[str, Any]] = {}
    if need_live:
        snap = fetch_tencent_batch(codes)
        for q in snap.get("quotes") or []:
            if not q.get("price"):
                continue
            live_map[q["ts_code"]] = q
            lb_bar = {
                "ts_code": q["ts_code"],
                "trade_date": target_date,
                "open": float(q.get("open") or q["price"]),
                "high": float(q.get("high") or q["price"]),
                "low": float(q.get("low") or q["price"]),
                "close": float(q["price"]),
                "pre_close": float(q.get("pre_close") or q["price"]),
                "pct_chg": float(q.get("pct_chg") or 0.0),
                "vol": float(q.get("vol") or 0.0),
                "amount": float(q.get("amount_wan") or 0.0) * 1e4,
            }
            bl = by_code[q["ts_code"]]
            if bl and bl[-1]["trade_date"] == target_date:
                bl[-1] = lb_bar
            else:
                bl.append(lb_bar)

    items: List[Dict[str, Any]] = []
    for tc, pk in peak_map.items():
        bl = by_code.get(tc) or []
        if len(bl) < 4:
            continue
        peak_date = pk["trade_date"]
        peak_idx = next((i for i, b in enumerate(bl) if b["trade_date"] == peak_date), -1)
        if peak_idx < 0:
            continue
        cur_b = bl[-1]
        days_since_peak = len(bl) - 1 - peak_idx
        if days_since_peak <= 0:
            # Still actively on its peak limit-up day today
            continue

        lb = int(pk["lianban_days"])
        first_idx = max(0, peak_idx - lb + 1)
        first_open = float(bl[first_idx]["open"] or bl[first_idx]["low"] or 0.0)
        peak_close = float(bl[peak_idx]["close"] or 0.0)
        cur_close = float(cur_b["close"] or 0.0)
        cur_pct = float(cur_b.get("pct_chg") or 0.0)
        cur_open = float(cur_b.get("open") or cur_close)
        cur_pc = float(cur_b.get("pre_close") or cur_open or cur_close)
        body_pct = abs(cur_close - cur_open) / cur_pc * 100.0 if cur_pc > 0 else 0.0

        # Pre-wave 60d runup before first board
        pre_slice = bl[max(0, first_idx - 60): first_idx + 1]
        pre_lows = [float(b["low"]) for b in pre_slice if float(b.get("low") or 0) > 0]
        pre_runup = round((first_open / min(pre_lows) - 1.0) * 100.0, 1) if (pre_lows and first_open > 0) else 0.0

        # Peak volume since peak_idx (captures break-board giant volume!)
        since_peak = bl[peak_idx:]
        peak_vol = max((float(b.get("vol") or 0.0) for b in since_peak), default=0.0)
        cur_vol = float(cur_b.get("vol") or 0.0)
        shrink_pct = round((cur_vol / peak_vol) * 100.0, 1) if peak_vol > 0 else 100.0

        dist_first = round((cur_close / first_open - 1.0) * 100.0, 2) if first_open > 0 else None
        dd_peak = round((cur_close / peak_close - 1.0) * 100.0, 2) if peak_close > 0 else None
        hold_first = bool(first_open > 0 and cur_close >= first_open * 0.97)

        ind = str(pk.get("industry") or "")
        s5 = ind_5d.get(ind, 0)
        if s5 >= 9:
            s_tag, s_lvl = "主线续命", "good"
        elif s5 >= 3:
            s_tag, s_lvl = "板块温热", "warn"
        else:
            s_tag, s_lvl = "板块死绝", "danger"

        reason = str(pk.get("reason") or pk.get("kpl_theme") or "")
        concepts = list(
            dict.fromkeys(
                t for t in extract_reason_themes(reason) + split_concept_text(pk.get("kpl_theme") or "") if not is_noise_concept(t)
            )
        )[:4]
        multi_concept_cnt = len(concepts)

        # Pullback stage diagnosis (strictly observational, no automated S/A/B buy grade!)
        has_recent_rezt = any(float(b.get("pct_chg") or 0) >= 9.5 for b in bl[peak_idx + 2:])
        if not hold_first:
            stage_tag, stage_level, stage_rank = "破位失守首板", "danger", 5
        elif cur_pct >= 9.5:
            stage_tag, stage_level, stage_rank = "反包涨停异动", "purple", 2
        elif days_since_peak <= 3:
            stage_tag, stage_level, stage_rank = "断板核洗期(勿接飞刀)", "warn", 4
        elif shrink_pct <= 38.0 and -3.0 <= cur_pct <= 4.0 and body_pct <= 3.2:
            stage_tag, stage_level, stage_rank = "地量深洗企稳", "good", 1
        elif has_recent_rezt:
            stage_tag, stage_level, stage_rank = "反包后震荡(防假反包)", "warn", 3
        else:
            stage_tag, stage_level, stage_rank = "缩量调整跟踪", "neutral", 3

        items.append(
            {
                "ts_code": tc,
                "name": pk.get("name") or tc,
                "industry": ind,
                "circ_mv": round(float(pk["circ_mv"]), 1) if pk.get("circ_mv") else None,
                "peak_lb": lb,
                "peak_date": peak_date,
                "days_since_peak": days_since_peak,
                "reason": reason,
                "concepts": concepts,
                "multi_concept_cnt": multi_concept_cnt,
                "sector_life_5d": s5,
                "sector_life_tag": s_tag,
                "sector_life_level": s_lvl,
                "pre_runup_60d": pre_runup,
                "close": round(cur_close, 2),
                "pct_chg": round(cur_pct, 2),
                "amount_yi": round(float(cur_b.get("amount") or 0.0) / 1e8, 2),
                "shrink_pct": shrink_pct,
                "first_open": round(first_open, 2),
                "peak_close": round(peak_close, 2),
                "dist_first_open_pct": dist_first,
                "drawdown_from_peak_pct": dd_peak,
                "hold_first_open": hold_first,
                "stage_tag": stage_tag,
                "stage_level": stage_level,
                "_stage_rank": stage_rank,
                "is_live": tc in live_map,
            }
        )

    # Sort: 地量深洗企稳 & 板块续命 first, then peak_lb desc, then shrink_pct asc
    items.sort(key=lambda x: (x["_stage_rank"], -(1 if x["sector_life_5d"] >= 9 else 0), -x["peak_lb"], x["shrink_pct"]))
    for it in items:
        it.pop("_stage_rank", None)

    summary = {
        "total": len(items),
        "deep_shrink_cnt": sum(1 for x in items if x["stage_tag"] == "地量深洗企稳"),
        "hot_sector_cnt": sum(1 for x in items if x["sector_life_5d"] >= 9),
        "dead_sector_cnt": sum(1 for x in items if x["sector_life_5d"] <= 2),
        "rezt_cnt": sum(1 for x in items if x["stage_tag"] == "反包涨停异动"),
    }
    return {
        "trade_date": target_date,
        "lookback_days": lookback_days,
        "disclaimer": "仅高标人气与板块续命观察雷达（经296日回测高标纯形态回调存在显著幸存者偏差，不打自动买点分，请结合新题材催化人工决策）",
        "summary": summary,
        "items": items,
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }


def compute_price_cap_v34(
    strategy: str,
    close_price: float,
    circ_mv: float,
    trigger_type: str = "zt",
    board_type: str = "main",
) -> Dict[str, Any]:
    """
    V3.4 Empirical Price × Circulating Market Cap Matrix (strictly zero-look-ahead, calibrated on 2026 full year).
      - Special: Barbell structure favoring 5~10元 × 30~100亿 light stars & ≥50元 × (50~100亿 or ≥200亿真涨停);
                 penalizing & S-blocking <2元, 10~20元×≥100亿, 20~30元×50~200亿, 100~200亿 weak zone, and ≥200亿 non-ZT.
      - Normal:  Monotonic ladder favoring ≥100亿/≥200亿 mid/high-price cores & 30~100亿 × 20~30元 growth弾射;
                 penalizing & S-blocking <3元, 30~50亿×<10元, 50~100亿×≥30元, and 100~200亿×<10元 weak zone.
    """
    if board_type != "main":
        return {
            "price_cap_delta": 0.0,
            "price_cap_tag": "20cm参考",
            "price_cap_level": "neutral",
            "price_cap_block_s": True,
        }

    p = float(close_price or 0.0)
    mv = float(circ_mv or 0.0)
    if p <= 0 or mv <= 0:
        return {
            "price_cap_delta": 0.0,
            "price_cap_tag": "",
            "price_cap_level": "neutral",
            "price_cap_block_s": False,
        }

    if strategy == "special":
        if p < 2.0:
            return {"price_cap_delta": -8.0, "price_cap_tag": "⚠️<2元死水", "price_cap_level": "danger", "price_cap_block_s": True}
        if mv >= 200.0 and trigger_type != "zt":
            return {"price_cap_delta": -5.0, "price_cap_tag": "⚠️大盘非板试盘", "price_cap_level": "warn", "price_cap_block_s": True}
        if mv >= 200.0 and p < 5.0:
            return {"price_cap_delta": -6.0, "price_cap_tag": "⚠️大盘低价死水", "price_cap_level": "danger", "price_cap_block_s": True}
        if 10.0 <= p < 20.0 and mv >= 100.0:
            return {"price_cap_delta": -7.0, "price_cap_tag": "⚠️中价大盘洼地", "price_cap_level": "danger", "price_cap_block_s": True}
        if 20.0 <= p < 30.0 and 50.0 <= mv < 200.0:
            return {"price_cap_delta": -8.0, "price_cap_tag": "⚠️中价洼地", "price_cap_level": "danger", "price_cap_block_s": True}
        if 100.0 <= mv < 200.0:
            return {"price_cap_delta": -4.0, "price_cap_tag": "⚠️百亿Special弱区", "price_cap_level": "warn", "price_cap_block_s": True}
        if p >= 50.0 and ((50.0 <= mv < 100.0) or (mv >= 200.0 and trigger_type == "zt")):
            return {"price_cap_delta": 10.0, "price_cap_tag": "🚀高价奇兵星", "price_cap_level": "good", "price_cap_block_s": False}
        if 5.0 <= p < 10.0 and 30.0 <= mv < 100.0:
            d = 9.0 if (40.0 <= mv < 50.0) else 7.5
            return {"price_cap_delta": d, "price_cap_tag": "🎯轻盘稳星", "price_cap_level": "good", "price_cap_block_s": False}
        if 3.0 <= p < 5.0 and 30.0 <= mv < 50.0:
            return {"price_cap_delta": 5.5, "price_cap_tag": "🎯低价稳星", "price_cap_level": "good", "price_cap_block_s": False}
        if 30.0 <= p < 50.0 and ((50.0 <= mv < 100.0) or (mv >= 200.0 and trigger_type == "zt")):
            return {"price_cap_delta": 5.0, "price_cap_tag": "✨高价星", "price_cap_level": "good", "price_cap_block_s": False}
        if 30.0 <= mv < 50.0:
            return {"price_cap_delta": 3.0, "price_cap_tag": "常规轻盘", "price_cap_level": "neutral", "price_cap_block_s": False}
        if 50.0 <= mv < 100.0:
            return {"price_cap_delta": 2.0, "price_cap_tag": "常规中盘", "price_cap_level": "neutral", "price_cap_block_s": False}
        return {"price_cap_delta": 0.0, "price_cap_tag": "", "price_cap_level": "neutral", "price_cap_block_s": False}

    # Normal strategy
    if p < 3.0:
        return {"price_cap_delta": -20.0, "price_cap_tag": "❌<3元禁碰", "price_cap_level": "danger", "price_cap_block_s": True}
    if mv >= 200.0:
        if p >= 50.0:
            return {"price_cap_delta": 16.0, "price_cap_tag": "🏛️200亿+超高价中军", "price_cap_level": "good", "price_cap_block_s": False}
        if (30.0 <= p < 50.0) or (5.0 <= p < 10.0):
            return {"price_cap_delta": 14.0, "price_cap_tag": "🏛️200亿+核心中军", "price_cap_level": "good", "price_cap_block_s": False}
        return {"price_cap_delta": 10.0, "price_cap_tag": "🏛️200亿+大中军", "price_cap_level": "good", "price_cap_block_s": False}
    if 100.0 <= mv < 200.0:
        if p >= 50.0:
            return {"price_cap_delta": 14.0, "price_cap_tag": "🏛️百亿高价中军", "price_cap_level": "good", "price_cap_block_s": False}
        if 20.0 <= p < 50.0:
            return {"price_cap_delta": 12.0, "price_cap_tag": "🏛️百亿中高价中军", "price_cap_level": "good", "price_cap_block_s": False}
        if 10.0 <= p < 20.0:
            return {"price_cap_delta": 8.0, "price_cap_tag": "🏛️百亿中军", "price_cap_level": "good", "price_cap_block_s": False}
        return {"price_cap_delta": -4.0, "price_cap_tag": "⚠️百亿低价弱区", "price_cap_level": "warn", "price_cap_block_s": True}
    if 30.0 <= mv < 100.0 and 20.0 <= p < 30.0:
        return {"price_cap_delta": 9.0, "price_cap_tag": "⚡中价成长弹射", "price_cap_level": "good", "price_cap_block_s": False}
    if 30.0 <= mv < 50.0 and p < 10.0:
        return {"price_cap_delta": -8.0, "price_cap_tag": "⚠️小盘低价回调坑", "price_cap_level": "danger", "price_cap_block_s": True}
    if 50.0 <= mv < 100.0 and p >= 30.0:
        return {"price_cap_delta": -5.0, "price_cap_tag": "⚠️中盘高价波动", "price_cap_level": "warn", "price_cap_block_s": True}
    if 50.0 <= mv < 100.0:
        return {"price_cap_delta": 3.0, "price_cap_tag": "常规中盘", "price_cap_level": "neutral", "price_cap_block_s": False}
    return {"price_cap_delta": 0.0, "price_cap_tag": "常规轻盘", "price_cap_level": "neutral", "price_cap_block_s": False}


def resolve_pit_circ_mv_map(
    conn: sqlite3.Connection,
    codes: List[str],
    target_date: str,
) -> Dict[str, float]:
    """Batch-resolve point-in-time circulating market cap (亿元) from daily_basic_ext strictly <= target_date (within 7d)."""
    clean = sorted({c for c in codes if c})
    if not clean:
        return {}
    try:
        min_d = (datetime.date.fromisoformat(target_date) - datetime.timedelta(days=10)).isoformat()
    except Exception:
        min_d = target_date
    c_ph = ",".join("?" for _ in clean)
    out: Dict[str, float] = {}
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date, circ_mv
        FROM daily_basic_ext
        WHERE trade_date >= ? AND trade_date <= ? AND ts_code IN ({c_ph}) AND circ_mv IS NOT NULL AND circ_mv > 0
        ORDER BY trade_date DESC
        """,
        [min_d, target_date, *clean],
    ).fetchall():
        tc = r["ts_code"]
        if tc not in out:
            out[tc] = round(float(r["circ_mv"]), 2)
    return out


def _trigger_display_label(trigger_type: str, board_type: str, high_pct: Optional[float] = None) -> str:
    is_20 = board_type in ("chinext", "star")
    if trigger_type == "zt":
        return "20cm涨停·参考" if is_20 else "涨停"
    if trigger_type == "broken":
        return "20cm炸板·参考" if is_20 else "炸板分歧"
    if trigger_type == "surge":
        return "20cm冲17%+·参考" if is_20 else "冲高9%+试盘"
    return "涨停"


def build_trigger_candidate_pool(
    conn: sqlite3.Connection,
    zt_dates: List[str],
    target_date: str,
    exclude_st: bool = True,
    exclude_star_bse: bool = True,
    include_surge_broken: bool = True,
    surge_10cm_min_pct: float = 9.0,
    surge_20cm_min_pct: float = 17.0,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int]]:
    """
    V3.3 Unified 3-Source Precursor Candidate Pool (strictly zero-look-ahead <= target_date):
      1. `zt`:     Hit limit-up in `zt_dates` (preserves 100% of V3.2 behavior)
      2. `broken`: Touched limit-up and broke (`broken_board_records`) in `zt_dates` (< target_date),
                   for stocks NOT already having a ZT in the window
      3. `surge`:  Intraday high >= 9.0% (10cm main) OR >= 17.0% (20cm chinext/star, ref-only)
                   without sealing limit-up, strictly < target_date, for stocks not in ZT

    Returns `(candidate_map, sector_surge_3d_map)` where `sector_surge_3d_map` maps industry ->
    count of distinct (ts_code, trade_date) strong-pulse events (ZT + broken + surge) in past 3 trading days.
    """
    if not zt_dates:
        return {}, {}

    d_ph = ",".join("?" for _ in zt_dates)
    st_clause = "AND r.is_st = 0" if exclude_st else ""
    zt_rows = conn.execute(
        f"""
        SELECT r.ts_code,
               MAX(r.trade_date) AS last_zt_date,
               COUNT(*) AS zt_cnt,
               MAX(r.lianban_days) AS max_lb,
               MAX(COALESCE(NULLIF(r.name, ''), sb.name, r.ts_code)) AS name,
               MAX(COALESCE(NULLIF(r.industry, ''), sb.industry, '')) AS industry,
               MAX(COALESCE(NULLIF(r.board_type, ''), sb.board, 'main')) AS board_type,
               MAX(COALESCE(r.circ_mv, sb.circ_mv)) AS circ_mv
        FROM limit_up_records r
        LEFT JOIN stock_basic sb ON r.ts_code = sb.ts_code
        WHERE r.trade_date IN ({d_ph}) {st_clause}
        GROUP BY r.ts_code
        """,
        zt_dates,
    ).fetchall()

    zt_map: Dict[str, Dict[str, Any]] = {}
    for r in zt_rows:
        item = dict(r)
        bt = str(item.get("board_type") or "main")
        if exclude_star_bse and bt in ("star", "bse"):
            continue
        item["trigger_type"] = "zt"
        item["trigger_label"] = _trigger_display_label("zt", bt)
        item["trigger_high_pct"] = None
        item["trigger_close_pct"] = None
        item["ref_only"] = bool(bt != "main")
        zt_map[item["ts_code"]] = item

    # Enrich ZT rows with latest ZT seal/reason details
    zt_codes = list(zt_map.keys())
    if zt_codes:
        c_ph = ",".join("?" for _ in zt_codes)
        for lr in conn.execute(
            f"""
            SELECT ts_code, trade_date, reason, kpl_theme, pct_chg,
                   seal_amount, lu_limit_order, turnover_amount, board_turnover_amount,
                   post_seal_turnover_amount, seal_retain_ratio, free_float,
                   open_times, first_seal_time, seal_style
            FROM limit_up_records
            WHERE trade_date IN ({d_ph}) AND ts_code IN ({c_ph})
            ORDER BY trade_date DESC
            """,
            [*zt_dates, *zt_codes],
        ).fetchall():
            ent = zt_map.get(lr["ts_code"])
            if ent and not ent.get("_zt_detail_loaded"):
                ent["_zt_detail_loaded"] = True
                ent["reason"] = lr["reason"] or lr["kpl_theme"] or ""
                tags = [
                    t
                    for t in extract_reason_themes(lr["reason"] or "") + split_concept_text(lr["kpl_theme"] or "")
                    if not is_noise_concept(t)
                ]
                ent["concepts"] = list(dict.fromkeys(tags))[:3]
                ent["zt_seal_amount"] = lr["seal_amount"]
                ent["zt_lu_limit_order"] = lr["lu_limit_order"]
                ent["zt_turnover_amount"] = lr["turnover_amount"]
                ent["zt_board_turnover_amount"] = lr["board_turnover_amount"]
                ent["zt_post_seal_turnover_amount"] = lr["post_seal_turnover_amount"]
                ent["zt_free_float"] = lr["free_float"]
                ent["zt_open_times"] = lr["open_times"]
                ent["zt_first_seal_hhmm"] = (lr["first_seal_time"] or "").split(" ")[-1][:5]
                ent["zt_seal_style"] = lr["seal_style"] or ""
                ent["trigger_close_pct"] = round(float(lr["pct_chg"]), 2) if lr["pct_chg"] is not None else None

    # Precompute 3-day industry strong-pulse counts (strictly <= target_date)
    d3 = zt_dates[-3:] if len(zt_dates) >= 3 else list(zt_dates)
    d3_ph = ",".join("?" for _ in d3)
    sector_pulse_events: Dict[str, set] = defaultdict(set)
    for r in conn.execute(
        f"""
        SELECT r.ts_code, r.trade_date, COALESCE(NULLIF(r.industry, ''), sb.industry, '') AS ind
        FROM limit_up_records r
        LEFT JOIN stock_basic sb ON r.ts_code = sb.ts_code
        WHERE r.trade_date IN ({d3_ph}) AND r.is_st = 0
        """,
        d3,
    ).fetchall():
        if r["ind"]:
            sector_pulse_events[r["ind"]].add((r["ts_code"], r["trade_date"]))

    m10_mult = 1.0 + float(surge_10cm_min_pct) / 100.0
    m20_mult = 1.0 + float(surge_20cm_min_pct) / 100.0
    for r in conn.execute(
        f"""
        SELECT d.ts_code, d.trade_date, sb.industry AS ind
        FROM daily_bars d
        JOIN stock_basic sb ON d.ts_code = sb.ts_code
        WHERE d.trade_date IN ({d3_ph})
          AND sb.is_st = 0
          AND d.pre_close > 0
          AND (
            (sb.board = 'main' AND d.high >= d.pre_close * ?)
            OR (sb.board IN ('chinext', 'star') AND d.high >= d.pre_close * ?)
          )
        """,
        [*d3, m10_mult, m20_mult],
    ).fetchall():
        if r["ind"]:
            sector_pulse_events[r["ind"]].add((r["ts_code"], r["trade_date"]))

    sector_surge_3d_map = {ind: len(ev) for ind, ev in sector_pulse_events.items()}

    # Add non-ZT `broken` and `surge` candidates from strictly prior dates in the window
    prev_dates = [d for d in zt_dates if d < target_date]
    if include_surge_broken and prev_dates:
        p_ph = ",".join("?" for _ in prev_dates)
        zb_pairs: Dict[Tuple[str, str], dict] = {}
        for r in conn.execute(
            f"""
            SELECT b.ts_code, b.trade_date, b.pct_chg, b.open_times, b.first_seal_time,
                   COALESCE(NULLIF(b.name, ''), sb.name, b.ts_code) AS name,
                   COALESCE(NULLIF(b.industry, ''), sb.industry, '') AS industry,
                   COALESCE(NULLIF(b.board_type, ''), sb.board, 'main') AS board_type,
                   COALESCE(b.circ_mv, sb.circ_mv) AS circ_mv,
                   sb.is_st AS sb_is_st,
                   sb.concepts AS sb_concepts
            FROM broken_board_records b
            LEFT JOIN stock_basic sb ON b.ts_code = sb.ts_code
            WHERE b.trade_date IN ({p_ph})
            """,
            prev_dates,
        ).fetchall():
            if exclude_st and (int(r["sb_is_st"] or 0) == 1 or "ST" in str(r["name"] or "").upper()):
                continue
            bt = str(r["board_type"] or "main")
            if bt == "bse" or (exclude_star_bse and bt == "star"):
                continue
            zb_pairs[(r["ts_code"], r["trade_date"])] = dict(r)

        # Query strong intraday surges in daily_bars (10cm >=9% OR 20cm >=17%) + all broken_board bars
        st_sb_clause = "AND sb.is_st = 0" if exclude_st else ""
        allowed_boards_sql = "('main', 'chinext')" if exclude_star_bse else "('main', 'chinext', 'star')"
        pulse_by_code: Dict[str, Dict[str, Any]] = {}
        for r in conn.execute(
            f"""
            SELECT d.ts_code, d.trade_date, d.high, d.close, d.pre_close, d.pct_chg,
                   sb.name, sb.industry, sb.board AS board_type, sb.circ_mv, sb.concepts
            FROM daily_bars d
            JOIN stock_basic sb ON d.ts_code = sb.ts_code
            WHERE d.trade_date IN ({p_ph})
              {st_sb_clause}
              AND sb.board IN {allowed_boards_sql}
              AND d.pre_close > 0
              AND (
                (sb.board = 'main' AND d.high >= d.pre_close * ?)
                OR (sb.board IN ('chinext', 'star') AND d.high >= d.pre_close * ?)
              )
            ORDER BY d.trade_date DESC
            """,
            [*prev_dates, m10_mult, m20_mult],
        ).fetchall():
            tc = r["ts_code"]
            if tc in zt_map or tc in pulse_by_code:
                continue
            td = r["trade_date"]
            bt = str(r["board_type"] or "main")
            hi_pct = round((float(r["high"]) / float(r["pre_close"]) - 1.0) * 100.0, 2)
            cl_pct = round(float(r["pct_chg"]), 2) if r["pct_chg"] is not None else round((float(r["close"]) / float(r["pre_close"]) - 1.0) * 100.0, 2)
            zb_row = zb_pairs.get((tc, td))
            ttype = "broken" if zb_row else "surge"
            pulse_by_code[tc] = {
                "ts_code": tc,
                "last_zt_date": td,
                "zt_cnt": 0,
                "max_lb": 0,
                "name": r["name"] or tc,
                "industry": r["industry"] or "",
                "board_type": bt,
                "circ_mv": r["circ_mv"],
                "trigger_type": ttype,
                "trigger_label": _trigger_display_label(ttype, bt, hi_pct),
                "trigger_high_pct": hi_pct,
                "trigger_close_pct": cl_pct,
                "ref_only": bool(bt != "main"),
                "zt_open_times": int(zb_row.get("open_times") or 1) if zb_row else 0,
                "zt_first_seal_hhmm": ((zb_row.get("first_seal_time") or "").split(" ")[-1][:5]) if zb_row else "",
                "zt_seal_style": "broken" if zb_row else "surge",
                "_raw_concepts": r["concepts"] or "",
            }

        # Also ensure any broken_board record whose bar was slightly below threshold (e.g. rounding) is included
        for (tc, td), zb_row in sorted(zb_pairs.items(), key=lambda kv: kv[0][1], reverse=True):
            if tc in zt_map:
                continue
            existing = pulse_by_code.get(tc)
            if existing and existing["last_zt_date"] >= td:
                continue
            bt = str(zb_row.get("board_type") or "main")
            cl_pct = round(float(zb_row["pct_chg"]), 2) if zb_row.get("pct_chg") is not None else None
            hi_est = 20.0 if bt in ("chinext", "star") else 10.0
            pulse_by_code[tc] = {
                "ts_code": tc,
                "last_zt_date": td,
                "zt_cnt": 0,
                "max_lb": 0,
                "name": zb_row.get("name") or tc,
                "industry": zb_row.get("industry") or "",
                "board_type": bt,
                "circ_mv": zb_row.get("circ_mv"),
                "trigger_type": "broken",
                "trigger_label": _trigger_display_label("broken", bt, hi_est),
                "trigger_high_pct": hi_est,
                "trigger_close_pct": cl_pct,
                "ref_only": bool(bt != "main"),
                "zt_open_times": int(zb_row.get("open_times") or 1),
                "zt_first_seal_hhmm": (zb_row.get("first_seal_time") or "").split(" ")[-1][:5],
                "zt_seal_style": "broken",
                "_raw_concepts": zb_row.get("sb_concepts") or "",
            }

        # Hydrate concepts & reason for non-ZT candidates from stock_concept_index / stock_basic
        extra_codes = list(pulse_by_code.keys())
        if extra_codes:
            e_ph = ",".join("?" for _ in extra_codes)
            concept_map: Dict[str, List[str]] = defaultdict(list)
            for cr in conn.execute(
                f"SELECT ts_code, concept_name FROM stock_concept_index WHERE ts_code IN ({e_ph})",
                extra_codes,
            ).fetchall():
                cname = str(cr["concept_name"] or "").strip()
                if cname and not is_noise_concept(cname) and cname not in concept_map[cr["ts_code"]]:
                    concept_map[cr["ts_code"]].append(cname)

            for tc, ent in pulse_by_code.items():
                tags = list(concept_map.get(tc, []))
                if not tags and ent.get("_raw_concepts"):
                    tags = [t for t in split_concept_text(ent["_raw_concepts"]) if not is_noise_concept(t)]
                ent["concepts"] = list(dict.fromkeys(tags))[:3]
                hi_s = f"冲+{ent['trigger_high_pct']:.1f}%" if ent.get("trigger_high_pct") is not None else ""
                cl_s = f"/收{ent['trigger_close_pct']:+.1f}%" if ent.get("trigger_close_pct") is not None else ""
                tag_s = "+".join(ent["concepts"][:2]) if ent["concepts"] else (ent.get("industry") or "")
                prefix = "炸板" if ent["trigger_type"] == "broken" else "试盘"
                ent["reason"] = f"[{prefix}{hi_s}{cl_s}] {tag_s}".strip()
                ent.pop("_raw_concepts", None)
                zt_map[tc] = ent

    # Attach 3-day sector surge resonance count to every candidate
    for ent in zt_map.values():
        ind = str(ent.get("industry") or "")
        ent["sector_surge_3d"] = int(sector_surge_3d_map.get(ind, 0)) if ind else 0

    return zt_map, sector_surge_3d_map


def detect_sector_ignition_signals(
    conn: sqlite3.Connection,
    target_date: str,
    matches: List[Dict[str, Any]],
    top3_industries: Optional[set] = None,
    days: int = 3,
    limit: int = 8,
) -> List[Dict[str, Any]]:
    """
    V3.3 Sector Pre-Ignition / Stealth Accumulation Radar (strictly <= target_date).
    Detects industries where multiple stocks have quietly pulsed (10cm >=9% / 20cm >=17% / broken / ZT)
    over the past 3 trading days and are now forming shrinking pullbacks (Special / Normal).
    Highlights BOTH:
      - `ignition` (🌱 启动前兆): NOT yet a Top-3 ZT consensus theme, but >=2-3 pulse stocks + pullback staging
      - `mainline` (🔥 主线蓄势): Active Top-3 mainstream theme with pullback candidates
    """
    d_rows = conn.execute(
        "SELECT cal_date FROM trade_calendar WHERE is_open = 1 AND cal_date <= ? ORDER BY cal_date DESC LIMIT ?",
        (target_date, max(2, days)),
    ).fetchall()
    d_win = [r[0] for r in d_rows]
    if not d_win:
        return []
    ph = ",".join("?" for _ in d_win)

    ind_zt: Dict[str, set] = defaultdict(set)
    ind_broken: Dict[str, set] = defaultdict(set)
    ind_surge10: Dict[str, set] = defaultdict(set)
    ind_pioneer20: Dict[str, set] = defaultdict(set)
    sample_names: Dict[str, Dict[str, str]] = defaultdict(dict)

    for r in conn.execute(
        f"""
        SELECT r.ts_code, COALESCE(NULLIF(r.name, ''), sb.name, r.ts_code) AS name,
               COALESCE(NULLIF(r.industry, ''), sb.industry, '') AS ind,
               COALESCE(NULLIF(r.board_type, ''), sb.board, 'main') AS bt
        FROM limit_up_records r
        LEFT JOIN stock_basic sb ON r.ts_code = sb.ts_code
        WHERE r.trade_date IN ({ph}) AND r.is_st = 0
        """,
        d_win,
    ).fetchall():
        ind = str(r["ind"] or "").strip()
        if not ind:
            continue
        ind_zt[ind].add(r["ts_code"])
        if r["bt"] in ("chinext", "star"):
            ind_pioneer20[ind].add(r["ts_code"])
        sample_names[ind][r["ts_code"]] = r["name"]

    for r in conn.execute(
        f"""
        SELECT b.ts_code, COALESCE(NULLIF(b.name, ''), sb.name, b.ts_code) AS name,
               COALESCE(NULLIF(b.industry, ''), sb.industry, '') AS ind,
               COALESCE(NULLIF(b.board_type, ''), sb.board, 'main') AS bt
        FROM broken_board_records b
        LEFT JOIN stock_basic sb ON b.ts_code = sb.ts_code
        WHERE b.trade_date IN ({ph}) AND COALESCE(sb.is_st, 0) = 0
        """,
        d_win,
    ).fetchall():
        ind = str(r["ind"] or "").strip()
        if not ind:
            continue
        if r["ts_code"] not in ind_zt[ind]:
            ind_broken[ind].add(r["ts_code"])
        if r["bt"] in ("chinext", "star"):
            ind_pioneer20[ind].add(r["ts_code"])
        sample_names[ind][r["ts_code"]] = r["name"]

    for r in conn.execute(
        f"""
        SELECT d.ts_code, sb.name, sb.industry AS ind, sb.board AS bt
        FROM daily_bars d
        JOIN stock_basic sb ON d.ts_code = sb.ts_code
        WHERE d.trade_date IN ({ph})
          AND sb.is_st = 0
          AND d.pre_close > 0
          AND (
            (sb.board = 'main' AND d.high >= d.pre_close * 1.09)
            OR (sb.board IN ('chinext', 'star') AND d.high >= d.pre_close * 1.17)
          )
        """,
        d_win,
    ).fetchall():
        ind = str(r["ind"] or "").strip()
        if not ind:
            continue
        tc = r["ts_code"]
        if r["bt"] in ("chinext", "star"):
            ind_pioneer20[ind].add(tc)
        elif tc not in ind_zt[ind] and tc not in ind_broken[ind]:
            ind_surge10[ind].add(tc)
        sample_names[ind][tc] = r["name"]

    matches_by_ind: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for m in matches or []:
        ind = str(m.get("industry") or "").strip()
        if ind:
            matches_by_ind[ind].append(m)

    top3 = top3_industries or set()
    all_inds = set(ind_zt.keys()) | set(ind_broken.keys()) | set(ind_surge10.keys()) | set(ind_pioneer20.keys()) | set(matches_by_ind.keys())

    out: List[Dict[str, Any]] = []
    for ind in all_inds:
        zt_n = len(ind_zt[ind])
        brk_n = len(ind_broken[ind])
        s10_n = len(ind_surge10[ind])
        p20_n = len(ind_pioneer20[ind])
        all_pulse = ind_zt[ind] | ind_broken[ind] | ind_surge10[ind] | ind_pioneer20[ind]
        pulse_total = len(all_pulse)
        m_list = matches_by_ind.get(ind, [])
        m_10cm = [x for x in m_list if not x.get("ref_only")]
        m_20cm = [x for x in m_list if x.get("ref_only")]
        m_non_zt = [x for x in m_list if x.get("trigger_type") in ("surge", "broken")]

        # Must have meaningful pulse clustering AND/OR pullback staging
        if pulse_total < 3 and len(m_list) < 2:
            continue
        if len(m_list) == 0 and (s10_n + brk_n + p20_n) < 3:
            continue

        is_top3 = ind in top3
        # Pre-ignition: NOT already top3 climax, has stealth pulses (surge10/broken/20cm pioneer) + pullback staging
        is_ignition = bool((not is_top3) and (s10_n + brk_n + p20_n >= 2) and (len(m_list) >= 1 or pulse_total >= 4))
        stage = "ignition" if is_ignition else ("mainline" if is_top3 else "warming")
        stage_label = "🌱 启动前兆" if stage == "ignition" else ("🔥 主线蓄势" if stage == "mainline" else "👀 异动升温")

        # Ignition strength score: favors stealth non-ZT pulses + 20cm pioneers + 10cm buyable pullbacks
        ig_score = round(
            s10_n * 3.0 + brk_n * 2.0 + p20_n * 2.5 + zt_n * 1.5 + len(m_10cm) * 4.0 + len(m_non_zt) * 2.5 + (4.0 if stage == "ignition" else 0.0),
            1,
        )

        # Pick notable pioneers (20cm / surge10 / ZT)
        pioneer_tags = []
        for tc in list(ind_pioneer20[ind])[:2]:
            pioneer_tags.append(f"{sample_names[ind].get(tc, tc)}(20cm)")
        for tc in list(ind_surge10[ind])[:2]:
            pioneer_tags.append(f"{sample_names[ind].get(tc, tc)}(冲9%)")
        for tc in list(ind_zt[ind])[:2]:
            if len(pioneer_tags) < 4:
                pioneer_tags.append(f"{sample_names[ind].get(tc, tc)}(板)")

        out.append(
            {
                "industry": ind,
                "stage": stage,
                "stage_label": stage_label,
                "ignition_score": ig_score,
                "pulse_total_3d": pulse_total,
                "zt_cnt_3d": zt_n,
                "surge10_cnt_3d": s10_n,
                "broken_cnt_3d": brk_n,
                "pioneer_20cm_cnt_3d": p20_n,
                "match_total": len(m_list),
                "match_10cm_cnt": len(m_10cm),
                "match_20cm_ref_cnt": len(m_20cm),
                "match_non_zt_cnt": len(m_non_zt),
                "match_codes": [x["ts_code"] for x in m_list[:6]],
                "match_names": [x.get("name", x["ts_code"]) for x in m_list[:6]],
                "pioneers": pioneer_tags[:4],
            }
        )

    out.sort(key=lambda x: (0 if x["stage"] == "ignition" else (1 if x["stage"] == "mainline" else 2), -x["ignition_score"], -x["match_10cm_cnt"]))
    return out[:limit]
