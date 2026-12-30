"""
AlphaReview V3.5 — Dedicated Intraday Microstructure / MA5 / Call-Auction & SSP/SSN Monitor
(`backend/core/intraday_monitor.py`).

Unifies Topic 1 (#1 SSP/SSN inclusion), Topic 3 (#3 explicit attack precursor reporting),
Topic 4 (#8 mandatory proactive risk red cards), and Topic 5A (#6 dedicated scheduled intraday module):
  1. Active Holdings Deep Monitor (09:25 auction + VWAP + 1-min microstructure + MA5 + 8-dim Risk Red Cards)
  2. Active Mainline Sector & Leader Tracker (live surging/inflow boards + sector pre-ignition radar)
  3. Active SSP & SSN Actionable Radar (10cm >=30亿 only):
     - Morning ignition alerts (D+2~5 🔥反包点火 / ⚡抢筹博板 / 🚨滞涨出货)
     - Afternoon secondary pullback / MA5-hover stabilization setups (so SSP/SSN are never omitted!)
  4. Explicit Attack Precursor Section (`surge >=9%` & `broken` 10cm candidates explicitly separated,
     always reporting exact count — including explicitly stating "0 matches" when none qualify!)
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional

from backend.core.ai_hub import (
    _resolve_target_date,
    fetch_live_sector_rankings,
    run_0925_auction_checkup,
    run_batch_stock_checkup,
)
from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.pattern_normal import get_normal_config, scan_normal_candidates
from backend.core.pattern_special import (
    _count_trading_days_between,
    _get_trading_dates_up_to,
    get_point_in_time_market_regime,
    get_special_config,
    scan_special_candidates,
)
from backend.core.pattern_v32 import (
    compute_intraday_micro_batch,
    diagnose_call_auction_signal,
    fetch_call_auction_batch,
    resolve_pit_circ_mv_map,
)
from backend.core.risk_guard_radar import evaluate_stock_risk_cards


def scan_ssp_ssn_actionable(
    conn: sqlite3.Connection,
    trade_date: str,
    use_live: bool = False,
    limit: int = 20,
) -> Dict[str, Any]:
    """
    Scan ALL active 10cm (>=30亿) SSP & SSN pool entries and classify today's actionable setups:
      - `morning_ignites`: D+2~5 call-auction ignition (🔥反包点火 / ⚡抢筹博板)
      - `afternoon_setups`: holding above trigger_low & MA5-hover / shrinking stabilization without fishing-line
      - `risk_traps`: 🚨滞涨出货 / ⚠️后期爆量 / 跌破触发低点 / 钓鱼线
    """
    rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT e.pool_type, e.ts_code, e.name, e.industry, e.board_type,
                   e.first_special_date, e.latest_special_date, e.entered_ssp_date,
                   e.last_zt_date, e.trigger_close, e.trigger_low, e.pattern_grade,
                   e.pattern_score, e.hit_count, e.status, e.meta_json,
                   sb.circ_mv AS sb_circ_mv
            FROM special_pool_entries e
            LEFT JOIN stock_basic sb ON e.ts_code = sb.ts_code
            WHERE e.pool_type IN ('ssp', 'ssn')
              AND e.status IN ('active', 'breakout')
              AND e.board_type = 'main'
            ORDER BY e.pattern_score DESC
            """
        ).fetchall()
    ]
    if not rows:
        return {
            "total_10cm_pool": 0,
            "ssp_count": 0,
            "ssn_count": 0,
            "morning_ignites": [],
            "afternoon_setups": [],
            "risk_traps": [],
            "empty_notice": "当前活跃 SSP/SSN 10cm 池为空。",
        }

    codes = sorted({r["ts_code"] for r in rows})
    pit_mv_map = resolve_pit_circ_mv_map(conn, codes, trade_date)
    q_map: Dict[str, Dict[str, Any]] = {}
    if use_live:
        try:
            q_map = {q["ts_code"]: q for q in (fetch_tencent_batch(codes).get("quotes") or [])}
        except Exception:
            q_map = {}

    # Filter >= 30亿 strictly
    valid_rows = []
    for r in rows:
        tc = r["ts_code"]
        lq_mv = float((q_map.get(tc) or {}).get("circ_mv") or 0.0) if use_live else 0.0
        mv = lq_mv if lq_mv > 0 else float(pit_mv_map.get(tc) or r.get("sb_circ_mv") or 0.0)
        if 0 < mv < 30.0:
            continue
        r["_mv"] = round(mv, 1) if mv > 0 else None
        valid_rows.append(r)

    if not valid_rows:
        return {
            "total_10cm_pool": 0,
            "ssp_count": 0,
            "ssn_count": 0,
            "morning_ignites": [],
            "afternoon_setups": [],
            "risk_traps": [],
            "empty_notice": "当前活跃 SSP/SSN 池无 ≥30亿 10cm 标的。",
        }

    vcodes = sorted({r["ts_code"] for r in valid_rows})
    d12 = _get_trading_dates_up_to(conn, trade_date, limit=12)
    bars_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if d12:
        ph_d = ",".join("?" for _ in d12)
        ph_c = ",".join("?" for _ in vcodes)
        for b in conn.execute(
            f"""
            SELECT ts_code, trade_date, open, high, low, close, pre_close, pct_chg, vol, amount
            FROM daily_bars
            WHERE trade_date IN ({ph_d}) AND ts_code IN ({ph_c})
            ORDER BY ts_code, trade_date ASC
            """,
            [*d12, *vcodes],
        ).fetchall():
            bars_map[b["ts_code"]].append(dict(b))

    auc_map = fetch_call_auction_batch(conn, vcodes, target_date=trade_date, use_live=use_live)
    micro_map = compute_intraday_micro_batch(vcodes, target_date=trade_date, use_live=use_live)
    regime_info = get_point_in_time_market_regime(conn, trade_date, use_live_quotes=use_live)
    reg_name = str((regime_info or {}).get("regime") or "")

    morning_ignites: List[Dict[str, Any]] = []
    afternoon_setups: List[Dict[str, Any]] = []
    risk_traps: List[Dict[str, Any]] = []

    for r in valid_rows:
        tc = r["ts_code"]
        q = q_map.get(tc) or {}
        blist = bars_map.get(tc) or []
        closes = [float(b["close"]) for b in blist if b.get("close")]
        lows = [float(b["low"]) for b in blist if b.get("low")]
        vols = [float(b["vol"]) for b in blist if b.get("vol")]

        cur_p = float(q.get("price") or (closes[-1] if closes else 0.0) or 0.0)
        cur_low = float(q.get("low") or (lows[-1] if lows else 0.0) or 0.0)
        cur_pct = float(q["pct_chg"]) if q.get("pct_chg") is not None else (float(blist[-1]["pct_chg"]) if blist else 0.0)
        ma5 = round(sum(closes[-5:]) / min(5, len(closes)), 2) if len(closes) >= 3 else 0.0
        prev_ma5 = round(sum(closes[-6:-1]) / 5.0, 2) if len(closes) >= 6 else 0.0
        ma10 = round(sum(closes[-10:]) / min(10, len(closes)), 2) if len(closes) >= 5 else 0.0
        ma5_rising = bool(ma5 > 0 and prev_ma5 > 0 and ma10 > 0 and ma5 > prev_ma5 and ma5 > ma10)
        ma5_hover = bool(ma5_rising and cur_low >= ma5 and cur_p <= ma5 * 1.04)

        trig_low = float(r.get("trigger_low") or 0.0)
        trig_close = float(r.get("trigger_close") or 0.0)
        hold_trig_low = bool(trig_low <= 0 or cur_p >= trig_low * 0.992)
        dist_trig_pct = round((cur_p / trig_close - 1.0) * 100.0, 2) if (trig_close > 0 and cur_p > 0) else None
        days_since_zt = _count_trading_days_between(conn, str(r.get("last_zt_date") or ""), trade_date)
        days_tracked = _count_trading_days_between(conn, str(r.get("latest_special_date") or ""), trade_date)

        # Volume vs previous day
        vol_vs_prev = None
        if len(vols) >= 2 and vols[-2] > 0:
            vol_vs_prev = round(vols[-1] / vols[-2], 2)

        vwap = None
        vs_vwap = None
        if q.get("amount_wan") and q.get("vol") and float(q["vol"]) > 0 and cur_p > 0:
            vwap = round((float(q["amount_wan"]) * 100.0) / float(q["vol"]), 2)
            vs_vwap = round((cur_p / vwap - 1.0) * 100.0, 2) if vwap > 0 else None

        ai = auc_map.get(tc) or {}
        adiag = diagnose_call_auction_signal(
            "pullback",
            open_pct=ai.get("open_pct"),
            auc_ratio_pct=ai.get("auc_ratio_pct"),
            auc_mult=ai.get("auc_mult"),
            days_since_zt=days_since_zt,
        )
        mi = micro_map.get(tc) or {}
        meta = {}
        try:
            meta = json.loads(r.get("meta_json") or "{}")
        except Exception:
            meta = {}

        entry = {
            "pool_type": r["pool_type"].upper(),
            "ts_code": tc,
            "name": r["name"],
            "industry": r["industry"] or "",
            "circ_mv_yi": r["_mv"],
            "grade": r["pattern_grade"],
            "score": r["pattern_score"],
            "trigger_type": meta.get("trigger_type") or "zt",
            "entered_date": r.get("entered_ssp_date") or r.get("latest_special_date"),
            "days_tracked": days_tracked,
            "days_since_zt": days_since_zt,
            "price": round(cur_p, 2) if cur_p > 0 else None,
            "pct_chg": round(cur_pct, 2),
            "dist_trigger_close_pct": dist_trig_pct,
            "hold_trigger_low": hold_trig_low,
            "ma5": ma5 or None,
            "ma5_hover": ma5_hover,
            "vs_vwap_pct": vs_vwap,
            "vol_vs_prev": vol_vs_prev,
            "auction_tag": adiag.get("auction_tag") or "",
            "auction_open_pct": ai.get("open_pct"),
            "auc_ratio_pct": ai.get("auc_ratio_pct"),
            "micro_tag": mi.get("micro_tag") or "",
            "fishing_line": bool(mi.get("fishing_line")),
        }

        # V3.5 Empirically Verified SSP/SSN Traps (2025H2–2026H2 clean PIT audit):
        #   - Auction danger / fishing line / breakdown below trigger_low
        #   - Chasing big rally (+5%..+9.5%) or high-volume bounce (vol >= 1.5x & pct >= +0.5%: -0.28% 0/3 pos)
        #   - Ice/Climax MA5 hover (catch-up-drop trap: SSP -0.29%, SSN -0.60% / T+5 -2.53%)
        #   - Late D+6+ decay in SSP/SSN
        is_chasing_yang = bool(cur_pct >= 5.0 or (vol_vs_prev is not None and vol_vs_prev >= 1.5 and cur_pct >= 0.5))
        is_non_osc_ma5 = bool(reg_name != "震荡" and ma5_hover)
        if adiag.get("auction_level") == "danger" or mi.get("fishing_line") or not hold_trig_low or is_chasing_yang or is_non_osc_ma5:
            reasons = []
            if adiag.get("auction_level") == "danger":
                reasons.append(adiag.get("auction_tag"))
            if mi.get("fishing_line"):
                reasons.append("钓鱼线诱多")
            if not hold_trig_low:
                reasons.append(f"跌破入池低点({trig_low:.2f})")
            if is_chasing_yang:
                reasons.append(f"放量/大阳追高陷阱({cur_pct:+.1f}%)")
            if is_non_osc_ma5:
                reasons.append(f"{reg_name}日MA5悬空补跌陷阱")
            entry["trap_reason"] = " + ".join(x for x in reasons if x)
            risk_traps.append(entry)
            continue

        if adiag.get("auction_level") in ("ignite", "good") and 1 <= days_since_zt <= 5:
            entry["signal_reason"] = f"早盘{adiag.get('auction_tag')} (距板D+{days_since_zt}, 竞昨比{ai.get('auc_ratio_pct')}%)"
            morning_ignites.append(entry)

        # V3.8 Transparent SSP/SSN Afternoon Setups:
        # Surface all clean D+1..5 setups holding trigger_low (no black-box score gating, no silent hiding!).
        # Macro regime caution (non-震荡 MA5 hover) is attached as a clear note rather than silently hiding candidates.
        is_zt_trig = (entry["trigger_type"] == "zt")
        if 1 <= days_tracked <= 5 and hold_trig_low:
            setup_reasons = []
            setup_priority = 0
            if ma5_hover and (entry["pool_type"] == "SSN" or is_zt_trig):
                lbl = f"📈{entry['pool_type']}沿MA5悬空" if reg_name == "震荡" else f"📈{entry['pool_type']}沿MA5({reg_name}注意防守)"
                setup_reasons.append(lbl)
                setup_priority += 20
            if 1 <= days_tracked <= 3 and vol_vs_prev is not None and vol_vs_prev < 1.0 and -2.5 <= cur_pct <= 3.5:
                setup_reasons.append(f"D+{days_tracked}二次缩量企稳({vol_vs_prev:.2f}x)")
                setup_priority += 15
            if cur_p >= ma5 > 0 and not ma5_hover and -2.0 <= cur_pct <= 3.0 and (vol_vs_prev is None or vol_vs_prev <= 1.15):
                setup_reasons.append("站稳MA5缩量横盘")
                setup_priority += 8
            if setup_reasons:
                if mi.get("micro_tag") == "早盘洗筹":
                    setup_reasons.append("🧼1min早盘洗筹")
                    setup_priority += 4
                if vs_vwap is not None and vs_vwap >= -0.2:
                    setup_reasons.append(f"站稳VWAP({vs_vwap:+.1f}%)")
                    setup_priority += 2
                entry["setup_score"] = round(float(setup_priority), 1)
                entry["setup_reasons"] = setup_reasons
                afternoon_setups.append(entry)

    morning_ignites.sort(key=lambda x: (-(x.get("auc_ratio_pct") or 0.0), -(x.get("score") or 0.0)))
    afternoon_setups.sort(key=lambda x: (-(x.get("setup_score") or 0.0), -(x.get("score") or 0.0)))
    risk_traps.sort(key=lambda x: -(x.get("score") or 0.0))

    return {
        "total_10cm_pool": len(valid_rows),
        "ssp_count": sum(1 for x in valid_rows if x["pool_type"] == "ssp"),
        "ssn_count": sum(1 for x in valid_rows if x["pool_type"] == "ssn"),
        "morning_ignites": morning_ignites[:limit],
        "afternoon_setups": afternoon_setups[:limit],
        "risk_traps": risk_traps[:limit],
    }


