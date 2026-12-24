"""
AlphaReview V3 P3 — Active Holding Risk Cockpit & Structured Scenario Combat Plan Engine.
Connects:
  - P1 Market Regime (position cap traffic-light: red/amber/green when holding > regime cap!)
  - P2 Five-Role Anchors (auto-embeds top 3 anchors into each holding's combat plan card)
  - Technical levels (MA5/MA10/MA20, 3d low defense price, prev intraday avg pivot, resistance reduce zone)
  - Prior ZT quality anatomy (max seal / retain ratio / board turnover) & LHB hot money
  - DeepSeek AI scenario refinement (with high-precision deterministic fallback)
"""
import datetime
import json
import sqlite3
from typing import Any, Dict, List, Optional

from backend.core.ai.service import _call_openai_compat, _get_ai_cfg
from backend.core.anchor_graph import get_stock_anchors
from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.regime_engine import get_market_regime_state
from backend.core.zt_metrics import compute_zt_derived_metrics
from backend.ingestion.minute_extractor import get_intraday_1min


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        if v is None or v == "":
            return default
        return float(v)
    except Exception:
        return default


def list_active_positions(conn: sqlite3.Connection, include_closed: bool = False) -> List[Dict[str, Any]]:
    where = "" if include_closed else "WHERE status = 'holding'"
    rows = conn.execute(f"SELECT * FROM active_positions {where} ORDER BY position_pct DESC, updated_at DESC").fetchall()
    return [dict(r) for r in rows]


def upsert_active_position(
    conn: sqlite3.Connection,
    ts_code: str,
    cost_price: float,
    position_pct: float,
    shares: int = 0,
    buy_date: str = "",
    thesis: str = "",
) -> Dict[str, Any]:
    tc = ts_code.strip().upper()
    sb = conn.execute("SELECT name FROM stock_basic WHERE ts_code=?", (tc,)).fetchone()
    name = sb["name"] if sb else tc
    bdate = buy_date.strip() or datetime.date.today().isoformat()
    conn.execute(
        """
        INSERT INTO active_positions (ts_code, name, cost_price, position_pct, shares, buy_date, thesis, status, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'holding', CURRENT_TIMESTAMP)
        ON CONFLICT(ts_code) DO UPDATE SET
            name=excluded.name,
            cost_price=excluded.cost_price,
            position_pct=excluded.position_pct,
            shares=excluded.shares,
            buy_date=excluded.buy_date,
            thesis=excluded.thesis,
            status='holding',
            updated_at=CURRENT_TIMESTAMP
        """,
        (tc, name, round(float(cost_price), 3), round(float(position_pct), 1), int(shares or 0), bdate, thesis.strip()),
    )
    row = conn.execute("SELECT * FROM active_positions WHERE ts_code=?", (tc,)).fetchone()
    return dict(row)


def close_active_position(conn: sqlite3.Connection, ts_code: str) -> Dict[str, Any]:
    tc = ts_code.strip().upper()
    conn.execute(
        "UPDATE active_positions SET status='closed', position_pct=0, updated_at=CURRENT_TIMESTAMP WHERE ts_code=?",
        (tc,),
    )
    return {"ok": True, "ts_code": tc}


