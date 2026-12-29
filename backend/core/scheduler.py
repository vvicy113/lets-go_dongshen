"""
State-Driven Self-Healing Daily Auto-Scheduler for AlphaReview (V3).
Never permanently skips a slot on transient errors or delayed upstream publishes:
  - Target-verified completion: only marks a slot done when DB acceptance criteria pass;
    otherwise enters backoff retry (every 15 min, up to 8 retries/day).
  - Multi-day gap auto-heal: periodically checks the last 3 completed trading days for
    missing daily_bars / kpl_auction / ZT metrics and backfills automatically.
  - Slots:
    * 09:15: Special->SSP & Normal->SSN rollover + cleanup
    * 09:26: Full-A auction burst snapshot
    * 14:00: Special tail-doji auto open scan
    * 15:05: Instant (<3s) Eastmoney official ZT/ZB/DT/overview/LHB archive
    * 15:36: Full Tushare main archive + 1min tape archiver
    * 18:10: Deep archive (KPL logic / moneyflow / LHB / 65-stock announcements)
    * 18:30: Nightly Stock Anchor Graph precomputation (P2)
    * 20:30: Late KPL 5-tag auction & seal metrics refresh
"""
import asyncio
import datetime
import time
from typing import Any, Dict, List, Optional

from backend.db.sqlite import db_session, get_connection

RETRY_BACKOFF_SECONDS = 15 * 60
MAX_DAILY_ATTEMPTS = 8


