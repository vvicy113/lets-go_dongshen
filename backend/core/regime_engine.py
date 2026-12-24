"""
AlphaReview V3 P1 — Real-Time Market Regime & Short-Term Sentiment Cycle Engine.
Dual-mode engine:
  - LIVE trading hours (09:15-15:00): 15s-cached zero-token domestic feeds
    (Tencent indices/turnover + Cailianpress breadth + Eastmoney ZT/ZB/DT + Eastmoney live industry/stock moneyflow)
  - POST-CLOSE / Historical review: authoritative SQLite archive (market_daily_stats + index_daily +
    limit_up/broken/dt + moneyflow_ind_daily + moneyflow_daily + hot_money_trades)
Outputs:
  - 6-dimension 0-100 Sentiment Temperature + 6-Phase State Machine (with 2-tick live hysteresis)
    (ice / repair / ferment / climax / divergence / ebb)
  - Style split & structural diagnosis tags (e.g., weight-defense vs small-cap bleed, 2->3 wipeout)
  - Real-time outflow culprits (top bleeding industries & heavyweight stocks) & inflow havens
  - Yesterday ZT / Lianban live premium, intraday scissors, and nuclear-button watchlist
  - Structured position guidance (max_total_pct, max_single_pct, action_stance)
  - Key-checkpoint AI Market Brief (DeepSeek / OpenAI-compat + zero-hallucination local fallback)
"""
import datetime
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from backend.core.ai.service import _call_openai_compat, _get_ai_cfg
from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.live_market import (
    _build_live_bundle,
    _direct_get_json,
    get_market_session_info,
)

_MF_CACHE_LOCK = threading.Lock()
_MF_LIVE_CACHE: Tuple[float, Dict[str, Any]] = (0.0, {})
_MF_TTL_SEC = 15.0

# Hysteresis debounce state for live regime phase switches
_HYSTERESIS_LOCK = threading.Lock()
_LIVE_PHASE_STATE: Dict[str, Any] = {
    "date": "",
    "confirmed_phase": "",
    "pending_phase": "",
    "pending_ticks": 0,
    "last_snap_ts": 0.0,
}

REGIME_META: Dict[str, Dict[str, Any]] = {
    "ice": {
        "label": "冰点",
        "badge": "🧊 冰点",
        "color": "cyan",
        "max_total_pct": 30,
        "max_single_pct": 20,
        "stance": "极度防守控仓 · 严禁追高中位接力，仅轻仓试错冰点反抽或前排首板活口",
    },
    "repair": {
        "label": "启动修复",
        "badge": "🌱 启动修复",
        "color": "emerald",
        "max_total_pct": 60,
        "max_single_pct": 35,
        "stance": "逢低聚焦先锋 · 围绕先于大盘企稳的新周期前排核心试错，去弱留强",
    },
    "ferment": {
        "label": "发酵主升",
        "badge": "🔥 发酵主升",
        "color": "red",
        "max_total_pct": 80,
        "max_single_pct": 40,
        "stance": "积极顺势进攻 · 紧跟主线核心高标与容量中军，缩量回调低吸或换手接力",
    },
    "climax": {
        "label": "情绪高潮",
        "badge": "🚀 情绪高潮",
        "color": "amber",
        "max_total_pct": 50,
        "max_single_pct": 30,
        "stance": "高潮防一致转分歧 · 持股享溢价不追后排杂毛，次日竞价去弱留强兑现",
    },
    "divergence": {
        "label": "高位分歧",
        "badge": "⚡ 高位分歧",
        "color": "orange",
        "max_total_pct": 55,
        "max_single_pct": 30,
        "stance": "汰弱留强控节奏 · 剔除掉队跟风与烂板，只留前排强承接核心或主线低位补涨",
    },
    "ebb": {
        "label": "退潮杀跌",
        "badge": "🩸 退潮杀跌",
        "color": "rose",
        "max_total_pct": 25,
        "max_single_pct": 15,
        "stance": "铁律防守避险 · 严禁盲目接飞刀与中位接力，高仓位优先借反抽降仓保本",
    },
}

CHECKPOINT_LABELS = {
    "auction": "09:26 竞价定调",
    "morning": "10:00 早盘半小时定性",
    "noon": "11:30 午盘总结",
    "tail": "14:00 尾盘定局",
    "post_close": "18:00 盘后终极复盘（含龙虎榜）",
    "instant": "盘中即时解读",
}


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        if v is None or v == "" or v == "-":
            return default
        return float(v)
    except Exception:
        return default


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def fetch_live_moneyflow_summary() -> Dict[str, Any]:
    """Fetch real-time industry & top-stock main moneyflow from Eastmoney (free, 15s TTL cache)."""
    global _MF_LIVE_CACHE
    now_ts = time.time()
    with _MF_CACHE_LOCK:
        if _MF_LIVE_CACHE[1] and (now_ts - _MF_LIVE_CACHE[0]) < _MF_TTL_SEC:
            return _MF_LIVE_CACHE[1]

    base_url = "https://push2.eastmoney.com/api/qt/clist/get"
    common = {
        "pn": 1,
        "pz": 8,
        "np": 1,
        "ut": "bd1d9ddb04089700cf9c27f6f7426281",
        "fltt": 2,
        "invt": 2,
        "fid": "f62",
    }

    def _q_ind(po: int) -> List[Dict[str, Any]]:
        data = _direct_get_json(
            base_url,
            {**common, "po": po, "fs": "m:90+t:2+f:!50", "fields": "f12,f14,f3,f62,f184,f204"},
            timeout=4.0,
        )
        diff = ((data or {}).get("data") or {}).get("diff") or []
        out = []
        for it in diff:
            out.append(
                {
                    "code": str(it.get("f12") or ""),
                    "name": str(it.get("f14") or ""),
                    "pct_chg": round(_safe_float(it.get("f3")), 2),
                    "net_yi": round(_safe_float(it.get("f62")) / 1e8, 2),
                    "net_rate": round(_safe_float(it.get("f184")), 2),
                    "lead_stock": str(it.get("f204") or ""),
                }
            )
        return out

    def _q_stk(po: int) -> List[Dict[str, Any]]:
        data = _direct_get_json(
            base_url,
            {
                **common,
                "po": po,
                "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
                "fields": "f12,f13,f14,f2,f3,f62,f184",
            },
            timeout=4.0,
        )
        diff = ((data or {}).get("data") or {}).get("diff") or []
        out = []
        for it in diff:
            sym = str(it.get("f12") or "").zfill(6)
            mkt = str(it.get("f13") or "0")
            ts_code = f"{sym}.SH" if (mkt == "1" or sym.startswith("6")) else f"{sym}.SZ"
            out.append(
                {
                    "ts_code": ts_code,
                    "name": str(it.get("f14") or ""),
                    "price": round(_safe_float(it.get("f2")), 2),
                    "pct_chg": round(_safe_float(it.get("f3")), 2),
                    "net_yi": round(_safe_float(it.get("f62")) / 1e8, 2),
                    "net_rate": round(_safe_float(it.get("f184")), 2),
                }
            )
        return out

    with ThreadPoolExecutor(max_workers=4) as ex:
        f_ind_in = ex.submit(_q_ind, 1)
        f_ind_out = ex.submit(_q_ind, 0)
        f_stk_in = ex.submit(_q_stk, 1)
        f_stk_out = ex.submit(_q_stk, 0)
        res = {
            "source": "eastmoney_live",
            "ind_inflow": f_ind_in.result(),
            "ind_outflow": f_ind_out.result(),
            "stock_inflow": f_stk_in.result(),
            "stock_outflow": f_stk_out.result(),
        }

    with _MF_CACHE_LOCK:
        _MF_LIVE_CACHE = (now_ts, res)
    return res