def _compute_technical_levels(conn: sqlite3.Connection, ts_code: str, trade_date: str) -> Dict[str, Any]:
    bars = [
        dict(r)
        for r in conn.execute(
            "SELECT trade_date, open, high, low, close, pre_close, pct_chg, vol, amount FROM daily_bars WHERE ts_code=? AND trade_date <= ? ORDER BY trade_date DESC LIMIT 25",
            (ts_code, trade_date),
        ).fetchall()
    ]
    bars.reverse()

    # Merge latest Tencent quote if DB bars lag behind trade_date
    q = {}
    try:
        qres = fetch_tencent_batch([ts_code])
        if qres.get("quotes"):
            q = qres["quotes"][0]
    except Exception:
        q = {}

    closes = [float(b["close"]) for b in bars if b.get("close")]
    highs = [float(b["high"]) for b in bars if b.get("high")]
    lows = [float(b["low"]) for b in bars if b.get("low")]
    cur_price = float(q.get("price") or (closes[-1] if closes else 0.0) or 0.0)
    if cur_price > 0 and (not bars or bars[-1]["trade_date"] < trade_date):
        closes_ext = closes + [cur_price]
        highs_ext = highs + [float(q.get("high") or cur_price)]
        lows_ext = lows + [float(q.get("low") or cur_price)]
    else:
        closes_ext, highs_ext, lows_ext = closes, highs, lows

    ma5 = round(sum(closes_ext[-5:]) / min(5, len(closes_ext)), 2) if closes_ext else cur_price
    ma10 = round(sum(closes_ext[-10:]) / min(10, len(closes_ext)), 2) if closes_ext else cur_price
    ma20 = round(sum(closes_ext[-20:]) / min(20, len(closes_ext)), 2) if closes_ext else cur_price
    low_3d = round(min(lows_ext[-3:]), 2) if lows_ext else round(cur_price * 0.97, 2)
    high_3d = round(max(highs_ext[-3:]), 2) if highs_ext else round(cur_price * 1.04, 2)
    high_10d = round(max(highs_ext[-10:]), 2) if highs_ext else round(cur_price * 1.08, 2)

    # Latest intraday VWAP pivot
    vwap = None
    try:
        intra = get_intraday_1min(conn, ts_code, trade_date)
        pts = intra.get("points") or []
        if pts and pts[-1].get("avg_price"):
            vwap = round(float(pts[-1]["avg_price"]), 2)
    except Exception:
        vwap = None

    # Latest ZT gene in last 15 days
    zt_row = conn.execute(
        """
        SELECT trade_date, open_times, first_seal_time, seal_amount, lu_limit_order,
               turnover_amount, board_turnover_amount, post_seal_turnover_amount,
               circ_mv, free_float, seal_style, reason, lianban_days
        FROM limit_up_records
        WHERE ts_code=? AND trade_date <= ?
        ORDER BY trade_date DESC LIMIT 1
        """,
        (ts_code, trade_date),
    ).fetchone()
    zt_gene = {}
    if zt_row:
        d = dict(zt_row)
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
        zt_gene = {
            "last_zt_date": d["trade_date"],
            "lianban_days": d["lianban_days"],
            "open_times": d["open_times"],
            "seal_amount_wan": d.get("seal_amount"),
            "max_seal_wan": d.get("lu_limit_order"),
            "seal_retain_pct": derived.get("seal_retain_ratio"),
            "board_turnover_wan": d.get("board_turnover_amount"),
            "zt_quality_tag": derived.get("zt_quality_tag") or "",
            "reason": d.get("reason") or "",
        }

    # Structural key prices
    defense_price = round(max(min(ma10, low_3d), cur_price * 0.94), 2) if cur_price > 0 else ma10
    if abs(low_3d - ma10) / max(cur_price, 0.01) <= 0.025:
        defense_price = round(min(low_3d, ma10), 2)
    pivot_price = round(vwap or ma5 or cur_price, 2)
    reduce_low = round(max(ma5, cur_price * 1.022), 2)
    reduce_high = round(max(high_3d, reduce_low * 1.018), 2)
    sb = conn.execute("SELECT board FROM stock_basic WHERE ts_code=?", (ts_code,)).fetchone()
    board = (sb["board"] if sb else "main") or "main"
    lim_mult = 1.20 if board in ("chinext", "star") else (1.30 if board == "bse" else 1.10)
    limit_up_next = round(cur_price * lim_mult, 2) if cur_price > 0 else 0.0
    target_price = round(min(limit_up_next, max(high_10d, reduce_high * 1.02)), 2) if cur_price > 0 else 0.0

    return {
        "current_price": round(cur_price, 2),
        "pct_chg": round(float(q.get("pct_chg") or (bars[-1]["pct_chg"] if bars else 0.0)), 2),
        "ma5": ma5,
        "ma10": ma10,
        "ma20": ma20,
        "low_3d": low_3d,
        "high_3d": high_3d,
        "high_10d": high_10d,
        "vwap": vwap,
        "defense_price": defense_price,
        "pivot_price": pivot_price,
        "reduce_zone_low": reduce_low,
        "reduce_zone_high": reduce_high,
        "target_price": target_price,
        "limit_up_next": limit_up_next,
        "zt_gene": zt_gene,
    }


