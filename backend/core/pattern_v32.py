"""AlphaReview V3.2–V3.4.5 Pattern Enhancements (strictly zero-look-ahead <= target_date):

1. V3.4.5 Short-Term Pulse-Wave & 60-Day Position Factor (`compute_wave_position_batch`):
   - Measures short-term attack pulse waves in the past 30 trading days strictly <= target_date:
     contiguous limit-up / broken-board days merge into one attack wave; >=1 non-attack adjustment
     day before a new limit-up/broken-board starts the next wave; a >=25% drawdown from the prior
     cycle peak resets the wave count (old cycle cleared).
   - Calibrated over 2026 full-year 237 trading days (21,032 Special+Normal 10cm>=30亿 signals):
     * Wave 1 low (<45%): +3 (首波低位)
     * Wave 2 higher-high (<60%): -1 (二波突破) vs non-breakout box: -4 (二波箱体, -1.29% worse T+5)
     * Wave 3+ repeat-pulse: -9 + hard S-grade lock (三波频冲 / 三波高位)
     * Doubled >=100% distribution zone: -12 + hard S-grade lock (翻倍高位)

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

# Lightweight in-memory TTL cache for live Tencent 1-min microstructure & 09:30 auction fetches (60s)
_LIVE_MICRO_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
_LIVE_MICRO_TTL_SEC = 60.0
_LIVE_AUCTION_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
_LIVE_AUCTION_TTL_SEC = 60.0


def _count_pulse_waves_30d(
    ev_map: Dict[int, str],
    bars_by_didx: Dict[int, Dict[str, Any]],
    pulse_start_idx: int,
    cur_i: int,
    reset_drop_pct: float = 0.0,
) -> Dict[str, Any]:
    """
    V3.5 strictly zero-look-ahead (`<= cur_i`) short-term pulse-wave analyzer (30 trading days).
    Upgraded per 2025H2–2026H2 32,749-signal empirical audit:
      - NO drawdown reset (`W30_D0`): previously resetting after >=25% crash washed A-kill dead-cat bounces
        back into Wave 1 (8.8% big-loss vs 3.8% native Wave 1, -1.10% worse at T+5 across all 3 half-years!).
      - Instead, tracks `crash_rebound = True` separately as a warning flag!
      - Identifies Wave 2 attack sequence (`✨炸调板洗盘`: OOS-verified in 25H2+26H1+26H2!)
        and `wave2_multi_day` (Wave 2 >=2 contiguous attack days -> +4.0% higher big-loss, FM t=-6.04).
    """
    evs = sorted(i for i in ev_map.keys() if pulse_start_idx <= i <= cur_i)
    if not evs:
        return {
            "waves": 1,
            "raw_waves": 0,
            "is_higher_high": False,
            "reset_happened": False,
            "crash_rebound": False,
            "wave2_seq_tag": "",
            "wave2_multi_day": False,
        }

    raw_waves: List[List[int]] = [[evs[0]]]
    for x in evs[1:]:
        if x - raw_waves[-1][-1] >= 2:
            raw_waves.append([x])
        else:
            raw_waves[-1].append(x)

    # Detect >=25% crash between prior wave peak and subsequent wave WITHOUT resetting wave count
    crash_rebound = False
    for idx_w in range(1, len(raw_waves)):
        prev_start = raw_waves[0][0]
        prev_end = raw_waves[idx_w - 1][-1]
        cur_start = raw_waves[idx_w][0]
        peak_hi = 0.0
        for d in range(prev_start, cur_start):
            b = bars_by_didx.get(d)
            if b:
                hi = float(b.get("high") or b.get("close") or 0.0)
                if hi > peak_hi:
                    peak_hi = hi
        trough_lo = 1e9
        for d in range(prev_end + 1, cur_start + 1):
            b = bars_by_didx.get(d)
            if b:
                lo = float(b.get("low") or b.get("close") or 0.0)
                if 0 < lo < trough_lo:
                    trough_lo = lo
        if peak_hi > 0 and trough_lo < 1e8 and (1.0 - trough_lo / peak_hi) * 100.0 >= 25.0:
            crash_rebound = True
            break

    wave_highs: List[float] = []
    for w in raw_waves:
        hi = 0.0
        for d in w:
            b = bars_by_didx.get(d)
            if b:
                h = float(b.get("high") or b.get("close") or 0.0)
                if h > hi:
                    hi = h
        wave_highs.append(hi)

    is_higher_high = bool(len(wave_highs) >= 2 and wave_highs[-1] > wave_highs[-2] * 1.005)

    wave2_seq_tag = ""
    wave2_multi_day = False
    if len(raw_waves) == 2:
        w1, w2 = raw_waves[0], raw_waves[1]
        w1_types = {ev_map.get(d, "") for d in w1}
        w2_types = {ev_map.get(d, "") for d in w2}
        w1_broken_only = ("broken" in w1_types and "zt" not in w1_types)
        w2_has_zt = ("zt" in w2_types)
        wave2_multi_day = len(w2) >= 2
        if w1_broken_only and w2_has_zt and not wave2_multi_day:
            wave2_seq_tag = "✨炸调板洗盘"
        elif wave2_multi_day:
            wave2_seq_tag = "⚠️连攻二波"

    return {
        "waves": max(1, len(raw_waves)),
        "raw_waves": len(raw_waves),
        "is_higher_high": is_higher_high,
        "reset_happened": False,
        "crash_rebound": crash_rebound,
        "wave2_seq_tag": wave2_seq_tag,
        "wave2_multi_day": wave2_multi_day,
    }


def compute_wave_position_batch(
    conn: sqlite3.Connection,
    codes: List[str],
    target_date: str,
    last_zt_map: Optional[Dict[str, str]] = None,
    live_quote_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    V3.5 Orthogonal 3-Factor Wave–Turnover–Position Engine (strictly zero-look-ahead <= target_date,
    calibrated across 2025H2 / 2026H1 / 2026H2 32,749 core + 98,568 broad PIT signals):
      1. No-reset 30d attack pulse wave (`W30_D0`) + separate `crash_rebound` (>=25% crash) flag
      2. 20d cumulative free-float turnover `trf_20d` (THE #1 cross-period alpha & risk driver:
         <150% locked healthy / 200-349% warn / >=350% chip exhaustion -> S-lock!)
      3. Ex-dividend-safe 60d runup tail-risk shield (70-99% warn / >=100% S-lock!)
    """
    clean = sorted({c for c in codes if c})
    if not clean:
        return {}

    d_rows = conn.execute(
        """
        SELECT cal_date FROM trade_calendar
        WHERE is_open = 1 AND cal_date <= ?
        ORDER BY cal_date DESC LIMIT 62
        """,
        (target_date,),
    ).fetchall()
    if d_rows:
        cal_asc = [str(r["cal_date"]) for r in reversed(d_rows)]
    else:
        b_rows = conn.execute(
            """
            SELECT DISTINCT trade_date FROM daily_bars
            WHERE trade_date <= ?
            ORDER BY trade_date DESC LIMIT 62
            """,
            (target_date,),
        ).fetchall()
        cal_asc = [str(r[0]) for r in reversed(b_rows)]

    if not cal_asc or cal_asc[-1] < target_date:
        cal_asc.append(target_date)
    d2i = {d: i for i, d in enumerate(cal_asc)}
    cur_i = d2i[target_date]
    min_date = cal_asc[0]
    pulse_start_idx = max(0, cur_i - 30)
    pulse_min_date = cal_asc[pulse_start_idx]
    trf20_start_idx = max(0, cur_i - 19)
    trf20_min_date = cal_asc[trf20_start_idx]

    c_ph = ",".join("?" for _ in clean)
    by_code: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    bars_by_code_idx: Dict[str, Dict[int, Dict[str, Any]]] = defaultdict(dict)
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date, open, high, low, close, pre_close, pct_chg
        FROM daily_bars
        WHERE trade_date >= ? AND trade_date <= ? AND ts_code IN ({c_ph})
        ORDER BY ts_code, trade_date ASC
        """,
        [min_date, target_date, *clean],
    ).fetchall():
        d = dict(r)
        tc = d["ts_code"]
        by_code[tc].append(d)
        di = d2i.get(str(d["trade_date"]))
        if di is not None:
            bars_by_code_idx[tc][di] = d

    # Batch-load 20-day free-float turnover `turnover_rate_f` (fallback `turnover_rate`) strictly <= target_date
    trf_20d_map: Dict[str, float] = defaultdict(float)
    trf_has_today: set = set()
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date, COALESCE(turnover_rate_f, turnover_rate, 0) AS trf
        FROM daily_basic_ext
        WHERE trade_date >= ? AND trade_date <= ? AND ts_code IN ({c_ph})
        """,
        [trf20_min_date, target_date, *clean],
    ).fetchall():
        tc = r["ts_code"]
        trf_20d_map[tc] += float(r["trf"] or 0.0)
        if r["trade_date"] == target_date:
            trf_has_today.add(tc)

    # Batch-load 30-day ZT & Broken-board attack events strictly <= target_date
    ev_by_code: Dict[str, Dict[int, str]] = defaultdict(dict)
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date
        FROM limit_up_records
        WHERE trade_date >= ? AND trade_date <= ? AND is_st = 0 AND ts_code IN ({c_ph})
        """,
        [pulse_min_date, target_date, *clean],
    ).fetchall():
        di = d2i.get(str(r["trade_date"]))
        if di is not None:
            ev_by_code[r["ts_code"]][di] = "zt"
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date
        FROM broken_board_records
        WHERE trade_date >= ? AND trade_date <= ? AND ts_code IN ({c_ph})
        """,
        [pulse_min_date, target_date, *clean],
    ).fetchall():
        di = d2i.get(str(r["trade_date"]))
        if di is not None and di not in ev_by_code[r["ts_code"]]:
            ev_by_code[r["ts_code"]][di] = "broken"

    # Overlay today's live candle & turnover if live
    if live_quote_map:
        for tc, q in live_quote_map.items():
            if tc not in by_code and tc not in clean:
                continue
            price = float(q.get("price") or 0.0)
            if price <= 0:
                continue
            hi = float(q.get("high") or price)
            lo = float(q.get("low") or price)
            pc = float(q.get("pre_close") or price)
            live_b = {
                "ts_code": tc,
                "trade_date": target_date,
                "open": float(q.get("open") or price),
                "high": hi,
                "low": lo,
                "close": price,
                "pre_close": pc,
                "pct_chg": float(q.get("pct_chg") or 0.0),
            }
            bl = by_code[tc]
            if bl and bl[-1]["trade_date"] == target_date:
                bl[-1] = live_b
            else:
                bl.append(live_b)
            bars_by_code_idx[tc][cur_i] = live_b
            if tc not in trf_has_today and q.get("turnover_rate"):
                trf_20d_map[tc] += float(q.get("turnover_rate") or 0.0)
            if cur_i not in ev_by_code[tc]:
                is_20 = tc.startswith(("300", "301", "688"))
                if q.get("is_limit_up"):
                    ev_by_code[tc][cur_i] = "zt"
                elif pc > 0 and hi >= pc * (1.195 if is_20 else 1.095):
                    ev_by_code[tc][cur_i] = "broken"

    out: Dict[str, Dict[str, Any]] = {}
    for tc in clean:
        bl = by_code.get(tc) or []
        if len(bl) < 5:
            out[tc] = {
                "wave_num": 1,
                "runup_60d": 0.0,
                "trf_20d": 0.0,
                "crash_rebound": False,
                "wave2_seq_tag": "",
                "wave_tag": "原生首波锁筹",
                "wave_level": "good",
                "high_risk_pos": False,
                "wave_delta": 0.0,
                "wave_higher_high": False,
                "wave_reset": False,
            }
            continue

        # Ex-dividend-safe 60-day cumulative runup strictly <= target_date
        w60 = bl[-61:]
        adj_idx = 1.0
        idx_series: List[float] = []
        low_series: List[float] = []
        for b in w60:
            pct = float(b.get("pct_chg") or 0.0)
            c_b = float(b.get("close") or 0.0)
            l_b = float(b.get("low") or c_b or 0.0)
            adj_idx *= (1.0 + pct / 100.0)
            idx_series.append(adj_idx)
            lo_ratio = (l_b / c_b) if (c_b > 0 and l_b > 0) else 1.0
            low_series.append(adj_idx * lo_ratio)
        lo60_idx = min(low_series) if low_series else 1.0
        runup60 = round((idx_series[-1] / lo60_idx - 1.0) * 100.0, 1) if lo60_idx > 0 else 0.0

        trf20 = round(float(trf_20d_map.get(tc, 0.0)), 1)
        pw = _count_pulse_waves_30d(ev_by_code[tc], bars_by_code_idx[tc], pulse_start_idx, cur_i, reset_drop_pct=0.0)
        wave_num = int(pw["waves"])
        is_higher_high = bool(pw["is_higher_high"])
        crash_rebound = bool(pw["crash_rebound"])
        wave2_seq_tag = str(pw["wave2_seq_tag"] or "")
        wave2_multi_day = bool(pw["wave2_multi_day"])

        # V3.5 Orthogonal 3-Factor Scoring (no HH/Box overfit, no 25% false reset!)
        delta = 0.0
        high_risk_pos = False

        if trf20 >= 350.0:
            delta -= 10.0
            high_risk_pos = True
        elif trf20 >= 200.0:
            delta -= 4.0

        if runup60 >= 100.0:
            delta -= 10.0
            high_risk_pos = True
        elif runup60 >= 70.0:
            delta -= 4.0

        if crash_rebound:
            delta -= 5.0
        elif wave_num <= 1 and trf20 < 150.0 and runup60 < 45.0:
            delta += 3.0
        elif wave_num >= 3:
            if trf20 >= 200.0:
                delta -= 8.0
                high_risk_pos = True
            else:
                delta -= 4.0
        elif wave_num == 2:
            if wave2_seq_tag == "✨炸调板洗盘":
                delta += 2.0
            elif wave2_multi_day:
                delta -= 3.0

        if runup60 >= 100.0:
            wave_tag, wave_level = "翻倍高位", "danger"
        elif trf20 >= 350.0:
            wave_tag, wave_level = f"筹码耗竭({trf20:.0f}%)", "danger"
        elif wave_num >= 3 and trf20 >= 200.0:
            wave_tag, wave_level = "爆量三波", "danger"
        elif crash_rebound:
            wave_tag, wave_level = "深跌反抽", "warn"
        elif runup60 >= 70.0:
            wave_tag, wave_level = "中高位", "warn"
        elif trf20 >= 200.0:
            wave_tag, wave_level = f"高换手({trf20:.0f}%)", "warn"
        elif wave_num >= 3:
            wave_tag, wave_level = "三波锁筹", "warn"
        elif wave_num == 2:
            wave_tag = wave2_seq_tag if wave2_seq_tag else "健康二波"
            wave_level = "warn" if wave2_multi_day else "neutral"
        elif trf20 < 150.0 and runup60 < 45.0:
            wave_tag, wave_level = "原生首波锁筹", "good"
        else:
            wave_tag, wave_level = "首波温和", "neutral"

        out[tc] = {
            "wave_num": wave_num,
            "runup_60d": runup60,
            "trf_20d": trf20,
            "crash_rebound": crash_rebound,
            "wave2_seq_tag": wave2_seq_tag,
            "wave_tag": wave_tag,
            "wave_level": wave_level,
            "high_risk_pos": high_risk_pos,
            "wave_delta": round(delta, 1),
            "wave_higher_high": is_higher_high,
            "wave_reset": False,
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
    V3.5 Pruned 3-Tier Price × PIT Circulating Market Cap Matrix
    (calibrated on 2025H2–2026H2 clean PIT daily_basic_ext, half the rules, 3/3 monotonic OOS):
      - Special (GOOD - AVOID = +0.23%, 3/3 strictly monotonic):
          AVOID (-6, blkS): 100–200亿 (-0.17% 3/3 neg), >=200亿 non-ZT, >=200亿 & <10元, >=50元 & <50亿
          GOOD  (+7):       5–10元 & 30–100亿, >=50元 & >=200亿 ZT (+0.28% / T+3 +0.89%), 20–30元 & 30–50亿
          Pruned OOS failures: 3–5×30–50, 30–50×50–100/200, jagged 40–50 sub-split, harsh <2元 -8 block.
      - Normal (GOOD - AVOID = +0.36%, T+3 spread +0.64%):
          AVOID (blkS):     <3元 (-16, 3/3 neg), 50–100亿 & >=30元 (-10, 3/3 neg -0.38%),
                            50–100亿 & <20元 (-6, fixes V3.4 inversion), 100–200亿 & 5–10元 (-5)
          GOOD  (+10):      >=200亿 & >=3元 (excl. 10–20元), 100–200亿 & 10–50元
          Pruned OOS failures: 100–200×>=50元 (-0.56% in 25H2), 30–100×20–30元 (-0.04%).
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
        if 100.0 <= mv < 200.0:
            return {"price_cap_delta": -6.0, "price_cap_tag": "⚠️百亿Special洼地", "price_cap_level": "danger", "price_cap_block_s": True}
        if mv >= 200.0 and trigger_type != "zt":
            return {"price_cap_delta": -6.0, "price_cap_tag": "⚠️大盘非板试盘", "price_cap_level": "danger", "price_cap_block_s": True}
        if mv >= 200.0 and p < 10.0:
            return {"price_cap_delta": -6.0, "price_cap_tag": "⚠️大盘低价弱区", "price_cap_level": "danger", "price_cap_block_s": True}
        if p >= 50.0 and mv < 50.0:
            return {"price_cap_delta": -6.0, "price_cap_tag": "⚠️小盘超高价弱区", "price_cap_level": "danger", "price_cap_block_s": True}
        if p >= 50.0 and mv >= 200.0 and trigger_type == "zt":
            return {"price_cap_delta": 7.0, "price_cap_tag": "🚀大盘高价真板星", "price_cap_level": "good", "price_cap_block_s": False}
        if 5.0 <= p < 10.0 and 30.0 <= mv < 100.0:
            return {"price_cap_delta": 7.0, "price_cap_tag": "🎯轻盘低价稳星", "price_cap_level": "good", "price_cap_block_s": False}
        if 20.0 <= p < 30.0 and 30.0 <= mv < 50.0:
            return {"price_cap_delta": 5.0, "price_cap_tag": "🎯轻盘中价星", "price_cap_level": "good", "price_cap_block_s": False}
        if p < 2.0:
            return {"price_cap_delta": -2.0, "price_cap_tag": "低价<2元提醒", "price_cap_level": "warn", "price_cap_block_s": False}
        return {"price_cap_delta": 0.0, "price_cap_tag": "常规区间", "price_cap_level": "neutral", "price_cap_block_s": False}

    # Normal strategy (V3.5 Pruned 3-Tier Matrix)
    if p < 3.0:
        return {"price_cap_delta": -16.0, "price_cap_tag": "❌<3元禁碰", "price_cap_level": "danger", "price_cap_block_s": True}
    if 50.0 <= mv < 100.0 and p >= 30.0:
        return {"price_cap_delta": -10.0, "price_cap_tag": "⚠️中盘高价巨坑", "price_cap_level": "danger", "price_cap_block_s": True}
    if 50.0 <= mv < 100.0 and p < 20.0:
        return {"price_cap_delta": -6.0, "price_cap_tag": "⚠️50-100亿低价弱区", "price_cap_level": "warn", "price_cap_block_s": True}
    if 100.0 <= mv < 200.0 and 5.0 <= p < 10.0:
        return {"price_cap_delta": -5.0, "price_cap_tag": "⚠️百亿5-10元弱区", "price_cap_level": "warn", "price_cap_block_s": True}
    if mv >= 200.0 and not (10.0 <= p < 20.0):
        lbl = "🏛️200亿+核心中军" if (5.0 <= p < 10.0 or 30.0 <= p < 50.0) else "🏛️200亿+大中军"
        return {"price_cap_delta": 10.0, "price_cap_tag": lbl, "price_cap_level": "good", "price_cap_block_s": False}
    if 100.0 <= mv < 200.0 and 10.0 <= p < 50.0:
        lbl = "🏛️百亿20-50元中军" if p >= 20.0 else "🏛️百亿10-20元中军"
        return {"price_cap_delta": 10.0, "price_cap_tag": lbl, "price_cap_level": "good", "price_cap_block_s": False}
    return {"price_cap_delta": 0.0, "price_cap_tag": "常规区间", "price_cap_level": "neutral", "price_cap_block_s": False}


def compute_burst_tag_v34(
    strategy: str,
    *,
    board_type: str,
    ref_only: bool,
    pattern_grade: str,
    trigger_type: str,
    max_lb: int,
    circ_mv: float,
    zt_quality_tag: str,
    theme_resonance: bool,
    wave_tag: str,
    runup_60d: float,
    regime: str,
    subtype_code: str = "",
) -> Dict[str, str]:
    """
    P0-1 Empirical Limit-Up & 2nd-Wave Burst Gene Radar (pure additive overlay — never mutates V3.4 score/grade!).
    Calibrated on 2026 full-year 238 trading days (21,900+ zero-look-ahead 10cm >=30亿 signals, H1 & H2 positive):
      - Hard guardrails: excludes 20cm ref_only, >=5B old dragons, doubled >=100%, and 3-wave high traps.
      - Special:
          1. 🔥S级连板星:   V3.4 S-grade + 2~4B ZT (T+1 ZT 7.1%, 5d ZT 20.5%, 5d>=15% 15.7%, T+1 +1.19%)
          2. 🔥强封主线星:  Strong-seal ZT + Top3 mainline + <80亿 + non-climax (5d>=20% 10.5%, T+1 +0.98%)
          3. 🐉3~4板龙回头: 3~4B ZT shrinking Doji + non-climax (T+1 ZT 11.1%, 3d ZT 29.6%, 5d ZT 33.8%)
      - Normal:
          1. 🔥2板首阴反包: N1 + 2B ZT + 30~100亿 + non-climax (T+1 ZT 10.3%, 3d ZT 20.7%, T+1 +1.60%)
          2. 🚀趋势中段二波: non-N2 + ZT + 1~2 wave mid-high (60d 60~99%) + non-climax (T+1 ZT 8.0%, 3d ZT 18.6%)
    """
    empty = {"burst_tag": "", "burst_level": "", "burst_tip": ""}
    if board_type != "main" or ref_only:
        return empty
    if trigger_type != "zt":
        return empty
    if max_lb >= 5 or runup_60d >= 100.0 or wave_tag in ("翻倍高位", "三波高位", "三波频冲"):
        return empty

    mv = float(circ_mv or 0.0)
    if strategy == "special":
        if pattern_grade == "S" and 2 <= max_lb <= 4:
            return {
                "burst_tag": "🔥S级连板星",
                "burst_level": "elite",
                "burst_tip": "配方A · V3.4 Special-S + 前期2~4板真涨停（2026全年T+1板7.1% / 5日板20.5% / 5日≥15% 15.7% / T+1均收+1.19%，大面仅8.3%）",
            }
        if zt_quality_tag in ("巨单强封", "强封锁筹") and theme_resonance and 0 < mv < 80.0 and regime != "高潮":
            return {
                "burst_tag": "🔥强封主线星",
                "burst_level": "high",
                "burst_tip": "配方B · 强封大单 + 主线Top3 + 流通<80亿 + 非高潮（2026全年3日板13.2% / 5日≥20% 10.5% / T+1均收+0.98%）",
            }
        if 3 <= max_lb <= 4 and regime != "高潮":
            return {
                "burst_tag": "🐉3~4板龙回头",
                "burst_level": "offense",
                "burst_tip": "配方D1 · 3~4板真涨停缩量十字星龙回头（2026全年T+1板11.1% / 3日板29.6% / 5日板33.8% / T+1+0.32%，忌Normal阴线接刀，需严守竞价止损）",
            }
        return empty

    # Normal strategy
    if subtype_code == "N2":
        return empty
    if subtype_code == "N1" and max_lb == 2 and 0 < mv < 100.0 and regime != "高潮":
        return {
            "burst_tag": "🔥2板首阴反包",
            "burst_level": "elite",
            "burst_tip": "配方C · N1首阴急缩 + 前期2板真涨停 + 30~100亿 + 非高潮（2026全年T+1板10.3% / 3日板20.7% / 5日板25.0% / T+1均收+1.60%）",
        }
    if wave_tag == "中高位" and regime != "高潮":
        return {
            "burst_tag": "🚀趋势中段二波",
            "burst_level": "offense",
            "burst_tip": "配方D2 · 1~2波趋势主升中段(60日涨60~99%)回踩Normal（2026全年T+1板8.0% / 3日板18.6% / 5日板25.5% / T+1均收+0.24%）",
        }
    return empty


def compute_ma5_trend_v34(
    strategy: str,
    *,
    board_type: str,
    ref_only: bool,
    low: float,
    close: float,
    ma5: Optional[float],
    prev_ma5: Optional[float],
    ma10: Optional[float],
    trigger_type: str,
    regime: str,
    circ_mv: float = 0.0,
    runup_60d: float = 0.0,
    wave_tag: str = "",
    subtype_code: str = "",
    price_cap_block_s: bool = False,
) -> Dict[str, Any]:
    """
    V3.4.3 Empirical MA5 Hover-Trend Radar & Ice-Hover Catch-Up-Drop Trap Alert
    (pure additive overlay — never mutates V3.4 pattern_score / pattern_grade!).

    Calibrated on 2026 full-year 238 trading days (100,238 broad samples + 27,766 Special/Normal signals):
      - Standalone broad MA5 pullback is negative-expectancy (-0.18% T+1 / -0.45% T+5), BUT
        superimposing "MA5↑ & MA5>MA10 & full-day low >= MA5 (悬空贴线)" onto V3.4 Special / Normal N1
        yields H1+H2 positive, ultra-low big-loss alpha:
          1. Special 真涨停 + 沿MA5悬空 (low>=MA5, close<=+4%): n=411, T+1 +0.36%, T+5 +0.57%, big-loss 2.9%, H1&H2 6/6 positive!
          2. Special 真涨停 + 强离MA5上方 (>+4%): n=188, T+1 +0.85%, win 58.0%, H1 +0.76% / H2 +0.98% (T+1 exit only!)
          3. Normal N1 + 沿MA5悬空 (震荡/≥100亿中军): n=672/393, T+1 +0.41~0.48%, T+3 +0.60~1.00%, big-loss 3.8~4.2%, H1&H2 T+1 positive!
          4. Trap Alert — 冰点日(<40板) + 沿MA5悬空: n=447, T+1 -0.63%, T+5 -1.75%, big-loss 11.0%, H2 -3.50% (强势股补跌重灾区!).
    """
    ma5_val = float(ma5 or 0.0)
    prev_m5 = float(prev_ma5 or 0.0)
    ma10_val = float(ma10 or 0.0)
    low_vs = round((low / ma5_val - 1.0) * 100.0, 2) if (ma5_val > 0 and low > 0) else None
    close_vs = round((close / ma5_val - 1.0) * 100.0, 2) if (ma5_val > 0 and close > 0) else None
    ma5_rising = bool(ma5_val > 0 and prev_m5 > 0 and ma10_val > 0 and ma5_val > prev_m5 and ma5_val > ma10_val)

    base = {
        "ma5_rising": ma5_rising,
        "low_vs_ma5_pct": low_vs,
        "close_vs_ma5_pct": close_vs,
        "ma5_trend_tag": "",
        "ma5_trend_level": "",
        "ma5_trend_tip": "",
        "is_ma5_hover": False,
    }
    if board_type != "main" or ref_only or not ma5_rising or low_vs is None or close_vs is None:
        return base

    is_hover = bool(low_vs >= 0.0 and close_vs <= 4.0)
    is_far_above = bool(close_vs > 4.0)
    if not (is_hover or is_far_above):
        return base

    reg = str(regime or "")
    is_ice = reg in ("冰点", "首冰", "连冰", "周五冰点") or ("冰" in reg)
    is_climax = reg == "高潮"
    not_doubled = bool(runup_60d < 100.0 and wave_tag not in ("翻倍高位", "三波高位", "三波频冲"))

    # 1. Ice-regime strong-stock catch-up drop warning (always alert!)
    if is_ice:
        return {
            **base,
            "ma5_trend_tag": "⚠️冰点悬空防补跌",
            "ma5_trend_level": "danger",
            "ma5_trend_tip": f"冰点日(<40板)全天悬空在MA5上方(低{low_vs:+.1f}%/收{close_vs:+.1f}%)——2026全年447样本 T+1 -0.63% / T+5 -1.75% / 大面11.0% / H2 -3.50%，高度警惕强势股补跌！",
            "is_ma5_hover": False,
        }

    if is_climax or not not_doubled or price_cap_block_s:
        return base

    # 2. Special elite MA5 signals (strictly ZT anchor — surge9% hover failed H2 at -0.50%!)
    if strategy == "special":
        if trigger_type != "zt":
            return base
        if is_hover:
            return {
                **base,
                "ma5_trend_tag": "📈沿5日线悬空",
                "ma5_trend_level": "elite",
                "ma5_trend_tip": f"Special 真涨停 + 沿MA5上方悬空蓄势(全天最低≥MA5, 低{low_vs:+.1f}%/收{close_vs:+.1f}%)：2026全年411样本 T+1 +0.36% / T+5 +0.57% / 胜率53.0% / 大面仅2.9%（H1&H2全周期6/6双正）",
                "is_ma5_hover": True,
            }
        return {
            **base,
            "ma5_trend_tag": "🚀强离5日线(T+1)",
            "ma5_trend_level": "high",
            "ma5_trend_tip": f"Special 真涨停 + 强站MA5上方>+4%(收{close_vs:+.1f}%)：2026全年188样本 T+1 +0.85% / 胜率58.0%（H1+0.76%/H2+0.98%），铁律：仅博T+1冲高兑现，忌久拿！",
            "is_ma5_hover": True,
        }

    # 3. Normal N1 elite MA5 hover (oscillation / >=100亿 trend core)
    if subtype_code == "N1" and is_hover:
        mv = float(circ_mv or 0.0)
        if mv >= 100.0:
            return {
                **base,
                "ma5_trend_tag": "📈中军沿5日线",
                "ma5_trend_level": "elite",
                "ma5_trend_tip": f"Normal N1 百亿中军 + 沿MA5上方悬空(低{low_vs:+.1f}%/收{close_vs:+.1f}%)：2026全年393样本 T+1 +0.48% / T+3 +1.00% / T+5 +0.75% / 大面仅3.8%（H1&H2 T+1双正）",
                "is_ma5_hover": True,
            }
        return {
            **base,
            "ma5_trend_tag": "📈沿5日线悬空",
            "ma5_trend_level": "high",
            "ma5_trend_tip": f"Normal N1 震荡市 + 沿MA5上方悬空(低{low_vs:+.1f}%/收{close_vs:+.1f}%)：2026全年672样本 T+1 +0.41% / T+3 +0.60% / 5日板15.8% / 大面仅4.2%（H1&H2 T+1双正）",
            "is_ma5_hover": True,
        }
    return base


def _load_local_1min_auction(ts_code: str, trade_date: str) -> Optional[Tuple[float, float, float]]:
    """Fast 2-line reader for exact 09:30 call auction (open_price, vol_hands, amt_wan) from local 1-min CSV."""
    ymd = trade_date.replace("-", "")
    year = ymd[:4]
    sym, _, ex = ts_code.upper().partition(".")
    pref = ("sh" if ex == "SH" else ("bj" if ex == "BJ" else "sz")) + sym
    candidates = [
        Path(DEFAULT_DATAS_DIR) / year / "每日数据" / ymd / "1min" / f"{pref}.csv",
        Path(MINUTES_LAKE_DIR) / "1min" / year / f"{sym}_{ex}_{ymd}.csv",
        Path(MINUTES_LAKE_DIR) / "1min" / year / f"{ts_code.upper()}_{ymd}.csv",
    ]
    fp = next((p for p in candidates if p.exists()), None)
    if fp is None:
        return None
    try:
        with open(fp, "r", encoding="utf-8", errors="ignore") as fh:
            rdr = csv.reader(fh)
            hdr = next(rdr, None)
            if not hdr:
                return None
            cols = [c.strip().lstrip("\ufeff") for c in hdr]
            idx = {n: i for i, n in enumerate(cols)}
            ti = idx.get("时间", idx.get("time", 1))
            oi = idx.get("开盘", idx.get("开盘价", idx.get("open", 2)))
            vi = idx.get("成交量", idx.get("vol", idx.get("volume", 6)))
            ai = idx.get("成交额", idx.get("amount", 7))
            for _ in range(4):
                row = next(rdr, None)
                if not row or len(row) <= max(ti, oi, vi):
                    break
                hhmm = row[ti].strip().split()[-1][:5]
                if hhmm in ("09:30", "09:25"):
                    op = float(row[oi])
                    vol = float(row[vi])
                    amt_yuan = float(row[ai]) if (ai is not None and ai < len(row) and row[ai]) else (op * vol * 100.0)
                    return (op, vol, round(amt_yuan / 1e4, 2))
    except Exception:
        return None
    return None


def _fetch_tencent_0930_auction(ts_code: str, target_date: str) -> Optional[Tuple[float, float, float]]:
    """Fetch exact 09:30 call-auction bar from Tencent minute endpoint (free, ~120ms)."""
    sym, _, ex = ts_code.upper().partition(".")
    qcode = ("sh" if ex == "SH" else "sz") + sym
    url = f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={qcode}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        raw = urllib.request.urlopen(req, timeout=2.5).read().decode("utf-8", errors="ignore")
        payload = json.loads(raw)
        d_obj = ((payload.get("data") or {}).get(qcode) or {}).get("data") or {}
        qdate_raw = str(d_obj.get("date") or "")
        if len(qdate_raw) == 8:
            qdate = f"{qdate_raw[:4]}-{qdate_raw[4:6]}-{qdate_raw[6:8]}"
            if qdate != target_date:
                return None
        arr = d_obj.get("data") or []
        if not arr:
            return None
        for row in arr[:3]:
            parts = str(row).split()
            if len(parts) >= 3 and parts[0] in ("0930", "0925"):
                op = float(parts[1])
                vol = float(parts[2])
                amt_yuan = float(parts[3]) if len(parts) >= 4 else (op * vol * 100.0)
                return (op, vol, round(amt_yuan / 1e4, 2))
    except Exception:
        return None
    return None


def fetch_call_auction_batch(
    conn: sqlite3.Connection,
    codes: List[str],
    target_date: str,
    use_live: bool = False,
    max_live_minute_fetch: int = 36,
) -> Dict[str, Dict[str, Any]]:
    """
    Resolve exact 09:25/09:30 call-auction metrics for a batch of stocks strictly <= target_date:
      - `open_price`, `pre_close`, `open_pct`, `auc_amt_wan`, `prev_day_amt_wan`,
        `auc_ratio_pct` (竞昨比%), `prev_auc_amt_wan`, `auc_mult` (竞价倍量), `auc_source`.
    Source priority:
      1) Live 09:20~09:29 Tencent snapshot (instant batch, exact pre-open auction!)
      2) SQLite `kpl_auction_records` & `limit_up_records`
      3) Fast local 1-min CSV `09:30` row
      4) Live/latest-day Tencent 1-min `0930` bar (concurrent, 60s TTL cache)
    """
    clean = list(dict.fromkeys(c.upper() for c in codes if c))
    if not clean:
        return {}

    # Find previous trading date strictly < target_date
    p_row = conn.execute(
        "SELECT cal_date FROM trade_calendar WHERE is_open = 1 AND cal_date < ? ORDER BY cal_date DESC LIMIT 1",
        (target_date,),
    ).fetchone()
    prev_date = str(p_row["cal_date"]) if p_row else ""
    if not prev_date:
        p2 = conn.execute(
            "SELECT MAX(trade_date) AS d FROM daily_bars WHERE trade_date < ?",
            (target_date,),
        ).fetchone()
        prev_date = str(p2["d"]) if (p2 and p2["d"]) else ""

    c_ph = ",".join("?" for _ in clean)
    prev_bars: Dict[str, Dict[str, Any]] = {}
    if prev_date:
        for r in conn.execute(
            f"SELECT ts_code, close, amount FROM daily_bars WHERE trade_date = ? AND ts_code IN ({c_ph})",
            [prev_date, *clean],
        ).fetchall():
            prev_bars[r["ts_code"]] = dict(r)

    cur_bars: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute(
        f"SELECT ts_code, open, close, pre_close, pct_chg, amount FROM daily_bars WHERE trade_date = ? AND ts_code IN ({c_ph})",
        [target_date, *clean],
    ).fetchall():
        cur_bars[r["ts_code"]] = dict(r)

    # DB exact auction records for target_date & prev_date
    kpl_cur: Dict[str, Dict[str, Any]] = {}
    kpl_prev: Dict[str, float] = {}
    dates_q = [d for d in (target_date, prev_date) if d]
    if dates_q:
        d_ph = ",".join("?" for _ in dates_q)
        for r in conn.execute(
            f"SELECT ts_code, trade_date, bid_amount, bid_pct_chg FROM kpl_auction_records WHERE trade_date IN ({d_ph}) AND ts_code IN ({c_ph}) AND bid_amount > 0",
            [*dates_q, *clean],
        ).fetchall():
            if r["trade_date"] == target_date:
                kpl_cur[r["ts_code"]] = dict(r)
            elif r["trade_date"] == prev_date:
                kpl_prev[r["ts_code"]] = float(r["bid_amount"])

        for r in conn.execute(
            f"SELECT ts_code, trade_date, auction_amount, auction_pct FROM limit_up_records WHERE trade_date IN ({d_ph}) AND ts_code IN ({c_ph}) AND auction_amount > 0",
            [*dates_q, *clean],
        ).fetchall():
            if r["trade_date"] == target_date and r["ts_code"] not in kpl_cur:
                kpl_cur[r["ts_code"]] = {"bid_amount": float(r["auction_amount"]), "bid_pct_chg": r["auction_pct"], "_src": "limit_up"}
            elif r["trade_date"] == prev_date and r["ts_code"] not in kpl_prev:
                kpl_prev[r["ts_code"]] = float(r["auction_amount"])

    now_dt = datetime.datetime.now()
    hhmm_now = now_dt.strftime("%H:%M")
    today_iso = now_dt.date().isoformat()
    r_max_d = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
    latest_db_date = str(r_max_d[0]) if (r_max_d and r_max_d[0]) else today_iso
    is_preopen_live = bool(use_live and target_date == today_iso and "09:20" <= hhmm_now < "09:30")
    allow_tencent_min = bool(use_live or target_date in (today_iso, latest_db_date))

    # Optional live batch snapshot (exact auction during 09:20-09:29, plus open/pre_close anytime live)
    live_q: Dict[str, Dict[str, Any]] = {}
    if use_live and target_date == today_iso:
        try:
            snap = fetch_tencent_batch(clean)
            live_q = {q["ts_code"]: q for q in (snap.get("quotes") or []) if q.get("ts_code")}
        except Exception:
            live_q = {}

    now_ts = time.time()
    out: Dict[str, Dict[str, Any]] = {}
    need_min_fetch: List[str] = []

    for tc in clean:
        pb = prev_bars.get(tc) or {}
        cb = cur_bars.get(tc) or {}
        lq = live_q.get(tc) or {}

        pre_close = float(lq.get("pre_close") or cb.get("pre_close") or pb.get("close") or 0.0)
        open_price = float(lq.get("open") or cb.get("open") or 0.0)
        if is_preopen_live and open_price <= 0 and float(lq.get("price") or 0.0) > 0:
            open_price = float(lq["price"])
        prev_day_amt_wan = round(float(pb.get("amount") or 0.0) / 1e4, 2) if pb.get("amount") else None

        auc_amt_wan: Optional[float] = None
        auc_src = ""
        open_pct: Optional[float] = None

        # Priority 1: Live 09:20-09:29 pre-open Tencent quote
        if is_preopen_live and lq and float(lq.get("amount_wan") or 0.0) > 0:
            auc_amt_wan = round(float(lq["amount_wan"]), 2)
            auc_src = "tencent_live_0925"
            if pre_close > 0 and open_price > 0:
                open_pct = round((open_price / pre_close - 1.0) * 100.0, 2)
        # Priority 2: DB kpl_auction_records / limit_up_records
        elif tc in kpl_cur:
            kc = kpl_cur[tc]
            auc_amt_wan = round(float(kc["bid_amount"]), 2)
            auc_src = kc.get("_src") or "kpl_auction"
            if kc.get("bid_pct_chg") is not None:
                open_pct = round(float(kc["bid_pct_chg"]), 2)
        # Priority 3: Local 1-min CSV 09:30 bar
        else:
            loc = _load_local_1min_auction(tc, target_date)
            if loc:
                if open_price <= 0:
                    open_price = loc[0]
                auc_amt_wan = loc[2]
                auc_src = "local_1min"
            else:
                cached = _LIVE_AUCTION_CACHE.get((tc, target_date))
                if cached and (now_ts - cached[0]) < _LIVE_AUCTION_TTL_SEC:
                    if open_price <= 0 and cached[1].get("open_price"):
                        open_price = float(cached[1]["open_price"])
                    auc_amt_wan = cached[1].get("auc_amt_wan")
                    auc_src = "tencent_0930_cache"
                elif allow_tencent_min and len(need_min_fetch) < max_live_minute_fetch:
                    need_min_fetch.append(tc)

        if open_pct is None and pre_close > 0 and open_price > 0:
            open_pct = round((open_price / pre_close - 1.0) * 100.0, 2)

        # Previous day's auction amount (for 竞价倍量)
        prev_auc_wan: Optional[float] = kpl_prev.get(tc)
        if prev_auc_wan is None and prev_date:
            ploc = _load_local_1min_auction(tc, prev_date)
            if ploc and ploc[2] > 0:
                prev_auc_wan = ploc[2]

        out[tc] = {
            "open_price": round(open_price, 2) if open_price > 0 else None,
            "pre_close": round(pre_close, 2) if pre_close > 0 else None,
            "open_pct": open_pct,
            "auc_amt_wan": auc_amt_wan,
            "prev_day_amt_wan": prev_day_amt_wan,
            "prev_auc_amt_wan": round(prev_auc_wan, 2) if prev_auc_wan else None,
            "auc_ratio_pct": round((auc_amt_wan / prev_day_amt_wan) * 100.0, 2) if (auc_amt_wan is not None and prev_day_amt_wan and prev_day_amt_wan > 0) else None,
            "auc_mult": round(auc_amt_wan / prev_auc_wan, 2) if (auc_amt_wan is not None and prev_auc_wan and prev_auc_wan > 0) else None,
            "auc_source": auc_src,
        }

    # Priority 4: Concurrent Tencent 1-min 0930 bar fetch for remaining items
    if need_min_fetch:
        def _w(tc: str) -> Tuple[str, Optional[Tuple[float, float, float]]]:
            return tc, _fetch_tencent_0930_auction(tc, target_date)

        with ThreadPoolExecutor(max_workers=8) as ex:
            for fut in as_completed([ex.submit(_w, tc) for tc in need_min_fetch]):
                try:
                    tc, res = fut.result()
                    if not res:
                        continue
                    op, _vol, amt_w = res
                    _LIVE_AUCTION_CACHE[(tc, target_date)] = (now_ts, {"open_price": op, "auc_amt_wan": amt_w})
                    ent = out[tc]
                    if not ent["open_price"] and op > 0:
                        ent["open_price"] = round(op, 2)
                    if ent["open_pct"] is None and ent["pre_close"] and ent["pre_close"] > 0 and op > 0:
                        ent["open_pct"] = round((op / ent["pre_close"] - 1.0) * 100.0, 2)
                    ent["auc_amt_wan"] = amt_w
                    ent["auc_source"] = "tencent_0930"
                    if ent["prev_day_amt_wan"] and ent["prev_day_amt_wan"] > 0:
                        ent["auc_ratio_pct"] = round((amt_w / ent["prev_day_amt_wan"]) * 100.0, 2)
                    if ent["prev_auc_amt_wan"] and ent["prev_auc_amt_wan"] > 0:
                        ent["auc_mult"] = round(amt_w / ent["prev_auc_amt_wan"], 2)
                except Exception:
                    continue

    return out


def diagnose_call_auction_signal(
    mode: str,
    *,
    open_pct: Optional[float],
    auc_ratio_pct: Optional[float],
    auc_mult: Optional[float] = None,
    days_since_zt: Optional[int] = None,
    prev_lb: int = 1,
    is_yizi_prev: bool = False,
    runup_60d: float = 0.0,
    is_20cm: bool = False,
) -> Dict[str, Any]:
    """
    P0-2 / P1 Quantitative 09:25 Call-Auction Diagnostic Engine (calibrated on 25,202 exact 2026 auction samples):
      - `mode='holding'` / `'pullback'`: Special/Normal T+1, active holdings, SSP/SSN morning decision radar.
      - `mode='prev_zt'`: D+1 limit-up continuation check stratified by board count (1B/2B/3B+),
                          60d height (<60% vs >=60%), and yizi/T-board vs turnover board.
    """
    is_high_prev = bool(runup_60d >= 60.0 or prev_lb >= 3)
    if mode == "prev_zt":
        if is_high_prev:
            rule_str = "高位/3板+反转 (≥5%强承接 / <2%失血)"
        elif is_yizi_prev:
            rule_str = "一字/T字×3 (甜点5~15% / 核雷≥15%)"
        else:
            rule_str = "低中位换手 (甜点3~10% / 核雷≥10%)"
    else:
        rule_str = ""

    if open_pct is None:
        return {
            "auction_tag": "",
            "auction_level": "neutral",
            "auction_action": "等待09:25竞价数据",
            "threshold_rule": rule_str,
        }

    op = float(open_pct)
    ar = float(auc_ratio_pct) if auc_ratio_pct is not None else None
    am = float(auc_mult) if auc_mult is not None else None
    yizi_open_cut = 19.0 if is_20cm else 9.5

    if mode == "prev_zt":
        if op >= yizi_open_cut:
            return {
                "auction_tag": "🔒一字顶死",
                "auction_level": "ignite",
                "auction_action": f"一字涨停开盘(+{op:.1f}%)，买不进，作板块强弱风向标",
                "threshold_rule": rule_str,
            }
        if ar is None:
            return {
                "auction_tag": "竞价待量",
                "auction_level": "neutral",
                "auction_action": "暂无竞价量能数据",
                "threshold_rule": rule_str,
            }
        if is_high_prev:
            if ar >= 5.0 and op >= -1.0:
                return {
                    "auction_tag": "👑高位承接转强",
                    "auction_level": "ignite",
                    "auction_action": f"高位/高标竞昨比{ar:.1f}%放量承接（实测封板率32%~38%、高走64%）",
                    "threshold_rule": rule_str,
                }
            if ar < 2.0:
                return {
                    "auction_tag": "❄️高位缩量失血",
                    "auction_level": "danger",
                    "auction_action": f"高位竞昨比仅{ar:.1f}%缩量冷清（实测全天-1.46%、封板仅8%），忌接力",
                    "threshold_rule": rule_str,
                }
            if op < -3.0:
                return {
                    "auction_tag": "⚠️高位低开核杀",
                    "auction_level": "danger",
                    "auction_action": f"高位/高标大幅低开{op:.1f}%，谨防核按钮A杀",
                    "threshold_rule": rule_str,
                }
            return {
                "auction_tag": "⚡高位换手观察",
                "auction_level": "neutral",
                "auction_action": f"高位竞昨比{ar:.1f}%，看09:30后能否快速承接转强",
                "threshold_rule": rule_str,
            }
        # Low/Mid 1~2B (yizi/T-board threshold = 3x turnover board)
        danger_ar = 15.0 if is_yizi_prev else 10.0
        lock_ar = 5.0 if is_yizi_prev else 3.0
        sweet_lo = 5.0 if is_yizi_prev else 3.0
        style_cn = "一字/T字" if is_yizi_prev else "换手"
        if ar >= danger_ar:
            return {
                "auction_tag": "💣天量兑现核雷",
                "auction_level": "danger",
                "auction_action": f"低中位{style_cn}{prev_lb}板竞昨比{ar:.1f}%爆天量（实测大面32%~43%、开→收-1.3%~-3.6%），严禁追高！",
                "threshold_rule": rule_str,
            }
        if 2.0 <= op < 5.0 and ar < lock_ar:
            return {
                "auction_tag": "✨黄金锁仓接力",
                "auction_level": "ignite",
                "auction_action": f"中高开+{op:.1f}%配缩量{ar:.1f}%（实测高走率70.3%、开→收+1.88%、大面仅8.6%）",
                "threshold_rule": rule_str,
            }
        if sweet_lo <= ar < danger_ar and op >= 0.0:
            return {
                "auction_tag": "🔥温和放量冲板",
                "auction_level": "good",
                "auction_action": f"竞昨比{ar:.1f}%落入{style_cn}黄金甜点区（实测当日封板率23%~28%）",
                "threshold_rule": rule_str,
            }
        if op >= 5.0 and ar < lock_ar:
            return {
                "auction_tag": "⚡缩量强高开",
                "auction_level": "good",
                "auction_action": f"强高开+{op:.1f}%配缩量{ar:.1f}%锁筹，盯09:35换手承接防秒砸",
                "threshold_rule": rule_str,
            }
        if op < -2.0:
            return {
                "auction_tag": "⚠️低开分歧",
                "auction_level": "warn",
                "auction_action": f"涨停次日低开{op:.1f}%，封板率不足5%，宜逢反抽处理",
                "threshold_rule": rule_str,
            }
        return {
            "auction_tag": "👀平开常态",
            "auction_level": "neutral",
            "auction_action": f"竞昨比{ar:.1f}%，按开盘5分钟强弱定去留",
            "threshold_rule": rule_str,
        }

    # Holding / Pullback (Special/Normal T+1, active holdings, SSP/SSN)
    # 0. One-word limit-up opening (>=9.5% or >=19% for 20cm) -> extreme strength, never a "high-open dump" warning
    if op >= yizi_open_cut:
        if mode == "holding":
            return {
                "auction_tag": "🚀一字涨停锁仓",
                "auction_level": "good",
                "auction_action": f"一字涨停开盘(+{op:.1f}%)，盯紧封单留存，不破板锁仓格局",
            }
        return {
            "auction_tag": "🚀一字顶板反包",
            "auction_level": "good",
            "auction_action": f"一字涨停直接反包(+{op:.1f}%)，买不进但可作板块强弱风向标，忌盲目排烂板",
        }

    # Respect exact auc_mult when available; fall back to auc_ratio_pct when missing or extreme (>=3%)
    is_vol_up = bool(
        (am is not None and am >= 1.2)
        or (am is None and ar is not None and ar >= 2.0)
        or (ar is not None and ar >= 3.0)
    )
    is_heavy_vol = bool(
        (am is not None and am >= 2.0)
        or (am is None and ar is not None and ar >= 2.5)
        or (ar is not None and ar >= 4.0)
    )

    # 1. Strong gap-up (4%~9.4%) + heavy volume -> classic take-profit trap (35.3% intraday drop)
    if op >= 4.0 and (is_vol_up or is_heavy_vol):
        return {
            "auction_tag": "💰高开爆量兑现",
            "auction_level": "warn",
            "auction_action": f"强高开+{op:.1f}%伴放量（实测开→收-2.27%、日内大面35.3%），非开盘秒板建议5分钟内落袋！",
        }
    # 2. Flat/mild-high + volume surge -> #1 hidden distribution trap (26.3% intraday big loss!)
    if 0.0 <= op < 1.5 and is_vol_up:
        return {
            "auction_tag": "🚨滞涨出货警报",
            "auction_level": "danger",
            "auction_action": f"平微高+{op:.1f}%却放量滞涨（实测开→收-1.26%、日内大面26.3%），开盘10分钟冲不起果断走！",
        }
    # 3. D+2..5 pullback ignition! (17%~29% limit-up rate)
    if days_since_zt is not None and 2 <= days_since_zt <= 5 and 0.5 <= op < 5.0 and ar is not None and ar >= 3.0:
        return {
            "auction_tag": "🔥反包点火",
            "auction_level": "ignite",
            "auction_action": f"D+{days_since_zt}缩量窗高开+{op:.1f}%+竞昨比{ar:.1f}%（实测当日封板率17%~29%！盯承接博板，次日兑现）",
        }
    # 4. Late D+6..10 sudden auction spike -> trap
    if days_since_zt is not None and days_since_zt >= 6 and ar is not None and ar >= 3.0:
        return {
            "auction_tag": "⚠️后期爆量慎追",
            "auction_level": "warn",
            "auction_action": f"距涨停已D+{days_since_zt}后突发竞价爆量({ar:.1f}%)，防老套牢盘拉高出货",
        }
    # 5. Mid gap-up + significant volume -> watch for board / protect profit
    if 1.5 <= op < 4.0 and ar is not None and ar >= 2.0:
        return {
            "auction_tag": "⚡抢筹点火博板",
            "auction_level": "ignite",
            "auction_action": f"中高开+{op:.1f}%配显著放量(竞昨{ar:.1f}%，实测封板率15%)，10分钟稳站均价线可博板",
        }
    # 6. Counter-intuitive lifesaver: Gap-down + volume flush -> 70.7% intraday rebound!
    if op < -1.5 and is_vol_up:
        return {
            "auction_tag": "🛡️恐慌出清别地板割",
            "auction_level": "good",
            "auction_action": f"低开{op:.1f}%带量出清（实测70.7%日内高走、开→收+0.91%、再杀大面仅7.3%），勿割在09:30，等早盘反抽减亏！",
        }
    # 7. Gap-down + low volume -> weak drift
    if op < -1.5:
        return {
            "auction_tag": "⚠️低开缩量防阴跌",
            "auction_level": "warn",
            "auction_action": f"低开{op:.1f}%缩量（日内大面19.7%），反抽无力或破前低严格止损",
        }
    # 8. Healthy mild/mid/strong high-open with light volume
    if 0.0 <= op < 1.5:
        return {
            "auction_tag": "✅缩量稳开看冲高",
            "auction_level": "good",
            "auction_action": f"平微高+{op:.1f}%缩量锁筹，不急着竞价卖，等早盘冲高（均高+2.75%）结合VWAP兑现",
        }
    if 1.5 <= op < 4.0:
        return {
            "auction_tag": "✨温和中高开",
            "auction_level": "good",
            "auction_action": f"中高开+{op:.1f}%（隔夜已赚+1.3%~+1.6%），15分钟稳站均价线可格局，滞涨即保利润",
        }
    if op >= 4.0:
        return {
            "auction_tag": "✨缩量高开看承接",
            "auction_level": "good",
            "auction_action": f"强高开+{op:.1f}%且未放巨量，盯09:35是否稳站均价线，冲高滞涨保利润",
        }
    return {
        "auction_tag": "👀微低开观察",
        "auction_level": "neutral",
        "auction_action": f"微低开{op:.1f}%，观察09:30~09:40能否快速翻红站上均价线",
    }


def resolve_pit_st_set(
    conn: sqlite3.Connection,
    codes: List[str],
    target_date: str,
) -> set:
    """Resolve exact point-in-time ST/delisting stocks as of `target_date` via `stock_name_history` (zero look-ahead)."""
    clean = sorted({c for c in codes if c})
    if not clean:
        return set()
    try:
        has_tbl = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='stock_name_history'"
        ).fetchone()
    except Exception:
        has_tbl = None
    if not has_tbl:
        return set()
    c_ph = ",".join("?" for _ in clean)
    st_set = set()
    # Latest name effective on or before target_date whose end_date is empty or >= target_date
    seen = set()
    for r in conn.execute(
        f"""
        SELECT ts_code, name, start_date, end_date
        FROM stock_name_history
        WHERE ts_code IN ({c_ph}) AND start_date <= ?
        ORDER BY ts_code, start_date DESC
        """,
        [*clean, target_date],
    ).fetchall():
        tc = r["ts_code"]
        if tc in seen:
            continue
        ed = str(r["end_date"] or "")
        if ed and ed < target_date:
            continue
        seen.add(tc)
        nm = str(r["name"] or "").upper()
        if "ST" in nm or "退" in nm:
            st_set.add(tc)
    return st_set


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
            pit_zb_mv = zb_row.get("circ_mv") if (zb_row and zb_row.get("circ_mv")) else None
            pulse_by_code[tc] = {
                "ts_code": tc,
                "last_zt_date": td,
                "zt_cnt": 0,
                "max_lb": 0,
                "name": (zb_row.get("name") if zb_row and zb_row.get("name") else None) or r["name"] or tc,
                "industry": (zb_row.get("industry") if zb_row and zb_row.get("industry") else None) or r["industry"] or "",
                "board_type": bt,
                "circ_mv": pit_zb_mv if pit_zb_mv is not None else r["circ_mv"],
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
        if exclude_st and pulse_by_code:
            pit_st_non_zt = resolve_pit_st_set(conn, list(pulse_by_code.keys()), target_date)
            for st_c in pit_st_non_zt:
                pulse_by_code.pop(st_c, None)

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
