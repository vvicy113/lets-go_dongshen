"""
Built-in zero-dependency daily + weekly pipeline scheduler for AlphaReview.
Automatically runs while the local server is running:
  - Mon-Fri 09:26: Full-A 09:25 auction burst snapshot
  - Mon-Fri 17:40: Post-market main archive (catch-up all missing trading days: daily K + adj + limits + weekday fallback ZT + 1min core pool + sentiment)
  - Mon-Fri 18:15: Post-market deep archive (KPL logic essays + moneyflow + LHB/hot money + 65-stock risk announcements)
  - Mon-Fri 20:30: Late KPL 5-tag refresh (catches delayed kpl_list auction/broken/zt tags + sentiment recompute)
  - Sunday  20:00: Weekly authoritative limit-up `.xls` pull from `http://39.98.238.239:8080/share/xEvUltk-`
                   (PLUS automatic non-blocking startup catch-up if remote file updated while Mac was asleep!)
"""
import asyncio
import datetime
from typing import Any, Dict, Optional

from backend.core.sentiment import recompute_market_sentiment
from backend.db.sqlite import db_session, get_connection


class DailyAutoScheduler:
    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._startup_task: Optional[asyncio.Task] = None
        self.running: bool = False
        self.last_runs: Dict[str, str] = {}
        self.last_results: Dict[str, str] = {}
        self.slots = [
            {"id": "auction_0926", "time": "09:26", "schedule": "交易日", "label": "09:25 全A竞价异动快照"},
            {"id": "main_1740", "time": "17:40", "schedule": "交易日", "label": "17:40 盘后主归档+缺口自动补齐+1min落盘"},
            {"id": "deep_1815", "time": "18:15", "schedule": "交易日", "label": "18:15 深度归档 (逻辑/资金/游资/65股扫雷)"},
            {"id": "kpl_2030", "time": "20:30", "schedule": "交易日", "label": "20:30 开盘啦 5 榜晚间补刷+重算情绪"},
            {"id": "weekly_zt_sun", "time": "20:00", "schedule": "每周日", "label": "周日 20:00 拉取周度权威涨停库(xEvUltk-)"},
        ]

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self.running = True
        self._task = asyncio.create_task(self._loop())
        self._startup_task = asyncio.create_task(self._startup_weekly_catchup())

    async def stop(self) -> None:
        self.running = False
        for t in (self._task, self._startup_task):
            if t and not t.done():
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass
        self._task = None
        self._startup_task = None

    def _is_schedule_enabled(self) -> bool:
        with db_session() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key='auto_schedule_enabled'").fetchone()
            return (row["value"] != "0") if row else True

    def _is_trading_day(self, today_iso: str) -> bool:
        with db_session() as conn:
            cal = conn.execute("SELECT is_open FROM trade_calendar WHERE cal_date=?", (today_iso,)).fetchone()
            if cal is not None:
                return int(cal["is_open"]) == 1
        return datetime.date.fromisoformat(today_iso).weekday() < 5

    async def _startup_weekly_catchup(self) -> None:
        """15s after server boot, silently check if the Sunday weekly share has a newer file and pull it."""
        await asyncio.sleep(15)
        if not self.running or not self._is_schedule_enabled():
            return
        try:
            today_iso = datetime.date.today().isoformat()
            summary = await asyncio.to_thread(self._run_slot_sync, "weekly_zt_sun", today_iso)
            if "未更新" not in summary:
                self.last_runs["weekly_zt_sun"] = today_iso
                self.last_results["weekly_zt_sun"] = f"{today_iso} 启动补齐 ✓ {summary}"
        except Exception as exc:
            self.last_results["weekly_zt_sun"] = f"启动检查异常: {exc}"

    def _run_slot_sync(self, slot_id: str, today_iso: str) -> str:
        from backend.core.feed.tencent_feed import fetch_tushare_auction_burst
        from backend.ingestion.daily_pipeline import (
            run_post_market_deep_pipeline,
            run_post_market_main_pipeline,
        )
        from backend.ingestion.kpl_sync import sync_kpl_day
        from backend.ingestion.tushare_sync import DEFAULT_TUSHARE_URL, TushareClient
        from backend.ingestion.weekly_zt_share import sync_weekly_zt_share

        if slot_id == "auction_0926":
            with db_session() as conn:
                res = fetch_tushare_auction_burst(conn, today_iso)
                return f"竞价快照 ok={res.get('ok')} count={res.get('total', 0)}"

        if slot_id == "main_1740":
            # target_date=None automatically catches up ALL missing trading days since MAX(daily_bars)
            res = run_post_market_main_pipeline(target_date=None)
            try:
                from backend.core.automation import run_post_market_automations
                run_post_market_automations(trade_date=None, lookback_days=5, backfill_recent_days=1)
            except Exception:
                pass
            return f"日K {res.get('daily_rows', 0)} · 分时 {res.get('minutes_archived', 0)} · 自动分组已更新"

        if slot_id == "deep_1815":
            res = run_post_market_deep_pipeline(target_date=today_iso)
            try:
                from backend.core.automation import run_post_market_automations
                run_post_market_automations(trade_date=today_iso, lookback_days=5, backfill_recent_days=1)
            except Exception:
                pass
            return f"逻辑 {res.get('kpl_logic_rows', 0)} · 公告 {res.get('announcements', {}).get('records', 0)} · 作战池/草稿已更新"

        if slot_id == "kpl_2030":
            conn = get_connection()
            try:
                cfg = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
                tok = cfg.get("tushare_token", "").strip()
                if not tok:
                    return "跳过(无Token)"
                cli = TushareClient(token=tok, http_url=cfg.get("tushare_http_url", DEFAULT_TUSHARE_URL))
                res = sync_kpl_day(conn, cli, today_iso, sync_concepts=True)
                recompute_market_sentiment(conn)
                return f"补刷竞价 {res.get('auction_rows', 0)} · 炸板 {res.get('zb_enriched', 0)}"
            finally:
                conn.close()

        if slot_id == "weekly_zt_sun":
            res = sync_weekly_zt_share(force=False, recompute_sentiment=True)
            if res.get("skipped"):
                return f"未更新 ({res.get('file', '')})"
            try:
                from backend.core.automation import run_post_market_automations
                run_post_market_automations(trade_date=res.get("max_date"), lookback_days=5, backfill_recent_days=5)
            except Exception:
                pass
            return f"{res.get('file', '')} 入库 {res.get('rows_upserted', 0)}条 至 {res.get('max_date', '')} · 周度分组已校准"

        return "noop"

    async def _loop(self) -> None:
        while self.running:
            try:
                now = datetime.datetime.now()
                today_iso = now.date().isoformat()
                hhmm = now.strftime("%H:%M")
                is_sunday = now.weekday() == 6

                if self._is_schedule_enabled():
                    is_open = self._is_trading_day(today_iso)
                    for slot in self.slots:
                        sid = slot["id"]
                        is_weekly_slot = sid == "weekly_zt_sun"
                        if is_weekly_slot and not is_sunday:
                            continue
                        if not is_weekly_slot and not is_open:
                            continue
                        end_min = int(slot["time"][3:]) + 4
                        end_hhmm = f"{slot['time'][:3]}{min(59, end_min):02d}"
                        if slot["time"] <= hhmm <= end_hhmm:
                            if self.last_runs.get(sid) != today_iso:
                                self.last_runs[sid] = today_iso
                                try:
                                    summary = await asyncio.to_thread(self._run_slot_sync, sid, today_iso)
                                    self.last_results[sid] = f"{today_iso} {hhmm} ✓ {summary}"
                                except Exception as exc:
                                    self.last_results[sid] = f"{today_iso} {hhmm} ✗ {exc}"
                # Lightweight ledger watch-folder check (auto-imports any dropped CSV/XLS statements)
                try:
                    from backend.ingestion.ledger_inbox import get_inbox_status, scan_ledger_inbox

                    if get_inbox_status().get("pending_count", 0) > 0:
                        def _do_inbox():
                            with db_session() as c:
                                return scan_ledger_inbox(c)
                        await asyncio.to_thread(_do_inbox)
                except Exception:
                    pass
            except Exception:
                pass
            await asyncio.sleep(30)

    def get_status(self) -> Dict[str, Any]:
        with db_session() as conn:
            cfg = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
        enabled = cfg.get("auto_schedule_enabled", "1") != "0"
        last_zt_at = cfg.get("weekly_zt_last_sync_at", "")
        return {
            "enabled": enabled,
            "running": self.running,
            "slots": [
                {
                    **s,
                    "last_run_date": self.last_runs.get(s["id"]) or (last_zt_at[:10] if s["id"] == "weekly_zt_sun" else ""),
                    "last_result": self.last_results.get(s["id"])
                    or (f"上次同步 {last_zt_at}" if (s["id"] == "weekly_zt_sun" and last_zt_at) else "待触发"),
                }
                for s in self.slots
            ],
        }


auto_scheduler = DailyAutoScheduler()