def generate_scenario_plan(
    conn: sqlite3.Connection,
    ts_code: str,
    trade_date: Optional[str] = None,
    role_type: str = "holding",
    use_llm: bool = True,
) -> Dict[str, Any]:
    """Generate and persist a structured scenario combat plan card for a holding or watchlist stock."""
    tc = ts_code.strip().upper()
    sb = conn.execute("SELECT name, industry, board FROM stock_basic WHERE ts_code=?", (tc,)).fetchone()
    name = sb["name"] if sb else tc
    regime_state = get_market_regime_state(conn, trade_date=trade_date, persist_snapshot=False)
    td = regime_state["trade_date"]
    reg = regime_state["regime"]

    levels = _compute_technical_levels(conn, tc, td)
    anchor_res = get_stock_anchors(conn, tc, trade_date=td, refresh=False)
    top_anchors = (anchor_res.get("anchors") or [])[:4]
    pos_row = conn.execute("SELECT * FROM active_positions WHERE ts_code=? AND status='holding'", (tc,)).fetchone()
    pos = dict(pos_row) if pos_row else None
    if pos:
        role_type = "holding"

    cur_p = levels["current_price"]
    def_p = levels["defense_price"]
    piv_p = levels["pivot_price"]
    red_lo = levels["reduce_zone_low"]
    red_hi = levels["reduce_zone_high"]
    tgt_p = levels["target_price"]
    lu_p = levels["limit_up_next"]

    # Check if position exceeds regime risk limit
    pos_pct = float(pos["position_pct"]) if pos else 0.0
    cost_p = float(pos["cost_price"]) if pos else 0.0
    overweight = bool(pos and pos_pct > reg["max_single_pct"])

    # Anchor hot-money check (last 2 days)
    anchor_codes = [a["ts_code"] for a in top_anchors]
    anchor_hm: List[Dict[str, Any]] = []
    if anchor_codes:
        ph = ",".join("?" for _ in anchor_codes)
        for r in conn.execute(
            f"SELECT ts_name, hm_name, net_amount FROM hot_money_trades WHERE trade_date=? AND ts_code IN ({ph}) ORDER BY ABS(net_amount) DESC LIMIT 6",
            [td, *anchor_codes],
        ).fetchall():
            anchor_hm.append({"stock": r["ts_name"], "seat": r["hm_name"], "net_wan": round(float(r["net_amount"]), 1)})

    anch_summary = [
        {
            "ts_code": a["ts_code"],
            "name": a["name"],
            "role": a["role"],
            "role_label": a["role_label"],
            "role_icon": a["role_icon"],
            "pct_chg": a["pct_chg"],
            "status_tag": a["status_tag"],
            "lead_mins": a.get("lead_mins", 0),
        }
        for a in top_anchors
    ]

    a_names = "、".join(f"{a['role_icon']}{a['name']}({a['status_tag']})" for a in anch_summary[:3]) or "同板块前排核心"
    first_anch = anch_summary[0]["name"] if anch_summary else "板块前排"

    if role_type == "holding":
        scenarios = [
            {
                "id": "gap_up",
                "title": f"情景 A：共振高开（>{piv_p:.2f}，+1.5%以上）",
                "trigger": f"开盘高于 {piv_p:.2f} 且 {first_anch} 承接强/不核按钮",
                "action": (
                    f"放量冲至 {red_lo:.2f}~{red_hi:.2f} 先兑现 1/2 降仓（当前周期建议单票≤{reg['max_single_pct']}%）；"
                    f"剩仓看能否带量突破 {tgt_p:.2f} 冲击涨停 {lu_p:.2f}，跌破分时均线清仓。若高开低走 5 分钟砸穿 {piv_p:.2f}，立刻减仓 1/2~2/3。"
                ),
                "bias": "reduce_profit",
            },
            {
                "id": "flat",
                "title": f"情景 B：平开震荡（{def_p:.2f} ~ {piv_p:.2f}）",
                "trigger": f"早盘 09:30–10:00 围绕强弱分水岭 {piv_p:.2f} 博弈",
                "action": (
                    f"冲高 {red_lo:.2f}~{red_hi:.2f} 无量滞涨即先减半仓落袋；"
                    f"若全天压在 {piv_p:.2f} 下方无力翻红且锚定股走弱，14:00 后主动降仓防范次日补跌。"
                ),
                "bias": "neutral",
            },
            {
                "id": "breakdown",
                "title": f"情景 C：低开破位（有效跌破防守线 {def_p:.2f}）",
                "trigger": f"锚定股({first_anch})核按钮或放量跌破 {def_p:.2f} 且 15 分钟拉不回",
                "action": (
                    f"严格执行止损纪律！反抽 {piv_p:.2f} 不过先砍 1/2~2/3，有效跌破 {def_p:.2f} 果断清仓或降至 20% 以下，"
                    f"绝不硬扛退至 MA20({levels['ma20']:.2f})。"
                ),
                "bias": "stop_loss",
            },
        ]
    else:
        scenarios = [
            {
                "id": "strong_confirm",
                "title": f"情景 A：强转强介入（站稳 {piv_p:.2f} 且板块共振）",
                "trigger": f"锚定股({a_names})强势领涨 + 放量突破 {red_lo:.2f}",
                "action": f"控制仓位 ≤{reg['max_single_pct']}% 分批试错，以 {def_p:.2f} 作为严格止损底线。",
                "bias": "buy",
            },
            {
                "id": "low_absorb",
                "title": f"情景 B：缩量分歧低吸（回踩 {def_p:.2f} 附近企稳）",
                "trigger": f"盘中缩量回踩 {def_p:.2f}~{piv_p:.2f} 不破且板块先锋封死",
                "action": f"小仓位（≤{min(20, reg['max_single_pct'])}%）低吸博弈反抽，破 {def_p:.2f} 无条件止损。",
                "bias": "neutral",
            },
            {
                "id": "abort",
                "title": f"情景 C：放弃观望（锚定核按钮或破位）",
                "trigger": f"锚定股大跌/炸板或股价直接跌破 {def_p:.2f}",
                "action": "直接放弃交易计划，保住本金等待情绪修复。",
                "bias": "stop_loss",
            },
        ]

    ai_brief = ""
    if use_llm:
        cfg = _get_ai_cfg(conn)
        ctx = {
            "stock": {"ts_code": tc, "name": name, "industry": sb["industry"] if sb else ""},
            "role": role_type,
            "holding": {"cost_price": cost_p, "position_pct": pos_pct, "overweight_warning": overweight} if pos else None,
            "regime": {"phase": reg["label"], "score": reg["score"], "max_single_pct": reg["max_single_pct"], "max_total_pct": reg["max_total_pct"]},
            "levels": levels,
            "anchors": anch_summary,
            "anchor_hot_money": anchor_hm,
        }
        sys_prompt = (
            "你是A股短线风控与交易计划军师。请严格基于输入 JSON，用 160~240 字输出极精炼的【核心博弈判断与操作铁律】，"
            "必须点出：①当前周期下的仓位风控原则；②最关键的锚定风向标（如亲兄弟/先锋/游资榜预期差）；③防守价与减仓区执行纪律。严禁编造任何未给数据。"
        )
        ok, txt, _ = _call_openai_compat(cfg, sys_prompt, json.dumps(ctx, ensure_ascii=False))
        if ok and txt.strip():
            ai_brief = txt.strip()

    if not ai_brief:
        zt_warn = (
            f"前涨停基因【{levels['zt_gene']['zt_quality_tag']}】(留存{levels['zt_gene'].get('seal_retain_pct') or '--'}%)，"
            if levels.get("zt_gene", {}).get("zt_quality_tag")
            else ""
        )
        ow_warn = f"⚠️ 当前仓位 {pos_pct:.0f}% 远超【{reg['label']}】建议上限({reg['max_single_pct']}%)，首要任务借冲高先降仓！" if overweight else ""
        ai_brief = (
            f"{ow_warn}当前市场处于【{reg['label']} {reg['score']:.0f}分】，{zt_warn}"
            f"核心盯紧 {a_names} 开盘承接：防守线 {def_p:.2f}，强弱分水岭 {piv_p:.2f}，压力减仓区 {red_lo:.2f}~{red_hi:.2f}。"
        )

    plan_type = "持仓应对" if role_type == "holding" else "低吸/强转强"
    buy_cond = f"站稳 {piv_p:.2f} / 减仓区 {red_lo:.2f}~{red_hi:.2f} · 盯 {first_anch}"
    abort_cond = f"有效跌破防守线 {def_p:.2f} 或锚定股核按钮"

    conn.execute(
        """
        INSERT INTO trade_plans (
            trade_date, ts_code, name, plan_type, buy_condition, abort_condition,
            target_position_pct, status, role_type, defense_price, pivot_price,
            reduce_zone_low, reduce_zone_high, target_price, anchors_json, scenarios_json, ai_brief, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(trade_date, ts_code) DO UPDATE SET
            name=excluded.name,
            plan_type=excluded.plan_type,
            buy_condition=excluded.buy_condition,
            abort_condition=excluded.abort_condition,
            target_position_pct=excluded.target_position_pct,
            status='active',
            role_type=excluded.role_type,
            defense_price=excluded.defense_price,
            pivot_price=excluded.pivot_price,
            reduce_zone_low=excluded.reduce_zone_low,
            reduce_zone_high=excluded.reduce_zone_high,
            target_price=excluded.target_price,
            anchors_json=excluded.anchors_json,
            scenarios_json=excluded.scenarios_json,
            ai_brief=excluded.ai_brief,
            updated_at=CURRENT_TIMESTAMP
        """,
        (
            td,
            tc,
            name,
            plan_type,
            buy_cond,
            abort_cond,
            reg["max_single_pct"],
            role_type,
            def_p,
            piv_p,
            red_lo,
            red_hi,
            tgt_p,
            json.dumps(anch_summary, ensure_ascii=False),
            json.dumps(scenarios, ensure_ascii=False),
            ai_brief,
        ),
    )
    conn.commit()
    return {
        "ok": True,
        "trade_date": td,
        "ts_code": tc,
        "name": name,
        "role_type": role_type,
        "levels": levels,
        "anchors": anch_summary,
        "scenarios": scenarios,
        "ai_brief": ai_brief,
        "overweight_warning": overweight,
    }