def _load_db_moneyflow_summary(conn: sqlite3.Connection, trade_date: str) -> Dict[str, Any]:
    ind_in = [
        {
            "code": r["ts_code"],
            "name": r["name"],
            "pct_chg": round(_safe_float(r["pct_chg"]), 2),
            "net_yi": round(_safe_float(r["net_amount"]) / 1e8, 2),
            "net_rate": round(_safe_float(r["net_amount_rate"]), 2),
            "lead_stock": r["lead_stock"] or "",
        }
        for r in conn.execute(
            """
            SELECT ts_code, name, pct_chg, net_amount, net_amount_rate, lead_stock
            FROM moneyflow_ind_daily
            WHERE trade_date=? AND content_type='行业'
            ORDER BY net_amount DESC LIMIT 8
            """,
            (trade_date,),
        ).fetchall()
    ]
    ind_out = [
        {
            "code": r["ts_code"],
            "name": r["name"],
            "pct_chg": round(_safe_float(r["pct_chg"]), 2),
            "net_yi": round(_safe_float(r["net_amount"]) / 1e8, 2),
            "net_rate": round(_safe_float(r["net_amount_rate"]), 2),
            "lead_stock": r["lead_stock"] or "",
        }
        for r in conn.execute(
            """
            SELECT ts_code, name, pct_chg, net_amount, net_amount_rate, lead_stock
            FROM moneyflow_ind_daily
            WHERE trade_date=? AND content_type='行业'
            ORDER BY net_amount ASC LIMIT 8
            """,
            (trade_date,),
        ).fetchall()
    ]
    stk_in = [
        {
            "ts_code": r["ts_code"],
            "name": r["name"],
            "pct_chg": round(_safe_float(r["bar_pct"]), 2) if r["bar_pct"] is not None else None,
            "net_yi": round(_safe_float(r["net_amount"]) / 1e4, 2),
            "net_rate": round(_safe_float(r["net_amount_rate"]), 2),
        }
        for r in conn.execute(
            """
            SELECT m.ts_code, m.name, m.net_amount, m.net_amount_rate, d.pct_chg AS bar_pct
            FROM moneyflow_daily m
            LEFT JOIN daily_bars d ON d.ts_code = m.ts_code AND d.trade_date = m.trade_date
            WHERE m.trade_date=?
            ORDER BY m.net_amount DESC LIMIT 8
            """,
            (trade_date,),
        ).fetchall()
    ]
    stk_out = [
        {
            "ts_code": r["ts_code"],
            "name": r["name"],
            "pct_chg": round(_safe_float(r["bar_pct"]), 2) if r["bar_pct"] is not None else None,
            "net_yi": round(_safe_float(r["net_amount"]) / 1e4, 2),
            "net_rate": round(_safe_float(r["net_amount_rate"]), 2),
        }
        for r in conn.execute(
            """
            SELECT m.ts_code, m.name, m.net_amount, m.net_amount_rate, d.pct_chg AS bar_pct
            FROM moneyflow_daily m
            LEFT JOIN daily_bars d ON d.ts_code = m.ts_code AND d.trade_date = m.trade_date
            WHERE m.trade_date=?
            ORDER BY m.net_amount ASC LIMIT 8
            """,
            (trade_date,),
        ).fetchall()
    ]
    return {
        "source": "db_archive",
        "ind_inflow": ind_in,
        "ind_outflow": ind_out,
        "stock_inflow": stk_in,
        "stock_outflow": stk_out,
    }


def _score_regime_metrics(m: Dict[str, Any]) -> Tuple[float, Dict[str, float]]:
    """
    6-dimension 100-point Sentiment Temperature model:
      1. breadth_20: market red ratio
      2. zt_dt_20: natural ZT vs DT & broken rate
      3. promotion_20: 1->2, 2->3 promotion & max_board height
      4. premium_20: yesterday ZT avg close, red rate, and intraday scissors
      5. noodle_10: nuclear drops & heavy losers
      6. volume_idx_10: turnover expansion vs 5d avg + ChiNext/CSI1000 trend
    """
    red_ratio = _safe_float(m.get("red_ratio"), 0.5)
    zt_count = int(m.get("zt_count") or 0)
    dt_count = int(m.get("dt_count") or 0)
    broken_rate = _safe_float(m.get("broken_rate"), 30.0)
    max_board = int(m.get("max_board") or 0)
    p12_rate = _safe_float(m.get("p1to2_rate"), 15.0)
    p23_rate = _safe_float(m.get("p2to3_rate"), 20.0)
    p23_den = int(m.get("p2to3_den") or 0)
    prev_zt_avg = _safe_float(m.get("prev_zt_avg_pct"), 0.0)
    prev_zt_scissors = _safe_float(m.get("prev_zt_scissors"), 0.0)
    prev_zt_red_rate = _safe_float(m.get("prev_zt_red_rate"), 50.0)
    prev_lb_avg = _safe_float(m.get("prev_lb_avg_pct"), 0.0)
    nuclear_cnt = int(m.get("nuclear_count") or 0)
    down5_cnt = int(m.get("down_5_count") or 0)
    vol_ratio_5d = _safe_float(m.get("vol_ratio_5d"), 1.0)
    cyb_pct = _safe_float(m.get("cyb_pct"), 0.0)

    # 1. Breadth (0-20)
    breadth_20 = _clamp((red_ratio - 0.12) / 0.68 * 20.0, 0.0, 20.0)

    # 2. ZT / DT / Broken rate (0-20)
    zt_part = _clamp((zt_count - 20) / 70.0 * 13.0, 0.0, 13.0)
    dt_pen = _clamp(dt_count / 30.0 * 7.0, 0.0, 7.0)
    br_part = _clamp((48.0 - broken_rate) / 28.0 * 7.0, 0.0, 7.0)
    zt_dt_20 = _clamp(zt_part + br_part - dt_pen, 0.0, 20.0)

    # 3. Promotion & height (0-20)
    height_pt = _clamp((max_board - 2) / 5.0 * 8.0, 0.0, 8.0)
    p12_pt = _clamp(p12_rate / 32.0 * 6.0, 0.0, 6.0)
    p23_pt = _clamp(p23_rate / 45.0 * 6.0, 0.0, 6.0) if p23_den > 0 else 3.0
    if p23_den >= 4 and p23_rate == 0:
        p23_pt = 0.0
    promotion_20 = _clamp(height_pt + p12_pt + p23_pt, 0.0, 20.0)

    # 4. Yesterday ZT premium & scissors (0-20)
    prem_pt = _clamp((prev_zt_avg + 2.5) / 6.0 * 10.0, 0.0, 10.0)
    scis_pt = _clamp((prev_zt_scissors + 2.0) / 4.0 * 5.0, 0.0, 5.0)
    red_pt = _clamp((prev_zt_red_rate - 25.0) / 55.0 * 5.0, 0.0, 5.0)
    premium_20 = _clamp(prem_pt + scis_pt + red_pt, 0.0, 20.0)

    # 5. Noodle / nuclear damage (0-10, higher = safer)
    noodle_pen = nuclear_cnt * 1.8 + _clamp((down5_cnt - 40) / 60.0 * 3.5, 0.0, 4.5)
    if prev_lb_avg <= -2.0:
        noodle_pen += 2.5
    noodle_10 = _clamp(10.0 - noodle_pen, 0.0, 10.0)

    # 6. Volume + ChiNext trend (0-10)
    vol_pt = _clamp((vol_ratio_5d - 0.78) / 0.42 * 5.0, 0.0, 5.0)
    idx_pt = _clamp((cyb_pct + 2.5) / 5.0 * 5.0, 0.0, 5.0)
    volume_idx_10 = _clamp(vol_pt + idx_pt, 0.0, 10.0)

    sub = {
        "breadth_20": round(breadth_20, 1),
        "zt_dt_20": round(zt_dt_20, 1),
        "promotion_20": round(promotion_20, 1),
        "premium_20": round(premium_20, 1),
        "noodle_10": round(noodle_10, 1),
        "volume_idx_10": round(volume_idx_10, 1),
    }
    total = round(sum(sub.values()), 1)
    return total, sub


