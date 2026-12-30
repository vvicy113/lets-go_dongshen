"""
AlphaReview V3.7 — 50-Slot Persistent Super Level2 Real-Time Streaming Engine
(`backend/core/feed/super_l2_stream.py`).

Maximizes all 50 Super Level2 live monitoring slots (`maxAccountSymbols=50`, `maxConnections=1`):
  - Single process-wide async WebSocket connection (`wss://market-api.gpdata.top/api/v1/super-level2-live`),
    strictly respecting:
      * `maxConnections = 1` (also multiplexes ad-hoc `op=query` calls from `super_l2.py` so a 2nd socket is NEVER opened!)
      * `maxAccountSymbols = 50` (1 slot = 1 unique symbol; multiple channels on the same symbol share 1 slot!)
      * `minCommandIntervalMs = 100` (enforced via serialized send lock >= 120ms)
      * `heartbeatIntervalSeconds = 20` (`{"op": "ping"}` every 18s)
      * `permessage-deflate` compression
  - Three-Phase Dynamic 50-Slot Hot-Swap (`unsubscribe_many` + `subscribe` with 0 cooldown):
      * Phase 1 `morning` (09:13–10:30): Holdings (4 ch) + Core Anchors (3 ch) + Active SSP/SSN (2 ch) + Prev-ZT/1B Seeds (2 ch) -> 50/50
      * Phase 2 `midday`  (10:30–13:55): Holdings + Core Anchors + SSP/SSN + Live Surging Leaders/Precursors -> 50/50
      * Phase 3 `tail`    (13:55–15:03): Holdings + Core Anchors + Full V3.5 4-Pool Tail Candidates (Special/Normal/SSP·SSN/3B-Dragon, 3 ch) -> 50/50
  - Zero-Latency In-Memory Rolling Microstructure State & Real-Time Alerts:
      * Real-time 09:30–09:35 Buy1 front big-order flash-cancel rate (`m5_flash_cancel`, 2026 t=+2.88)
      * Real-time 14:48–14:57 Tail Triple-Trap (`Rule C`: `ask_wall_r>=3.0`, `end_lot_ratio>=1.30`, `end_obi5>=0.25`, 2026 t=+2.27)
      * Real-time Limit-Up Buy1 seal-order drop (>=50% from 60s peak) & 09:20 auction fake-bid drop
      * Real-time Exchange-Grade 4-Tier Active Flow (`L2_TIER_BIG_DUMP` / `L2_TIER_INST_ACCUM`)
      * Persists urgent L2 alerts into `alert_events` and broadcasts via `feed_hub`.
"""
from __future__ import annotations

import asyncio
import datetime
import json
import sqlite3
import threading
import time
import uuid
from collections import deque
from statistics import mean
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

from backend.core.feed.super_l2 import (
    WSS_LIVE_URL,
    _parse_holographic_snapshot,
    _parse_tier_stats,
    _to_symbol,
    get_super_l2_config,
)
from backend.db.sqlite import db_session

MAX_SLOTS = 50
MIN_CMD_INTERVAL_SEC = 0.13
HEARTBEAT_SEC = 18.0

# Channel profiles by slot priority group (all channels on 1 symbol still consume ONLY 1 slot!)
GROUP_CHANNELS: Dict[str, List[str]] = {
    "holding": ["order-queue", "large-order-details", "holographic-queue", "trade-tier-statistics"],
    "anchor": ["order-queue", "large-order-details", "trade-tier-statistics"],
    "tail_candidate": ["order-queue", "holographic-queue", "trade-tier-statistics"],
    "ssp_ssn": ["order-queue", "trade-tier-statistics"],
    "prev_zt_dragon": ["order-queue", "trade-tier-statistics"],
    "intraday_mover": ["order-queue", "trade-tier-statistics"],
    "watchlist": ["order-queue", "trade-tier-statistics"],
}

ALL_MANAGED_APIS = [
    "order-queue",
    "large-order-details",
    "holographic-queue",
    "trade-tier-statistics",
]


def _now_hm() -> str:
    return datetime.datetime.now().strftime("%H:%M")


def _now_hms() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


def _is_in_trading_window(conn: Optional[sqlite3.Connection] = None) -> bool:
    now = datetime.datetime.now()
    today_iso = now.date().isoformat()
    is_open = now.weekday() < 5
    if conn is not None:
        try:
            row = conn.execute("SELECT is_open FROM trade_calendar WHERE cal_date=?", (today_iso,)).fetchone()
            if row is not None:
                is_open = int(row["is_open"]) == 1
        except Exception:
            pass
    if not is_open:
        return False
    t = now.time()
    return (
        datetime.time(9, 13, 30) <= t <= datetime.time(11, 32, 0)
        or datetime.time(12, 58, 0) <= t <= datetime.time(15, 3, 0)
    )


def detect_combat_phase(now: Optional[datetime.datetime] = None) -> str:
    dt = now or datetime.datetime.now()
    hm = dt.strftime("%H:%M")
    if hm < "10:32":
        return "morning"
    if hm < "13:55":
        return "midday"
    return "tail"