class DailyAutoScheduler:
    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self.running: bool = False
        self.completed_dates: Dict[str, str] = {}
        self.attempt_counts: Dict[str, int] = {}
        self.attempt_day: str = ""
        self.last_attempt_ts: Dict[str, float] = {}
        self.last_results: Dict[str, str] = {}
        self._last_gap_heal_ts: float = 0.0
        self.slots = [
            {"id": "special_0915", "time": "09:15", "label": "09:15 Special→SSP & Normal→SSN 闭门迁移与淘汰"},
            {"id": "auction_0926", "time": "09:26", "label": "09:25 全A竞价异动快照"},
            {"id": "special_1400", "time": "14:00", "label": "14:00 Special 尾盘缩量十字星自动开放扫描"},
            {"id": "fast_1505", "time": "15:05", "label": "15:05 东财秒级三池+情绪概览+龙虎榜兜底落库"},
            {"id": "main_1536", "time": "15:36", "label": "15:35 盘后主归档 (日K/复权/情绪) + 1min分时落盘"},
            {"id": "deep_1810", "time": "18:10", "label": "18:00 深度归档 (逻辑/资金/游资/65股扫雷)"},
            {"id": "anchors_1830", "time": "18:30", "label": "18:30 活跃股五角色锚定图谱增量预计算"},
            {"id": "nightly_ecology_1845", "time": "18:45", "label": "18:45 每日题材生态与周期切换晚报自动生成"},
            {"id": "kpl_2030", "time": "20:30", "label": "20:30 开盘啦 5 榜与竞价晚间补刷"},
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

    def _reset_day_counters_if_needed(self, today_iso: str) -> None:
        if self.attempt_day != today_iso:
            self.attempt_day = today_iso
            self.attempt_counts.clear()
            self.last_attempt_ts.clear()

    def _is_enabled(self) -> bool:
        with db_session() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key='auto_schedule_enabled'").fetchone()
            return not (row and row["value"] == "0")

    def _is_trading_day(self, date_iso: str) -> bool:
        with db_session() as conn:
            cal = conn.execute("SELECT is_open FROM trade_calendar WHERE cal_date=?", (date_iso,)).fetchone()
            if cal is not None:
                return int(cal["is_open"]) == 1
        return datetime.date.fromisoformat(date_iso).weekday() < 5

    def _is_slot_satisfied(self, slot_id: str, today_iso: str) -> bool:
        """Authoritative DB acceptance check for each slot (never blindly trusts prior attempt)."""
        with db_session() as conn:
            if slot_id == "special_0915":
                r1 = conn.execute("SELECT value FROM app_settings WHERE key='special_last_rollover_date'").fetchone()
                r2 = conn.execute("SELECT value FROM app_settings WHERE key='normal_last_rollover_date'").fetchone()
                return bool(r1 and r1["value"] >= today_iso and r2 and r2["value"] >= today_iso)
            if slot_id == "auction_0926":
                cnt = conn.execute("SELECT COUNT(*) FROM kpl_auction_records WHERE trade_date=?", (today_iso,)).fetchone()[0]
                return cnt > 0
            if slot_id == "special_1400":
                cnt = conn.execute(
                    "SELECT COUNT(*) FROM special_pool_entries WHERE pool_type='special' AND latest_special_date=?",
                    (today_iso,),
                ).fetchone()[0]
                return cnt > 0
            if slot_id == "fast_1505":
                zb = conn.execute("SELECT COUNT(*) FROM broken_board_records WHERE trade_date=?", (today_iso,)).fetchone()[0]
                dt = conn.execute("SELECT COUNT(*) FROM limit_down_records WHERE trade_date=?", (today_iso,)).fetchone()[0]
                st = conn.execute(
                    "SELECT total_amount, up_count, down_count FROM market_daily_stats WHERE trade_date=?",
                    (today_iso,),
                ).fetchone()
                has_overview = bool(st and ((st["total_amount"] or 0) > 0 or (st["up_count"] or 0) + (st["down_count"] or 0) > 0))
                return (zb > 0 or dt > 0) and has_overview
            if slot_id == "main_1536":
                bars = conn.execute("SELECT COUNT(*) FROM daily_bars WHERE trade_date=?", (today_iso,)).fetchone()[0]
                return bars >= 3000
            if slot_id == "deep_1810":
                lhb = conn.execute("SELECT COUNT(*) FROM dragon_tiger_records WHERE trade_date=?", (today_iso,)).fetchone()[0]
                mf = conn.execute("SELECT COUNT(*) FROM moneyflow_daily WHERE trade_date=?", (today_iso,)).fetchone()[0]
                return lhb > 0 and mf >= 1000
            if slot_id == "anchors_1830":
                cnt = conn.execute("SELECT COUNT(*) FROM stock_anchor_links WHERE updated_date=?", (today_iso,)).fetchone()[0]
                return cnt >= 50
            if slot_id == "nightly_ecology_1845":
                cnt = conn.execute("SELECT COUNT(*) FROM nightly_ecology_reports WHERE trade_date=?", (today_iso,)).fetchone()[0]
                return cnt >= 1
            if slot_id == "kpl_2030":
                auc = conn.execute("SELECT COUNT(*) FROM kpl_auction_records WHERE trade_date=?", (today_iso,)).fetchone()[0]
                return auc > 0
        return False

    def _needs_catchup(self, slot_id: str, today_iso: str, hhmm: str) -> bool:
        if self.completed_dates.get(slot_id) == today_iso:
            return False

        # Respect slot activation window
        slot_time = next((s["time"] for s in self.slots if s["id"] == slot_id), "23:59")
        if slot_id == "auction_0926":
            if not ("09:26" <= hhmm <= "09:35"):
                return False
        elif hhmm < slot_time:
            return False

        if self._is_slot_satisfied(slot_id, today_iso):
            self.completed_dates[slot_id] = today_iso
            return False

        attempts = self.attempt_counts.get(slot_id, 0)
        if attempts >= MAX_DAILY_ATTEMPTS:
            return False
        last_ts = self.last_attempt_ts.get(slot_id, 0.0)
        if last_ts > 0 and (time.time() - last_ts) < RETRY_BACKOFF_SECONDS:
            return False
        return True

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
            from backend.core.pattern_normal import rollover_normal_to_ssn
            from backend.core.pattern_special import rollover_special_to_ssp

            with db_session() as conn:
                res = rollover_special_to_ssp(conn, today_iso)
                cl = res.get("cleanup") or {}
                nres = rollover_normal_to_ssn(conn, today_iso)
                ncl = nres.get("cleanup") or {}
                return (
                    f"SSP+{res.get('moved', 0)}(汰{cl.get('expired', 0)+cl.get('breakdown', 0)}) · "
                    f"SSN+{nres.get('moved', 0)}(汰{ncl.get('expired', 0)+ncl.get('breakdown', 0)})"
                )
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
                return (
                    f"涨停 {res.get('zt_rows', 0)} · 炸板 {res.get('zb_rows', 0)} · "
                    f"跌停 {res.get('dt_rows', 0)} · 龙虎榜 {res.get('lhb_rows', 0)}"
                )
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
        if slot_id == "anchors_1830":
            try:
                from backend.core.anchor_graph import precompute_active_anchors

                with db_session() as conn:
                    res = precompute_active_anchors(conn, trade_date=today_iso)
                    return f"锚定图谱更新 {res.get('stocks_processed', 0)} 股 / {res.get('links_written', 0)} 边"
            except ImportError:
                return "锚定模块尚未启用"
        if slot_id == "nightly_ecology_1845":
            from backend.core.nightly_ecology import generate_nightly_ecology_report

            with db_session() as conn:
                res = generate_nightly_ecology_report(conn, trade_date=today_iso, persist=True)
                s = res.get("summary") or {}
                th = s.get("themes_top") or []
                top_name = th[0]["name"] if th else "无"
                return f"晚报已落库 · Top主线:{top_name} · SSP/SSN:{(s.get('ssp_ssn_summary') or {}).get('total', 0)}只"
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

    def heal_recent_gaps_sync(self, days: int = 3, progress_cb=None) -> Dict[str, Any]:
        """Scan the last N completed trading days and heal missing daily_bars / market_stats / KPL / ZT metrics."""
        from backend.core.sentiment import recompute_market_sentiment
        from backend.core.zt_metrics import enrich_limit_up_day_metrics
        from backend.ingestion.daily_pipeline import run_post_market_main_pipeline
        from backend.ingestion.kpl_sync import sync_kpl_day
        from backend.ingestion.tushare_sync import DEFAULT_TUSHARE_URL, TushareClient

        now = datetime.datetime.now()
        today_iso = now.date().isoformat()
        include_today = now.strftime("%H:%M") >= "15:40"

        with db_session() as conn:
            cmp_op = "<=" if include_today else "<"
            cal_rows = conn.execute(
                f"SELECT cal_date FROM trade_calendar WHERE is_open=1 AND cal_date {cmp_op} ? ORDER BY cal_date DESC LIMIT ?",
                (today_iso, max(1, days)),
            ).fetchall()
            target_dates: List[str] = [r["cal_date"] for r in cal_rows]

        healed: List[Dict[str, Any]] = []
        need_sentiment_recompute = False

        for i, td in enumerate(reversed(target_dates)):
            if progress_cb:
                progress_cb(int(10 + 75 * (i / max(1, len(target_dates)))), f"正在检查并补齐 {td} 数据缺口...")
            with db_session() as conn:
                bars = conn.execute("SELECT COUNT(*) FROM daily_bars WHERE trade_date=?", (td,)).fetchone()[0]
                auc = conn.execute("SELECT COUNT(*) FROM kpl_auction_records WHERE trade_date=?", (td,)).fetchone()[0]
                zt_total = conn.execute("SELECT COUNT(*) FROM limit_up_records WHERE trade_date=? AND is_st=0", (td,)).fetchone()[0]
                zt_no_bt = conn.execute(
                    "SELECT COUNT(*) FROM limit_up_records WHERE trade_date=? AND is_st=0 AND board_turnover_amount IS NULL",
                    (td,),
                ).fetchone()[0]
                cfg = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
                tok = cfg.get("tushare_token", "").strip()
                http_url = cfg.get("tushare_http_url", DEFAULT_TUSHARE_URL).strip()

            day_report: Dict[str, Any] = {"trade_date": td, "actions": []}
            if bars < 3000 and tok:
                try:
                    res = run_post_market_main_pipeline(target_date=td)
                    day_report["actions"].append(f"main_pipeline(daily={res.get('daily_rows', 0)})")
                    if res.get("daily_rows", 0) >= 3000:
                        need_sentiment_recompute = True
                except Exception as exc:
                    day_report["actions"].append(f"main_pipeline_err:{exc}")
            elif auc == 0 and tok:
                try:
                    conn = get_connection()
                    try:
                        cli = TushareClient(token=tok, http_url=http_url)
                        kres = sync_kpl_day(conn, cli, td, sync_concepts=True)
                        day_report["actions"].append(f"kpl_sync(auc={kres.get('auction_rows', 0)})")
                    finally:
                        conn.close()
                except Exception as exc:
                    day_report["actions"].append(f"kpl_err:{exc}")

            if zt_total > 0 and zt_no_bt > 0:
                try:
                    with db_session() as conn:
                        enr = enrich_limit_up_day_metrics(conn, td)
                        day_report["actions"].append(f"zt_metrics(updated={enr.get('updated', 0)})")
                except Exception as exc:
                    day_report["actions"].append(f"zt_metrics_err:{exc}")

            if day_report["actions"]:
                healed.append(day_report)

        if need_sentiment_recompute:
            if progress_cb:
                progress_cb(90, "正在重算市场情绪统计与连板晋级率...")
            with db_session() as conn:
                recompute_market_sentiment(conn)

        if progress_cb:
            progress_cb(100, f"近 {days} 日数据缺口巡检与修复完成（处理 {len(healed)} 个交易日）")
        return {"checked_dates": target_dates, "healed": healed}

    async def _loop(self) -> None:
        await asyncio.sleep(3)
        while self.running:
            try:
                now = datetime.datetime.now()
                today_iso = now.date().isoformat()
                hhmm = now.strftime("%H:%M")
                self._reset_day_counters_if_needed(today_iso)

                if self._is_enabled():
                    if self._is_trading_day(today_iso):
                        for slot in self.slots:
                            sid = slot["id"]
                            if self._needs_catchup(sid, today_iso, hhmm):
                                self.attempt_counts[sid] = self.attempt_counts.get(sid, 0) + 1
                                self.last_attempt_ts[sid] = time.time()
                                try:
                                    summary = await asyncio.to_thread(self._run_slot_sync, sid, today_iso)
                                    ok = self._is_slot_satisfied(sid, today_iso)
                                    if ok:
                                        self.completed_dates[sid] = today_iso
                                        self.last_results[sid] = f"{today_iso} {hhmm} ✓ {summary}"
                                    else:
                                        self.last_results[sid] = (
                                            f"{today_iso} {hhmm} ⏳ 待重试({self.attempt_counts[sid]}/{MAX_DAILY_ATTEMPTS}) · {summary}"
                                        )
                                except Exception as exc:
                                    self.last_results[sid] = (
                                        f"{today_iso} {hhmm} ✗ 重试({self.attempt_counts[sid]}/{MAX_DAILY_ATTEMPTS}): {exc}"
                                    )

                    # Every 60 minutes (outside live trading 09:20-15:05), auto-heal last 3 completed trading days
                    in_live_window = self._is_trading_day(today_iso) and ("09:20" <= hhmm <= "15:05")
                    if not in_live_window and (time.time() - self._last_gap_heal_ts) >= 3600:
                        self._last_gap_heal_ts = time.time()
                        try:
                            await asyncio.to_thread(self.heal_recent_gaps_sync, 3)
                        except Exception:
                            pass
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
                    "last_run_date": self.completed_dates.get(s["id"], ""),
                    "attempts_today": self.attempt_counts.get(s["id"], 0),
                    "last_result": self.last_results.get(s["id"], "待触发"),
                }
                for s in self.slots
            ],
        }


auto_scheduler = DailyAutoScheduler()