def _classify_phase_raw(
    score: float,
    m: Dict[str, Any],
    prev_phase: str,
    prev_score: Optional[float],
) -> Tuple[str, bool]:
    """Return (raw_phase, is_double_ice)."""
    zt_count = int(m.get("zt_count") or 0)
    dt_count = int(m.get("dt_count") or 0)
    broken_rate = _safe_float(m.get("broken_rate"), 30.0)
    red_ratio = _safe_float(m.get("red_ratio"), 0.5)
    prev_zt_scissors = _safe_float(m.get("prev_zt_scissors"), 0.0)
    prev_lb_avg = _safe_float(m.get("prev_lb_avg_pct"), 0.0)
    p23_den = int(m.get("p2to3_den") or 0)
    p23_num = int(m.get("p2to3_num") or 0)
    delta = (score - prev_score) if prev_score is not None else 0.0

    # 1. Ice point (extreme cold)
    is_ice = (
        score < 28.0
        or (zt_count <= 36 and dt_count >= 18 and red_ratio < 0.30)
        or (zt_count <= 32 and red_ratio < 0.22)
    )
    if is_ice:
        is_double_ice = prev_phase in ("ice", "ebb") and (prev_score is not None and prev_score < 36.0)
        return "ice", is_double_ice

    # 2. Climax
    if score >= 78.0 or (red_ratio >= 0.78 and zt_count >= 82 and broken_rate <= 28.0):
        return "climax", False

    # 3. Ebb (retreat / cascading selloff)
    if (
        (dt_count >= 18 and prev_lb_avg <= -1.2)
        or (score < 40.0 and delta <= -14.0)
        or (p23_den >= 5 and p23_num == 0 and dt_count >= 16 and red_ratio < 0.35)
    ):
        return "ebb", False

    # 4. Repair (rebounding out of ice/ebb)
    if prev_phase in ("ice", "ebb") and delta >= 10.0 and score < 62.0:
        return "repair", False

    # 5. Divergence (pullback/high broken rate after hot phase)
    if (
        (prev_phase in ("climax", "ferment") and (broken_rate >= 36.0 or prev_zt_scissors <= -1.0 or delta <= -10.0))
        or (40.0 <= score < 56.0 and broken_rate >= 35.0)
    ):
        return "divergence", False

    # 6. Ferment (healthy uptrend)
    if score >= 56.0:
        return "ferment", False

    return ("repair" if delta >= 6.0 else "divergence"), False


def _apply_live_hysteresis(trade_date: str, raw_phase: str) -> Tuple[str, bool]:
    """Require 2 consecutive live ticks to flip confirmed_phase; returns (confirmed_phase, just_shifted)."""
    with _HYSTERESIS_LOCK:
        st = _LIVE_PHASE_STATE
        if st["date"] != trade_date or not st["confirmed_phase"]:
            st["date"] = trade_date
            st["confirmed_phase"] = raw_phase
            st["pending_phase"] = ""
            st["pending_ticks"] = 0
            return raw_phase, False

        if raw_phase == st["confirmed_phase"]:
            st["pending_phase"] = ""
            st["pending_ticks"] = 0
            return raw_phase, False

        if raw_phase == st["pending_phase"]:
            st["pending_ticks"] += 1
            if st["pending_ticks"] >= 2:
                st["confirmed_phase"] = raw_phase
                st["pending_phase"] = ""
                st["pending_ticks"] = 0
                return raw_phase, True
        else:
            st["pending_phase"] = raw_phase
            st["pending_ticks"] = 1
        return st["confirmed_phase"], False


