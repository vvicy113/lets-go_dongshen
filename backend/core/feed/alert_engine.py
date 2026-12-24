"""
Real-time & Replay Intraday Alert Engine (V2.6 Short-Term Combat Edition).
Detects:
  - board_break: board-aware (10cm/20cm/30cm) broken-board alert (no hardcoded pct < 8.5 bug!)
  - seal_order_drop: urgent alert when bid1 seal order amount drops >=50% within 60s BEFORE break
  - auction_cancel: 09:19:30-09:20:15 fake yizi bid1 cancel detector
  - hit_limit_up: newly sealed limit-up alert
  - rapid_rally: 3-minute straight surge alert
  - nuclear_drop: sharp sell-off / nuclear button alert
"""
import datetime
import json
import sqlite3
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Tuple


class AlertEngine:
    def __init__(self) -> None:
        # ts_code -> deque[(epoch_sec, pct_chg)]
        self._history: Dict[str, Deque[Tuple[float, float]]] = defaultdict(lambda: deque(maxlen=80))
        # ts_code -> deque[(epoch_sec, bid1_amount_wan)] for seal-order drop & 09:20 cancel detection
        self._bid_history: Dict[str, Deque[Tuple[float, float]]] = defaultdict(lambda: deque(maxlen=40))
        self._was_sealed: Dict[str, bool] = {}
        self._cooldown: Dict[Tuple[str, str], float] = {}

    def reset(self) -> None:
        self._history.clear()
        self._bid_history.clear()
        self._was_sealed.clear()
        self._cooldown.clear()

    def evaluate(
        self,
        conn: sqlite3.Connection,
        quotes: List[Dict[str, Any]],
        trade_date: str,
        persist: bool = True,
        warmup: bool = False,
    ) -> List[Dict[str, Any]]:
        rules = [
            dict(r)
            for r in conn.execute("SELECT id, name, rule_type, params_json FROM alert_rules WHERE enabled = 1").fetchall()
        ]
        rule_map: Dict[str, Dict[str, Any]] = {}
        for r in rules:
            try:
                rule_map[r["rule_type"]] = json.loads(r["params_json"] or "{}")
            except Exception:
                rule_map[r["rule_type"]] = {}

        now_ts = time.time()
        fired: List[Dict[str, Any]] = []

        # Build reverse anchor map for active holdings: anchor_code -> list[(holding_code, holding_name)]
        anchor_owners: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
        if any(r in rule_map for r in ("anchor_nuclear", "anchor_break", "anchor_surge")):
            try:
                rows_anc = conn.execute(
                    """
                    SELECT l.anchor_code, p.ts_code AS hold_code, p.name AS hold_name
                    FROM active_positions p
                    JOIN stock_anchor_links l ON l.ts_code = p.ts_code
                    WHERE p.status = 'holding'
                    ORDER BY l.base_score DESC
                    """
                ).fetchall()
                seen_pair = set()
                for r in rows_anc:
                    key = (r["anchor_code"], r["hold_code"])
                    if key not in seen_pair:
                        seen_pair.add(key)
                        anchor_owners[r["anchor_code"]].append((r["hold_code"], r["hold_name"] or r["hold_code"]))
            except Exception:
                pass

        def _can_fire(code: str, rtype: str, cooldown_sec: float = 120.0) -> bool:
            last = self._cooldown.get((code, rtype), 0.0)
            if now_ts - last < cooldown_sec:
                return False
            self._cooldown[(code, rtype)] = now_ts
            return True

        for q in quotes:
            code = q["ts_code"]
            name = q.get("name") or code
            pct = float(q.get("pct_chg") or 0.0)
            price = float(q.get("price") or 0.0)
            pre_close = float(q.get("pre_close") or 0.0)
            up_limit = float(q.get("up_limit") or 0.0)
            bid1 = float(q.get("bid1") or 0.0)
            bid1_vol = float(q.get("bid1_vol") or 0.0)  # 手
            bid1_amt_wan = float(q.get("bid1_amount_wan") or (bid1 * bid1_vol * 100.0 / 1e4))
            q_time = q.get("quote_time") or datetime.datetime.now().strftime("%H:%M:%S")
            is_lu = bool(q.get("is_limit_up"))
            is_brk = bool(q.get("is_broken"))

            hist = self._history[code]
            hist.append((now_ts, pct))
            bhist = self._bid_history[code]
            if bid1_amt_wan > 0:
                bhist.append((now_ts, bid1_amt_wan))

            # The first snapshot after opening or reconnecting establishes state.
            # It must not be interpreted as a newly observed board event.
            if warmup:
                self._was_sealed[code] = is_lu
                continue

            # Board-aware drawdown from limit-up price (works identically for 10cm, 20cm, and 30cm!)
            drop_from_limit = (
                ((up_limit - price) / pre_close * 100.0)
                if (up_limit > 0 and pre_close > 0 and price > 0)
                else 0.0
            )
            min_drop_cfg = float(rule_map.get("board_break", {}).get("min_drop_pct", 1.5))

            # 1. Board break (炸板瞬间报警 — 修复20cm/30cm回撤口径)
            if "board_break" in rule_map:
                was_lu = self._was_sealed.get(code, False)
                if (was_lu and not is_lu) or (is_brk and drop_from_limit >= min_drop_cfg):
                    if _can_fire(code, "board_break", 180):
                        fired.append(
                            {
                                "trade_date": trade_date,
                                "trigger_time": q_time,
                                "ts_code": code,
                                "name": name,
                                "rule_type": "board_break",
                                "message": f"⚡ 盘中炸板报警：{name} 现价 {price:.2f} ({pct:+.2f}%，距涨停回撤 -{drop_from_limit:.1f}%)",
                                "payload": q,
                            }
                        )

            # 2. Seal order sharp drop BEFORE board breaks (买一封单骤降救命预警)
            if "seal_order_drop" in rule_map and is_lu and len(bhist) >= 2:
                drop_ratio = float(rule_map["seal_order_drop"].get("drop_ratio", 0.5))
                min_peak_wan = float(rule_map["seal_order_drop"].get("min_peak_wan", 2000.0))
                recent_bids = [amt for ts_i, amt in bhist if now_ts - ts_i <= 60.0]
                peak_wan = max(recent_bids) if recent_bids else 0.0
                if peak_wan >= min_peak_wan and bid1_amt_wan <= peak_wan * (1.0 - drop_ratio):
                    if _can_fire(code, "seal_order_drop", 120):
                        drop_pct = round((1.0 - bid1_amt_wan / peak_wan) * 100.0, 0)
                        fired.append(
                            {
                                "trade_date": trade_date,
                                "trigger_time": q_time,
                                "ts_code": code,
                                "name": name,
                                "rule_type": "seal_order_drop",
                                "message": f"🚨 封单骤降预警：{name} 买一封单由 {peak_wan:.0f}万骤降至 {bid1_amt_wan:.0f}万 (-{drop_pct:.0f}%)",
                                "payload": q,
                            }
                        )

            # 3. 09:19:30 - 09:20:15 Fake Yizi Auction Cancel Monitor (9:20 假一字撤单监控)
            if "auction_cancel" in rule_map and "09:19:30" <= q_time <= "09:20:30" and len(bhist) >= 2:
                drop_ratio = float(rule_map["auction_cancel"].get("drop_ratio", 0.5))
                min_peak_wan = float(rule_map["auction_cancel"].get("min_peak_wan", 1500.0))
                peak_wan = max(amt for _, amt in bhist)
                if peak_wan >= min_peak_wan and bid1_amt_wan <= peak_wan * (1.0 - drop_ratio):
                    if _can_fire(code, "auction_cancel", 180):
                        fired.append(
                            {
                                "trade_date": trade_date,
                                "trigger_time": q_time,
                                "ts_code": code,
                                "name": name,
                                "rule_type": "auction_cancel",
                                "message": f"⚠️ 9:20撤单警示：{name} 竞价买单从 {peak_wan:.0f}万撤至 {bid1_amt_wan:.0f}万",
                                "payload": q,
                            }
                        )

            # 4. Hit limit-up (封板提醒)
            if "hit_limit_up" in rule_map and is_lu and not self._was_sealed.get(code, False):
                if _can_fire(code, "hit_limit_up", 180):
                    seal_note = f"，封单 {bid1_amt_wan:.0f}万" if bid1_amt_wan > 0 else ""
                    fired.append(
                        {
                            "trade_date": trade_date,
                            "trigger_time": q_time,
                            "ts_code": code,
                            "name": name,
                            "rule_type": "hit_limit_up",
                            "message": f"🔥 封死涨停：{name} {price:.2f} ({pct:+.2f}%{seal_note})",
                            "payload": q,
                        }
                    )

            self._was_sealed[code] = is_lu

            # 5. Rapid rally (3-min surge)
            if "rapid_rally" in rule_map and len(hist) >= 2:
                thresh = float(rule_map["rapid_rally"].get("pct_delta", 3.0))
                win = float(rule_map["rapid_rally"].get("window_sec", 180))
                base_pct = None
                for ts_i, p_i in hist:
                    if now_ts - ts_i <= win:
                        base_pct = p_i
                        break
                if base_pct is not None and (pct - base_pct) >= thresh:
                    if _can_fire(code, "rapid_rally", 180):
                        fired.append(
                            {
                                "trade_date": trade_date,
                                "trigger_time": q_time,
                                "ts_code": code,
                                "name": name,
                                "rule_type": "rapid_rally",
                                "message": f"🚀 直线急拉：{name} 短时拉升 +{pct - base_pct:.2f}% (现 {pct:+.2f}%)",
                                "payload": q,
                            }
                        )

            # 6. Nuclear drop (核按钮急杀)
            if "nuclear_drop" in rule_map:
                max_p = float(rule_map["nuclear_drop"].get("max_pct", -6.0))
                if pct <= max_p and _can_fire(code, "nuclear_drop", 300):
                    fired.append(
                        {
                            "trade_date": trade_date,
                            "trigger_time": q_time,
                            "ts_code": code,
                            "name": name,
                            "rule_type": "nuclear_drop",
                            "message": f"🧊 核按钮急杀：{name} 跌幅达 {pct:+.2f}%",
                            "payload": q,
                        }
                    )

            # 7. P2 Holding Anchor Linkage Alerts (持仓股锚定联防：提前 1~3 分钟预警!)
            owners = anchor_owners.get(code)
            if owners:
                owner_str = "、".join(f"【{hn}】" for _, hn in owners[:2])
                if "anchor_nuclear" in rule_map:
                    a_max_p = float(rule_map["anchor_nuclear"].get("max_pct", -4.5))
                    a_drop3 = float(rule_map["anchor_nuclear"].get("drop_3m", -3.0))
                    base_3m = next((p_i for ts_i, p_i in hist if now_ts - ts_i <= 180.0), None)
                    fast_drop = (base_3m is not None) and ((pct - base_3m) <= a_drop3)
                    if (pct <= a_max_p or fast_drop) and _can_fire(code, "anchor_nuclear", 240):
                        fired.append(
                            {
                                "trade_date": trade_date,
                                "trigger_time": q_time,
                                "ts_code": code,
                                "name": name,
                                "rule_type": "anchor_nuclear",
                                "message": f"🚨 锚定核按钮联防：持仓{owner_str}锚定股【{name}】急杀 {pct:+.2f}%！",
                                "payload": q,
                            }
                        )
                if "anchor_break" in rule_map and is_brk and drop_from_limit >= 1.5:
                    if _can_fire(code, "anchor_break", 240):
                        fired.append(
                            {
                                "trade_date": trade_date,
                                "trigger_time": q_time,
                                "ts_code": code,
                                "name": name,
                                "rule_type": "anchor_break",
                                "message": f"⚡ 锚定炸板联防：持仓{owner_str}锚定股【{name}】盘中炸板 ({pct:+.2f}%)，警惕跟风跳水！",
                                "payload": q,
                            }
                        )
                if "anchor_surge" in rule_map and len(hist) >= 2:
                    a_delta = float(rule_map["anchor_surge"].get("min_pct_delta", 3.0))
                    base_3m = next((p_i for ts_i, p_i in hist if now_ts - ts_i <= 180.0), None)
                    if (is_lu or (base_3m is not None and (pct - base_3m) >= a_delta)) and _can_fire(code, "anchor_surge", 240):
                        fired.append(
                            {
                                "trade_date": trade_date,
                                "trigger_time": q_time,
                                "ts_code": code,
                                "name": name,
                                "rule_type": "anchor_surge",
                                "message": f"🔥 锚定领涨脉冲：持仓{owner_str}锚定股【{name}】急速拉升 ({pct:+.2f}%)，关注联动脉冲！",
                                "payload": q,
                            }
                        )

        if persist and fired:
            persisted: List[Dict[str, Any]] = []
            for ev in fired:
                cur = conn.execute(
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
                        json.dumps(
                            {"price": ev["payload"].get("price"), "pct_chg": ev["payload"].get("pct_chg")},
                            ensure_ascii=False,
                        ),
                    ),
                )
                if cur.rowcount:
                    ev["id"] = cur.lastrowid
                    persisted.append(ev)
            conn.commit()
            fired = persisted
        return fired
