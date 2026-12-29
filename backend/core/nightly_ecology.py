"""
AlphaReview V3.5 — Nightly Theme Ecology Auto-Review Engine (`backend/core/nightly_ecology.py`).

Designed for Topic 5B (#7): Runs automatically after post-market deep archive (18:45+) or on demand
to generate a comprehensive, zero-hallucination daily Theme Ecology & Cycle Transition Report:
  1. Market Water-Level, Turnover Trend (万亿成交额 vs MA5/MA20) & Emotion Cycle State
  2. Cycle Transition & Low-Position Dragon Discovery Radar (via `dragon_cycle.py`)
  3. 5-Dimension Limit-Up Ladder Clusters (Theme / Hot-Money Resonance & Rotation / Name Memes / Events / Bridges)
  4. Top-5 Active Mainline Concepts 5-Day Lifecycle Evolution Matrix
  5. Sector Pre-Ignition Radar & Explicit Attack Precursors (`surge >=9%` & `broken` 10cm)
  6. Active SSP/SSN Watchlist + Active Holdings Mandatory Risk Red-Card Audit
Persists structured JSON + Markdown report to `nightly_ecology_reports` & `storage/reports/`.
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.config import STORAGE_DIR
from backend.core.ai_hub import _resolve_target_date, get_concept_5d_evolution
from backend.core.intraday_monitor import scan_ssp_ssn_actionable
from backend.core.ladder_cluster import get_multidim_ladder_clusters
from backend.core.pattern_normal import get_normal_config, scan_normal_candidates
from backend.core.pattern_special import (
    _get_trading_dates_up_to,
    get_point_in_time_market_regime,
    get_special_config,
    scan_special_candidates,
)
from backend.core.regime_engine import get_market_regime_state
from backend.core.risk_guard_radar import evaluate_stock_risk_cards

REPORTS_DIR = STORAGE_DIR / "reports"


def _compute_turnover_context(conn: sqlite3.Connection, trade_date: str) -> Dict[str, Any]:
    rows = conn.execute(
        """
        SELECT trade_date, total_amount, zt_count, broken_count, broken_rate, dt_count,
               max_board, prev_zt_avg_pct, up_count, down_count
        FROM market_daily_stats
        WHERE trade_date <= ? AND total_amount > 0
        ORDER BY trade_date DESC LIMIT 20
        """,
        (trade_date,),
    ).fetchall()
    if not rows:
        return {}
    amts = [float(r["total_amount"] or 0.0) / 1e12 for r in rows]  # 万亿元
    cur = dict(rows[0])
    cur_t = amts[0]
    prev_t = amts[1] if len(amts) >= 2 else cur_t
    ma5_t = sum(amts[:5]) / min(5, len(amts))
    ma20_t = sum(amts) / len(amts)
    if cur_t >= 2.2:
        vol_style = "🔥 高量能扩张期（承载百亿大科技核心）"
    elif cur_t >= 1.8:
        vol_style = "🟢 温和放量甜点（全策略低大面温床）"
    elif cur_t >= 1.4:
        vol_style = "⚠️ 缩量轮动控仓期（避杂毛小科技与一日游）"
    else:
        vol_style = "🧊 极致地量期（只做核心抱团或低位试错，严控追高）"
    return {
        "trade_date": cur["trade_date"],
        "turnover_trillion": round(cur_t, 3),
        "turnover_diff_yi": round((cur_t - prev_t) * 1e4, 0),
        "ma5_trillion": round(ma5_t, 3),
        "ma20_trillion": round(ma20_t, 3),
        "vol_style_label": vol_style,
        "zt_count": int(cur["zt_count"] or 0),
        "broken_count": int(cur["broken_count"] or 0),
        "broken_rate": round(float(cur["broken_rate"] or 0.0), 1),
        "dt_count": int(cur["dt_count"] or 0),
        "max_board": int(cur["max_board"] or 0),
        "prev_zt_avg_pct": round(float(cur["prev_zt_avg_pct"]), 2) if cur["prev_zt_avg_pct"] is not None else None,
        "up_count": int(cur["up_count"] or 0),
        "down_count": int(cur["down_count"] or 0),
    }


def generate_nightly_ecology_report(
    conn: sqlite3.Connection,
    trade_date: Optional[str] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    t0 = time.time()
    td, _ = _resolve_target_date(conn, trade_date)

    # 1. Regime + Turnover context
    regime_state = get_market_regime_state(conn, trade_date=td, persist_snapshot=False)
    water = get_point_in_time_market_regime(conn, td, use_live_quotes=False)
    turnover = _compute_turnover_context(conn, td)

    # 2. Cycle Transition & Low-Position Dragon Radar (graceful import)
    dragon_radar: Dict[str, Any] = {}
    try:
        from backend.core.dragon_cycle import scan_cycle_transition_dragons

        dragon_radar = scan_cycle_transition_dragons(conn, trade_date=td)
    except Exception:
        dragon_radar = {}

    # 3. 5-Dimension Ladder Clusters
    clusters = get_multidim_ladder_clusters(conn, trade_date=td, live=False, include_st=False, lookback_lhb_days=3)

    # 4. Top-5 Themes 5-Day Evolution (normalize composite cluster labels to searchable concept keywords)
    _THEME_QUERY_ALIAS = {
        "新能源与固态电池": "固态电池",
        "AI与算力": "算力",
        "网络安全与信创": "网络安全",
        "机器人产业链": "机器人",
        "华为与消费电子": "华为",
        "海峡两岸/区域": "海峡两岸",
    }
    theme_clusters = (clusters.get("theme_clusters") or [])[:5]
    evolutions: List[Dict[str, Any]] = []
    for tc in theme_clusters:
        tname = str(tc.get("name") or "").strip()
        if not tname:
            continue
        q_candidates = [_THEME_QUERY_ALIAS.get(tname, tname)]
        if "与" in tname:
            q_candidates.extend([p.strip() for p in tname.split("与") if p.strip()])
        if "/" in tname:
            q_candidates.extend([p.strip() for p in tname.split("/") if p.strip()])
        q_candidates.append(tname.replace("产业链", "").replace("概念", "").strip())
        for qn in dict.fromkeys(x for x in q_candidates if x):
            try:
                ev = get_concept_5d_evolution(conn, name=qn, days=5, trade_date=td, live=False)
                if ev.get("timeline"):
                    evolutions.append(
                        {
                            "name": tname,
                            "query_used": qn,
                            "today_zt": tc.get("count", 0),
                            "max_lb": tc.get("max_lb", 1),
                            "stage": ev.get("lifecycle_stage") or "",
                            "tip": ev.get("lifecycle_tip") or "",
                            "daily_counts": [
                                {
                                    "date": d.get("trade_date", "")[5:],
                                    "zt": d.get("zt_cnt", 0),
                                    "zt20": d.get("zt_20cm_cnt", 0),
                                    "broken": d.get("broken_cnt", 0),
                                    "surge9": d.get("surge_cnt", 0),
                                    "max_lb": d.get("max_lb", 0),
                                }
                                for d in (ev.get("timeline") or [])
                            ],
                        }
                    )
                    break
            except Exception:
                continue

    # 5. Patterns + Explicit Attack Precursors + SSP/SSN Watchlist
    sp = scan_special_candidates(conn, target_date=td, cfg=get_special_config(conn), use_live_quotes=False)
    nm = scan_normal_candidates(conn, target_date=td, cfg=get_normal_config(conn), use_live_quotes=False)
    sp_10 = [m for m in (sp.get("matches") or []) if not m.get("ref_only")]
    nm_10 = [m for m in (nm.get("matches") or []) if not m.get("ref_only")]
    sector_ignition = (sp.get("sector_ignition") or [])[:6]
    ssp_ssn = scan_ssp_ssn_actionable(conn, td, use_live=False, limit=10)

    # 6. Active Holdings Risk Audit
    holdings_risk = evaluate_stock_risk_cards(conn, None, mode="holding", trade_date=td, live=False, include_holdings=True)

    # Build clean Markdown nightly report
    reg = regime_state.get("regime") or {}
    lines: List[str] = [
        f"# AlphaReview 每日题材生态与周期复盘晚报 ({td})",
        "",
        "## 1. 大盘水位、量能风格与情绪周期",
        f"- **水位红绿灯**：{water.get('label', '')} — {water.get('tip', '')}",
        f"- **情绪阶段**：`{reg.get('label', '')}`（评分 `{reg.get('score', '')}` / 仓位建议参考：{reg.get('action_stance', '')}）",
    ]
    if turnover:
        lines.append(
            f"- **量能与广度**：两市成交 **`{turnover['turnover_trillion']} 万亿`**（较昨日 `{turnover['turnover_diff_yi']:+.0f} 亿`，MA5 `{turnover['ma5_trillion']}` / MA20 `{turnover['ma20_trillion']}`）· {turnover['vol_style_label']}"
        )
        lines.append(
            f"- **短线核心指标**：涨停 `{turnover['zt_count']}` / 炸板 `{turnover['broken_count']}`（炸板率 `{turnover['broken_rate']}%`）/ 跌停 `{turnover['dt_count']}` / 空间板 `{turnover['max_board']}B` / 昨涨停均溢价 `{turnover['prev_zt_avg_pct']}%` / 涨 `{turnover['up_count']}` 跌 `{turnover['down_count']}`"
        )

    if dragon_radar:
        ct_state = dragon_radar.get("cycle_state") or {}
        lines += [
            "",
            "## 2. 周期切换与低位真龙雷达",
            f"- **周期节点判定**：**{ct_state.get('label', '常态')}** — {ct_state.get('summary', '')}",
        ]
        dcands = dragon_radar.get("candidates") or []
        if dcands:
            for c in dcands[:6]:
                lines.append(
                    f"  - `{c['ts_code']}` **{c['name']}**（{c['lianban_days']}板 · {c['industry']} · 首封 {c['first_seal_hhmm']} · 流通 {c['circ_mv']}亿 · 评分 {c['dragon_score']}）：{' / '.join(c.get('tags') or [])}"
                )
        else:
            lines.append("  - 今日未触发显著的周期切换低位真龙信号。")

    lines += ["", "## 3. 涨停梯队五维生态聚类"]
    for tc in (clusters.get("theme_clusters") or [])[:6]:
        stocks_txt = "、".join(f"{s['name']}({s['lianban_days']}B)" for s in (tc.get("members") or [])[:6])
        gaps = tc.get("echelon_gaps") or []
        gap_txt = f" [{' / '.join(str(g) for g in gaps)}]" if gaps else ""
        lines.append(f"- **🎯 {tc.get('name')}**（{tc.get('count')}板 · 最高{tc.get('max_lb')}B{gap_txt}）：{stocks_txt}")

    hm_rot = (clusters.get("seat_rotations") or [])[:5]
    if hm_rot:
        lines.append("- **🐉 游资腾笼换鸟轨迹（近3日）**：")
        for rot in hm_rot:
            sold_txt = "、".join(f"{x['name']}(-{x.get('sell_wan', 0):.0f}w)" for x in (rot.get("sold") or [])[:3])
            buy_txt = "、".join(f"{x['name']}(+{x.get('buy_wan', 0):.0f}w)" for x in (rot.get("bought_zt") or [])[:3])
            lines.append(f"  - `{rot.get('hm_name')}`：出 `{sold_txt}` → 进 `{buy_txt}`")

    ev_clusters = (clusters.get("event_clusters") or [])[:4]
    if ev_clusters:
        lines.append(
            "- **⚡ 重大事件/巨链催化**："
            + "；".join(f"{e.get('name')}({e.get('count')}股)" for e in ev_clusters)
        )

    meme_clusters = (clusters.get("name_meme_clusters") or [])[:3]
    if meme_clusters:
        lines.append(
            "- **🔮 玄学字辈共振**："
            + "；".join(f"{m.get('name')}({m.get('count')}股)" for m in meme_clusters)
        )

    if evolutions:
        lines += ["", "## 4. Top 主线近 5 日生命周期演变"]
        for ev in evolutions:
            trail = " → ".join(f"{d['date']}:{d['zt']}板({d['max_lb']}B)" for d in ev["daily_counts"])
            lines.append(f"- **{ev['name']}** [{ev['stage'] or '观察'}]：{trail}")

    sp_surge = [m for m in sp_10 if m.get("trigger_type") == "surge"]
    sp_brk = [m for m in sp_10 if m.get("trigger_type") == "broken"]
    nm_surge = [m for m in nm_10 if m.get("trigger_type") == "surge"]
    nm_brk = [m for m in nm_10 if m.get("trigger_type") == "broken"]

    lines += [
        "",
        "## 5. 板块启动前兆、攻击前驱与四池汇总",
        f"- **板块启动前兆**：" + ("；".join(f"{x.get('industry')}({x.get('stage_label') or x.get('stage')})" for x in sector_ignition) if sector_ignition else "无明显多股共振前兆"),
        f"- **Special 10cm**：共 `{len(sp_10)}` 只（涨停基因 `{len(sp_10)-len(sp_surge)-len(sp_brk)}` / 冲高≥9% `{len(sp_surge)}` / 炸板 `{len(sp_brk)}`）",
        f"- **Normal 10cm**：共 `{len(nm_10)}` 只（涨停基因 `{len(nm_10)-len(nm_surge)-len(nm_brk)}` / 冲高≥9% `{len(nm_surge)}` / 炸板 `{len(nm_brk)}`）",
        f"- **SSP/SSN 活跃追踪池（10cm ≥30亿）**：共 `{ssp_ssn.get('total_10cm_pool', 0)}` 只（SSP `{ssp_ssn.get('ssp_count', 0)}` / SSN `{ssp_ssn.get('ssn_count', 0)}`），今日二次企稳候选 `{len(ssp_ssn.get('afternoon_setups') or [])}` 只。",
    ]

    h_items = holdings_risk.get("items") or []
    lines += ["", "## 6. 当前持仓强制风险红牌体检"]
    if not h_items:
        lines.append("- 当前空仓，无活跃持仓风险。")
    else:
        for hi in h_items:
            lines.append(f"- **`{hi['ts_code']}` {hi['name']}** — 裁决 **`{hi['verdict']}`**（风险分 `{hi['risk_score']}`，红牌 `{hi['red_count']}` / 黄牌 `{hi['amber_count']}`）")
            for rc in hi.get("red_cards") or []:
                lines.append(f"  - 🔴 **{rc['title']}**：{rc['detail']}")
            for ac in hi.get("amber_cards") or []:
                lines.append(f"  - 🟡 **{ac['title']}**：{ac['detail']}")
            for sh in hi.get("anti_panic_shields") or []:
                lines.append(f"  - 🛡️ **{sh['title']}**：{sh['detail']}")

    report_md = "\n".join(lines) + "\n"
    summary_payload = {
        "trade_date": td,
        "water_light": water,
        "turnover": turnover,
        "regime": reg,
        "dragon_radar": dragon_radar,
        "themes_top": (clusters.get("theme_clusters") or [])[:8],
        "evolutions": evolutions,
        "sector_ignition": sector_ignition,
        "ssp_ssn_summary": {
            "total": ssp_ssn.get("total_10cm_pool", 0),
            "afternoon_setups": (ssp_ssn.get("afternoon_setups") or [])[:8],
            "risk_traps": (ssp_ssn.get("risk_traps") or [])[:6],
        },
        "precursor_counts": {
            "special_surge9": len(sp_surge),
            "special_broken": len(sp_brk),
            "normal_surge9": len(nm_surge),
            "normal_broken": len(nm_brk),
        },
        "holdings_risk": holdings_risk,
    }

    if persist:
        try:
            conn.execute(
                """
                INSERT INTO nightly_ecology_reports (
                    trade_date, regime_phase, regime_score, cycle_transition_tag, summary_json, report_md, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(trade_date) DO UPDATE SET
                    regime_phase=excluded.regime_phase,
                    regime_score=excluded.regime_score,
                    cycle_transition_tag=excluded.cycle_transition_tag,
                    summary_json=excluded.summary_json,
                    report_md=excluded.report_md,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (
                    td,
                    str(reg.get("phase") or ""),
                    float(reg.get("score") or 0.0),
                    str((dragon_radar.get("cycle_state") or {}).get("tag") or ""),
                    json.dumps(summary_payload, ensure_ascii=False),
                    report_md,
                ),
            )
            REPORTS_DIR.mkdir(parents=True, exist_ok=True)
            (REPORTS_DIR / f"nightly_ecology_{td}.md").write_text(report_md, encoding="utf-8")
        except Exception:
            pass

    return {
        "trade_date": td,
        "summary": summary_payload,
        "report_md": report_md,
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }


def get_latest_nightly_ecology(conn: sqlite3.Connection, trade_date: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if trade_date:
        row = conn.execute("SELECT * FROM nightly_ecology_reports WHERE trade_date = ?", (trade_date,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM nightly_ecology_reports ORDER BY trade_date DESC LIMIT 1").fetchone()
    if not row:
        return None
    d = dict(row)
    d["summary"] = json.loads(d.pop("summary_json", "{}") or "{}")
    return d