def _extract_archive_day_metrics(conn: sqlite3.Connection, trade_date: str) -> Dict[str, Any]:
    """Assemble metrics dict for a historical/archived date from SQLite."""
    ov = conn.execute("SELECT * FROM market_daily_stats WHERE trade_date=?", (trade_date,)).fetchone()
    ov_d = dict(ov) if ov else {}
    idx_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT ts_code, name, close, pct_chg, amount FROM index_daily WHERE trade_date=?",
            (trade_date,),
        ).fetchall()
    ]
    idx_map = {r["ts_code"]: r for r in idx_rows}

    total_amount = float(ov_d.get("total_amount") or 0.0)
    if total_amount <= 0:
        total_amount = sum(
            float(idx_map[c].get("amount") or 0.0)
            for c in ("000001.SH", "399001.SZ", "899050.BJ")
            if c in idx_map
        )

    # 5-day avg turnover baseline
    prev_amts = [
        float(r[0])
        for r in conn.execute(
            "SELECT total_amount FROM market_daily_stats WHERE trade_date < ? AND total_amount > 0 ORDER BY trade_date DESC LIMIT 5",
            (trade_date,),
        ).fetchall()
    ]
    avg_5d_amt = (sum(prev_amts) / len(prev_amts)) if prev_amts else total_amount
    vol_ratio_5d = (total_amount / avg_5d_amt) if avg_5d_amt > 0 else 1.0

    up_c = int(ov_d.get("up_count") or 0)
    dn_c = int(ov_d.get("down_count") or 0)
    fl_c = int(ov_d.get("flat_count") or 0)
    tot_c = up_c + dn_c + fl_c
    # Fallback estimate if up/down missing on un-synced day
    sh_pct = _safe_float((idx_map.get("000001.SH") or {}).get("pct_chg"))
    cyb_pct = _safe_float((idx_map.get("399006.SZ") or {}).get("pct_chg"))
    kc_pct = _safe_float((idx_map.get("000688.SH") or {}).get("pct_chg"))
    zz1000_pct = _safe_float((idx_map.get("000852.SH") or {}).get("pct_chg"))
    red_ratio = (up_c / tot_c) if tot_c > 0 else _clamp(0.5 + cyb_pct * 0.14, 0.10, 0.90)

    zt_count = int(ov_d.get("zt_count") or 0)
    if zt_count == 0:
        zt_count = conn.execute(
            "SELECT COUNT(*) FROM limit_up_records WHERE trade_date=? AND is_st=0", (trade_date,)
        ).fetchone()[0]
    zb_count = int(ov_d.get("broken_count") or 0)
    if zb_count == 0:
        zb_count = conn.execute(
            "SELECT COUNT(*) FROM broken_board_records WHERE trade_date=?", (trade_date,)
        ).fetchone()[0]
    dt_count = int(ov_d.get("dt_count") or 0)
    if dt_count == 0:
        dt_count = conn.execute(
            "SELECT COUNT(*) FROM limit_down_records WHERE trade_date=?", (trade_date,)
        ).fetchone()[0]
    broken_rate = _safe_float(
        ov_d.get("broken_rate"),
        round(zb_count / (zt_count + zb_count) * 100.0, 2) if (zt_count + zb_count) > 0 else 0.0,
    )

    p12_num, p12_den = int(ov_d.get("p1to2_num") or 0), int(ov_d.get("p1to2_den") or 0)
    p23_num, p23_den = int(ov_d.get("p2to3_num") or 0), int(ov_d.get("p2to3_den") or 0)
    p12_rate = round(p12_num / p12_den * 100.0, 1) if p12_den > 0 else 0.0
    p23_rate = round(p23_num / p23_den * 100.0, 1) if p23_den > 0 else 0.0

    # Yesterday ZT nuclear buttons from daily_bars if available
    prev_d_row = conn.execute(
        "SELECT MAX(trade_date) FROM limit_up_records WHERE trade_date < ?", (trade_date,)
    ).fetchone()
    prev_d = prev_d_row[0] if prev_d_row and prev_d_row[0] else ""
    nuclear_list: List[Dict[str, Any]] = []
    prev_zt_avg = ov_d.get("prev_zt_avg_pct")
    prev_zt_open = ov_d.get("prev_zt_open_avg_pct")
    prev_zt_red = ov_d.get("prev_zt_red_rate")
    prev_lb_avg = ov_d.get("prev_lb_avg_pct")
    prev_zt_scissors = ov_d.get("prev_zt_intraday_scissors")

    if prev_d:
        prev_joined = conn.execute(
            """
            SELECT l.ts_code, l.name, l.lianban_days, l.industry, d.open, d.pre_close, d.close, d.pct_chg
            FROM limit_up_records l
            JOIN daily_bars d ON d.ts_code = l.ts_code AND d.trade_date = ?
            WHERE l.trade_date = ? AND l.is_st = 0
            ORDER BY d.pct_chg ASC
            """,
            (trade_date, prev_d),
        ).fetchall()
        if prev_joined:
            pcts = [float(r["pct_chg"]) for r in prev_joined]
            opcts = [
                ((float(r["open"]) / float(r["pre_close"]) - 1.0) * 100.0)
                for r in prev_joined
                if float(r["pre_close"] or 0) > 0
            ]
            lb_pcts = [float(r["pct_chg"]) for r in prev_joined if int(r["lianban_days"] or 1) >= 2]
            if prev_zt_avg is None:
                prev_zt_avg = round(sum(pcts) / len(pcts), 2)
            if prev_zt_open is None and opcts:
                prev_zt_open = round(sum(opcts) / len(opcts), 2)
            if prev_zt_red is None:
                prev_zt_red = round(sum(1 for p in pcts if p > 0) / len(pcts) * 100.0, 1)
            if prev_lb_avg is None and lb_pcts:
                prev_lb_avg = round(sum(lb_pcts) / len(lb_pcts), 2)
            for r in prev_joined:
                if float(r["pct_chg"]) <= -6.0:
                    nuclear_list.append(
                        {
                            "ts_code": r["ts_code"],
                            "name": r["name"],
                            "prev_lb": int(r["lianban_days"] or 1),
                            "pct_chg": round(float(r["pct_chg"]), 2),
                            "industry": r["industry"] or "",
                        }
                    )

    if prev_zt_scissors is None and prev_zt_avg is not None and prev_zt_open is not None:
        prev_zt_scissors = round(float(prev_zt_avg) - float(prev_zt_open), 2)

    # Top themes & max_board stocks
    top_themes = [
        {"name": r["theme_name"], "count": r["cnt"], "max_lb": r["max_lb"]}
        for r in conn.execute(
            """
            SELECT theme_name, COUNT(DISTINCT ts_code) AS cnt, MAX(lianban_days) AS max_lb
            FROM limit_up_themes
            WHERE trade_date=? AND theme_level='reason'
            GROUP BY theme_name
            ORDER BY cnt DESC, max_lb DESC LIMIT 6
            """,
            (trade_date,),
        ).fetchall()
    ]
    top_zt = [
        dict(r)
        for r in conn.execute(
            """
            SELECT ts_code, name, lianban_days, first_seal_time, open_times, seal_amount, lu_limit_order, industry, reason
            FROM limit_up_records
            WHERE trade_date=? AND is_st=0
            ORDER BY lianban_days DESC, COALESCE(seal_amount, 0) DESC LIMIT 8
            """,
            (trade_date,),
        ).fetchall()
    ]
    max_board = int(ov_d.get("max_board") or (top_zt[0]["lianban_days"] if top_zt else 0))

    return {
        "trade_date": trade_date,
        "indices": idx_rows,
        "sh_pct": sh_pct,
        "cyb_pct": cyb_pct,
        "kc_pct": kc_pct,
        "zz1000_pct": zz1000_pct,
        "total_amount_yi": round(total_amount / 1e8, 1),
        "projected_amount_yi": None,
        "avg_5d_amount_yi": round(avg_5d_amt / 1e8, 1),
        "vol_ratio_5d": round(vol_ratio_5d, 3),
        "up_count": up_c,
        "down_count": dn_c,
        "flat_count": fl_c,
        "up_5_count": int(ov_d.get("up_5_count") or 0),
        "down_5_count": int(ov_d.get("down_5_count") or 0),
        "red_ratio": round(red_ratio, 4),
        "zt_count": zt_count,
        "broken_count": zb_count,
        "broken_rate": round(broken_rate, 1),
        "dt_count": dt_count,
        "max_board": max_board,
        "lianban_count": int(ov_d.get("lianban_count") or 0),
        "p1to2_num": p12_num,
        "p1to2_den": p12_den,
        "p1to2_rate": p12_rate,
        "p2to3_num": p23_num,
        "p2to3_den": p23_den,
        "p2to3_rate": p23_rate,
        "prev_zt_avg_pct": prev_zt_avg,
        "prev_zt_open_avg_pct": prev_zt_open,
        "prev_zt_red_rate": prev_zt_red,
        "prev_zt_scissors": prev_zt_scissors,
        "prev_lb_avg_pct": prev_lb_avg,
        "nuclear_count": len(nuclear_list),
        "nuclear_list": nuclear_list[:8],
        "top_themes": top_themes,
        "top_zt": top_zt,
    }


