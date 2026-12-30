"""
AlphaReview V3.5 — Active Risk Red-Card Engine (`backend/core/risk_guard_radar.py`).

Designed for Topic 4 (#8): Proactive, mandatory risk interrogation BEFORE any buy recommendation,
position switch, or holding review — never relying on trader intuition alone.

Audits every stock across 8 deterministic dimensions (zero look-ahead <= trade_date):
  1. Universe / Liquidity Hard Boundary (ST, STAR, BSE, 20cm ref-only, circ_mv < 30亿)
  2. Board Gene & Post-ZT Distribution Toxicity (放量烂板 / 撤单漏单 / 次日放量巨阴 / 近期跌停破位)
  3. Wave Position & Overextension (3波+/翻倍高位 / 二波箱体 / 冰点MA5悬空补跌陷阱)
  4. Intraday Microstructure & VWAP Weakness (10:30-14:00 钓鱼线诱多 / 压制VWAP / 冲高大幅回落)
  5. 09:25 Call-Auction Traps + Anti-Panic Shield (滞涨出货 / 高开爆量兑现 / 恐慌出清别割地板)
  6. Main Moneyflow & LHB Seat Selling Pressure (近2日主力持续大幅流出 / 龙虎榜砸盘)
  7. Sector Contagion & Anchor Negative Feedback (同业跌停潮 / 锚定核心核按钮或炸板)
  8. Announcements & Market Water-Level Gate (减持/问询/解禁/亏损公告 + 高潮/周内首冰开仓红灯)

Returns structured `red_cards`, `amber_cards`, `anti_panic_shields`, `risk_score (0-100)`,
and a crisp `verdict`: `VETO` | `CAUTION` | `PASS`.
"""
from __future__ import annotations

import datetime
import sqlite3
from collections import defaultdict
from typing import Any, Dict, List, Optional

from backend.core.ai_hub import _resolve_stock_inputs, _resolve_target_date
from backend.core.feed.live_zt_pool import fetch_live_zt_ladder
from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.pattern_special import _get_trading_dates_up_to, get_point_in_time_market_regime
from backend.core.pattern_v32 import (
    compute_intraday_micro_batch,
    compute_wave_position_batch,
    diagnose_call_auction_signal,
    fetch_call_auction_batch,
    resolve_pit_circ_mv_map,
    resolve_pit_st_set,
)
from backend.core.zt_metrics import compute_zt_derived_metrics


def _make_card(dim: str, code: str, title: str, detail: str, weight: int) -> Dict[str, Any]:
    return {
        "dimension": dim,
        "code": code,
        "title": title,
        "detail": detail,
        "weight": weight,
    }


