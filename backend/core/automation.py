"""
Post-Market & Intraday Smart Automation Engine for AlphaReview:
  1. Daily Date Archive Groups: auto-create `{date} 涨停`, `{date} 炸板`, `{date} 跌停`
  2. Recent Concept Resonance Clusters: auto-group stocks that hit ZT / ZB / DT in the last N days
     sharing hot concepts (`🔥 近N日·{concept}`) + retreat resonance (`⚠️ 近N日·跌停亏钱共振`)
  3. Smart Combat Pools:
       - `🎯 明日高标晋级观察` (lianban >= 2 + trend leaders + high-board broken)
       - `🐉 龙虎榜游资/机构合买` (today's LHB hot-money / institutional net buys)
       - `⚡ 强势涨停回踩低吸` (recent ZT pullback near MA5/MA10 with shrinking vol)
       - `⚠️ 严重异动监管预警` (10d/30d severe deviation imminent/triggered)
  4. Non-destructive Daily Review Draft Auto-Fill (only fills blank fields, never overwrites user notes)
"""
import datetime
import json
import sqlite3
import time
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from backend.core.concept_repo import is_noise_concept, rebuild_concept_index, split_concept_text
from backend.core.regulatory import calc_regulatory_status
from backend.core.stock_utils import extract_reason_themes
from backend.db.sqlite import get_connection, init_db