def _build_style_tags(m: Dict[str, Any], mf: Dict[str, Any]) -> List[str]:
    tags: List[str] = []
    sh = _safe_float(m.get("sh_pct"))
    cyb = _safe_float(m.get("cyb_pct"))
    zz = _safe_float(m.get("zz1000_pct"))
    if sh - cyb >= 1.2 and cyb <= -1.2:
        tags.append(f"权重护盘·双创破位(沪{sh:+.1f}%/创{cyb:+.1f}%)")
    elif cyb - sh >= 1.2 and cyb >= 1.0:
        tags.append(f"成长小票领涨(创{cyb:+.1f}%)")
    elif sh >= 0.8 and cyb >= 1.2:
        tags.append("大小盘共振普涨")
    elif sh <= -1.0 and cyb <= -1.8:
        tags.append("全线泥沙俱下")
    elif abs(sh) < 0.5 and abs(zz) < 0.6:
        tags.append("指数窄幅结构轮动")

    vr = _safe_float(m.get("vol_ratio_5d"), 1.0)
    if vr >= 1.15:
        tags.append(f"明显放量(+{(vr-1)*100:.0f}%)")
    elif vr <= 0.88:
        tags.append(f"地量缩量({(vr-1)*100:.0f}%)")

    p23_den = int(m.get("p2to3_den") or 0)
    p23_num = int(m.get("p2to3_num") or 0)
    if p23_den >= 4 and p23_num == 0:
        tags.append(f"2进3断层团灭(0/{p23_den})")
    elif p23_den >= 3 and p23_num / p23_den >= 0.5:
        tags.append(f"连板接力通畅(2进3 {p23_num}/{p23_den})")

    ind_out = mf.get("ind_outflow") or []
    ind_in = mf.get("ind_inflow") or []
    if ind_out and ind_out[0].get("net_yi", 0) <= -20:
        top_o = "、".join(x["name"] for x in ind_out[:2])
        tags.append(f"主力出逃:{top_o}")
    if ind_in and ind_in[0].get("net_yi", 0) >= 5:
        top_i = "、".join(x["name"] for x in ind_in[:2])
        tags.append(f"资金承接:{top_i}")
    return tags[:5]


def _get_prev_day_regime(conn: sqlite3.Connection, trade_date: str) -> Tuple[str, Optional[float]]:
    row = conn.execute(
        """
        SELECT regime_phase, regime_score
        FROM market_regime_snapshots
        WHERE trade_date < ?
        ORDER BY trade_date DESC, is_final DESC, snap_time DESC
        LIMIT 1
        """,
        (trade_date,),
    ).fetchone()
    if row:
        return str(row["regime_phase"] or ""), float(row["regime_score"])

    # Fast deterministic fallback from previous trading day's archived stats
    prev_d_row = conn.execute(
        "SELECT MAX(trade_date) FROM market_daily_stats WHERE trade_date < ?", (trade_date,)
    ).fetchone()
    if not prev_d_row or not prev_d_row[0]:
        return "", None
    pm = _extract_archive_day_metrics(conn, prev_d_row[0])
    pscore, _ = _score_regime_metrics(pm)
    pphase, _ = _classify_phase_raw(pscore, pm, "", None)
    return pphase, pscore