# ==============================================================================
# 3-Phase Dynamic 50-Slot Roster Builder (Strictly <= 50 unique symbols)
# ==============================================================================
def build_50_slot_plan(
    conn: sqlite3.Connection,
    *,
    phase: str = "auto",  # 'auto' | 'morning' | 'midday' | 'tail'
    custom_codes: Optional[List[str]] = None,
    use_live: bool = False,
) -> Dict[str, Any]:
    """
    Assemble up to 50 highest-value 10cm symbols for the given combat phase,
    tagging each symbol with its `group`, `role_label`, `strategy_hint`, and subscribed `apis`.
    """
    eff_phase = detect_combat_phase() if (not phase or phase == "auto") else phase.lower()
    if eff_phase not in ("morning", "midday", "tail"):
        eff_phase = "morning"

    row_td = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
    latest_db_date = str(row_td[0]) if (row_td and row_td[0]) else datetime.date.today().isoformat()
    today_iso = datetime.date.today().isoformat()
    target_td = today_iso if use_live else latest_db_date

    # Name & basic info cache
    sb_map: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute("SELECT ts_code, name, industry, board, circ_mv, is_st FROM stock_basic").fetchall():
        sb_map[r["ts_code"]] = dict(r)

    slots: List[Dict[str, Any]] = []
    seen_sym: Set[str] = set()

    def _add_slot(
        ts_code: str,
        group: str,
        role_label: str,
        *,
        strategy_hint: str = "",
        extra_meta: Optional[Dict[str, Any]] = None,
        allow_non_main: bool = False,
    ) -> bool:
        if len(slots) >= MAX_SLOTS:
            return False
        tc = (ts_code or "").strip().upper()
        if not tc:
            return False
        if "." not in tc and len(tc) == 6:
            tc = f"{tc}.SH" if tc.startswith(("6", "9")) else f"{tc}.SZ"
        sym = _to_symbol(tc)
        if len(sym) != 6 or not sym.isdigit() or sym in seen_sym:
            return False
        info = sb_map.get(tc) or {}
        if not allow_non_main:
            if int(info.get("is_st") or 0) == 1:
                return False
            board = str(info.get("board") or "main")
            if board not in ("main", ""):
                return False
            mv = float(info.get("circ_mv") or 0.0)
            if 0 < mv < 30.0:
                return False
        seen_sym.add(sym)
        apis = list(GROUP_CHANNELS.get(group) or ["order-queue", "trade-tier-statistics"])
        slots.append(
            {
                "slot_idx": len(slots) + 1,
                "symbol": sym,
                "ts_code": tc,
                "name": info.get("name") or tc,
                "industry": info.get("industry") or "",
                "circ_mv": round(float(info.get("circ_mv") or 0.0), 1) or None,
                "group": group,
                "role_label": role_label,
                "strategy_hint": strategy_hint,
                "apis": apis,
                "meta": extra_meta or {},
            }
        )
        return True

    # 0. Optional user-pinned custom codes first
    for c in (custom_codes or []):
        _add_slot(c, "holding", "手动置顶监控", allow_non_main=True)

    # 1. Tier A (Always): Active real holdings (4 channels full-stack!)
    holding_codes: List[str] = []
    for r in conn.execute(
        "SELECT ts_code, name, cost_price, position_pct FROM active_positions WHERE status='holding' ORDER BY position_pct DESC"
    ).fetchall():
        holding_codes.append(r["ts_code"])
        _add_slot(
            r["ts_code"],
            "holding",
            f"实盘持仓({r['position_pct'] or 0:.0f}%)",
            extra_meta={"cost_price": r["cost_price"], "position_pct": r["position_pct"]},
            allow_non_main=True,
        )

    # 2. Tier B (Always): Core Anchors of Active Holdings + Latest Session Anchors (3 channels, capped at 10)
    anchor_added = 0
    max_anchors = 10

    def _add_anchor(code: str, lbl: str) -> None:
        nonlocal anchor_added
        if anchor_added >= max_anchors:
            return
        if _add_slot(code, "anchor", lbl, allow_non_main=True):
            anchor_added += 1

    # 2a. From active trade_plans.anchors_json
    for r in conn.execute(
        "SELECT ts_code, anchors_json FROM trade_plans WHERE status != 'archived' ORDER BY id DESC LIMIT 6"
    ).fetchall():
        try:
            ancs = json.loads(r["anchors_json"] or "[]")
            for a in ancs:
                if a.get("ts_code"):
                    _add_anchor(a["ts_code"], f"持仓锚·{a.get('role_label') or '核心锚'}")
        except Exception:
            pass

    # 2b. From latest decision_session anchors (e.g. 海能达/天奥/星网宇达/通鼎/天融信)
    last_sid_row = conn.execute("SELECT MAX(id) FROM decision_sessions").fetchone()
    if last_sid_row and last_sid_row[0]:
        for r in conn.execute(
            "SELECT ts_code, name, grade FROM decision_items WHERE session_id=? AND role='anchor' ORDER BY sort_order ASC",
            (last_sid_row[0],),
        ).fetchall():
            _add_anchor(r["ts_code"], f"复盘核心锚({r['grade'] or 'S'})")

    # 2c. From stock_anchor_links for active holdings (top 4 per holding)
    if holding_codes:
        ph = ",".join("?" for _ in holding_codes)
        for r in conn.execute(
            f"""
            SELECT anchor_code, base_score
            FROM stock_anchor_links
            WHERE ts_code IN ({ph})
            ORDER BY base_score DESC
            LIMIT 8
            """,
            holding_codes,
        ).fetchall():
            _add_anchor(r["anchor_code"], "图谱共振锚")

    # 3. Phase-Specific Main Fill (up to 50/50 slots!)
    if eff_phase == "tail":
        # TAIL COMBAT (13:55–15:03): Fill remaining ~39 slots with live V3.5 4-Pool Tail Candidates!
        try:
            from backend.core.pattern_special import get_special_config, scan_special_candidates

            sp_res = scan_special_candidates(conn, target_td, cfg=get_special_config(conn), use_live_quotes=use_live)
            sp_10cm = [c for c in (sp_res.get("matches") or []) if not c.get("ref_only")]
            for c in sp_10cm[:16]:
                _add_slot(
                    c["ts_code"],
                    "tail_candidate",
                    f"Special({c.get('pattern_grade', '')}级)",
                    strategy_hint="special",
                    extra_meta={"pool": "special", "grade": c.get("pattern_grade"), "above_ma5": c.get("above_ma5")},
                )
        except Exception:
            pass

        try:
            from backend.core.pattern_normal import get_normal_config, scan_normal_candidates

            nm_res = scan_normal_candidates(conn, target_td, cfg=get_normal_config(conn), use_live_quotes=use_live)
            nm_10cm = [c for c in (nm_res.get("matches") or []) if not c.get("ref_only")]
            for c in nm_10cm[:16]:
                _add_slot(
                    c["ts_code"],
                    "tail_candidate",
                    f"Normal({c.get('pattern_grade', '')}级·{c.get('subtype_code', '')})",
                    strategy_hint="normal",
                    extra_meta={"pool": "normal", "grade": c.get("pattern_grade"), "above_ma5": c.get("above_ma5")},
                )
        except Exception:
            pass

        try:
            from backend.core.dragon_cycle import _scan_3b_deep_shrink_setups

            d3_list = _scan_3b_deep_shrink_setups(conn, latest_db_date, limit=6)
            for c in d3_list:
                _add_slot(
                    c["ts_code"],
                    "tail_candidate",
                    f"3B+真龙低吸({c.get('max_lb','3')}B)",
                    strategy_hint="dragon_3b",
                    extra_meta={"pool": "dragon_3b", "max_lb": c.get("max_lb")},
                )
        except Exception:
            pass

        # Active SSP / SSN pool entries
        for r in conn.execute(
            """
            SELECT ts_code, pool_type, pattern_grade, pattern_score
            FROM special_pool_entries
            WHERE pool_type IN ('ssp', 'ssn') AND status IN ('active', 'breakout') AND board_type = 'main'
            ORDER BY pattern_score DESC
            LIMIT 16
            """
        ).fetchall():
            _add_slot(
                r["ts_code"],
                "tail_candidate",
                f"{str(r['pool_type']).upper()}追踪({r['pattern_grade'] or ''})",
                strategy_hint=str(r["pool_type"]),
            )

    elif eff_phase == "midday":
        # MIDDAY (10:30–13:55): Keep SSP/SSN + Hot-swap into live intraday leaders & attack precursors!
        for r in conn.execute(
            """
            SELECT ts_code, pool_type, pattern_grade
            FROM special_pool_entries
            WHERE pool_type IN ('ssp', 'ssn') AND status IN ('active', 'breakout') AND board_type = 'main'
            ORDER BY pattern_score DESC
            LIMIT 15
            """
        ).fetchall():
            _add_slot(r["ts_code"], "ssp_ssn", f"{str(r['pool_type']).upper()}追踪({r['pattern_grade'] or ''})")

        if use_live:
            try:
                from backend.core.feed.live_zt_pool import fetch_live_zt_ladder

                lad = fetch_live_zt_ladder(conn)
                for z in (lad.get("records") or [])[:20]:
                    _add_slot(
                        z.get("ts_code") or "",
                        "intraday_mover",
                        f"盘中封板({z.get('lianban_days', 1)}B)",
                    )
            except Exception:
                pass
            try:
                from backend.core.feed.tencent_feed import fetch_live_market_movers

                mv = fetch_live_market_movers(limit=25)
                for m in (mv.get("items") or []):
                    if float(m.get("pct_chg") or 0) >= 5.5:
                        _add_slot(
                            m.get("ts_code") or "",
                            "intraday_mover",
                            f"盘中冲锋({float(m.get('pct_chg') or 0):+.1f}%)",
                        )
            except Exception:
                pass

    else:
        # MORNING (09:13–10:30): Active SSP/SSN + Yesterday's 10cm >=30亿 ZT Ladder & 1B/2B Dragon Seeds!
        for r in conn.execute(
            """
            SELECT ts_code, pool_type, pattern_grade, pattern_score
            FROM special_pool_entries
            WHERE pool_type IN ('ssp', 'ssn') AND status IN ('active', 'breakout') AND board_type = 'main'
            ORDER BY pattern_score DESC
            LIMIT 15
            """
        ).fetchall():
            _add_slot(
                r["ts_code"],
                "ssp_ssn",
                f"{str(r['pool_type']).upper()}早盘点火({r['pattern_grade'] or ''})",
                strategy_hint=str(r["pool_type"]),
            )

        # Dragon cycle 2B & 1B seeds from latest completed trading day
        try:
            from backend.core.dragon_cycle import scan_cycle_transition_dragons

            dc = scan_cycle_transition_dragons(conn, trade_date=latest_db_date, limit=12)
            for c in (dc.get("candidates_2b") or [])[:8]:
                _add_slot(c["ts_code"], "prev_zt_dragon", f"2B卡位龙({c.get('grade','')})")
            for c in (dc.get("candidates_1b") or [])[:8]:
                _add_slot(c["ts_code"], "prev_zt_dragon", f"1B活口种子({c.get('grade','')})")
            for c in (dc.get("dragon_pullback_s_plus") or [])[:6]:
                _add_slot(c["ts_code"], "prev_zt_dragon", f"3B+真龙低吸", strategy_hint="dragon_3b")
        except Exception:
            pass

    # 4. Top up remaining slots to 50/50 with yesterday's strongest 10cm >=30亿 ZT ladder + watchlist + active plans!
    if len(slots) < MAX_SLOTS:
        zt_ld_row = conn.execute("SELECT MAX(trade_date) FROM limit_up_records").fetchone()
        zt_ld = str(zt_ld_row[0]) if (zt_ld_row and zt_ld_row[0]) else ""
        if zt_ld:
            for r in conn.execute(
                """
                SELECT ts_code, lianban_days, seal_amount
                FROM limit_up_records
                WHERE trade_date = ? AND is_st = 0 AND COALESCE(board_type, 'main') = 'main'
                ORDER BY lianban_days DESC, COALESCE(seal_amount, 0) DESC
                LIMIT 50
                """,
                (zt_ld,),
            ).fetchall():
                if not _add_slot(r["ts_code"], "prev_zt_dragon", f"昨{r['lianban_days']}B涨停梯队"):
                    if len(slots) >= MAX_SLOTS:
                        break

    if len(slots) < MAX_SLOTS:
        for r in conn.execute("SELECT DISTINCT ts_code FROM watchlist_items LIMIT 30").fetchall():
            if not _add_slot(r["ts_code"], "watchlist", "自选监控"):
                if len(slots) >= MAX_SLOTS:
                    break

    if len(slots) < MAX_SLOTS:
        for r in conn.execute("SELECT DISTINCT ts_code FROM trade_plans WHERE status != 'archived' ORDER BY id DESC LIMIT 20").fetchall():
            if not _add_slot(r["ts_code"], "watchlist", "计划跟踪"):
                if len(slots) >= MAX_SLOTS:
                    break

    # Summary by group
    group_counts: Dict[str, int] = {}
    total_sub_channels = 0
    for s in slots:
        group_counts[s["group"]] = group_counts.get(s["group"], 0) + 1
        total_sub_channels += len(s["apis"])

    return {
        "phase": eff_phase,
        "target_date": target_td,
        "slot_count": len(slots),
        "max_slots": MAX_SLOTS,
        "utilization_pct": round(len(slots) / MAX_SLOTS * 100.0, 1),
        "total_channel_subscriptions": total_sub_channels,
        "group_counts": group_counts,
        "slots": slots,
    }