def evaluate_stock_risk_cards(
    conn: sqlite3.Connection,
    codes_or_names: Optional[List[str]] = None,
    *,
    mode: str = "candidate",  # 'candidate' | 'holding' | 'auto'
    trade_date: Optional[str] = None,
    live: Optional[bool] = None,
    include_holdings: bool = False,
    include_l2: bool = False,
    l2_mode: str = "auto",
    strategy_hints: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    Run mandatory 8-dimension proactive risk audit on target stocks (and/or active holdings).
    Strictly zero-look-ahead (`<= trade_date`).
    """
    td, auto_live = _resolve_target_date(conn, trade_date)
    use_live = auto_live if live is None else bool(live)

    # Load active holdings map (for holding-mode stop-loss & anti-panic checks)
    holdings_map: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute(
        "SELECT ts_code, name, cost_price, position_pct, shares, buy_date, thesis FROM active_positions WHERE status='holding'"
    ).fetchall():
        holdings_map[r["ts_code"]] = dict(r)

    # Load latest active trade plans (to inspect preset defense/stop prices)
    plan_stop_map: Dict[str, float] = {}
    for r in conn.execute(
        """
        SELECT ts_code, defense_price, trade_date
        FROM trade_plans
        WHERE status != 'archived' AND defense_price IS NOT NULL AND defense_price > 0
        ORDER BY trade_date DESC, id DESC
        """
    ).fetchall():
        if r["ts_code"] not in plan_stop_map:
            plan_stop_map[r["ts_code"]] = float(r["defense_price"])

    raw_inputs = list(codes_or_names or [])
    if include_holdings or not raw_inputs:
        for hcode in holdings_map.keys():
            if hcode not in raw_inputs:
                raw_inputs.append(hcode)

    codes = _resolve_stock_inputs(conn, raw_inputs)
    regime_info = get_point_in_time_market_regime(conn, td, use_live_quotes=use_live)
    if not codes:
        return {
            "trade_date": td,
            "is_live": use_live,
            "market_regime": regime_info,
            "summary": {"total": 0, "veto": 0, "caution": 0, "pass": 0},
            "items": [],
        }

    c_ph = ",".join("?" for _ in codes)
    sb_map = {
        r["ts_code"]: dict(r)
        for r in conn.execute(
            f"SELECT ts_code, name, industry, board, circ_mv, is_st FROM stock_basic WHERE ts_code IN ({c_ph})",
            codes,
        ).fetchall()
    }

    pit_mv_map = resolve_pit_circ_mv_map(conn, codes, td)
    pit_st_set = resolve_pit_st_set(conn, codes, td)

    l2_map: Dict[str, Dict[str, Any]] = {}
    if include_l2 and codes:
        try:
            from backend.core.feed.super_l2 import evaluate_l2_microstructure

            l2_res = evaluate_l2_microstructure(
                conn,
                codes,
                mode=l2_mode,
                trade_date=td,
                live=use_live,
                strategy_hints=strategy_hints,
            )
            l2_map = l2_res.get("items") or {}
        except Exception:
            l2_map = {}

    q_map: Dict[str, Dict[str, Any]] = {}
    if use_live:
        try:
            q_map = {q["ts_code"]: q for q in (fetch_tencent_batch(codes).get("quotes") or [])}
        except Exception:
            q_map = {}

    d12 = _get_trading_dates_up_to(conn, td, limit=12)
    d10 = d12[-10:] if len(d12) >= 10 else d12
    d5 = d12[-5:] if len(d12) >= 5 else d12
    d3 = d12[-3:] if len(d12) >= 3 else d12

    bars_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if d12:
        ph_d = ",".join("?" for _ in d12)
        for r in conn.execute(
            f"""
            SELECT ts_code, trade_date, open, high, low, close, pre_close, pct_chg, vol, amount
            FROM daily_bars
            WHERE trade_date IN ({ph_d}) AND ts_code IN ({c_ph})
            ORDER BY ts_code, trade_date ASC
            """,
            [*d12, *codes],
        ).fetchall():
            bars_map[r["ts_code"]].append(dict(r))

    # Recent ZT gene in past 10 trading days
    zt_gene_map: Dict[str, Dict[str, Any]] = {}
    if d10:
        ph_d10 = ",".join("?" for _ in d10)
        for r in conn.execute(
            f"""
            SELECT ts_code, trade_date, open_times, seal_amount, lu_limit_order,
                   turnover_amount, board_turnover_amount, post_seal_turnover_amount,
                   circ_mv, free_float, seal_style, lianban_days
            FROM limit_up_records
            WHERE trade_date IN ({ph_d10}) AND ts_code IN ({c_ph})
            ORDER BY trade_date DESC
            """,
            [*d10, *codes],
        ).fetchall():
            if r["ts_code"] not in zt_gene_map:
                d = dict(r)
                derived = compute_zt_derived_metrics(
                    seal_amount=d.get("seal_amount"),
                    max_seal_amount=d.get("lu_limit_order"),
                    turnover_amount=d.get("turnover_amount"),
                    board_turnover_amount=d.get("board_turnover_amount"),
                    post_seal_turnover_amount=d.get("post_seal_turnover_amount"),
                    circ_mv=d.get("circ_mv"),
                    free_float=d.get("free_float"),
                    open_times=int(d.get("open_times") or 0),
                    seal_style=d.get("seal_style") or "",
                )
                d["zt_quality_tag"] = derived.get("zt_quality_tag") or ""
                d["seal_retain_ratio"] = derived.get("seal_retain_ratio")
                zt_gene_map[r["ts_code"]] = d

    # Recent broken-board records in past 5 trading days
    zb_recent_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if d5:
        ph_d5 = ",".join("?" for _ in d5)
        for r in conn.execute(
            f"""
            SELECT ts_code, trade_date, pct_chg, drawdown_from_high, open_times
            FROM broken_board_records
            WHERE trade_date IN ({ph_d5}) AND ts_code IN ({c_ph})
            ORDER BY trade_date DESC
            """,
            [*d5, *codes],
        ).fetchall():
            zb_recent_map[r["ts_code"]].append(dict(r))

    # Moneyflow last 3 days
    mf_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if d3:
        ph_d3 = ",".join("?" for _ in d3)
        for r in conn.execute(
            f"""
            SELECT ts_code, trade_date, net_amount, net_amount_rate, buy_elg_amount
            FROM moneyflow_daily
            WHERE trade_date IN ({ph_d3}) AND ts_code IN ({c_ph})
            ORDER BY trade_date DESC
            """,
            [*d3, *codes],
        ).fetchall():
            mf_map[r["ts_code"]].append(dict(r))

    # LHB last 3 days
    lhb_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if d3:
        ph_d3 = ",".join("?" for _ in d3)
        for r in conn.execute(
            f"""
            SELECT ts_code, trade_date, reason, net_buy
            FROM dragon_tiger_records
            WHERE trade_date IN ({ph_d3}) AND ts_code IN ({c_ph})
            ORDER BY trade_date DESC
            """,
            [*d3, *codes],
        ).fetchall():
            lhb_map[r["ts_code"]].append(dict(r))

    # Announcements last 10 calendar days (negative / risk alerts)
    ann_cut = (datetime.date.fromisoformat(td) - datetime.timedelta(days=10)).isoformat()
    neg_ann_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date, title, sentiment, tags_json
        FROM stock_announcements
        WHERE ts_code IN ({c_ph}) AND trade_date >= ? AND trade_date <= ?
        ORDER BY trade_date DESC
        """,
        [*codes, ann_cut, td],
    ).fetchall():
        title = str(r["title"] or "")
        sent = str(r["sentiment"] or "neutral")
        risk_kw = any(
            k in title
            for k in ("减持", "问询", "立案", "处罚", "警示函", "监管函", "亏损", "预亏", "解禁", "质押", "退市", "ST", "违规", "诉讼", "终止")
        )
        if sent == "negative" or risk_kw:
            neg_ann_map[r["ts_code"]].append({"date": r["trade_date"], "title": title})

    # Industry limit-down contagion on trade_date
    ind_dt_map: Dict[str, List[str]] = defaultdict(list)
    if use_live:
        try:
            lzt = fetch_live_zt_ladder(conn, include_st=False)
            for dt_it in (lzt.get("dt_items") or []):
                ind_k = str(dt_it.get("industry") or "").strip()
                if ind_k:
                    ind_dt_map[ind_k].append(str(dt_it.get("name") or dt_it.get("ts_code") or ""))
        except Exception:
            pass
    if not ind_dt_map:
        for r in conn.execute(
            """
            SELECT COALESCE(NULLIF(d.industry, ''), sb.industry, '') AS ind,
                   COALESCE(NULLIF(d.name, ''), sb.name, d.ts_code) AS nm
            FROM limit_down_records d
            LEFT JOIN stock_basic sb ON d.ts_code = sb.ts_code
            WHERE d.trade_date = ? AND COALESCE(sb.is_st, 0) = 0
            """,
            (td,),
        ).fetchall():
            if r["ind"]:
                ind_dt_map[r["ind"]].append(r["nm"])

    # Anchors top 3 + their latest/live performance
    anchor_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    all_anchor_codes: set = set()
    for r in conn.execute(
        f"""
        SELECT l.ts_code, l.anchor_code, sb.name AS anchor_name, l.base_score
        FROM stock_anchor_links l
        LEFT JOIN stock_basic sb ON l.anchor_code = sb.ts_code
        WHERE l.ts_code IN ({c_ph})
        ORDER BY l.ts_code, l.base_score DESC
        """,
        codes,
    ).fetchall():
        if len(anchor_map[r["ts_code"]]) < 3:
            anchor_map[r["ts_code"]].append({"ts_code": r["anchor_code"], "name": r["anchor_name"] or r["anchor_code"]})
            all_anchor_codes.add(r["anchor_code"])

    anchor_pct_map: Dict[str, float] = {}
    if all_anchor_codes:
        ac_list = sorted(all_anchor_codes)
        if use_live:
            try:
                for aq in (fetch_tencent_batch(ac_list).get("quotes") or []):
                    if aq.get("pct_chg") is not None:
                        anchor_pct_map[aq["ts_code"]] = float(aq["pct_chg"])
            except Exception:
                pass
        missing_ac = [c for c in ac_list if c not in anchor_pct_map]
        if missing_ac:
            ph_ac = ",".join("?" for _ in missing_ac)
            for r in conn.execute(
                f"SELECT ts_code, pct_chg FROM daily_bars WHERE trade_date = ? AND ts_code IN ({ph_ac})",
                [td, *missing_ac],
            ).fetchall():
                anchor_pct_map[r["ts_code"]] = float(r["pct_chg"] or 0.0)

    # Wave + 1-min microstructure + 09:25 call auction
    wave_map = compute_wave_position_batch(conn, codes, td, live_quote_map=q_map if use_live else None)
    micro_map = compute_intraday_micro_batch(codes, target_date=td, use_live=use_live)
    auction_map = fetch_call_auction_batch(conn, codes, target_date=td, use_live=use_live)

    items_out: List[Dict[str, Any]] = []
    veto_cnt = caution_cnt = pass_cnt = 0

    reg_name = str((regime_info or {}).get("regime") or "")
    reg_sub = str((regime_info or {}).get("ice_sub") or "")
    zt_cnt_today = (regime_info or {}).get("zt_cnt")

    for tc in codes:
        sb = sb_map.get(tc, {})
        name = str(sb.get("name") or tc)
        board = str(sb.get("board") or "main")
        industry = str(sb.get("industry") or "")
        q = q_map.get(tc, {})
        blist = bars_map.get(tc, [])
        holding = holdings_map.get(tc)
        eff_mode = "holding" if (mode == "holding" or (mode == "auto" and holding)) else "candidate"

        # Resolve PIT circ_mv
        lq_mv = float(q.get("circ_mv") or 0.0) if use_live else 0.0
        eff_mv = lq_mv if lq_mv > 0 else float(pit_mv_map.get(tc) or (zt_gene_map.get(tc) or {}).get("circ_mv") or sb.get("circ_mv") or 0.0)
        is_st_pit = bool(tc in pit_st_set or int(sb.get("is_st") or 0) == 1 or "ST" in name.upper())

        red_cards: List[Dict[str, Any]] = []
        amber_cards: List[Dict[str, Any]] = []
        shields: List[Dict[str, Any]] = []

        # ------------------------------------------------------------------
        # 1. Universe / Liquidity Hard Boundary
        # ------------------------------------------------------------------
        if is_st_pit:
            red_cards.append(_make_card("交易池红线", "ST_VETO", "ST / 退市风险股", f"{name} 处于 ST/风险警示状态，永久排除。", 45))
        if board in ("star", "bse"):
            red_cards.append(_make_card("交易池红线", "BOARD_VETO", f"非主板标的 ({board})", "永久排除科创板与北交所。", 45))
        elif board == "chinext":
            red_cards.append(_make_card("交易池红线", "CHINEXT_REF_ONLY", "20cm 创业板（仅作主线参考）", "资金边界禁买 20cm，只作板块风向标，严禁列为实买。", 40))
        if 0 < eff_mv < 30.0:
            red_cards.append(_make_card("交易池红线", "MICRO_CAP_VETO", f"流通市值踩 <30亿 红线 ({eff_mv:.1f}亿)", "微盘流动性与暴雷风险极高，永久一票否决。", 40))

        # ------------------------------------------------------------------
        # 2. Board Gene & Post-ZT Distribution Toxicity
        # ------------------------------------------------------------------
        zg = zt_gene_map.get(tc)
        if zg:
            qtag = str(zg.get("zt_quality_tag") or "")
            ot = int(zg.get("open_times") or 0)
            retain = zg.get("seal_retain_ratio")
            if qtag in ("缩量一字", "放量一字") or str(zg.get("seal_style") or "") == "yizi":
                red_cards.append(
                    _make_card(
                        "封板毒基因",
                        "YIZI_NO_TURNOVER",
                        f"前期为一字无换手板 ({zg['trade_date']} {qtag or '一字板'})",
                        "V3.5 实证：一字板回调 25H2–26H2 三期全负（Special -0.30%~-0.63%），筹码断层极易获利盘集中砸盘。",
                        28,
                    )
                )
            elif qtag == "放量烂板" or ot >= 4:
                if reg_name == "高潮":
                    red_cards.append(
                        _make_card(
                            "封板毒基因",
                            "ROTTEN_BOARD_CLIMAX",
                            f"高潮期存在放量烂板 ({zg['trade_date']} {ot}次开板)",
                            "高潮市叠加多炸烂板次日分歧大面率高，严防退潮补跌。",
                            28,
                        )
                    )
                else:
                    amber_cards.append(
                        _make_card(
                            "封板分歧提醒",
                            "ROTTEN_BOARD_AMBER",
                            f"近期存在多开烂板 ({zg['trade_date']} {ot}次开板)",
                            "10cm ≥30亿 震荡市烂板并非绝对禁区，但须严看次日是否放巨量砸阴及板块承接。",
                            14,
                        )
                    )
            elif qtag == "撤单漏单" or (retain is not None and float(retain) < 15.0):
                amber_cards.append(
                    _make_card(
                        "封板毒基因",
                        "SEAL_LEAK",
                        f"涨停日撤单漏单 (封单留存 {retain}%)",
                        f"{zg['trade_date']} 涨停封单大幅衰减，承接纯度偏弱，需配强主线确认。",
                        16,
                    )
                )

            # Check next day after ZT for massive distribution bar (vol >= 2.3x & drop <= -3%)
            zt_d = zg["trade_date"]
            for idx_b, b in enumerate(blist):
                if b["trade_date"] == zt_d and idx_b + 1 < len(blist):
                    nxt = blist[idx_b + 1]
                    v_zt = float(b.get("vol") or 0.0)
                    v_nxt = float(nxt.get("vol") or 0.0)
                    nxt_pct = float(nxt.get("pct_chg") or 0.0)
                    if v_zt > 0 and v_nxt >= v_zt * 2.3 and nxt_pct <= -3.0:
                        red_cards.append(
                            _make_card(
                                "筹码派发",
                                "POST_ZT_DUMP",
                                f"涨停次日放天量砸阴 ({nxt['trade_date']} 量{v_nxt/v_zt:.1f}x / {nxt_pct:+.1f}%)",
                                "主力借涨停溢价巨量出货，短期套牢盘沉重，严禁轻易低吸接飞刀。",
                                35,
                            )
                        )

        # Recent single-day heavy nuclear drop in last 5 days
        for b in blist[-5:]:
            bpct = float(b.get("pct_chg") or 0.0)
            if bpct <= -7.5:
                amber_cards.append(
                    _make_card(
                        "筹码破位",
                        "RECENT_NUCLEAR",
                        f"近5日曾现核跌 ({b['trade_date']} {bpct:+.1f}%)",
                        "短期上方存在深套恐慌盘，反抽易遇解套抛压。",
                        18,
                    )
                )
                break

        # Recent broken board with deep drawdown
        if zb_recent_map.get(tc):
            zb0 = zb_recent_map[tc][0]
            if float(zb0.get("pct_chg") or 0.0) < 2.0:
                amber_cards.append(
                    _make_card(
                        "炸板套牢",
                        "DEEP_BROKEN_BOARD",
                        f"近期炸板深度回落 ({zb0['trade_date']} 收{float(zb0.get('pct_chg') or 0):+.1f}%)",
                        "炸板日收盘承接弱（<+2%），上方追板套牢筹码较重。",
                        18,
                    )
                )

        # ------------------------------------------------------------------
        # 3. Wave–Turnover–Position & MA5 Ice Trap (V3.5 Orthogonal 3-Factor)
        # ------------------------------------------------------------------
        wi = wave_map.get(tc) or {}
        wave_num = int(wi.get("wave_num") or 1)
        runup60 = float(wi.get("runup_60d") or 0.0)
        trf20 = float(wi.get("trf_20d") or 0.0)
        crash_rebound = bool(wi.get("crash_rebound"))
        wave_tag = str(wi.get("wave_tag") or "")
        if runup60 >= 100.0:
            red_cards.append(
                _make_card(
                    "位置高位",
                    "DOUBLED_HIGH",
                    f"60日翻倍高位区 (+{runup60:.0f}%)",
                    "纯T+1实证：翻倍高位隔夜直接核按率(O1≤-3%)高达4.1%（低位仅1.0%），次日大面率14.9%（熊市33%），严禁满仓接力。",
                    32,
                )
            )
        if trf20 >= 350.0:
            red_cards.append(
                _make_card(
                    "筹码耗竭",
                    "CHIP_EXHAUSTION_350",
                    f"近20日自由流通累计换手 {trf20:.0f}% (≥350% 派发红线)",
                    "V3.5 头号隔夜核按杀手：跨三期 O1(-0.25%) 与 C1(-0.37%) 全负，隔夜核按率暴增4.3倍至3.4%、T+2 -0.76%、大面12.0%！",
                    32,
                )
            )
        elif trf20 >= 200.0:
            amber_cards.append(
                _make_card(
                    "换手偏热",
                    "HIGH_TURNOVER_200",
                    f"近20日自由流通累计换手偏高 ({trf20:.0f}%)",
                    "筹码换手进入200~349%偏热区（隔夜核按率升至2.4%），若叠加第3波以上风险显著放大。",
                    15,
                )
            )
        if wave_num >= 3 and trf20 >= 200.0:
            red_cards.append(
                _make_card(
                    "爆量三波",
                    "WAVE3_HIGH_TRF",
                    f"30日内第 {wave_num} 波 + 高换手 ({trf20:.0f}%)",
                    "多轮脉冲叠加高换手，隔夜低开闷杀与次日大面风险双重共振。",
                    28,
                )
            )
        elif crash_rebound:
            amber_cards.append(
                _make_card(
                    "深跌反抽陷阱",
                    "CRASH_REBOUND_25",
                    "前波峰值后曾深跌 ≥25%（A杀反抽套牢区）",
                    "V3.5 实证：深跌≥25%后再次涨停的隔夜核按率翻倍(2.2%)、次日大面率达 8.7%（原生首波的2.1倍），上方套牢盘沉重。",
                    18,
                )
            )

        # Compute MA5 & check ice-day MA5 hover catch-up-drop trap
        closes = [float(b["close"]) for b in blist if b.get("close")]
        lows = [float(b["low"]) for b in blist if b.get("low")]
        cur_price = float(q.get("price") or (closes[-1] if closes else 0.0) or 0.0)
        cur_low = float(q.get("low") or (lows[-1] if lows else 0.0) or 0.0)
        cur_high = float(q.get("high") or (float(blist[-1]["high"]) if blist else 0.0) or 0.0)
        ma5 = round(sum(closes[-5:]) / min(5, len(closes)), 2) if len(closes) >= 3 else 0.0
        ma10 = round(sum(closes[-10:]) / min(10, len(closes)), 2) if len(closes) >= 5 else 0.0
        if reg_name == "冰点" and ma5 > 0 and cur_low >= ma5 and cur_price >= ma5:
            red_cards.append(
                _make_card(
                    "冰点补跌陷阱",
                    "ICE_MA5_CATCHUP",
                    "冰点日沿 MA5 悬空防补跌",
                    "冰点退潮日全天悬在 5 日线上方的强势股极易在次日补跌杀估值，切勿当成抗跌买点。",
                    26,
                )
            )

        # ------------------------------------------------------------------
        # 4. 1-Min Intraday Microstructure & VWAP
        # ------------------------------------------------------------------
        mi = micro_map.get(tc) or {}
        if mi.get("fishing_line"):
            red_cards.append(
                _make_card(
                    "分时微结构",
                    "FISHING_LINE",
                    f"盘中钓鱼线诱多警报 ({mi.get('peak_3m_time', '')} 3m脉冲 {mi.get('peak_3m_ret', '')}%)",
                    "10:30–14:00 突发最大量急拉后回落，典型主力拉高派发特征。",
                    28,
                )
            )
        if q.get("amount_wan") and q.get("vol") and float(q["vol"]) > 0 and cur_price > 0:
            vwap = (float(q["amount_wan"]) * 100.0) / float(q["vol"])
            vs_vwap = (cur_price / vwap - 1.0) * 100.0 if vwap > 0 else 0.0
            if vs_vwap <= -1.2:
                amber_cards.append(
                    _make_card(
                        "盘口承接",
                        "BELOW_VWAP",
                        f"现价明显压制于 VWAP 下方 ({vs_vwap:+.2f}%)",
                        f"现价 {cur_price:.2f} 低于分时均价 {vwap:.2f}，日内追高筹码普遍浮亏。",
                        15,
                    )
                )
        if cur_high > 0 and cur_price > 0:
            drop_from_hi = (cur_price / cur_high - 1.0) * 100.0
            if drop_from_hi <= -4.5:
                amber_cards.append(
                    _make_card(
                        "日内回落",
                        "INTRADAY_FADE",
                        f"日内冲高大幅回落 ({drop_from_hi:.1f}%)",
                        f"最高 {cur_high:.2f} 回落至 {cur_price:.2f}，日内抛压偏重。",
                        16,
                    )
                )

        # ------------------------------------------------------------------
        # 5. 09:25 Call-Auction Trap & Anti-Panic Shield
        # ------------------------------------------------------------------
        ai = auction_map.get(tc) or {}
        if ai.get("open_pct") is not None:
            diag = diagnose_call_auction_signal(
                "holding",
                open_pct=ai.get("open_pct"),
                auc_ratio_pct=ai.get("auc_ratio_pct"),
                auc_mult=ai.get("auc_mult"),
            )
            atag = diag.get("auction_tag") or ""
            # Distinguish holding morning-exit trap vs candidate afternoon warning
            is_bought_today = bool(holding and str(holding.get("buy_date") or "") == td)
            if atag in ("🚨滞涨出货警报", "💰高开爆量兑现"):
                if eff_mode == "holding" and not is_bought_today:
                    red_cards.append(
                        _make_card(
                            "集合竞价陷阱",
                            "AUCTION_DUMP_TRAP",
                            f"09:25 {atag} (开{ai.get('open_pct'):+.1f}% / 竞昨比{ai.get('auc_ratio_pct')}%)",
                            diag.get("auction_action") or "高开/平开爆量滞涨属头号出货陷阱，开盘冲高果断兑现。",
                            30,
                        )
                    )
                else:
                    amber_cards.append(
                        _make_card(
                            "早盘竞价痕迹",
                            "AUCTION_AMBER_TRACE",
                            f"今早 09:25 曾现 {atag} (开{ai.get('open_pct'):+.1f}% / 竞昨比{ai.get('auc_ratio_pct')}%)",
                            "今早集合竞价存在兑现/滞涨放量痕迹，尾盘介入或隔日持有需严看全天承接与次日竞价。",
                            14,
                        )
                    )
            elif atag == "🛡️恐慌出清别地板割" and eff_mode == "holding" and not is_bought_today:
                shields.append(
                    _make_card(
                        "防情绪错杀护盾",
                        "AUCTION_PANIC_SHIELD",
                        f"09:25 放量低开恐慌出清 (开{ai.get('open_pct'):+.1f}%)",
                        "恐慌盘已于竞价集中释放，切忌 09:30 地板盲目市价割肉，等待 09:45–10:15 反抽再决断。",
                        0,
                    )
                )

        # ------------------------------------------------------------------
        # 6. Moneyflow & LHB Selling Pressure
        # ------------------------------------------------------------------
        # Note: `moneyflow_daily.net_amount` is already stored in 万元 (Tushare moneyflow_dc unit).
        mfs = mf_map.get(tc) or []
        if len(mfs) >= 2:
            m0 = float(mfs[0].get("net_amount") or 0.0)
            m1 = float(mfs[1].get("net_amount") or 0.0)
            if m0 < -2000 and m1 < -2000:
                amber_cards.append(
                    _make_card(
                        "资金失血",
                        "CONSECUTIVE_OUTFLOW",
                        f"连续 2 日主力净流出 ({mfs[0]['trade_date']} {m0:+.0f}万 / {mfs[1]['trade_date']} {m1:+.0f}万)",
                        "大资金连续撤离，需警惕缩量回调实为无承接阴跌。",
                        18,
                    )
                )
        lhbs = lhb_map.get(tc) or []
        for lb in lhbs[:2]:
            nb = float(lb.get("net_buy") or 0.0)
            nb_wan = nb / 1e4 if abs(nb) > 1e5 else nb
            if nb_wan <= -3500:
                red_cards.append(
                    _make_card(
                        "龙虎榜砸盘",
                        "LHB_HEAVY_SELL",
                        f"近3日龙虎榜大幅净卖 ({lb['trade_date']} {nb_wan:+.0f}万)",
                        f"榜因：{lb.get('reason', '')}，席位大举出货后短期接力承压。",
                        26,
                    )
                )
                break

        # ------------------------------------------------------------------
        # 7. Sector Contagion & Anchor Negative Feedback
        # ------------------------------------------------------------------
        dt_peers = ind_dt_map.get(industry) or []
        if len(dt_peers) >= 2:
            red_cards.append(
                _make_card(
                    "板块核杀传染",
                    "SECTOR_DT_WAVE",
                    f"同行业「{industry}」当日出现 {len(dt_peers)} 家跌停",
                    f"同线核杀标的：{', '.join(dt_peers[:4])}，板块正处退潮踩踏期，防补跌传染。",
                    28,
                )
            )
        elif len(dt_peers) == 1:
            amber_cards.append(
                _make_card(
                    "板块负反馈",
                    "SECTOR_SINGLE_DT",
                    f"同行业「{industry}」出现跌停 ({dt_peers[0]})",
                    "板块内存在亏钱效应，需确认个股是否为独立强承接核心。",
                    12,
                )
            )

        bad_anchors = []
        for anc in anchor_map.get(tc, []):
            ap = anchor_pct_map.get(anc["ts_code"])
            if ap is not None and ap <= -5.0:
                bad_anchors.append(f"{anc['name']}({ap:+.1f}%)")
        if bad_anchors:
            amber_cards.append(
                _make_card(
                    "锚定股核按钮",
                    "ANCHOR_WEAKNESS",
                    f"核心锚定股急跌：{', '.join(bad_anchors)}",
                    "强关联领涨/共振锚走弱，严防情绪传导拖累本股。",
                    18,
                )
            )

        # ------------------------------------------------------------------
        # 8. Announcements & Market Water-Level Gate + Holding Stop-Loss Shield
        # ------------------------------------------------------------------
        nanns = neg_ann_map.get(tc) or []
        if nanns:
            red_cards.append(
                _make_card(
                    "公告黑天鹅",
                    "NEG_ANNOUNCEMENT",
                    f"近10日存在风险/利空公告 ({len(nanns)}条)",
                    f"最新：{nanns[0]['date']}《{nanns[0]['title'][:42]}》",
                    30,
                )
            )

        if eff_mode == "candidate":
            if reg_name == "高潮":
                red_cards.append(
                    _make_card(
                        "大盘水位红灯",
                        "REGIME_CLIMAX_GATE",
                        f"当日高潮核雷水位 ({zt_cnt_today}板 > 75板)",
                        "高潮日尾盘开新仓次日极易遭遇一致转分歧大面，纪律上优先空仓等次日分歧。",
                        28,
                    )
                )
            elif reg_name == "冰点" and reg_sub == "首冰":
                red_cards.append(
                    _make_card(
                        "大盘水位红灯",
                        "REGIME_FIRST_ICE_GATE",
                        f"周内首冰退潮第1日 ({zt_cnt_today}板 < 40板)",
                        "退潮首日惯性下杀风险极大，严禁左侧盲目接飞刀。",
                        28,
                    )
                )
        elif holding:
            # Holding-specific stop-loss & anti-panic check
            cost_p = float(holding.get("cost_price") or 0.0)
            stop_p = plan_stop_map.get(tc) or (round(cost_p * 0.965, 2) if cost_p > 0 else 0.0)
            pnl_pct = round((cur_price / cost_p - 1.0) * 100.0, 2) if (cost_p > 0 and cur_price > 0) else None
            if stop_p > 0 and cur_price > 0:
                if cur_price <= stop_p:
                    red_cards.append(
                        _make_card(
                            "持仓止损红线",
                            "HOLDING_STOP_BREACH",
                            f"现价 {cur_price:.2f} 已击穿防守止损位 {stop_p:.2f}",
                            "严格按计划执行止损（若在 09:30–09:35 早盘急洗期观察 5 分钟，确认有效跌破无条件执行）。",
                            35,
                        )
                    )
                elif pnl_pct is not None and -2.5 <= pnl_pct <= 0.0 and len(red_cards) == 0:
                    shields.append(
                        _make_card(
                            "防午后错杀护盾",
                            "HOLDING_STOP_INTACT",
                            f"浮亏 {pnl_pct:+.2f}% 仍高于硬止损 {stop_p:.2f} ({(cur_price/stop_p-1)*100:+.1f}%缓冲)",
                            "未破预设硬止损且无板块/放量破位红牌，严禁在盘中第一根恐慌绿柱里市价砸地板，至少观察 10–15 分钟看均线反抽。",
                            0,
                        )
                    )

        # ------------------------------------------------------------------
        # 9. Optional Super Level2 Microstructure Red Cards & Morning Shield (V3.6)
        # ------------------------------------------------------------------
        l2_item = l2_map.get(tc)
        if l2_item and l2_item.get("ok"):
            for rf in l2_item.get("red_flags") or []:
                code_str = str(rf.get("code") or "")
                # Candidate mode focuses on buy-side tail traps & 4-tier dump; holding mode focuses on morning flash-cancel & 4-tier dump
                if eff_mode == "holding" and code_str == "L2_TAIL_DOUBLE_TRAP":
                    continue
                if eff_mode == "candidate" and code_str == "L2_M5_FLASH_CANCEL_TRAP":
                    continue
                red_cards.append(
                    _make_card(
                        "L2微结构红牌",
                        code_str or "L2_RED",
                        str(rf.get("title") or "L2微结构风险"),
                        str(rf.get("detail") or ""),
                        int(rf.get("weight") or 24),
                    )
                )
            for af in l2_item.get("amber_flags") or []:
                amber_cards.append(
                    _make_card(
                        "L2微结构预警",
                        str(af.get("code") or "L2_AMBER"),
                        str(af.get("title") or "L2微结构警示"),
                        str(af.get("detail") or ""),
                        int(af.get("weight") or 10),
                    )
                )
            for sh in l2_item.get("anti_panic_shields") or []:
                shields.append(
                    _make_card(
                        "L2防错杀护盾",
                        str(sh.get("code") or "L2_SHIELD"),
                        str(sh.get("title") or "L2防错杀护盾"),
                        str(sh.get("detail") or ""),
                        0,
                    )
                )

        risk_score = min(100, sum(c["weight"] for c in red_cards) + sum(c["weight"] for c in amber_cards))
        if red_cards or risk_score >= 70:
            verdict = "VETO"
            veto_cnt += 1
        elif amber_cards or risk_score >= 20:
            verdict = "CAUTION"
            caution_cnt += 1
        else:
            verdict = "PASS"
            pass_cnt += 1

        items_out.append(
            {
                "ts_code": tc,
                "name": name,
                "mode": eff_mode,
                "industry": industry,
                "board": board,
                "circ_mv_yi": round(eff_mv, 1) if eff_mv > 0 else None,
                "price": round(cur_price, 2) if cur_price > 0 else None,
                "ma5": ma5 or None,
                "ma10": ma10 or None,
                "verdict": verdict,
                "risk_score": risk_score,
                "red_count": len(red_cards),
                "amber_count": len(amber_cards),
                "red_cards": red_cards,
                "amber_cards": amber_cards,
                "anti_panic_shields": shields,
                "l2_micro": (
                    {
                        "verdict": l2_item.get("verdict"),
                        "tail_trap_count": l2_item.get("tail_trap_count"),
                        "positive_tags": l2_item.get("positive_tags") or [],
                        "tail": l2_item.get("tail"),
                        "morning": l2_item.get("morning"),
                        "live_orderbook": l2_item.get("live_orderbook"),
                        "tier_stats": l2_item.get("tier_stats"),
                    }
                    if l2_item
                    else None
                ),
            }
        )

    items_out.sort(key=lambda x: (-x["red_count"], -x["risk_score"]))
    return {
        "trade_date": td,
        "is_live": use_live,
        "market_regime": regime_info,
        "summary": {
            "total": len(items_out),
            "veto": veto_cnt,
            "caution": caution_cnt,
            "pass": pass_cnt,
        },
        "items": items_out,
    }