def get_market_regime_state(
    conn: sqlite3.Connection,
    trade_date: Optional[str] = None,
    force_live: Optional[bool] = None,
    persist_snapshot: bool = True,
) -> Dict[str, Any]:
    """Compute real-time (during live trading) or archived Market Regime & Sentiment Cycle state."""
    t0 = time.time()
    session = get_market_session_info(conn)
    today_iso = session["today"]

    if not trade_date:
        if session["today_active"]:
            trade_date = today_iso
        else:
            r = conn.execute("SELECT MAX(trade_date) FROM market_daily_stats").fetchone()
            trade_date = r[0] if (r and r[0]) else today_iso

    use_live = (
        bool(force_live)
        if force_live is not None
        else bool(trade_date == today_iso and session["should_use_live"])
    )

    if use_live:
        bundle = _build_live_bundle(conn, trade_date)
        ov = bundle["overview"]
        mf = fetch_live_moneyflow_summary()
        idx_map = {x["ts_code"]: x for x in (ov.get("indices") or [])}
        br = ov.get("breadth") or {}
        st = ov.get("sentiment") or {}
        pm = ov.get("promotion") or {}
        pr = ov.get("prev_zt_performance") or {}

        tot_amt_yuan = float(ov.get("total_amount_yuan") or 0.0)
        proj_amt_yuan = ov.get("projected_amount_yuan")
        eff_amt = float(proj_amt_yuan or tot_amt_yuan or 0.0)
        prev_amts = [
            float(r[0])
            for r in conn.execute(
                "SELECT total_amount FROM market_daily_stats WHERE trade_date < ? AND total_amount > 0 ORDER BY trade_date DESC LIMIT 5",
                (trade_date,),
            ).fetchall()
        ]
        avg_5d = (sum(prev_amts) / len(prev_amts)) if prev_amts else eff_amt
        vol_ratio_5d = (eff_amt / avg_5d) if avg_5d > 0 else 1.0

        up_c = int(br.get("up_count") or 0)
        dn_c = int(br.get("down_count") or 0)
        fl_c = int(br.get("flat_count") or 0)
        tot_c = up_c + dn_c + fl_c
        cyb_pct = _safe_float((idx_map.get("399006.SZ") or {}).get("pct_chg"))
        red_ratio = (up_c / tot_c) if tot_c > 0 else _clamp(0.5 + cyb_pct * 0.14, 0.10, 0.90)

        p12 = pm.get("p1to2") or {}
        p23 = pm.get("p2to3") or {}
        p12_num, p12_den = int(p12.get("num") or 0), int(p12.get("den") or 0)
        p23_num, p23_den = int(p23.get("num") or 0), int(p23.get("den") or 0)

        # Build live nuclear list from yesterday's ZT pool via Tencent quotes
        prev_date = session["prev_trade_date"]
        nuclear_list: List[Dict[str, Any]] = []
        if prev_date:
            prev_zts = [
                dict(r)
                for r in conn.execute(
                    "SELECT ts_code, name, lianban_days, industry FROM limit_up_records WHERE trade_date=? AND is_st=0",
                    (prev_date,),
                ).fetchall()
            ]
            if prev_zts:
                qres = fetch_tencent_batch([x["ts_code"] for x in prev_zts])
                qmap = {q["ts_code"]: q for q in (qres.get("quotes") or [])}
                for x in prev_zts:
                    q = qmap.get(x["ts_code"])
                    if q and _safe_float(q.get("pct_chg")) <= -6.0:
                        nuclear_list.append(
                            {
                                "ts_code": x["ts_code"],
                                "name": x["name"],
                                "prev_lb": int(x["lianban_days"] or 1),
                                "pct_chg": round(_safe_float(q.get("pct_chg")), 2),
                                "industry": x["industry"] or "",
                            }
                        )
                nuclear_list.sort(key=lambda r: r["pct_chg"])

        top_zt = (bundle.get("zt_items") or [])[:8]
        metrics = {
            "trade_date": trade_date,
            "indices": ov.get("indices") or [],
            "sh_pct": _safe_float((idx_map.get("000001.SH") or {}).get("pct_chg")),
            "cyb_pct": cyb_pct,
            "kc_pct": _safe_float((idx_map.get("000688.SH") or {}).get("pct_chg")),
            "zz1000_pct": _safe_float((idx_map.get("000852.SH") or {}).get("pct_chg")),
            "total_amount_yi": round(tot_amt_yuan / 1e8, 1),
            "projected_amount_yi": round(float(proj_amt_yuan) / 1e8, 1) if proj_amt_yuan else None,
            "avg_5d_amount_yi": round(avg_5d / 1e8, 1),
            "vol_ratio_5d": round(vol_ratio_5d, 3),
            "up_count": up_c,
            "down_count": dn_c,
            "flat_count": fl_c,
            "up_5_count": int(br.get("up_5_count") or 0),
            "down_5_count": int(br.get("down_5_count") or 0),
            "red_ratio": round(red_ratio, 4),
            "zt_count": int(st.get("zt_count") or 0),
            "broken_count": int(st.get("broken_count") or 0),
            "broken_rate": _safe_float(st.get("broken_rate")),
            "dt_count": int(st.get("dt_count") or 0),
            "max_board": int(st.get("max_board") or 0),
            "lianban_count": int(st.get("lianban_count") or 0),
            "p1to2_num": p12_num,
            "p1to2_den": p12_den,
            "p1to2_rate": round(p12_num / p12_den * 100.0, 1) if p12_den > 0 else 0.0,
            "p2to3_num": p23_num,
            "p2to3_den": p23_den,
            "p2to3_rate": round(p23_num / p23_den * 100.0, 1) if p23_den > 0 else 0.0,
            "prev_zt_avg_pct": pr.get("avg_pct"),
            "prev_zt_open_avg_pct": pr.get("open_avg_pct"),
            "prev_zt_red_rate": pr.get("red_rate"),
            "prev_zt_scissors": pr.get("scissors"),
            "prev_lb_avg_pct": pr.get("lb_avg_pct"),
            "nuclear_count": len(nuclear_list),
            "nuclear_list": nuclear_list[:8],
            "top_themes": [],
            "top_zt": [
                {
                    "ts_code": s["ts_code"],
                    "name": s["name"],
                    "lianban_days": s["lianban_days"],
                    "first_seal_time": s.get("first_seal_time", ""),
                    "open_times": s.get("open_times", 0),
                    "seal_amount": s.get("seal_amount"),
                    "industry": s.get("industry", ""),
                    "reason": s.get("reason", ""),
                }
                for s in top_zt
            ],
        }
        snap_time = bundle.get("timestamp") or datetime.datetime.now().strftime("%H:%M:%S")
    else:
        metrics = _extract_archive_day_metrics(conn, trade_date)
        mf = _load_db_moneyflow_summary(conn, trade_date)
        if not mf["ind_inflow"] and trade_date == today_iso:
            mf = fetch_live_moneyflow_summary()
        snap_time = "15:00:00"

    prev_phase, prev_score = _get_prev_day_regime(conn, trade_date)
    score, sub_scores = _score_regime_metrics(metrics)
    raw_phase, is_double_ice = _classify_phase_raw(score, metrics, prev_phase, prev_score)

    if use_live and session["is_live_session"]:
        phase, just_shifted = _apply_live_hysteresis(trade_date, raw_phase)
    else:
        phase, just_shifted = raw_phase, False

    meta = REGIME_META.get(phase, REGIME_META["divergence"])
    regime_label = "二次冰点·博弈修复" if (phase == "ice" and is_double_ice) else meta["label"]
    regime_badge = "🧊 二次冰点" if (phase == "ice" and is_double_ice) else meta["badge"]
    style_tags = _build_style_tags(metrics, mf)

    # Hot money summary if present for trade_date
    hot_money = [
        {
            "hm_name": r["hm_name"],
            "ts_code": r["ts_code"],
            "ts_name": r["ts_name"],
            "net_wan": round(_safe_float(r["net_amount"]), 1),
        }
        for r in conn.execute(
            """
            SELECT hm_name, ts_code, ts_name, net_amount
            FROM hot_money_trades
            WHERE trade_date=?
            ORDER BY ABS(net_amount) DESC LIMIT 10
            """,
            (trade_date,),
        ).fetchall()
    ]

    # One-line deterministic summary
    out_culp = "、".join(f"{x['name']}({x['net_yi']:+.1f}亿)" for x in (mf.get("stock_outflow") or [])[:3])
    in_lead = "、".join(f"{x['name']}({x['net_yi']:+.1f}亿)" for x in (mf.get("ind_inflow") or [])[:2])
    summary_line = (
        f"温度 {score:.0f}/100（{regime_label}）· 涨停{metrics['zt_count']}/炸板{metrics['broken_count']}({metrics['broken_rate']:.0f}%)/跌停{metrics['dt_count']} · "
        f"最高{metrics['max_board']}板"
        + (f" · 主力出逃:{out_culp}" if out_culp else "")
        + (f" · 避险承接:{in_lead}" if in_lead else "")
    )

    result = {
        "trade_date": trade_date,
        "is_live": use_live,
        "session_phase": session["phase"],
        "snap_time": snap_time,
        "elapsed_ms": round((time.time() - t0) * 1000.0, 1),
        "regime": {
            "phase": phase,
            "raw_phase": raw_phase,
            "just_shifted": just_shifted,
            "is_double_ice": is_double_ice,
            "label": regime_label,
            "badge": regime_badge,
            "color": meta["color"],
            "score": score,
            "prev_score": prev_score,
            "score_delta": round(score - prev_score, 1) if prev_score is not None else None,
            "sub_scores": sub_scores,
            "max_total_pct": meta["max_total_pct"],
            "max_single_pct": meta["max_single_pct"],
            "action_stance": meta["stance"],
            "style_tags": style_tags,
            "summary_line": summary_line,
        },
        "metrics": metrics,
        "moneyflow": mf,
        "hot_money": hot_money,
    }

    # Persist snapshot (live: throttled every 180s; archive: persist final if absent)
    if persist_snapshot:
        should_save = False
        is_final = 0 if (use_live and session["is_live_session"]) else 1
        save_time = snap_time[:5] if not is_final else "15:00"
        if is_final:
            ex = conn.execute(
                "SELECT 1 FROM market_regime_snapshots WHERE trade_date=? AND is_final=1 LIMIT 1",
                (trade_date,),
            ).fetchone()
            should_save = ex is None
        else:
            with _HYSTERESIS_LOCK:
                if time.time() - _LIVE_PHASE_STATE["last_snap_ts"] >= 180.0 or just_shifted:
                    _LIVE_PHASE_STATE["last_snap_ts"] = time.time()
                    should_save = True
        if should_save:
            try:
                conn.execute(
                    """
                    INSERT INTO market_regime_snapshots (
                        trade_date, snap_time, is_final, regime_phase, regime_label, regime_score,
                        sub_scores_json, style_tags_json, outflow_culprits_json, inflow_leaders_json,
                        prev_zt_metrics_json, action_stance, summary_text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(trade_date, snap_time) DO UPDATE SET
                        is_final=MAX(market_regime_snapshots.is_final, excluded.is_final),
                        regime_phase=excluded.regime_phase,
                        regime_label=excluded.regime_label,
                        regime_score=excluded.regime_score,
                        sub_scores_json=excluded.sub_scores_json,
                        style_tags_json=excluded.style_tags_json,
                        outflow_culprits_json=excluded.outflow_culprits_json,
                        inflow_leaders_json=excluded.inflow_leaders_json,
                        prev_zt_metrics_json=excluded.prev_zt_metrics_json,
                        action_stance=excluded.action_stance,
                        summary_text=excluded.summary_text
                    """,
                    (
                        trade_date,
                        save_time,
                        is_final,
                        phase,
                        regime_label,
                        score,
                        json.dumps(sub_scores, ensure_ascii=False),
                        json.dumps(style_tags, ensure_ascii=False),
                        json.dumps(
                            {
                                "industries": (mf.get("ind_outflow") or [])[:5],
                                "stocks": (mf.get("stock_outflow") or [])[:5],
                            },
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            {
                                "industries": (mf.get("ind_inflow") or [])[:5],
                                "stocks": (mf.get("stock_inflow") or [])[:5],
                            },
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            {
                                "avg_pct": metrics.get("prev_zt_avg_pct"),
                                "open_avg_pct": metrics.get("prev_zt_open_avg_pct"),
                                "red_rate": metrics.get("prev_zt_red_rate"),
                                "scissors": metrics.get("prev_zt_scissors"),
                                "lb_avg_pct": metrics.get("prev_lb_avg_pct"),
                                "nuclear_list": metrics.get("nuclear_list") or [],
                            },
                            ensure_ascii=False,
                        ),
                        meta["stance"],
                        summary_line,
                    ),
                )
            except Exception:
                pass

    return result