# ==============================================================================
# Per-Symbol Real-Time Rolling Microstructure State
# ==============================================================================
class _SymbolLiveState:
    def __init__(self, slot: Dict[str, Any], pre_close: float = 0.0, up_limit: float = 0.0) -> None:
        self.slot = slot
        self.symbol: str = slot["symbol"]
        self.ts_code: str = slot["ts_code"]
        self.name: str = slot["name"]
        self.group: str = slot["group"]
        self.strategy_hint: str = slot.get("strategy_hint") or ""
        self.pre_close: float = pre_close
        self.up_limit: float = up_limit

        self.last_update_ts: float = 0.0
        self.msg_count: int = 0

        # Order-queue rolling metrics
        self.b1_price: Optional[float] = None
        self.a1_price: Optional[float] = None
        self.b1_vol: int = 0
        self.a1_vol: int = 0
        self.b1_amt_wan: float = 0.0
        self.b1_avg_lot: Optional[float] = None
        self.a1_avg_lot: Optional[float] = None
        self.lot_ratio: Optional[float] = None
        self.b1_max_lot: Optional[int] = None

        # Morning 09:30-09:35 flash-cancel detector (2026 t=+2.88!)
        self._prev_bp: Optional[float] = None
        self._prev_b0: Optional[float] = None
        self.m5_flash_checks: int = 0
        self.m5_flash_cancels: int = 0
        self.m5_flash_cancel_rate: Optional[float] = None
        self.p935_px: Optional[float] = None

        # Auction 09:19 -> 09:20 tracker
        self.auc_919_px: Optional[float] = None
        self.auc_920_px: Optional[float] = None

        # Seal order peak tracker (rolling 60s)
        self._seal_hist: Deque[Tuple[float, float]] = deque(maxlen=80)

        # Tail 14:48-14:57 rolling buffers (Rule C!)
        self._tail_lot_ratios: Deque[float] = deque(maxlen=240)
        self._tail_obi5: Deque[float] = deque(maxlen=120)
        self._tail_ask_walls: Deque[float] = deque(maxlen=120)
        self._rolling_lot_ratios: Deque[float] = deque(maxlen=60)

        # Holographic 10-level latest snapshot
        self.live_hq: Optional[Dict[str, Any]] = None

        # 4-tier active trade statistics
        self.tier_stats: Optional[Dict[str, Any]] = None

        # Recent big-order stream (large-order-details)
        self.recent_big_orders: Deque[Dict[str, Any]] = deque(maxlen=12)

    def _cur_pct(self) -> Optional[float]:
        px = self.b1_price or self.a1_price
        if px and self.pre_close > 0:
            return round((px / self.pre_close - 1.0) * 100.0, 2)
        return None

    def on_order_queue(self, data: Dict[str, Any], hms: str, now_ts: float) -> None:
        self.last_update_ts = now_ts
        self.msg_count += 1
        # Support both {buy1/sell1} (order-queue WSS) and {buyOne/sellOne} or {bids/asks}
        b1 = data.get("buy1") or data.get("buyOne") or {}
        a1 = data.get("sell1") or data.get("sellOne") or {}
        if not b1 and isinstance(data.get("bids"), list) and data["bids"]:
            b1 = data["bids"][0]
        if not a1 and isinstance(data.get("asks"), list) and data["asks"]:
            a1 = data["asks"][0]

        bp = float(b1.get("price") or 0)
        ap = float(a1.get("price") or 0)
        bv = int(b1.get("totalVolume") or b1.get("volume") or 0)
        av = int(a1.get("totalVolume") or a1.get("volume") or 0)
        if bp > 0:
            self.b1_price = bp
        if ap > 0:
            self.a1_price = ap
        self.b1_vol = bv
        self.a1_vol = av
        if bp > 0 and bv > 0:
            self.b1_amt_wan = round(bp * bv * 100.0 / 1e4, 1)
            self._seal_hist.append((now_ts, self.b1_amt_wan))

        raw_bq = b1.get("queue") or []
        raw_aq = a1.get("queue") or []
        bq = [float(x["volume"] if isinstance(x, dict) else x) for x in raw_bq if float((x["volume"] if isinstance(x, dict) else x) or 0) > 0]
        aq = [float(x["volume"] if isinstance(x, dict) else x) for x in raw_aq if float((x["volume"] if isinstance(x, dict) else x) or 0) > 0]

        if bq:
            self.b1_avg_lot = round(sum(bq) / len(bq), 1)
            self.b1_max_lot = int(max(bq))
        elif b1.get("orderCount"):
            self.b1_avg_lot = round(bv / max(1, int(b1["orderCount"])), 1)
        if aq:
            self.a1_avg_lot = round(sum(aq) / len(aq), 1)
        elif a1.get("orderCount"):
            self.a1_avg_lot = round(av / max(1, int(a1["orderCount"])), 1)

        if self.b1_avg_lot and self.a1_avg_lot and self.a1_avg_lot > 0:
            lr = round(self.b1_avg_lot / self.a1_avg_lot, 2)
            self.lot_ratio = lr
            self._rolling_lot_ratios.append(lr)
            if "14:48:00" <= hms <= "14:56:59":
                self._tail_lot_ratios.append(lr)

        # Auction 09:19 -> 09:20 price tracking
        if "09:15:00" <= hms <= "09:19:59" and bp > 0:
            self.auc_919_px = bp
        elif "09:20:00" <= hms <= "09:21:00" and self.auc_920_px is None and bp > 0:
            self.auc_920_px = bp

        # Morning 09:30:00 - 09:35:30 Buy1 front big-order flash-cancel tracking (exact 2026 formula!)
        if "09:30:00" <= hms <= "09:35:30":
            if bp > 0:
                self.p935_px = bp
            if bq:
                if self._prev_bp == bp and self._prev_b0 is not None and self._prev_b0 >= 100:
                    self.m5_flash_checks += 1
                    if bq[0] < self._prev_b0 * 0.5 and (len(bq) < 2 or bq[1] < self._prev_b0 * 0.5):
                        self.m5_flash_cancels += 1
                    if self.m5_flash_checks >= 5:
                        self.m5_flash_cancel_rate = round(self.m5_flash_cancels / self.m5_flash_checks, 3)
                self._prev_bp = bp
                self._prev_b0 = bq[0]
            else:
                self._prev_bp = None
                self._prev_b0 = None

    def on_holographic_queue(self, data: Dict[str, Any], hms: str, now_ts: float) -> None:
        self.last_update_ts = now_ts
        self.msg_count += 1
        hq = _parse_holographic_snapshot(data)
        if not hq:
            return
        self.live_hq = hq
        if hq.get("b1_price"):
            self.b1_price = float(hq["b1_price"])
        if hq.get("a1_price"):
            self.a1_price = float(hq["a1_price"])
        if hq.get("live_lot_ratio") is not None:
            self.lot_ratio = hq["live_lot_ratio"]
            self._rolling_lot_ratios.append(hq["live_lot_ratio"])
            if "14:48:00" <= hms <= "14:56:59":
                self._tail_lot_ratios.append(hq["live_lot_ratio"])
        if "14:48:00" <= hms <= "14:56:59":
            if hq.get("live_obi5") is not None:
                self._tail_obi5.append(hq["live_obi5"])
            if hq.get("live_ask_wall_r") is not None:
                self._tail_ask_walls.append(hq["live_ask_wall_r"])

    def on_tier_stats(self, data: Dict[str, Any], now_ts: float) -> None:
        self.last_update_ts = now_ts
        self.msg_count += 1
        ts = _parse_tier_stats(data)
        if ts:
            self.tier_stats = ts

    def on_large_orders(self, data: Dict[str, Any], now_ts: float) -> None:
        self.last_update_ts = now_ts
        self.msg_count += 1
        rows = data.get("rows") or []
        for r in rows[-6:]:
            self.recent_big_orders.append(r)

    def evaluate_snapshot(self) -> Dict[str, Any]:
        """Compute zero-latency Rule C + Morning Flash-Cancel + 4-Tier verdict from live memory state."""
        hq = self.live_hq or {}
        tier = self.tier_stats or {}
        is_dragon3b = "dragon" in self.strategy_hint.lower() or "3b" in self.strategy_hint.lower()

        # Prefer 14:48–14:57 rolling mean when available, else latest live snapshot
        eff_wall = round(mean(self._tail_ask_walls), 2) if self._tail_ask_walls else hq.get("live_ask_wall_r")
        eff_obi5 = round(mean(self._tail_obi5), 3) if self._tail_obi5 else hq.get("live_obi5")
        eff_lot = (
            round(mean(self._tail_lot_ratios), 2)
            if self._tail_lot_ratios
            else (round(mean(self._rolling_lot_ratios), 2) if self._rolling_lot_ratios else self.lot_ratio)
        )
        is_sealed_zt = bool(
            (eff_obi5 is not None and eff_obi5 >= 0.98 and eff_wall is None)
            or (self.up_limit > 0 and self.b1_price and self.b1_price >= self.up_limit - 0.005 and self.a1_vol == 0)
        )

        trap_hits: List[str] = []
        red_tags: List[str] = []
        pos_tags: List[str] = []

        if is_sealed_zt:
            pos_tags.append(f"封板无卖盘(买一{self.b1_amt_wan:.0f}万)")
        else:
            if eff_wall is not None and eff_wall >= 3.0:
                trap_hits.append(f"卖墙({eff_wall:.2f}x)")
            if (not is_dragon3b) and eff_lot is not None and eff_lot >= 1.30:
                trap_hits.append(f"表层大托单({eff_lot:.2f}x)")
            if eff_obi5 is not None and eff_obi5 >= 0.25:
                trap_hits.append(f"五档假委买({eff_obi5:+.2f})")

            if len(trap_hits) >= 2:
                red_tags.append(f"L2尾盘双陷阱({'+'.join(trap_hits)})")
            elif len(trap_hits) == 0 and (eff_wall is not None or eff_lot is not None or eff_obi5 is not None):
                pos_tags.append("L2洁净盘口(0/3)")
            if is_dragon3b and eff_lot is not None and eff_lot >= 1.30:
                pos_tags.append(f"3B真龙大单托底({eff_lot:.2f}x)")

        main_net = tier.get("main_net_wan")
        small_net = tier.get("small_net_wan")
        if main_net is not None and small_net is not None:
            if main_net <= -1500.0 and small_net >= 1000.0:
                red_tags.append(f"四档大单派发(主力{main_net:+.0f}万/小单{small_net:+.0f}万)")
            elif main_net >= 2000.0 and small_net < 0:
                pos_tags.append(f"四档主力吃货(主力{main_net:+.0f}万)")

        fc = self.m5_flash_cancel_rate
        if fc is not None:
            if fc >= 0.50:
                red_tags.append(f"🚨09:35买一闪撤({fc*100:.0f}%≥50%)")
            elif fc < 0.20:
                pos_tags.append(f"🛡️09:35真大单稳守(闪撤{fc*100:.0f}%)")

        if red_tags:
            verdict = "L2_VETO"
        elif len(trap_hits) == 1:
            verdict = "L2_CAUTION"
        elif pos_tags:
            verdict = "L2_BOOST"
        else:
            verdict = "L2_NEUTRAL"

        # Composite combat score for zero-latency sorting on the 50-slot board
        rank_score = 50.0
        if verdict == "L2_VETO":
            rank_score -= 35.0
        elif verdict == "L2_CAUTION":
            rank_score -= 10.0
        elif verdict == "L2_BOOST":
            rank_score += 20.0
        if main_net is not None:
            rank_score += max(-20.0, min(25.0, main_net / 200.0))
        if len(trap_hits) == 0 and eff_wall is not None:
            rank_score += 10.0

        return {
            "slot_idx": self.slot["slot_idx"],
            "symbol": self.symbol,
            "ts_code": self.ts_code,
            "name": self.name,
            "industry": self.slot.get("industry") or "",
            "circ_mv": self.slot.get("circ_mv"),
            "group": self.group,
            "role_label": self.slot.get("role_label") or "",
            "strategy_hint": self.strategy_hint,
            "apis": self.slot.get("apis") or [],
            "price": self.b1_price or self.a1_price,
            "pct_chg": self._cur_pct(),
            "is_sealed_zt": is_sealed_zt,
            "b1_amt_wan": self.b1_amt_wan,
            "ask_wall_r": eff_wall,
            "lot_ratio": eff_lot,
            "obi5": eff_obi5,
            "tail_trap_count": len(trap_hits),
            "tail_trap_hits": trap_hits,
            "m5_flash_cancel": fc,
            "m5_flash_checks": self.m5_flash_checks,
            "main_net_wan": main_net,
            "small_net_wan": small_net,
            "super_large_net_wan": tier.get("super_large_net_wan"),
            "turnover_yi": tier.get("turnover_yi"),
            "verdict": verdict,
            "rank_score": round(rank_score, 1),
            "red_tags": red_tags,
            "pos_tags": pos_tags,
            "msg_count": self.msg_count,
            "last_update_age_sec": round(time.time() - self.last_update_ts, 1) if self.last_update_ts > 0 else None,
        }