def get_combat_cockpit(conn: sqlite3.Connection, trade_date: Optional[str] = None) -> Dict[str, Any]:
    """Assemble full P3 Holding Risk Cockpit: Regime cap + Holdings live PnL/risk + Structured Scenario Plan Cards."""
    regime_state = get_market_regime_state(conn, trade_date=trade_date, persist_snapshot=False)
    td = regime_state["trade_date"]
    reg = regime_state["regime"]

    positions = list_active_positions(conn, include_closed=False)
    plans = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM trade_plans WHERE status != 'archived' ORDER BY trade_date DESC, id DESC LIMIT 20"
        ).fetchall()
    ]
    # Keep latest plan per ts_code
    plan_by_code: Dict[str, Dict[str, Any]] = {}
    for p in plans:
        if p["ts_code"] not in plan_by_code:
            try:
                p["anchors"] = json.loads(p.get("anchors_json") or "[]")
            except Exception:
                p["anchors"] = []
            try:
                p["scenarios"] = json.loads(p.get("scenarios_json") or "[]")
            except Exception:
                p["scenarios"] = []
            plan_by_code[p["ts_code"]] = p

    all_codes: List[str] = list(dict.fromkeys([x["ts_code"] for x in positions] + list(plan_by_code.keys())))
    # Also fetch quotes for embedded anchors so plan cards show live anchor pct!
    anchor_codes: List[str] = []
    for p in plan_by_code.values():
        for a in (p.get("anchors") or [])[:4]:
            if a.get("ts_code"):
                anchor_codes.append(a["ts_code"])
    fetch_codes = list(dict.fromkeys(all_codes + anchor_codes))[:60]
    qmap: Dict[str, dict] = {}
    if fetch_codes:
        try:
            qres = fetch_tencent_batch(fetch_codes)
            qmap = {q["ts_code"]: q for q in (qres.get("quotes") or [])}
        except Exception:
            qmap = {}

    total_pos_pct = round(sum(float(x.get("position_pct") or 0.0) for x in positions), 1)
    max_single_held = max((float(x.get("position_pct") or 0.0) for x in positions), default=0.0)

    # Risk traffic light
    risk_alerts: List[str] = []
    risk_level = "green"
    if total_pos_pct > reg["max_total_pct"]:
        risk_level = "red" if (reg["phase"] in ("ice", "ebb") or total_pos_pct >= reg["max_total_pct"] + 30) else "amber"
        risk_alerts.append(
            f"总仓位 {total_pos_pct:.0f}% 超出【{reg['label']}】建议上限 {reg['max_total_pct']}%，请逢冲高/反抽优先降仓！"
        )
    if max_single_held > reg["max_single_pct"]:
        risk_level = "red" if (max_single_held >= 50 and reg["phase"] in ("ice", "ebb", "divergence")) else max(risk_level, "amber")
        risk_alerts.append(
            f"单票最高仓位 {max_single_held:.0f}% 超出建议上限 {reg['max_single_pct']}%（严防冰点/退潮期单票黑天鹅）"
        )

    enriched_positions = []
    for pos in positions:
        tc = pos["ts_code"]
        q = qmap.get(tc) or {}
        cur_p = float(q.get("price") or 0.0)
        pct_chg = float(q.get("pct_chg") or 0.0)
        cost = float(pos.get("cost_price") or 0.0)
        pnl_pct = round((cur_p / cost - 1.0) * 100.0, 2) if (cost > 0 and cur_p > 0) else None
        pl = plan_by_code.get(tc)
        def_p = float(pl["defense_price"]) if (pl and pl.get("defense_price")) else None
        red_lo = float(pl["reduce_zone_low"]) if (pl and pl.get("reduce_zone_low")) else None
        red_hi = float(pl["reduce_zone_high"]) if (pl and pl.get("reduce_zone_high")) else None

        trigger_state = "normal"
        trigger_msg = ""
        if cur_p > 0 and def_p and cur_p <= def_p:
            trigger_state = "breach_defense"
            trigger_msg = f"🚨 现价 {cur_p:.2f} 已触及/跌破生命防守线 {def_p:.2f}！"
        elif cur_p > 0 and red_lo and cur_p >= red_lo:
            trigger_state = "in_reduce_zone"
            trigger_msg = f"🎯 现价 {cur_p:.2f} 已进入压力减仓区 ({red_lo:.2f}~{red_hi or red_lo:.2f})"

        enriched_positions.append(
            {
                **pos,
                "current_price": round(cur_p, 2),
                "pct_chg": round(pct_chg, 2),
                "pnl_pct": pnl_pct,
                "overweight": float(pos.get("position_pct") or 0.0) > reg["max_single_pct"],
                "trigger_state": trigger_state,
                "trigger_msg": trigger_msg,
                "plan": pl,
            }
        )

    # Enrich plan cards with live prices & anchor live pcts
    enriched_plans = []
    for tc, pl in plan_by_code.items():
        q = qmap.get(tc) or {}
        cur_p = float(q.get("price") or 0.0)
        pct_chg = float(q.get("pct_chg") or 0.0)
        live_anchors = []
        for a in pl.get("anchors") or []:
            aq = qmap.get(a["ts_code"]) or {}
            live_anchors.append(
                {
                    **a,
                    "live_price": round(float(aq.get("price") or 0.0), 2) if aq else None,
                    "live_pct": round(float(aq.get("pct_chg")), 2) if (aq and aq.get("pct_chg") is not None) else a.get("pct_chg"),
                }
            )
        def_p = float(pl["defense_price"]) if pl.get("defense_price") else None
        red_lo = float(pl["reduce_zone_low"]) if pl.get("reduce_zone_low") else None
        trigger_state = "normal"
        if cur_p > 0 and def_p and cur_p <= def_p:
            trigger_state = "breach_defense"
        elif cur_p > 0 and red_lo and cur_p >= red_lo:
            trigger_state = "in_reduce_zone"
        enriched_plans.append(
            {
                **pl,
                "current_price": round(cur_p, 2),
                "pct_chg": round(pct_chg, 2),
                "anchors": live_anchors,
                "trigger_state": trigger_state,
            }
        )

    return {
        "trade_date": td,
        "regime": reg,
        "risk": {
            "level": risk_level,
            "total_position_pct": total_pos_pct,
            "max_total_pct": reg["max_total_pct"],
            "max_single_held": max_single_held,
            "max_single_pct": reg["max_single_pct"],
            "alerts": risk_alerts,
        },
        "positions": enriched_positions,
        "plans": enriched_plans,
    }