def _upsert_auto_group(
    conn: sqlite3.Connection,
    name: str,
    group_type: str,
    color: str,
    ref_date: str,
    sort_order: int,
    items: List[Dict[str, Any]],
    meta: Optional[Dict[str, Any]] = None,
) -> int:
    """Create or replace an automated watchlist group without ever touching manual groups."""
    meta_str = json.dumps(meta or {}, ensure_ascii=False)
    row = conn.execute(
        "SELECT id, group_type FROM watchlist_groups WHERE name = ?",
        (name,),
    ).fetchone()
    if row:
        if row["group_type"] == "manual":
            # Never overwrite a user-created manual group of the same name
            return 0
        gid = int(row["id"])
        conn.execute(
            """
            UPDATE watchlist_groups
            SET color = ?, group_type = ?, ref_date = ?, sort_order = ?, meta_json = ?
            WHERE id = ?
            """,
            (color, group_type, ref_date, sort_order, meta_str, gid),
        )
        conn.execute("DELETE FROM watchlist_items WHERE group_id = ?", (gid,))
    else:
        cur = conn.execute(
            """
            INSERT INTO watchlist_groups (name, color, sort_order, group_type, ref_date, is_pinned, meta_json)
            VALUES (?, ?, ?, ?, ?, 0, ?)
            """,
            (name, color, sort_order, group_type, ref_date, meta_str),
        )
        gid = int(cur.lastrowid)

    if items:
        batch = []
        seen: Set[str] = set()
        for idx, it in enumerate(items):
            code = str(it["ts_code"]).strip().upper()
            if not code or code in seen:
                continue
            seen.add(code)
            batch.append(
                (
                    gid,
                    code,
                    it.get("added_date") or ref_date,
                    it.get("added_price"),
                    str(it.get("tag") or "")[:40],
                    str(it.get("remark") or "")[:160],
                    idx,
                )
            )
        conn.executemany(
            """
            INSERT OR REPLACE INTO watchlist_items
                (group_id, ts_code, added_date, added_price, tag, remark, sort_order)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            batch,
        )
    return len(items)


def _resolve_latest_date(conn: sqlite3.Connection, trade_date: Optional[str]) -> str:
    if trade_date:
        return trade_date
    r = conn.execute("SELECT MAX(trade_date) FROM limit_up_records").fetchone()
    if r and r[0]:
        return str(r[0])
    r2 = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
    return str(r2[0]) if (r2 and r2[0]) else datetime.date.today().isoformat()


def sync_daily_date_groups(conn: sqlite3.Connection, trade_date: str) -> Dict[str, int]:
    """Create/update `{trade_date} 涨停`, `{trade_date} 炸板`, `{trade_date} 跌停` date groups."""
    # Sort order descending by date so newest dates sort first
    ymd_int = int(trade_date.replace("-", ""))
    base_order = 30000000 - ymd_int

    # 1. Limit-up (non-ST)
    zt_rows = conn.execute(
        """
        SELECT r.ts_code, r.lianban_days, r.first_seal_time, r.reason, r.industry,
               COALESCE(b.close, r.close_price) AS close_price, r.kpl_status
        FROM limit_up_records r
        LEFT JOIN daily_bars b ON r.ts_code = b.ts_code AND r.trade_date = b.trade_date
        WHERE r.trade_date = ? AND r.is_st = 0
        ORDER BY r.lianban_days DESC, r.first_seal_time ASC, COALESCE(r.seal_amount, 0) DESC
        """,
        (trade_date,),
    ).fetchall()
    zt_items = [
        {
            "ts_code": r["ts_code"],
            "added_date": trade_date,
            "added_price": r["close_price"],
            "tag": (
                r["kpl_status"]
                if r["kpl_status"]
                else (f"{r['lianban_days']}连板" if (r["lianban_days"] or 1) > 1 else "首板")
            ),
            "remark": f"{(r['first_seal_time'] or '').split(' ')[-1][:5]} {r['reason'] or r['industry'] or ''}".strip(),
        }
        for r in zt_rows
    ]
    zt_cnt = 0
    if zt_items:
        zt_cnt = _upsert_auto_group(
            conn,
            name=f"{trade_date} 涨停",
            group_type="daily_zt",
            color="#EF4444",
            ref_date=trade_date,
            sort_order=base_order * 10 + 1,
            items=zt_items,
            meta={"category": "zt", "count": len(zt_items)},
        )

    # 2. Broken boards
    zb_rows = conn.execute(
        """
        SELECT z.ts_code, z.prev_lianban_days, z.drawdown_from_high, z.kpl_theme, z.industry,
               COALESCE(b.close, z.close_price) AS close_price
        FROM broken_board_records z
        LEFT JOIN daily_bars b ON z.ts_code = b.ts_code AND z.trade_date = b.trade_date
        WHERE z.trade_date = ?
        ORDER BY z.prev_lianban_days DESC, COALESCE(z.amount_wan, 0) DESC
        """,
        (trade_date,),
    ).fetchall()
    zb_items = [
        {
            "ts_code": r["ts_code"],
            "added_date": trade_date,
            "added_price": r["close_price"],
            "tag": f"昨{r['prev_lianban_days']}板炸" if (r["prev_lianban_days"] or 0) >= 2 else "炸板",
            "remark": f"回落{r['drawdown_from_high'] or 0:.1f}% {r['kpl_theme'] or r['industry'] or ''}".strip(),
        }
        for r in zb_rows
    ]
    zb_cnt = 0
    if zb_items:
        zb_cnt = _upsert_auto_group(
            conn,
            name=f"{trade_date} 炸板",
            group_type="daily_zb",
            color="#F59E0B",
            ref_date=trade_date,
            sort_order=base_order * 10 + 2,
            items=zb_items,
            meta={"category": "zb", "count": len(zb_items)},
        )

    # 3. Limit-down
    dt_rows = conn.execute(
        """
        SELECT d.ts_code, d.continuous_days, d.industry,
               COALESCE(b.close, d.close_price) AS close_price
        FROM limit_down_records d
        LEFT JOIN daily_bars b ON d.ts_code = b.ts_code AND d.trade_date = b.trade_date
        WHERE d.trade_date = ?
        ORDER BY d.continuous_days DESC, COALESCE(d.amount_wan, 0) DESC
        """,
        (trade_date,),
    ).fetchall()
    dt_items = [
        {
            "ts_code": r["ts_code"],
            "added_date": trade_date,
            "added_price": r["close_price"],
            "tag": f"{r['continuous_days']}连跌停" if (r["continuous_days"] or 1) > 1 else "跌停",
            "remark": r["industry"] or "",
        }
        for r in dt_rows
    ]
    dt_cnt = 0
    if dt_items:
        dt_cnt = _upsert_auto_group(
            conn,
            name=f"{trade_date} 跌停",
            group_type="daily_dt",
            color="#10B981",
            ref_date=trade_date,
            sort_order=base_order * 10 + 3,
            items=dt_items,
            meta={"category": "dt", "count": len(dt_items)},
        )

    conn.commit()
    return {"zt": zt_cnt, "zb": zb_cnt, "dt": dt_cnt}


def sync_recent_concept_cluster_groups(
    conn: sqlite3.Connection,
    trade_date: str,
    lookback_days: int = 5,
    min_stocks: int = 3,
    max_groups: int = 8,
) -> Dict[str, Any]:
    """
    Scan all limit-up / broken / limit-down stocks over the last `lookback_days` trading days,
    cluster stocks sharing the same core concept into dynamic rolling groups (`🔥 近N日·{concept}`),
    plus a retreat/limit-down resonance group (`⚠️ 近N日·跌停亏钱共振`).
    """
    rebuild_concept_index(conn, force=False)
    date_rows = conn.execute(
        "SELECT DISTINCT trade_date FROM limit_up_records WHERE trade_date <= ? ORDER BY trade_date DESC LIMIT ?",
        (trade_date, lookback_days),
    ).fetchall()
    recent_dates = [r["trade_date"] for r in date_rows]
    if not recent_dates:
        return {"groups_created": 0, "lookback_days": lookback_days}

    d_ph = ",".join("?" for _ in recent_dates)
    # Build per-stock recent activity footprint
    footprint: Dict[str, Dict[str, Any]] = {}

    for r in conn.execute(
        f"""
        SELECT trade_date, ts_code, lianban_days, reason, kpl_theme, industry, concepts, close_price
        FROM limit_up_records
        WHERE trade_date IN ({d_ph}) AND is_st = 0
        ORDER BY trade_date DESC, lianban_days DESC
        """,
        recent_dates,
    ).fetchall():
        code = r["ts_code"]
        fp = footprint.setdefault(
            code,
            {
                "ts_code": code,
                "zt_days": 0,
                "max_lb": 0,
                "zb_days": 0,
                "dt_days": 0,
                "latest_date": r["trade_date"],
                "latest_event": "",
                "reason": "",
                "price": r["close_price"],
                "themes": set(),
            },
        )
        fp["zt_days"] += 1
        lb = int(r["lianban_days"] or 1)
        fp["max_lb"] = max(fp["max_lb"], lb)
        if not fp["latest_event"]:
            fp["latest_date"] = r["trade_date"]
            fp["latest_event"] = f"{r['trade_date'][5:]} {lb}板" if lb > 1 else f"{r['trade_date'][5:]} 首板"
            fp["reason"] = r["reason"] or r["industry"] or ""
        for t in extract_reason_themes(r["reason"] or "") + split_concept_text(r["kpl_theme"] or ""):
            if not is_noise_concept(t):
                fp["themes"].add(t)

    for r in conn.execute(
        f"""
        SELECT trade_date, ts_code, prev_lianban_days, kpl_theme, industry, close_price
        FROM broken_board_records
        WHERE trade_date IN ({d_ph})
        ORDER BY trade_date DESC
        """,
        recent_dates,
    ).fetchall():
        code = r["ts_code"]
        fp = footprint.setdefault(
            code,
            {
                "ts_code": code,
                "zt_days": 0,
                "max_lb": 0,
                "zb_days": 0,
                "dt_days": 0,
                "latest_date": r["trade_date"],
                "latest_event": "",
                "reason": r["kpl_theme"] or r["industry"] or "",
                "price": r["close_price"],
                "themes": set(),
            },
        )
        fp["zb_days"] += 1
        if not fp["latest_event"]:
            fp["latest_event"] = f"{r['trade_date'][5:]} 炸板"
        for t in split_concept_text(r["kpl_theme"] or ""):
            if not is_noise_concept(t):
                fp["themes"].add(t)

    dt_pool_codes: List[str] = []
    for r in conn.execute(
        f"""
        SELECT trade_date, ts_code, continuous_days, industry, close_price
        FROM limit_down_records
        WHERE trade_date IN ({d_ph})
        ORDER BY trade_date DESC, continuous_days DESC
        """,
        recent_dates,
    ).fetchall():
        code = r["ts_code"]
        if code not in dt_pool_codes:
            dt_pool_codes.append(code)
        fp = footprint.setdefault(
            code,
            {
                "ts_code": code,
                "zt_days": 0,
                "max_lb": 0,
                "zb_days": 0,
                "dt_days": 0,
                "latest_date": r["trade_date"],
                "latest_event": "",
                "reason": r["industry"] or "",
                "price": r["close_price"],
                "themes": set(),
            },
        )
        fp["dt_days"] += 1
        if not fp["latest_event"]:
            cd = int(r["continuous_days"] or 1)
            fp["latest_event"] = f"{r['trade_date'][5:]} {cd}跌停" if cd > 1 else f"{r['trade_date'][5:]} 跌停"

    # Fetch latest closing price on `trade_date` + KPL/THS concepts for all active footprint stocks
    all_codes = list(footprint.keys())
    if not all_codes:
        return {"groups_created": 0, "lookback_days": lookback_days}

    c_ph = ",".join("?" for _ in all_codes)
    latest_close = {
        r["ts_code"]: r["close"]
        for r in conn.execute(
            f"SELECT ts_code, close FROM daily_bars WHERE trade_date = ? AND ts_code IN ({c_ph})",
            [trade_date, *all_codes],
        ).fetchall()
    }
    for code, fp in footprint.items():
        if code in latest_close and latest_close[code]:
            fp["price"] = latest_close[code]

    # Map concept -> active stocks using focused concepts (prefer KPL + reason themes, plus focused THS concepts < 260 members)
    concept_sizes = {
        r["concept_name"]: int(r["cnt"])
        for r in conn.execute(
            "SELECT concept_name, COUNT(DISTINCT ts_code) AS cnt FROM stock_concept_index GROUP BY concept_name"
        ).fetchall()
    }
    concept_to_codes: Dict[str, Set[str]] = defaultdict(set)
    kpl_concept_names: Set[str] = set()

    for code, fp in footprint.items():
        for t in fp["themes"]:
            concept_to_codes[t].add(code)

    for r in conn.execute(
        f"SELECT concept_name, ts_code, source FROM stock_concept_index WHERE ts_code IN ({c_ph})",
        all_codes,
    ).fetchall():
        cn = r["concept_name"]
        if is_noise_concept(cn):
            continue
        if r["source"] == "kpl":
            kpl_concept_names.add(cn)
            concept_to_codes[cn].add(r["ts_code"])
        elif r["source"] == "ths" and concept_sizes.get(cn, 9999) <= 220:
            concept_to_codes[cn].add(r["ts_code"])

    # Score candidate concept clusters (focus on concepts with >= min_stocks active stocks, weighted by zt_days & today activity)
    candidates = []
    for cname, members in concept_to_codes.items():
        if len(members) < min_stocks:
            continue
        zt_members = [c for c in members if footprint[c]["zt_days"] > 0]
        if len(zt_members) < max(2, min_stocks - 1):
            continue
        today_zt = sum(1 for c in members if footprint[c]["latest_date"] == trade_date and footprint[c]["zt_days"] > 0)
        max_lb = max((footprint[c]["max_lb"] for c in members), default=1)
        total_zt_hits = sum(footprint[c]["zt_days"] for c in members)
        kpl_bonus = 1.35 if cname in kpl_concept_names else 1.0
        # Penalize overly broad concepts
        size_penalty = 1.0 if concept_sizes.get(cname, 50) <= 120 else 0.78
        score = (total_zt_hits * 2.0 + today_zt * 3.5 + max_lb * 2.0 + len(members) * 0.5) * kpl_bonus * size_penalty
        candidates.append((score, cname, members, len(zt_members), today_zt, max_lb))

    candidates.sort(key=lambda x: -x[0])

    # Deduplicate overlapping concept clusters (skip if >75% identical to an already-chosen cluster)
    chosen = []
    chosen_sets: List[Set[str]] = []
    for cand in candidates:
        members = cand[2]
        if any(len(members & prev) / max(len(members), 1) >= 0.75 for prev in chosen_sets):
            continue
        chosen.append(cand)
        chosen_sets.append(members)
        if len(chosen) >= max_groups:
            break

    # Remove stale old concept_cluster groups before writing fresh rolling ones
    conn.execute("DELETE FROM watchlist_groups WHERE group_type = 'concept_cluster'")

    created_names = []
    for rank_i, (score, cname, members, zt_mem_cnt, today_zt, max_lb) in enumerate(chosen):
        sorted_codes = sorted(
            members,
            key=lambda c: (
                -int(footprint[c]["latest_date"] == trade_date),
                -footprint[c]["max_lb"],
                -footprint[c]["zt_days"],
                -footprint[c]["zb_days"],
            ),
        )[:25]
        items = [
            {
                "ts_code": c,
                "added_date": footprint[c]["latest_date"],
                "added_price": footprint[c]["price"],
                "tag": footprint[c]["latest_event"],
                "remark": footprint[c]["reason"],
            }
            for c in sorted_codes
        ]
        gname = f"近{lookback_days}日·{cname}"
        _upsert_auto_group(
            conn,
            name=gname,
            group_type="concept_cluster",
            color="#F97316" if rank_i < 3 else "#F59E0B",
            ref_date=trade_date,
            sort_order=100 + rank_i,
            items=items,
            meta={
                "concept_name": cname,
                "lookback_days": lookback_days,
                "zt_members": zt_mem_cnt,
                "today_zt": today_zt,
                "max_board": max_lb,
            },
        )
        created_names.append(gname)

    # Also build a dedicated Retreat / Limit-Down Resonance group if >= 3 limit-down stocks in lookback window
    if len(dt_pool_codes) >= 3:
        dt_sorted = sorted(
            dt_pool_codes,
            key=lambda c: (-footprint[c]["dt_days"], footprint[c]["latest_date"] != trade_date),
        )[:25]
        dt_items = [
            {
                "ts_code": c,
                "added_date": footprint[c]["latest_date"],
                "added_price": footprint[c]["price"],
                "tag": f"{footprint[c]['dt_days']}次跌停" if footprint[c]["dt_days"] > 1 else footprint[c]["latest_event"],
                "remark": footprint[c]["reason"],
            }
            for c in dt_sorted
        ]
        _upsert_auto_group(
            conn,
            name=f"近{lookback_days}日·跌停亏钱共振",
            group_type="concept_cluster",
            color="#10B981",
            ref_date=trade_date,
            sort_order=120,
            items=dt_items,
            meta={"category": "retreat", "lookback_days": lookback_days},
        )
        created_names.append(f"近{lookback_days}日·跌停亏钱共振")

    conn.commit()
    return {
        "groups_created": len(created_names),
        "names": created_names,
        "lookback_days": lookback_days,
        "dates": recent_dates,
    }


def sync_smart_combat_pools(conn: sqlite3.Connection, trade_date: str) -> Dict[str, int]:
    """Generate 4 high-ROI daily combat pools: High-Board Watch, LHB Hot-Money, ZT Pullback, Regulatory Alert."""
    res = {"high_board": 0, "lhb_buy": 0, "zt_pullback": 0, "regulatory": 0}

    # 1. Tomorrow High-Board & Promotion Watch Pool
    hb_items: List[Dict[str, Any]] = []
    seen_hb: Set[str] = set()
    for r in conn.execute(
        """
        SELECT r.ts_code, r.lianban_days, r.reason, r.industry, r.kpl_status,
               COALESCE(b.close, r.close_price) AS close_price
        FROM limit_up_records r
        LEFT JOIN daily_bars b ON r.ts_code = b.ts_code AND r.trade_date = b.trade_date
        WHERE r.trade_date = ? AND r.is_st = 0 AND r.lianban_days >= 2
        ORDER BY r.lianban_days DESC, COALESCE(r.seal_amount, 0) DESC
        """,
        (trade_date,),
    ).fetchall():
        seen_hb.add(r["ts_code"])
        hb_items.append(
            {
                "ts_code": r["ts_code"],
                "added_date": trade_date,
                "added_price": r["close_price"],
                "tag": r["kpl_status"] or f"{r['lianban_days']}连板",
                "remark": r["reason"] or r["industry"] or "",
            }
        )
    for r in conn.execute(
        """
        SELECT z.ts_code, z.prev_lianban_days, z.drawdown_from_high, z.kpl_theme, z.industry,
               COALESCE(b.close, z.close_price) AS close_price
        FROM broken_board_records z
        LEFT JOIN daily_bars b ON z.ts_code = b.ts_code AND z.trade_date = b.trade_date
        WHERE z.trade_date = ? AND z.prev_lianban_days >= 2
        ORDER BY z.prev_lianban_days DESC
        """,
        (trade_date,),
    ).fetchall():
        if r["ts_code"] not in seen_hb:
            seen_hb.add(r["ts_code"])
            hb_items.append(
                {
                    "ts_code": r["ts_code"],
                    "added_date": trade_date,
                    "added_price": r["close_price"],
                    "tag": f"昨{r['prev_lianban_days']}板炸",
                    "remark": f"回落{r['drawdown_from_high'] or 0:.1f}% {r['kpl_theme'] or r['industry'] or ''}".strip(),
                }
            )
    if hb_items:
        res["high_board"] = _upsert_auto_group(
            conn,
            name="明日高标晋级观察",
            group_type="smart_pool",
            color="#EF4444",
            ref_date=trade_date,
            sort_order=201,
            items=hb_items,
            meta={"pool_id": "high_board", "desc": "今日全部≥2连板与高标炸板，次日开盘盯承接与晋级"},
        )

    # 2. LHB Hot Money & Institutional Net-Buy Pool
    lhb_items: List[Dict[str, Any]] = []
    hm_by_stock: Dict[str, Tuple[float, List[str]]] = defaultdict(lambda: (0.0, []))
    for r in conn.execute(
        "SELECT ts_code, hm_name, net_amount FROM hot_money_trades WHERE trade_date = ? AND net_amount > 0 ORDER BY net_amount DESC",
        (trade_date,),
    ).fetchall():
        tot, names = hm_by_stock[r["ts_code"]]
        if len(names) < 3:
            names.append(r["hm_name"])
        hm_by_stock[r["ts_code"]] = (tot + float(r["net_amount"] or 0.0), names)

    for r in conn.execute(
        """
        SELECT d.ts_code, d.net_buy, d.reason, d.seats_json, b.close
        FROM dragon_tiger_records d
        LEFT JOIN daily_bars b ON d.ts_code = b.ts_code AND d.trade_date = b.trade_date
        WHERE d.trade_date = ? AND COALESCE(d.net_buy, 0) > 1500
        ORDER BY d.net_buy DESC
        LIMIT 25
        """,
        (trade_date,),
    ).fetchall():
        hm_tot, hm_names = hm_by_stock.get(r["ts_code"], (0.0, []))
        has_inst = "机构专用" in (r["seats_json"] or "")
        if not hm_names and not has_inst and float(r["net_buy"] or 0) < 3500:
            continue
        tag_parts = []
        if hm_names:
            tag_parts.append("/".join(hm_names[:2]))
        if has_inst:
            tag_parts.append("机构")
        lhb_items.append(
            {
                "ts_code": r["ts_code"],
                "added_date": trade_date,
                "added_price": r["close"],
                "tag": "+".join(tag_parts) or "龙虎净买",
                "remark": f"净买+{round(float(r['net_buy'] or 0))}万 · {r['reason'] or ''}"[:120],
            }
        )
    if lhb_items:
        res["lhb_buy"] = _upsert_auto_group(
            conn,
            name="龙虎榜游资机构合买",
            group_type="smart_pool",
            color="#A855F7",
            ref_date=trade_date,
            sort_order=202,
            items=lhb_items[:20],
            meta={"pool_id": "lhb_buy", "desc": "当日知名游资/机构大额净买入上榜标的"},
        )

    # 3. Strong ZT Pullback (N-day low-absorption candidates: hit ZT 2~7 trading days ago, currently pulling back smoothly)
    recent_8 = [
        r["trade_date"]
        for r in conn.execute(
            "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date <= ? ORDER BY trade_date DESC LIMIT 8",
            (trade_date,),
        ).fetchall()
    ]
    if len(recent_8) >= 4:
        win_dates = recent_8[2:]  # 2~7 trading days ago (exclude today & yesterday)
        w_ph = ",".join("?" for _ in win_dates)
        zt_cands = conn.execute(
            f"""
            SELECT ts_code, MAX(trade_date) AS zt_date, MAX(lianban_days) AS max_lb, MAX(reason) AS reason
            FROM limit_up_records
            WHERE trade_date IN ({w_ph}) AND is_st = 0
            GROUP BY ts_code
            """,
            win_dates,
        ).fetchall()
        pb_items: List[Dict[str, Any]] = []
        for r in zt_cands:
            code = r["ts_code"]
            bars = conn.execute(
                "SELECT trade_date, open, high, low, close, pct_chg, vol FROM daily_bars WHERE ts_code = ? AND trade_date <= ? ORDER BY trade_date DESC LIMIT 10",
                (code, trade_date),
            ).fetchall()
            if len(bars) < 5 or bars[0]["trade_date"] != trade_date:
                continue
            today_b = bars[0]
            # Find the ZT bar
            zt_bar = next((b for b in bars if b["trade_date"] == r["zt_date"]), None)
            if not zt_bar or not zt_bar["open"] or not today_b["close"]:
                continue
            ma5 = sum(float(b["close"]) for b in bars[:5]) / 5.0
            ma10 = sum(float(b["close"]) for b in bars[: min(10, len(bars))]) / min(10, len(bars))
            c = float(today_b["close"])
            # Conditions: not limit-up today, holding above ZT open, near MA5/MA10 (-3%..+4%), shrinking volume vs ZT bar
            if (
                float(today_b["pct_chg"] or 0) < 7.0
                and float(today_b["pct_chg"] or 0) > -6.5
                and c >= float(zt_bar["open"]) * 0.99
                and abs(c / ma5 - 1.0) <= 0.045
                and c >= ma10 * 0.97
                and float(today_b["vol"] or 0) < float(zt_bar["vol"] or 1e12) * 0.92
            ):
                pb_items.append(
                    {
                        "ts_code": code,
                        "added_date": trade_date,
                        "added_price": c,
                        "tag": f"{r['zt_date'][5:]}涨停回踩",
                        "remark": f"缩量回踩MA5({ma5:.2f}) · {r['reason'] or ''}"[:120],
                        "_score": (int(r["max_lb"] or 1) * 10) - abs(c / ma5 - 1.0) * 100,
                    }
                )
        pb_items.sort(key=lambda x: -x["_score"])
        if pb_items:
            res["zt_pullback"] = _upsert_auto_group(
                conn,
                name="强势涨停缩量回踩低吸",
                group_type="smart_pool",
                color="#06B6D4",
                ref_date=trade_date,
                sort_order=203,
                items=pb_items[:20],
                meta={"pool_id": "zt_pullback", "desc": "近2~7日涨停、缩量回踩MA5/MA10且不破起涨阳线底"},
            )

    # 4. Regulatory Severe Deviation Alert Pool
    reg_cands = conn.execute(
        """
        SELECT DISTINCT r.ts_code, sb.board, r.lianban_days, r.reason
        FROM limit_up_records r
        LEFT JOIN stock_basic sb ON r.ts_code = sb.ts_code
        WHERE r.trade_date >= (SELECT MIN(d) FROM (SELECT DISTINCT trade_date AS d FROM limit_up_records WHERE trade_date <= ? ORDER BY trade_date DESC LIMIT 5))
          AND r.trade_date <= ?
          AND r.is_st = 0
          AND r.lianban_days >= 2
        """,
        (trade_date, trade_date),
    ).fetchall()
    reg_items: List[Dict[str, Any]] = []
    seen_reg: Set[str] = set()
    for r in reg_cands:
        code = r["ts_code"]
        if code in seen_reg:
            continue
        seen_reg.add(code)
        try:
            st = calc_regulatory_status(conn, code, trade_date, r["board"])
        except Exception:
            continue
        if not st:
            continue
        if st.get("risk_level") in ("triggered", "imminent") or float(st.get("dev_10d") or 0) >= 75 or float(st.get("dev_30d") or 0) >= 150:
            bar_r = conn.execute("SELECT close FROM daily_bars WHERE ts_code=? AND trade_date=?", (code, trade_date)).fetchone()
            reg_items.append(
                {
                    "ts_code": code,
                    "added_date": trade_date,
                    "added_price": bar_r["close"] if bar_r else None,
                    "tag": st.get("badge") or f"10日+{st.get('dev_10d', 0):.0f}%",
                    "remark": f"10日偏离{st.get('dev_10d', 0):+.1f}% / 30日{st.get('dev_30d', 0):+.1f}% · {r['reason'] or ''}"[:120],
                    "_dev": max(float(st.get("dev_10d") or 0), float(st.get("dev_30d") or 0) / 2.0),
                }
            )
    reg_items.sort(key=lambda x: -x["_dev"])
    if reg_items:
        res["regulatory"] = _upsert_auto_group(
            conn,
            name="严重异动监管预警池",
            group_type="smart_pool",
            color="#E11D48",
            ref_date=trade_date,
            sort_order=204,
            items=reg_items[:18],
            meta={"pool_id": "regulatory", "desc": "逼近或触发10日100%/30日200%严重异动监控红线"},
        )

    conn.commit()
    return res


def generate_auto_review_draft(conn: sqlite3.Connection, trade_date: str) -> bool:
    """Non-destructively pre-fill today's `daily_reviews` skeleton when user hasn't written notes yet."""
    st = conn.execute("SELECT * FROM market_daily_stats WHERE trade_date = ?", (trade_date,)).fetchone()
    if not st:
        return False

    existing = conn.execute("SELECT * FROM daily_reviews WHERE trade_date = ?", (trade_date,)).fetchone()
    if existing and (existing["main_themes_note"] or existing["self_review"]):
        # Respect user's manual notes
        return False

    # Top themes today
    top_themes = conn.execute(
        """
        SELECT theme_name, COUNT(DISTINCT ts_code) AS cnt, MAX(lianban_days) AS max_lb
        FROM limit_up_themes
        WHERE trade_date = ? AND theme_level = 'reason'
        GROUP BY theme_name
        ORDER BY cnt DESC, max_lb DESC
        LIMIT 5
        """,
        (trade_date,),
    ).fetchall()
    theme_lines = "、".join(f"{r['theme_name']}({r['cnt']}板/高{r['max_lb']})" for r in top_themes)

    # Highest boards
    top_lbs = conn.execute(
        "SELECT name, lianban_days, reason FROM limit_up_records WHERE trade_date=? AND is_st=0 ORDER BY lianban_days DESC, COALESCE(seal_amount,0) DESC LIMIT 4",
        (trade_date,),
    ).fetchall()
    lb_str = "、".join(f"{r['name']}({r['lianban_days']}板)" for r in top_lbs)

    # Top hot money buys
    top_hm = conn.execute(
        "SELECT hm_name, ts_name, net_amount FROM hot_money_trades WHERE trade_date=? AND net_amount > 0 ORDER BY net_amount DESC LIMIT 4",
        (trade_date,),
    ).fetchall()
    hm_str = "、".join(f"{r['hm_name']}买{r['ts_name']}(+{round(r['net_amount'])}万)" for r in top_hm)

    zt_cnt = int(st["zt_count"] or 0)
    zb_cnt = int(st["broken_count"] or 0)
    dt_cnt = int(st["dt_count"] or 0)
    max_b = int(st["max_board"] or 0)
    amt_yi = round(float(st["total_amount"] or 0.0) / 1e8, 0)
    prev_prem = st["prev_zt_avg_pct"]
    prem_str = f"{prev_prem:+.2f}%" if prev_prem is not None else "--"

    # Heuristic emotion phase draft
    if dt_cnt >= 25 or (prev_prem is not None and prev_prem < -1.5):
        auto_phase = "退潮/冰点"
    elif zt_cnt >= 75 and max_b >= 5:
        auto_phase = "主升/高潮"
    elif zb_cnt >= 30 and zt_cnt >= 40:
        auto_phase = "分歧"
    else:
        auto_phase = "震荡修复"

    draft_themes = (
        f"[系统自动盘后摘要 {trade_date}]\n"
        f"• 市场量能：{amt_yi:.0f}亿 | 涨停 {zt_cnt} / 炸板 {zb_cnt} / 跌停 {dt_cnt} | 最高 {max_b}板 | 昨涨停溢价 {prem_str}\n"
        f"• 核心主线：{theme_lines or '轮动分散'}\n"
        f"• 空间高标：{lb_str or '--'}\n"
        f"• 游资动向：{hm_str or '待同步龙虎榜'}"
    )

    conn.execute(
        """
        INSERT INTO daily_reviews (trade_date, emotion_phase, main_themes_note)
        VALUES (?, ?, ?)
        ON CONFLICT(trade_date) DO UPDATE SET
            emotion_phase = CASE WHEN daily_reviews.emotion_phase = '' THEN excluded.emotion_phase ELSE daily_reviews.emotion_phase END,
            main_themes_note = CASE WHEN daily_reviews.main_themes_note = '' THEN excluded.main_themes_note ELSE daily_reviews.main_themes_note END,
            updated_at = CURRENT_TIMESTAMP
        """,
        (trade_date, auto_phase, draft_themes),
    )
    conn.commit()
    return True


def run_post_market_automations(
    trade_date: Optional[str] = None,
    lookback_days: int = 5,
    backfill_recent_days: int = 1,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Dict[str, Any]:
    """Run the full post-market automation suite (daily groups + concept clusters + smart pools + review draft)."""
    init_db()
    conn = get_connection()
    t0 = time.time()
    try:
        td = _resolve_latest_date(conn, trade_date)
        if progress_cb:
            progress_cb(15, f"自动生成每日涨停/炸板/跌停日期分组 (截至 {td})...")

        if backfill_recent_days > 1:
            d_rows = conn.execute(
                "SELECT DISTINCT trade_date FROM limit_up_records WHERE trade_date <= ? ORDER BY trade_date DESC LIMIT ?",
                (td, backfill_recent_days),
            ).fetchall()
            dates_to_build = [r["trade_date"] for r in reversed(d_rows)]
        else:
            dates_to_build = [td]

        daily_res = {}
        for d in dates_to_build:
            daily_res[d] = sync_daily_date_groups(conn, d)

        if progress_cb:
            progress_cb(45, f"自动聚类近 {lookback_days} 日涨停/炸板/跌停同概念共振分组...")
        concept_res = sync_recent_concept_cluster_groups(conn, td, lookback_days=lookback_days)

        if progress_cb:
            progress_cb(72, "自动生成明日高标/游资合买/回踩低吸/监管预警作战池...")
        smart_res = sync_smart_combat_pools(conn, td)

        if progress_cb:
            progress_cb(90, "自动预填当日盘后复盘摘要草稿...")
        draft_filled = generate_auto_review_draft(conn, td)

        elapsed = round(time.time() - t0, 2)
        if progress_cb:
            progress_cb(100, f"自动化任务完成 ({td}，耗时 {elapsed}s)")
        return {
            "ok": True,
            "trade_date": td,
            "daily_groups": daily_res,
            "concept_clusters": concept_res,
            "smart_pools": smart_res,
            "review_draft_filled": draft_filled,
            "elapsed_seconds": elapsed,
        }
    finally:
        conn.close()