# ==============================================================================
# Process-Wide Singleton 50-Slot Persistent Async WSS Stream Engine
# ==============================================================================
class SuperL2StreamEngine:
    def __init__(self) -> None:
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._runner_task: Optional[asyncio.Task] = None
        self._ws = None
        self._connected: bool = False
        self._running: bool = False
        self._force_active: bool = False
        self._manual_phase: Optional[str] = None
        self._manual_custom_codes: List[str] = []

        self._send_lock: Optional[asyncio.Lock] = None
        self._query_lock: Optional[asyncio.Lock] = None
        self._last_send_ts: float = 0.0
        self._pending_queries: Dict[str, asyncio.Future] = {}

        # Active subscription state
        self._state_lock = threading.RLock()
        self._current_phase: str = ""
        self._current_plan: Dict[str, Any] = {}
        self._states: Dict[str, _SymbolLiveState] = {}  # symbol(6-digit) -> _SymbolLiveState
        self._subscribed_pairs: Set[Tuple[str, str]] = set()  # (api, symbol)
        self._server_active_symbols: int = 0
        self._server_active_subs: int = 0
        self._last_sync_ts: float = 0.0
        self._last_sync_slot_key: str = ""
        self._last_error: str = ""
        self._total_rx_msgs: int = 0
        self._alerts: Deque[Dict[str, Any]] = deque(maxlen=120)
        self._alert_cooldown: Dict[Tuple[str, str], float] = {}

    def start(self) -> None:
        if self._runner_task and not self._runner_task.done():
            return
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._send_lock = asyncio.Lock()
        self._query_lock = asyncio.Lock()
        self._running = True
        self._runner_task = asyncio.create_task(self._supervisor_loop())

    async def stop(self) -> None:
        self._running = False
        self._force_active = False
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None
        self._connected = False
        if self._runner_task and not self._runner_task.done():
            self._runner_task.cancel()
            try:
                await self._runner_task
            except asyncio.CancelledError:
                pass
        self._runner_task = None
        # Fail any in-flight queries cleanly
        for fut in list(self._pending_queries.values()):
            if not fut.done():
                fut.set_exception(RuntimeError("SuperL2StreamEngine stopped"))
        self._pending_queries.clear()

    def is_connected(self) -> bool:
        return bool(self._connected and self._ws is not None)

    def query_sync(self, api: str, params: Dict[str, Any], timeout_sec: float = 10.0) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """
        Thread-safe bridge allowing synchronous callers (`super_l2.py`) to multiplex `op=query`
        over THIS SAME single WSS connection (`maxConnections=1`) whenever the stream is live!
        """
        if not self.is_connected() or self._loop is None or self._loop.is_closed():
            return None, "STREAM_NOT_CONNECTED"
        try:
            cfut = asyncio.run_coroutine_threadsafe(self._async_query(api, params, timeout_sec), self._loop)
            return cfut.result(timeout=timeout_sec + 2.0)
        except Exception as exc:
            return None, f"STREAM_QUERY_ERR:{str(exc)[:140]}"

    async def _send_json_throttled(self, payload: Dict[str, Any]) -> None:
        if self._ws is None:
            raise RuntimeError("WSS not connected")
        if self._send_lock is None:
            self._send_lock = asyncio.Lock()
        async with self._send_lock:
            gap = time.monotonic() - self._last_send_ts
            if gap < MIN_CMD_INTERVAL_SEC:
                await asyncio.sleep(MIN_CMD_INTERVAL_SEC - gap)
            await self._ws.send(json.dumps(payload))
            self._last_send_ts = time.monotonic()

    async def _async_query(self, api: str, params: Dict[str, Any], timeout_sec: float = 10.0) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        if not self.is_connected():
            return None, "STREAM_NOT_CONNECTED"
        if self._query_lock is None:
            self._query_lock = asyncio.Lock()
        # Upstream gpdata.top enforces max 1 in-flight op=query per WSS socket (`QUERY_IN_PROGRESS`);
        # serialize all op=query calls cleanly over the shared connection!
        async with self._query_lock:
            if not self.is_connected():
                return None, "STREAM_NOT_CONNECTED"
            req_id = f"sq-{uuid.uuid4().hex[:10]}"
            loop = asyncio.get_running_loop()
            fut: asyncio.Future = loop.create_future()
            self._pending_queries[req_id] = fut
            try:
                await self._send_json_throttled({"op": "query", "id": req_id, "api": api, "params": params})
                res = await asyncio.wait_for(fut, timeout=timeout_sec)
                return res
            except asyncio.TimeoutError:
                return None, f"WSS query timeout ({api})"
            except Exception as exc:
                return None, f"WSS query error ({api}): {str(exc)[:140]}"
            finally:
                self._pending_queries.pop(req_id, None)

    async def force_start(self, *, phase: str = "auto", custom_codes: Optional[List[str]] = None) -> Dict[str, Any]:
        """Manually engage the 50-slot WSS live stream (even outside trading hours for testing/prep)."""
        self._force_active = True
        self._manual_phase = None if phase == "auto" else phase
        if custom_codes is not None:
            self._manual_custom_codes = list(custom_codes)
        if not self._runner_task or self._runner_task.done():
            self.start()
        # Wait briefly (up to 6s) for connect + initial 50-slot subscribe
        for _ in range(30):
            if self._connected and self._server_active_symbols > 0:
                break
            await asyncio.sleep(0.2)
        if self._connected:
            await self.sync_slots_now(phase=phase, custom_codes=custom_codes)
        return self.get_status()

    async def force_stop(self) -> Dict[str, Any]:
        """Manually put the 50-slot stream into standby and cleanly release all slots."""
        self._force_active = False
        self._manual_phase = None
        if self._ws is not None:
            try:
                await self._unsubscribe_all_locked()
            except Exception:
                pass
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None
        self._connected = False
        with self._state_lock:
            self._subscribed_pairs.clear()
            self._server_active_symbols = 0
            self._server_active_subs = 0
        return self.get_status()

    async def _unsubscribe_all_locked(self) -> None:
        if not self._connected or not self._subscribed_pairs:
            return
        by_api: Dict[str, List[str]] = {}
        for api, sym in self._subscribed_pairs:
            by_api.setdefault(api, []).append(sym)
        for api, syms in by_api.items():
            if syms:
                await self._send_json_throttled(
                    {"op": "unsubscribe_many", "id": f"ua-{uuid.uuid4().hex[:6]}", "apis": [api], "symbols": sorted(set(syms))}
                )

    async def sync_slots_now(
        self,
        *,
        phase: str = "auto",
        custom_codes: Optional[List[str]] = None,
        seed_top_n: int = 8,
    ) -> Dict[str, Any]:
        """Compute the 50-slot roster for `phase` and hot-swap subscriptions diff-wise with 0 cooldown."""
        eff_phase = phase if phase != "auto" else (self._manual_phase or detect_combat_phase())
        eff_custom = custom_codes if custom_codes is not None else self._manual_custom_codes

        def _build() -> Tuple[Dict[str, Any], Dict[str, Tuple[float, float]]]:
            with db_session() as conn:
                in_live = _is_in_trading_window(conn)
                plan = build_50_slot_plan(conn, phase=eff_phase, custom_codes=eff_custom, use_live=in_live)
                codes = [s["ts_code"] for s in plan["slots"]]
                ref_map: Dict[str, Tuple[float, float]] = {}
                if codes:
                    ph = ",".join("?" for _ in codes)
                    # Pre-close from latest daily_bars
                    for r in conn.execute(
                        f"""
                        SELECT b.ts_code, b.close
                        FROM daily_bars b
                        INNER JOIN (
                            SELECT ts_code, MAX(trade_date) AS md FROM daily_bars WHERE ts_code IN ({ph}) GROUP BY ts_code
                        ) m ON b.ts_code = m.ts_code AND b.trade_date = m.md
                        """,
                        codes,
                    ).fetchall():
                        ref_map[r["ts_code"]] = (float(r["close"] or 0.0), 0.0)
                    # Up limit from latest stk_limit_daily
                    for r in conn.execute(
                        f"""
                        SELECT l.ts_code, l.up_limit
                        FROM stk_limit_daily l
                        WHERE l.trade_date = (SELECT MAX(trade_date) FROM stk_limit_daily) AND l.ts_code IN ({ph})
                        """,
                        codes,
                    ).fetchall():
                        pc, _ = ref_map.get(r["ts_code"], (0.0, 0.0))
                        ref_map[r["ts_code"]] = (pc, float(r["up_limit"] or 0.0))
                return plan, ref_map

        plan, ref_map = await asyncio.to_thread(_build)

        desired_pairs: Set[Tuple[str, str]] = set()
        new_states: Dict[str, _SymbolLiveState] = {}
        with self._state_lock:
            for s in plan["slots"]:
                sym = s["symbol"]
                pc, ul = ref_map.get(s["ts_code"], (0.0, 0.0))
                existing = self._states.get(sym)
                if existing is not None:
                    existing.slot = s
                    existing.group = s["group"]
                    existing.strategy_hint = s.get("strategy_hint") or ""
                    if pc > 0:
                        existing.pre_close = pc
                    if ul > 0:
                        existing.up_limit = ul
                    new_states[sym] = existing
                else:
                    new_states[sym] = _SymbolLiveState(s, pre_close=pc, up_limit=ul)
                for api in s["apis"]:
                    desired_pairs.add((api, sym))

            to_unsub = self._subscribed_pairs - desired_pairs
            to_sub = desired_pairs - self._subscribed_pairs
            self._states = new_states
            self._current_plan = plan
            self._current_phase = plan["phase"]

        if not self._connected:
            return {"ok": True, "connected": False, "plan": plan, "note": "已更新 50 槽预排表（当前非交易休市待机态，开盘自动接入）"}

        # 1) Unsubscribe removed (api, symbol) first so slot headroom opens BEFORE new subscribes!
        if to_unsub:
            unsub_by_api: Dict[str, List[str]] = {}
            for api, sym in to_unsub:
                unsub_by_api.setdefault(api, []).append(sym)
            for api, syms in unsub_by_api.items():
                await self._send_json_throttled(
                    {"op": "unsubscribe_many", "id": f"un-{uuid.uuid4().hex[:6]}", "apis": [api], "symbols": sorted(set(syms))}
                )

        # 2) Batch subscribe new (api, symbol) grouped by api (at most 4 commands for all 50 slots!)
        if to_sub:
            sub_by_api: Dict[str, List[str]] = {}
            for api, sym in to_sub:
                sub_by_api.setdefault(api, []).append(sym)
            for api, syms in sub_by_api.items():
                await self._send_json_throttled(
                    {"op": "subscribe", "id": f"sb-{uuid.uuid4().hex[:6]}", "apis": [api], "symbols": sorted(set(syms))}
                )

        with self._state_lock:
            self._subscribed_pairs = set(desired_pairs)
            self._last_sync_ts = time.time()

        # 3) Fast initial snapshot seed for top priority symbols (holdings + core anchors) so board isn't blank!
        if seed_top_n > 0 and self._connected:
            asyncio.create_task(self._seed_initial_snapshots(plan["slots"][:seed_top_n]))

        return {
            "ok": True,
            "connected": True,
            "phase": plan["phase"],
            "slot_count": plan["slot_count"],
            "added_subs": len(to_sub),
            "removed_subs": len(to_unsub),
            "plan": plan,
        }

    async def _seed_initial_snapshots(self, priority_slots: List[Dict[str, Any]]) -> None:
        """Seed trade-tier-statistics + holographic-queue on top symbols immediately after subscribe."""
        for s in priority_slots:
            if not self._connected:
                return
            sym = s["symbol"]
            hms = _now_hms()
            now_ts = time.time()
            try:
                tier_data, err = await self._async_query("trade-tier-statistics", {"symbol": sym}, timeout_sec=6.0)
                if not err and tier_data:
                    with self._state_lock:
                        st = self._states.get(sym)
                        if st:
                            st.on_tier_stats(tier_data, now_ts)
                if "holographic-queue" in (s.get("apis") or []):
                    hq_data, err2 = await self._async_query("holographic-queue", {"symbol": sym}, timeout_sec=6.0)
                    if not err2 and hq_data:
                        with self._state_lock:
                            st = self._states.get(sym)
                            if st:
                                st.on_holographic_queue(hq_data, hms, now_ts)
            except Exception:
                pass

    async def _supervisor_loop(self) -> None:
        """Background supervisor: connects during trading windows (or force_active), reconnects on drop."""
        backoff = 2.0
        while self._running:
            try:
                with db_session() as conn:
                    cfg = get_super_l2_config(conn)
                    in_win = _is_in_trading_window(conn)

                if not cfg["enabled"]:
                    await asyncio.sleep(15.0)
                    continue

                if not (in_win or self._force_active):
                    if self._connected:
                        await self.force_stop()
                    await asyncio.sleep(15.0)
                    continue

                # Close any idle synchronous WSS socket in super_l2.py before opening our master connection!
                try:
                    from backend.core.feed.super_l2 import _WSS_GATEWAY

                    _WSS_GATEWAY.close()
                except Exception:
                    pass

                await self._run_single_session(cfg["api_key"])
                backoff = 2.0
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._last_error = f"{_now_hms()} {str(exc)[:160]}"
                self._connected = False
                self._ws = None
                await asyncio.sleep(backoff)
                backoff = min(20.0, backoff * 1.6)

    async def _run_single_session(self, api_key: str) -> None:
        import websockets

        async with websockets.connect(
            WSS_LIVE_URL,
            additional_headers={"X-API-Key": api_key},
            open_timeout=15,
            close_timeout=4,
            ping_interval=None,  # We manage explicit JSON {"op": "ping"} every 18s
            max_size=12 * 1024 * 1024,
        ) as ws:
            self._ws = ws
            await ws.send(json.dumps({"op": "auth", "apiKey": api_key}))
            self._last_send_ts = time.monotonic()
            raw_auth = await asyncio.wait_for(ws.recv(), timeout=10.0)
            auth_obj = json.loads(raw_auth)
            if auth_obj.get("error") or auth_obj.get("type") == "error":
                raise RuntimeError(f"WSS auth failed: {str(auth_obj)[:160]}")

            self._connected = True
            self._last_error = ""
            with self._state_lock:
                self._subscribed_pairs.clear()
                self._server_active_symbols = 0
                self._server_active_subs = 0

            # Start reader + heartbeat + phase-rotation tasks concurrently
            reader = asyncio.create_task(self._reader_loop(ws))
            hb = asyncio.create_task(self._heartbeat_loop())
            rotator = asyncio.create_task(self._phase_rotator_loop())

            # Initial 50-slot subscribe
            await self.sync_slots_now(phase=self._manual_phase or "auto")

            done, pending = await asyncio.wait([reader, hb, rotator], return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass
            for t in done:
                exc = t.exception()
                if exc and not isinstance(exc, asyncio.CancelledError):
                    raise exc

    async def _heartbeat_loop(self) -> None:
        while self._running and self._connected:
            await asyncio.sleep(HEARTBEAT_SEC)
            if not self._connected:
                break
            # Auto-disconnect right after trading window closes (unless force_active)
            if not self._force_active:
                with db_session() as conn:
                    if not _is_in_trading_window(conn):
                        await self._unsubscribe_all_locked()
                        if self._ws:
                            await self._ws.close()
                        break
            await self._send_json_throttled({"op": "ping"})

    async def _phase_rotator_loop(self) -> None:
        """Auto hot-swap 50 slots across morning (09:14) -> midday (10:32) -> tail (13:56 & 14:18)."""
        while self._running and self._connected:
            await asyncio.sleep(30.0)
            if not self._connected or self._manual_phase:
                continue
            now = datetime.datetime.now()
            hm = now.strftime("%H:%M")
            desired_phase = detect_combat_phase(now)
            # Trigger hot-swap on phase change OR at 14:18 (after 14:00 Special opens)
            slot_key = f"{now.date().isoformat()}:{desired_phase}:{'1418' if hm >= '14:18' else 'base'}"
            if desired_phase != self._current_phase or (desired_phase == "tail" and hm >= "14:18" and self._last_sync_slot_key != slot_key):
                self._last_sync_slot_key = slot_key
                try:
                    await self.sync_slots_now(phase=desired_phase, seed_top_n=8)
                except Exception as exc:
                    self._last_error = f"{_now_hms()} rotate err: {str(exc)[:120]}"

    async def _reader_loop(self, ws) -> None:
        async for raw in ws:
            try:
                obj = json.loads(raw)
            except Exception:
                continue
            self._total_rx_msgs += 1
            mtype = str(obj.get("type") or "")

            if mtype == "pong":
                continue

            if mtype in ("subscribed_many", "unsubscribed_many"):
                if obj.get("activeSymbols") is not None:
                    self._server_active_symbols = int(obj["activeSymbols"])
                if obj.get("activeSubscriptions") is not None:
                    self._server_active_subs = int(obj["activeSubscriptions"])
                continue

            # Resolve multiplexed op=query responses
            req_id = obj.get("id")
            if req_id and req_id in self._pending_queries:
                fut = self._pending_queries.get(req_id)
                if fut and not fut.done():
                    if mtype == "error" or obj.get("error"):
                        fut.set_result((None, str(obj.get("error") or obj.get("message") or obj)[:160]))
                    else:
                        fut.set_result((obj.get("data"), None))
                continue

            if mtype == "error":
                self._last_error = f"{_now_hms()} WSS ERR: {str(obj)[:180]}"
                continue

            # Live pushed channel data! Flexibly unwrap envelope: {api, symbol, data}
            api = str(obj.get("api") or obj.get("channel") or "")
            data = obj.get("data") if isinstance(obj.get("data"), dict) else obj
            sym = _to_symbol(str(obj.get("symbol") or data.get("symbol") or ""))
            if not sym or not api:
                continue

            hms = _now_hms()
            now_ts = time.time()
            fired_alert: Optional[Dict[str, Any]] = None

            with self._state_lock:
                st = self._states.get(sym)
                if st is None:
                    continue
                if api == "order-queue":
                    st.on_order_queue(data, hms, now_ts)
                elif api == "holographic-queue":
                    st.on_holographic_queue(data, hms, now_ts)
                elif api == "trade-tier-statistics":
                    st.on_tier_stats(data, now_ts)
                elif api == "large-order-details":
                    st.on_large_orders(data, now_ts)
                fired_alert = self._check_realtime_alerts_locked(st, hms, now_ts)

            if fired_alert:
                await self._dispatch_alert(fired_alert)

    def _can_alert_locked(self, sym: str, rule_type: str, cooldown_sec: float = 180.0) -> bool:
        now = time.time()
        last = self._alert_cooldown.get((sym, rule_type), 0.0)
        if now - last < cooldown_sec:
            return False
        self._alert_cooldown[(sym, rule_type)] = now
        return True

    def _check_realtime_alerts_locked(self, st: _SymbolLiveState, hms: str, now_ts: float) -> Optional[Dict[str, Any]]:
        today_iso = datetime.date.today().isoformat()
        # 1. Morning 09:30–09:40 Buy1 Flash-Cancel Trap (2026 t=+2.88!) on Holdings / Anchors
        if st.group in ("holding", "anchor") and "09:31:00" <= hms <= "09:40:00":
            fc = st.m5_flash_cancel_rate
            if fc is not None and st.m5_flash_checks >= 5:
                if fc >= 0.50 and self._can_alert_locked(st.symbol, "l2_m5_flash_cancel", 300.0):
                    return {
                        "trade_date": today_iso,
                        "trigger_time": hms,
                        "ts_code": st.ts_code,
                        "name": st.name,
                        "rule_type": "l2_m5_flash_cancel",
                        "severity": "red",
                        "message": f"🚨 L2早盘假托闪撤红牌：【{st.name}】09:30-09:35买一排头大单闪撤率 {fc*100:.0f}%≥50%（2026实证均亏-1.01%/胜率28.6%），果断逢反抽离场！",
                        "payload": {"price": st.b1_price, "pct_chg": st._cur_pct(), "flash_cancel": fc},
                    }
                if st.group == "holding" and hms >= "09:34:50" and fc < 0.20 and self._can_alert_locked(st.symbol, "l2_m5_real_support", 600.0):
                    return {
                        "trade_date": today_iso,
                        "trigger_time": hms,
                        "ts_code": st.ts_code,
                        "name": st.name,
                        "rule_type": "l2_m5_real_support",
                        "severity": "green",
                        "message": f"🛡️ L2买一大单真托稳守：【{st.name}】09:30-09:35闪撤仅 {fc*100:.0f}%<20%（2026实证全天+2.51%/胜率82.4%/大面0%），拿稳主升！",
                        "payload": {"price": st.b1_price, "pct_chg": st._cur_pct(), "flash_cancel": fc},
                    }

        # 2. Limit-Up Buy1 Seal Order Drop >= 50% within 60s (Holdings / Anchors / SSP·SSN)
        if st.group in ("holding", "anchor", "ssp_ssn") and st.up_limit > 0 and st.b1_price and st.b1_price >= st.up_limit - 0.005:
            recent_60s = [amt for ts_i, amt in st._seal_hist if now_ts - ts_i <= 60.0]
            if len(recent_60s) >= 3:
                peak_wan = max(recent_60s)
                if peak_wan >= 2000.0 and st.b1_amt_wan <= peak_wan * 0.50:
                    if self._can_alert_locked(st.symbol, "l2_seal_drop", 180.0):
                        return {
                            "trade_date": today_iso,
                            "trigger_time": hms,
                            "ts_code": st.ts_code,
                            "name": st.name,
                            "rule_type": "l2_seal_drop",
                            "severity": "red",
                            "message": f"⚡ L2封单骤降漏单：【{st.name}】({st.slot['role_label']})买一封单60秒内由 {peak_wan:.0f}万 骤降至 {st.b1_amt_wan:.0f}万，严防炸板联防！",
                            "payload": {"price": st.b1_price, "peak_wan": peak_wan, "now_wan": st.b1_amt_wan},
                        }

        # 3. 4-Tier Active Flow Big Dump on Holdings
        if st.group == "holding" and st.tier_stats:
            mn = st.tier_stats.get("main_net_wan")
            sn = st.tier_stats.get("small_net_wan")
            if mn is not None and sn is not None and mn <= -1500.0 and sn >= 1000.0:
                if self._can_alert_locked(st.symbol, "l2_tier_big_dump", 600.0):
                    return {
                        "trade_date": today_iso,
                        "trigger_time": hms,
                        "ts_code": st.ts_code,
                        "name": st.name,
                        "rule_type": "l2_tier_big_dump",
                        "severity": "amber",
                        "message": f"🔴 L2四档主力派发：【{st.name}】超大单+大单净流出 {mn:+.0f}万、小单净接 {sn:+.0f}万，冲高遇阻严控兑现！",
                        "payload": {"price": st.b1_price, "main_net_wan": mn, "small_net_wan": sn},
                    }

        # 4. SSP/SSN Morning/Intraday Ignition Alert
        if st.group == "ssp_ssn" and st.tier_stats and "09:30:00" <= hms <= "14:55:00":
            mn = st.tier_stats.get("main_net_wan")
            sn = st.tier_stats.get("small_net_wan")
            if mn is not None and sn is not None and mn >= 2000.0 and sn < 0:
                if self._can_alert_locked(st.symbol, "l2_ssp_ignition", 900.0):
                    return {
                        "trade_date": today_iso,
                        "trigger_time": hms,
                        "ts_code": st.ts_code,
                        "name": st.name,
                        "rule_type": "l2_ssp_ignition",
                        "severity": "green",
                        "message": f"🔥 L2活跃池真主力点火：【{st.name}】({st.slot['role_label']})四档主力净买 {mn:+.0f}万、小单净出 {sn:+.0f}万！",
                        "payload": {"price": st.b1_price, "main_net_wan": mn, "small_net_wan": sn},
                    }

        return None

    async def _dispatch_alert(self, ev: Dict[str, Any]) -> None:
        with self._state_lock:
            self._alerts.appendleft(ev)

        def _persist() -> None:
            try:
                with db_session() as conn:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO alert_events (
                            trade_date, trigger_time, ts_code, name, rule_type, message, payload_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ev["trade_date"],
                            ev["trigger_time"],
                            ev["ts_code"],
                            ev["name"],
                            ev["rule_type"],
                            ev["message"],
                            json.dumps(ev.get("payload") or {}, ensure_ascii=False),
                        ),
                    )
            except Exception:
                pass

        await asyncio.to_thread(_persist)
        try:
            from backend.core.feed.hub import feed_hub

            await feed_hub.broadcast({"type": "alerts", "items": [ev]})
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Public Zero-Latency Status & Live Board Readers
    # ------------------------------------------------------------------
    def get_status(self) -> Dict[str, Any]:
        with self._state_lock:
            return {
                "running": self._running,
                "connected": self._connected,
                "force_active": self._force_active,
                "phase": self._current_phase or detect_combat_phase(),
                "manual_phase": self._manual_phase,
                "max_slots": MAX_SLOTS,
                "planned_slots": len(self._states),
                "server_active_symbols": self._server_active_symbols,
                "server_active_subscriptions": self._server_active_subs,
                "utilization_pct": round(self._server_active_symbols / MAX_SLOTS * 100.0, 1) if self._connected else 0.0,
                "group_counts": (self._current_plan.get("group_counts") or {}),
                "total_rx_msgs": self._total_rx_msgs,
                "last_sync_at": datetime.datetime.fromtimestamp(self._last_sync_ts).strftime("%H:%M:%S") if self._last_sync_ts else "",
                "last_error": self._last_error,
                "recent_alerts": list(self._alerts)[:20],
            }

    def get_live_board(self, *, group: Optional[str] = None, only_clean: bool = False) -> Dict[str, Any]:
        """0-ms in-memory combat board across all 50 subscribed slots."""
        with self._state_lock:
            items = [st.evaluate_snapshot() for st in self._states.values()]
            status = self.get_status()

        if group:
            items = [it for it in items if it["group"] == group]
        if only_clean:
            items = [it for it in items if it["verdict"] != "L2_VETO"]

        # Sort holdings first, then anchors, then by live L2 combat rank_score descending!
        grp_ord = {"holding": 0, "anchor": 1, "tail_candidate": 2, "ssp_ssn": 3, "intraday_mover": 4, "prev_zt_dragon": 5, "watchlist": 6}
        items.sort(key=lambda x: (grp_ord.get(x["group"], 9), -x["rank_score"], x["slot_idx"]))

        veto_cnt = sum(1 for x in items if x["verdict"] == "L2_VETO")
        boost_cnt = sum(1 for x in items if x["verdict"] == "L2_BOOST")
        caution_cnt = sum(1 for x in items if x["verdict"] == "L2_CAUTION")

        return {
            "status": status,
            "summary": {
                "total": len(items),
                "boost": boost_cnt,
                "caution": caution_cnt,
                "veto": veto_cnt,
            },
            "items": items,
        }


super_l2_stream = SuperL2StreamEngine()
