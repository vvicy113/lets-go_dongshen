"""
UnifiedFeedHub: Shared WebSocket streaming backbone for BOTH:
  - V2 Live Intraday Radar (Tencent ~185ms batch polling)
  - V2.5 Historical 1-Minute Replay Trainer (reads local 1min data at 1x/5x/15x/30x speed)
"""
import asyncio
import datetime
from typing import Any, Dict, List, Optional, Set

from fastapi import WebSocket

from backend.core.feed.alert_engine import AlertEngine
from backend.core.feed.tencent_feed import fetch_tencent_batch
from backend.core.stock_utils import calc_limit_prices, parse_board_info
from backend.db.sqlite import db_session
from backend.ingestion.minute_extractor import get_intraday_1min


class UnifiedFeedHub:
    def __init__(self) -> None:
        self.clients: Set[WebSocket] = set()
        self.mode: str = "idle"  # 'idle' | 'live' | 'replay'
        self.alert_engine = AlertEngine()
        self._task: Optional[asyncio.Task] = None
        self._replay_paused: bool = False
        self._replay_speed: int = 5
        self._replay_index: int = 0
        self._replay_date: str = ""
        self._replay_codes: List[str] = []
        self._replay_series: Dict[str, Dict[str, Any]] = {}
        self._replay_timeline: List[str] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)
        await ws.send_json({"type": "status", "mode": self.mode, "replay_date": self._replay_date})

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def broadcast(self, payload: Dict[str, Any]) -> None:
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    async def stop(self) -> None:
        self.mode = "idle"
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        await self.broadcast({"type": "status", "mode": "idle"})

    async def start_live(self, codes: List[str], interval: float = 3.0) -> None:
        await self.stop()
        self.mode = "live"
        self.alert_engine.reset()
        self._task = asyncio.create_task(self._live_loop(codes, max(2.0, interval)))
        await self.broadcast({"type": "status", "mode": "live", "count": len(codes)})

    async def _live_loop(self, codes: List[str], interval: float) -> None:
        today = datetime.date.today().isoformat()
        with db_session() as conn:
            lim_rows = conn.execute(
                "SELECT ts_code, up_limit, down_limit FROM stk_limit_daily WHERE trade_date = (SELECT MAX(trade_date) FROM stk_limit_daily)"
            ).fetchall()
            limit_map = {r["ts_code"]: {"up_limit": r["up_limit"], "down_limit": r["down_limit"]} for r in lim_rows}

        first_snapshot = True
        while self.mode == "live":
            snap = await asyncio.to_thread(fetch_tencent_batch, codes, limit_map)
            now = datetime.datetime.now()
            current_time = now.time()
            in_trading_session = (
                now.weekday() < 5
                and (
                    datetime.time(9, 15) <= current_time <= datetime.time(11, 35)
                    or datetime.time(12, 55) <= current_time <= datetime.time(15, 5)
                )
            )
            if first_snapshot or in_trading_session:
                with db_session() as conn:
                    alerts = self.alert_engine.evaluate(
                        conn,
                        snap["quotes"],
                        today,
                        persist=in_trading_session and not first_snapshot,
                        warmup=first_snapshot,
                    )
            else:
                # Tencent may keep returning the last quote after the session.
                # Do not turn that stale snapshot into a new intraday event.
                alerts = []
            first_snapshot = False
            await self.broadcast({"type": "quotes", **snap})
            if alerts:
                await self.broadcast({"type": "alerts", "items": alerts})
            await asyncio.sleep(interval)

    async def start_replay(self, trade_date: str, codes: List[str], speed: int = 5) -> Dict[str, Any]:
        await self.stop()
        self.mode = "replay"
        self._replay_paused = False
        self._replay_speed = max(1, min(60, speed))
        self._replay_date = trade_date
        self._replay_codes = codes[:12]
        self._replay_index = 0
        self.alert_engine.reset()

        # Preload 1min intraday data for selected replay stocks
        series: Dict[str, Dict[str, Any]] = {}
        time_set = set()
        with db_session() as conn:
            name_map = dict(conn.execute("SELECT ts_code, name FROM stock_basic").fetchall())
            for code in self._replay_codes:
                data = get_intraday_1min(conn, code, trade_date)
                if data["available"]:
                    pts_by_t = {p["time"]: p for p in data["points"]}
                    pre_c = data["pre_close"] or data["points"][0]["open"]
                    nm = name_map.get(code, code)
                    _, board, is_st = parse_board_info(code, nm)
                    up_p, dn_p = calc_limit_prices(pre_c, board, is_st)
                    series[code] = {
                        "name": nm,
                        "pre_close": pre_c,
                        "up_limit": up_p,
                        "down_limit": dn_p,
                        "pts": pts_by_t,
                        "high_so_far": 0.0,
                        "low_so_far": 999999.0,
                        "cum_vol": 0.0,
                        "cum_amt": 0.0,
                    }
                    time_set.update(pts_by_t.keys())

        self._replay_series = series
        self._replay_timeline = sorted(time_set)

        if not self._replay_timeline:
            self.mode = "idle"
            await self.broadcast({"type": "status", "mode": "idle", "error": f"{trade_date} 无可用 1min 数据"})
            return {"ok": False, "message": f"{trade_date} 无可用本地 1min 分钟数据"}

        self._task = asyncio.create_task(self._replay_loop())
        await self.broadcast(
            {
                "type": "status",
                "mode": "replay",
                "replay_date": trade_date,
                "total_steps": len(self._replay_timeline),
                "speed": self._replay_speed,
            }
        )
        return {"ok": True, "total_steps": len(self._replay_timeline), "stocks": len(series)}

    async def _emit_replay_step(self, idx: int) -> None:
        t_str = self._replay_timeline[idx]
        quotes = []
        for code, meta in self._replay_series.items():
            pt = meta["pts"].get(t_str)
            if not pt:
                continue
            price = pt["price"]
            meta["high_so_far"] = max(meta["high_so_far"], pt["high"])
            meta["low_so_far"] = min(meta["low_so_far"], pt["low"])
            meta["cum_vol"] += pt["vol"]
            meta["cum_amt"] += pt["amount"]
            up_p, dn_p = meta["up_limit"], meta["down_limit"]
            is_lu = bool(up_p > 0 and price >= up_p - 0.005)
            is_dn = bool(dn_p > 0 and price <= dn_p + 0.005)
            is_brk = bool(up_p > 0 and meta["high_so_far"] >= up_p - 0.005 and not is_lu)
            quotes.append(
                {
                    "ts_code": code,
                    "name": meta["name"],
                    "price": price,
                    "pre_close": meta["pre_close"],
                    "open": pt["open"],
                    "high": round(meta["high_so_far"], 2),
                    "low": round(meta["low_so_far"], 2),
                    "vwap": pt["vwap"],
                    "pct_chg": pt["pct_chg"],
                    "vol": round(meta["cum_vol"], 1),
                    "amount_wan": round(meta["cum_amt"] / 1e4, 1),
                    "up_limit": up_p,
                    "down_limit": dn_p,
                    "is_limit_up": is_lu,
                    "is_limit_down": is_dn,
                    "is_broken": is_brk,
                    "quote_time": f"{t_str}:00",
                }
            )
        with db_session() as conn:
            alerts = self.alert_engine.evaluate(conn, quotes, self._replay_date, persist=False)
        await self.broadcast(
            {
                "type": "quotes",
                "source": "replay_1min",
                "trade_date": self._replay_date,
                "timestamp": f"{t_str}:00",
                "step": idx + 1,
                "total_steps": len(self._replay_timeline),
                "quotes": quotes,
            }
        )
        if alerts:
            await self.broadcast({"type": "alerts", "items": alerts})

    async def _replay_loop(self) -> None:
        while self.mode == "replay" and self._replay_index < len(self._replay_timeline):
            if self._replay_paused:
                await asyncio.sleep(0.25)
                continue
            await self._emit_replay_step(self._replay_index)
            self._replay_index += 1
            await asyncio.sleep(max(0.08, 1.0 / self._replay_speed))
        if self.mode == "replay":
            self.mode = "idle"
            await self.broadcast({"type": "status", "mode": "idle", "finished": True})


feed_hub = UnifiedFeedHub()