def run_intraday_combat_monitor(
    conn: sqlite3.Connection,
    *,
    trade_date: Optional[str] = None,
    live: Optional[bool] = None,
    extra_watch: Optional[List[str]] = None,
    include_patterns: bool = True,
) -> Dict[str, Any]:
    """
    Dedicated Intraday Monitor combining:
      - Holdings (09:25 auction + VWAP + 1-min micro + MA5 + Mandatory 8-dim Risk Cards)
      - Mainline Live Sectors & Pre-Ignition Radar
      - SSP / SSN Actionable Radar (Morning Ignite + Afternoon Secondary Setups)
      - Explicit Attack Precursors (`surge >=9%` & `broken` 10cm, never silently hidden)
      - Top Special / Normal Picks all audited by `evaluate_stock_risk_cards`
    """
    t0 = time.time()
    td, auto_live = _resolve_target_date(conn, trade_date)
    use_live = auto_live if live is None else bool(live)

    regime_info = get_point_in_time_market_regime(conn, td, use_live_quotes=use_live)
    sectors = fetch_live_sector_rankings(conn, limit=12, force=False)

    # 1. Holdings full checkup + mandatory Risk Red Cards
    holding_codes = [
        r["ts_code"]
        for r in conn.execute("SELECT ts_code FROM active_positions WHERE status='holding'").fetchall()
    ]
    watch_codes = list(holding_codes)
    for w in (extra_watch or []):
        if w not in watch_codes:
            watch_codes.append(w)

    holdings_checkup = run_batch_stock_checkup(conn, watch_codes, trade_date=td, live=use_live) if watch_codes else {"items": []}
    holdings_risk = evaluate_stock_risk_cards(conn, watch_codes, mode="auto", trade_date=td, live=use_live) if watch_codes else {"items": []}
    risk_by_code = {x["ts_code"]: x for x in (holdings_risk.get("items") or [])}
    for it in (holdings_checkup.get("items") or []):
        it["risk_audit"] = risk_by_code.get(it["ts_code"])

    # 2. 09:25 Call-Auction quick context
    auction_ctx = run_0925_auction_checkup(conn, trade_date=td, live=use_live, extra_stocks=extra_watch, include_prev_zt=False)

    # 3. SSP / SSN Actionable Radar (wider pool: up to 20 choices)
    ssp_ssn = scan_ssp_ssn_actionable(conn, td, use_live=use_live, limit=20)

    # 4. Special / Normal + Explicit Attack Precursors (`surge` & `broken`)
    patterns_block: Dict[str, Any] = {}
    precursor_block: Dict[str, Any] = {
        "special_surge9": [],
        "special_broken": [],
        "normal_surge9": [],
        "normal_broken": [],
        "status_note": "",
    }
    sector_ignition: List[Dict[str, Any]] = []
    if include_patterns:
        sp = scan_special_candidates(conn, target_date=td, cfg=get_special_config(conn), use_live_quotes=use_live)
        nm = scan_normal_candidates(conn, target_date=td, cfg=get_normal_config(conn), use_live_quotes=use_live)
        sector_ignition = (sp.get("sector_ignition") or [])[:8]

        sp_10 = [m for m in (sp.get("matches") or []) if not m.get("ref_only")]
        nm_10 = [m for m in (nm.get("matches") or []) if not m.get("ref_only")]

        def _brief(m: Dict[str, Any], is_normal: bool = False) -> Dict[str, Any]:
            return {
                "ts_code": m["ts_code"],
                "name": m["name"],
                "industry": m.get("industry", ""),
                "grade": m.get("pattern_grade"),
                "score": m.get("pattern_score"),
                "close": m.get("close"),
                "pct_chg": m.get("pct_chg"),
                "above_ma5": bool(m.get("above_ma5", False)),
                "close_vs_ma5_pct": m.get("close_vs_ma5_pct"),
                "theme_resonance": bool(m.get("theme_resonance", False)),
                "pos_tag": m.get("pos_tag", ""),
                "trigger_type": m.get("trigger_type", "zt"),
                "trigger_label": m.get("trigger_label", "涨停"),
                "trigger_high_pct": m.get("trigger_high_pct"),
                "shrink_pct": m.get("shrink_pct"),
                "trf_20d": m.get("trf_20d"),
                "crash_rebound": m.get("crash_rebound", False),
                "wave2_seq_tag": m.get("wave2_seq_tag", ""),
                "wave_tag": m.get("wave_tag", ""),
                "ma5_trend_tag": m.get("ma5_trend_tag", ""),
                "burst_tag": m.get("burst_tag", ""),
                "micro_tag": m.get("micro_tag", ""),
                "subtype": m.get("subtype_code", "") if is_normal else m.get("doji_shape", ""),
                "circ_mv_yi": m.get("circ_mv"),
            }

        precursor_block["special_surge9"] = [_brief(m) for m in sp_10 if m.get("trigger_type") == "surge"][:12]
        precursor_block["special_broken"] = [_brief(m) for m in sp_10 if m.get("trigger_type") == "broken"][:12]
        precursor_block["normal_surge9"] = [_brief(m, True) for m in nm_10 if m.get("trigger_type") == "surge"][:12]
        precursor_block["normal_broken"] = [_brief(m, True) for m in nm_10 if m.get("trigger_type") == "broken"][:12]

        tot_prec = (
            len(precursor_block["special_surge9"])
            + len(precursor_block["special_broken"])
            + len(precursor_block["normal_surge9"])
            + len(precursor_block["normal_broken"])
        )
        if tot_prec == 0:
            precursor_block["status_note"] = f"今日 ({td}) 10cm ≥30亿 池中无符合条件的冲高≥9%试盘或炸板回调标的。"
        else:
            precursor_block["status_note"] = (
                f"今日 ({td}) 攻击前驱共命中 {tot_prec} 只："
                f"Special(冲高9%+: {len(precursor_block['special_surge9'])}, 炸板: {len(precursor_block['special_broken'])}) · "
                f"Normal(冲高9%+: {len(precursor_block['normal_surge9'])}, 炸板: {len(precursor_block['normal_broken'])})"
            )

        # V3.8 Broader Choice Pool: audit top 12 Special + top 12 Normal + top 8 SSP/SSN (up to 32 candidates!)
        top_cand_codes = []
        for lst in (sp_10[:12], nm_10[:12], ssp_ssn.get("afternoon_setups", [])[:8]):
            for it in lst:
                if it["ts_code"] not in top_cand_codes:
                    top_cand_codes.append(it["ts_code"])
        cand_risk = evaluate_stock_risk_cards(conn, top_cand_codes[:32], mode="candidate", trade_date=td, live=use_live) if top_cand_codes else {"items": []}
        cand_risk_map = {x["ts_code"]: x for x in (cand_risk.get("items") or [])}

        patterns_block = {
            "special_10cm_total": len(sp_10),
            "normal_10cm_total": len(nm_10),
            "special_top": [{**_brief(m), "risk_audit": cand_risk_map.get(m["ts_code"])} for m in sp_10[:20]],
            "normal_top": [{**_brief(m, True), "risk_audit": cand_risk_map.get(m["ts_code"])} for m in nm_10[:20]],
        }

    return {
        "trade_date": td,
        "is_live": use_live,
        "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "market_regime": regime_info,
        "holdings_monitor": holdings_checkup.get("items") or [],
        "auction_summary": auction_ctx.get("summary") or {},
        "mainline_sectors": {
            "concept_gainers": (sectors.get("concept_gainers") or [])[:10],
            "concept_inflow": (sectors.get("concept_inflow") or [])[:8],
            "concept_losers": (sectors.get("concept_losers") or [])[:6],
            "sector_ignition": sector_ignition,
        },
        "ssp_ssn_radar": ssp_ssn,
        "attack_precursors": precursor_block,
        "patterns_with_risk": patterns_block,
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }
