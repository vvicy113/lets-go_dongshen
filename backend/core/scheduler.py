"""
State-Driven Daily Auto-Scheduler for AlphaReview (V2.7).
Never misses a trading day even if the Mac slept or server started late:
  - >= 09:26 (09:26-09:35): 09:25 Full-A auction burst snapshot
  - >= 15:05 (catch-up anytime after close if missing): Instant (<3s) Eastmoney official ZT/ZB/DT/LHB archive
  - >= 15:36 (catch-up anytime after 15:36 if daily_bars < 3000): Full 15:35 Tushare main archive + 1min tape archiver
  - >= 18:10 (catch-up anytime after 18:10 if LHB/logic missing): Full 18:00 deep archive (logic/moneyflow/LHB/65-stock ann)
  - >= 20:30 (catch-up anytime after 20:30 if kpl_auction missing): Late KPL 5-tag refresh
"""
import asyncio
import datetime
from typing import Any, Dict, Optional

from backend.db.sqlite import db_session, get_connection


class DailyAutoScheduler:
    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self.running: bool = False
        self.last_runs: Dict[str, str] = {}
        self.last_results: Dict[str, str] = {}
        self.slots = [
            {"id": "special_0915", "time": "09:15", "label": "09:15 Special 闭门迁移至 SSP & 淘汰清理"},
            {"id": "auction_0926", "time": "09:26", "label": "09:25 全A竞价异动快照"},
            {"id": "special_1400", "time": "14:00", "label": "14:00 Special 尾盘缩量十字星自动开放扫描"},
            {"id": "fast_1505", "time": "15:05", "label": "15:05 东财秒级官方三池+龙虎榜落库"},
            {"id": "main_1536", "time": "15:36", "label": "15:35 盘后主归档 + 1min分时落盘"},
            {"id": "deep_1810", "time": "18:10", "label": "18:00 深度归档 (逻辑/资金/游资/65股扫雷)"},
            {"id": "kpl_2030", "time": "20:30", "label": "20:30 开盘啦 5 榜晚间补刷"},
        ]

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self.running = True
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self.running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    def _is_enabled_and_trading_day(self, today_iso: str) -> bool:
        with db_session() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key='auto_schedule_enabled'").fetchone()
            if row and row["value"] == "0":
                return False
            cal = conn.execute("SELECT is_open FROM trade_calendar WHERE cal_date=?", (today_iso,)).fetchone()
            if cal is not None:
                return int(cal["is_open"]) == 1
        return datetime.date.fromisoformat(today_iso).weekday() < 5

    def _needs_catchup(self, slot_id: str, today_iso: str, hhmm: str) -> bool:
        if self.last_runs.get(slot_id) == today_iso:
            return False
        if slot_id == "auction_0926":
            return "09:26" <= hhmm <= "09:35"

        with db_session() as conn:
            if slot_id == "special_0915" and hhmm >= "09:15":
                r = conn.execute("SELECT value FROM app_settings WHERE key='special_last_rollover_date'").fetchone()
                return not (r and r["value"] >= today_iso)
            if slot_id == "special_1400" and hhmm >= "14:00":
                cnt = conn.execute(
                    "SELECT COUNT(*) FROM special_pool_entries WHERE pool_type='special' AND latest_special_date=?",
                    (today_iso,),
                ).fetchone()[0]
                return cnt == 0
            if slot_id == "fast_1505" and hhmm >= "15:05":
                zb = conn.execute("SELECT COUNT(*) FROM broken_board_records WHERE trade_date=?", (today_iso,)).fetchone()[0]
                dt = conn.execute("SELECT COUNT(*) FROM limit_down_records WHERE trade_date=?", (today_iso,)).fetchone()[0]
                return zb == 0 and dt == 0
            if slot_id == "main_1536" and hhmm >= "15:36":
                bars = conn.execute("SELECT COUNT(*) FROM daily_bars WHERE trade_date=?", (today_iso,)).fetchone()[0]
                return bars < 3000
            if slot_id == "deep_1810" and hhmm >= "18:10":
                lhb = conn.execute("SELECT COUNT(*) FROM dragon_tiger_records WHERE trade_date=?", (today_iso,)).fetchone()[0]
                logic = conn.execute("SELECT COUNT(*) FROM kpl_stock_logic WHERE trade_date=?", (today_iso,)).fetchone()[0]
                return lhb == 0 or logic == 0
            if slot_id == "kpl_2030" and hhmm >= "20:30":
                auc = conn.execute("SELECT COUNT(*) FROM kpl_auction_records WHERE trade_date=?", (today_iso,)).fetchone()[0]
                return auc == 0
        return False

    def _run_slot_sync(self, slot_id: str, today_iso: str) -> str:
        from backend.core.feed.tencent_feed import fetch_tushare_auction_burst
        from backend.core.live_market import sync_today_fast_from_eastmoney
        from backend.ingestion.daily_pipeline import (
            run_post_market_deep_pipeline,
            run_post_market_main_pipeline,
        )
        from backend.ingestion.kpl_sync import sync_kpl_day
        from backend.ingestion.tushare_sync import DEFAULT_TUSHARE_URL, TushareClient

        if slot_id == "special_0915":
            from backend.core.pattern_special import rollover_special_to_ssp

            with db_session() as conn:
                res = rollover_special_to_ssp(conn, today_iso)
                cl = res.get("cleanup") or {}
                return f"迁入SSP {res.get('moved', 0)} · 过期剔除 {cl.get('expired', 0)} · 破位剔除 {cl.get('breakdown', 0)}"
        if slot_id == "special_1400":
            from backend.core.pattern_special import get_special_dashboard_state

            with db_session() as conn:
                st = get_special_dashboard_state(conn, force_scan=True)
                s = st.get("summary") or {}
                return f"Special 命中 {s.get('special_count', 0)} 只 (S级 {s.get('special_s_grade', 0)})"
        if slot_id == "auction_0926":
            with db_session() as conn:
                res = fetch_tushare_auction_burst(conn, today_iso)
                return f"竞价快照 ok={res.get('ok')} count={res.get('total', 0)}"
        if slot_id == "fast_1505":
            with db_session() as conn:
                res = sync_today_fast_from_eastmoney(conn, today_iso)
                return f"炸板 {res.get('zb_rows', 0)} · 跌停 {res.get('dt_rows', 0)} · 龙虎榜 {res.get('lhb_rows', 0)}"
        if slot_id == "main_1536":
            res = run_post_market_main_pipeline(target_date=today_iso)
            with db_session() as conn:
                fast = sync_today_fast_from_eastmoney(conn, today_iso)
            return f"日K {res.get('daily_rows', 0)} · 炸板 {fast.get('zb_rows', 0)} · 分时 {res.get('minutes_archived', 0)}"
        if slot_id == "deep_1810":
            res = run_post_market_deep_pipeline(target_date=today_iso)
            with db_session() as conn:
                fast = sync_today_fast_from_eastmoney(conn, today_iso)
            return f"逻辑 {res.get('kpl_logic_rows', 0)} · 龙虎榜 {max(res.get('lhb', {}).get('top_list', 0), fast.get('lhb_rows', 0))}"
        if slot_id == "kpl_2030":
            conn = get_connection()
            try:
                cfg = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
                tok = cfg.get("tushare_token", "").strip()
                if not tok:
                    return "跳过(无Token)"
                cli = TushareClient(token=tok, http_url=cfg.get("tushare_http_url", DEFAULT_TUSHARE_URL))
                res = sync_kpl_day(conn, cli, today_iso, sync_concepts=True)
                return f"补刷竞价 {res.get('auction_rows', 0)} · 炸板 {res.get('zb_enriched', 0)}"
            finally:
                conn.close()
        return "noop"

    async def _loop(self) -> None:
        # Short initial delay so server startup stays instantaneous, then check immediately for catch-up!
        await asyncio.sleep(3)
        while self.running:
            try:
                now = datetime.datetime.now()
                today_iso = now.date().isoformat()
                hhmm = now.strftime("%H:%M")
                if self._is_enabled_and_trading_day(today_iso):
                    for slot in self.slots:
                        sid = slot["id"]
                        if self._needs_catchup(sid, today_iso, hhmm):
                            self.last_runs[sid] = today_iso
                            try:
                                summary = await asyncio.to_thread(self._run_slot_sync, sid, today_iso)
                                self.last_results[sid] = f"{today_iso} {hhmm} ✓ {summary}"
                            except Exception as exc:
                                self.last_results[sid] = f"{today_iso} {hhmm} ✗ {exc}"
            except Exception:
                pass
            await asyncio.sleep(60)

    def get_status(self) -> Dict[str, Any]:
        with db_session() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key='auto_schedule_enabled'").fetchone()
            enabled = (row["value"] != "0") if row else True
        return {
            "enabled": enabled,
            "running": self.running,
            "slots": [
                {
                    **s,
                    "last_run_date": self.last_runs.get(s["id"], ""),
                    "last_result": self.last_results.get(s["id"], "待触发"),
                }
                for s in self.slots
            ],
        }


auto_scheduler = DailyAutoScheduler()