def get_regime_history(conn: sqlite3.Connection, days: int = 20) -> Dict[str, Any]:
    """Return recent N trading days of emotion temperature & regime phases."""
    dates = [
        r[0]
        for r in conn.execute(
            "SELECT trade_date FROM market_daily_stats ORDER BY trade_date DESC LIMIT ?",
            (max(5, min(60, days)),),
        ).fetchall()
    ]
    dates.reverse()
    items = []
    prev_p = ""
    prev_s: Optional[float] = None
    for td in dates:
        m = _extract_archive_day_metrics(conn, td)
        sc, sub = _score_regime_metrics(m)
        ph, dbl = _classify_phase_raw(sc, m, prev_p, prev_s)
        meta = REGIME_META.get(ph, REGIME_META["divergence"])
        items.append(
            {
                "trade_date": td,
                "score": sc,
                "phase": ph,
                "label": "二次冰点" if (ph == "ice" and dbl) else meta["label"],
                "color": meta["color"],
                "zt_count": m["zt_count"],
                "dt_count": m["dt_count"],
                "broken_rate": m["broken_rate"],
                "max_board": m["max_board"],
                "total_amount_yi": m["total_amount_yi"],
                "prev_zt_avg_pct": m["prev_zt_avg_pct"],
            }
        )
        prev_p, prev_s = ph, sc
    return {"days": len(items), "items": items}


def get_regime_intraday_curve(conn: sqlite3.Connection, trade_date: str) -> Dict[str, Any]:
    rows = conn.execute(
        """
        SELECT snap_time, regime_phase, regime_label, regime_score, sub_scores_json, summary_text
        FROM market_regime_snapshots
        WHERE trade_date=?
        ORDER BY snap_time ASC
        """,
        (trade_date,),
    ).fetchall()
    return {
        "trade_date": trade_date,
        "points": [
            {
                "time": r["snap_time"],
                "phase": r["regime_phase"],
                "label": r["regime_label"],
                "score": r["regime_score"],
                "summary": r["summary_text"],
            }
            for r in rows
        ],
    }


def generate_regime_brief(
    conn: sqlite3.Connection,
    trade_date: Optional[str] = None,
    checkpoint: str = "instant",
    use_llm: bool = True,
) -> Dict[str, Any]:
    """Generate zero-hallucination structured Market Regime Brief via DeepSeek (with deterministic local fallback)."""
    state = get_market_regime_state(conn, trade_date=trade_date, persist_snapshot=True)
    td = state["trade_date"]
    reg = state["regime"]
    m = state["metrics"]
    mf = state["moneyflow"]
    cp_label = CHECKPOINT_LABELS.get(checkpoint, checkpoint)

    # Compact verified JSON payload for LLM (zero unverified numbers!)
    ctx = {
        "trade_date": td,
        "checkpoint": cp_label,
        "is_live": state["is_live"],
        "snap_time": state["snap_time"],
        "regime": {
            "phase": reg["label"],
            "score": reg["score"],
            "prev_score": reg["prev_score"],
            "sub_scores": reg["sub_scores"],
            "style_tags": reg["style_tags"],
            "max_total_pct": reg["max_total_pct"],
            "max_single_pct": reg["max_single_pct"],
        },
        "indices": [
            {"name": x.get("name"), "close": x.get("close"), "pct_chg": x.get("pct_chg")}
            for x in (m.get("indices") or [])
        ],
        "turnover": {
            "actual_yi": m["total_amount_yi"],
            "projected_yi": m["projected_amount_yi"],
            "avg_5d_yi": m["avg_5d_amount_yi"],
            "vol_ratio_5d": m["vol_ratio_5d"],
        },
        "breadth_and_emotion": {
            "up": m["up_count"],
            "down": m["down_count"],
            "red_ratio_pct": round(m["red_ratio"] * 100, 1),
            "zt_count": m["zt_count"],
            "broken_count": m["broken_count"],
            "broken_rate": m["broken_rate"],
            "dt_count": m["dt_count"],
            "max_board": m["max_board"],
            "p1to2": f"{m['p1to2_num']}/{m['p1to2_den']} ({m['p1to2_rate']}%)",
            "p2to3": f"{m['p2to3_num']}/{m['p2to3_den']} ({m['p2to3_rate']}%)",
            "prev_zt_open_avg": m["prev_zt_open_avg_pct"],
            "prev_zt_avg": m["prev_zt_avg_pct"],
            "prev_zt_scissors": m["prev_zt_scissors"],
            "prev_zt_red_rate": m["prev_zt_red_rate"],
            "prev_lb_avg": m["prev_lb_avg_pct"],
            "nuclear_list": m["nuclear_list"][:5],
        },
        "outflow_culprits": {
            "industries": (mf.get("ind_outflow") or [])[:5],
            "stocks": (mf.get("stock_outflow") or [])[:5],
        },
        "inflow_leaders": {
            "industries": (mf.get("ind_inflow") or [])[:5],
            "stocks": (mf.get("stock_inflow") or [])[:5],
        },
        "top_themes": m.get("top_themes") or [],
        "top_limit_up": (m.get("top_zt") or [])[:6],
        "hot_money_top": (state.get("hot_money") or [])[:8],
    }

    used_llm = False
    model_used = "local_regime_engine"
    content = ""

    if use_llm:
        cfg = _get_ai_cfg(conn)
        sys_prompt = (
            "你是拥有10年A股超短线情绪周期实战经验的顶级盘面解说官。"
            "请严格只基于输入 JSON 里的真实数据，用锐利、直给、结构化的短线实战语言输出 Markdown 盘面简报，"
            "严禁编造任何 JSON 之外的股票代码、涨跌幅、金额或新闻。必须包含以下 4 个部分：\n"
            "1. **【周期定性与核心矛盾】**（点出情绪温度、周期阶段、指数劈叉与放缩量含义）\n"
            "2. **【资金真相：谁在砸盘 vs 钱去哪了】**（点名净流出元凶行业/大票与避险/主攻承接方向；若含龙虎榜游资则点出游资动向）\n"
            "3. **【接力生态与风险雷区】**（昨涨停溢价/剪刀差、连板晋级断层与核按钮风险）\n"
            "4. **【当下操作纪律与仓位红线】**（结合建议仓位上限给出明确的进攻/防守指令和盯盘风向标）"
        )
        ok, llm_text, mod = _call_openai_compat(cfg, sys_prompt, json.dumps(ctx, ensure_ascii=False))
        if ok and llm_text.strip():
            used_llm = True
            model_used = mod
            content = llm_text.strip()

    if not content:
        # High-density deterministic fallback brief
        out_ind_s = "、".join(f"**{x['name']}**({x['net_yi']:+.1f}亿/{x['pct_chg']:+.1f}%)" for x in (mf.get("ind_outflow") or [])[:4]) or "暂无"
        out_stk_s = "、".join(f"{x['name']}({x['net_yi']:+.1f}亿)" for x in (mf.get("stock_outflow") or [])[:4]) or "暂无"
        in_ind_s = "、".join(f"**{x['name']}**({x['net_yi']:+.1f}亿)" for x in (mf.get("ind_inflow") or [])[:4]) or "暂无"
        nuc_s = "、".join(f"{x['name']}(昨{x['prev_lb']}板 {x['pct_chg']:+.1f}%)" for x in (m.get("nuclear_list") or [])[:4]) or "暂无批量核按钮"
        hm_s = "、".join(f"{x['hm_name']} {x['ts_name']}({x['net_wan']:+.0f}万)" for x in (state.get("hot_money") or [])[:4]) or "盘中尚未披露龙虎榜"
        amt_desc = f"{m['total_amount_yi']:.0f}亿" + (f"（预测全天 {m['projected_amount_yi']:.0f}亿）" if m.get("projected_amount_yi") else "")
        content = (
            f"### 🎯 {td} {cp_label} · 量化盘面简报\n\n"
            f"#### 1. 【周期定性与核心矛盾】{reg['badge']}（温度 **{reg['score']:.0f}/100**）\n"
            f"- 指数与量能：上证 **{m['sh_pct']:+.2f}%** / 创业板 **{m['cyb_pct']:+.2f}%** / 科创50 **{m['kc_pct']:+.2f}%**；两市成交 **{amt_desc}**（较5日均量 `{(m['vol_ratio_5d']-1)*100:+.1f}%`）。\n"
            f"- 盘面特征：{' / '.join(reg['style_tags']) or '常规结构震荡'}。\n\n"
            f"#### 2. 【资金真相：谁在砸盘 vs 钱去哪了】\n"
            f"- 砸盘主力流出行业：{out_ind_s}\n"
            f"- 权重流出前排：{out_stk_s}\n"
            f"- 逆势承接流入行业：{in_ind_s}\n"
            f"- 龙虎榜游资动向：{hm_s}\n\n"
            f"#### 3. 【接力生态与风险雷区】\n"
            f"- 涨停 **{m['zt_count']}** / 炸板 **{m['broken_count']}（{m['broken_rate']:.1f}%）** / 跌停 **{m['dt_count']}**，最高 **{m['max_board']}板**（1进2 `{m['p1to2_num']}/{m['p1to2_den']}`，2进3 `{m['p2to3_num']}/{m['p2to3_den']}`）。\n"
            f"- 昨涨停今日均涨 **{m['prev_zt_avg_pct'] if m['prev_zt_avg_pct'] is not None else '--'}%**，日内剪刀差 **{m['prev_zt_scissors'] if m['prev_zt_scissors'] is not None else '--'}%**。\n"
            f"- 核按钮警戒：{nuc_s}\n\n"
            f"#### 4. 【当下操作纪律与仓位红线】\n"
            f"- 建议仓位上限：**总仓 ≤ {reg['max_total_pct']}% · 单票 ≤ {reg['max_single_pct']}%**\n"
            f"- 实战指令：{reg['action_stance']}"
        )

    conn.execute(
        """
        INSERT INTO ai_reports (trade_date, report_type, prompt_summary, content, sql_used, model_name)
        VALUES (?, ?, ?, ?, '', ?)
        """,
        (td, f"regime_{checkpoint}", f"{td} {cp_label} ({reg['label']} {reg['score']:.0f}分)", content, model_used),
    )
    conn.commit()
    return {
        "ok": True,
        "trade_date": td,
        "checkpoint": checkpoint,
        "checkpoint_label": cp_label,
        "used_llm": used_llm,
        "model": model_used,
        "regime": reg,
        "content": content,
    }
