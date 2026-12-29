"""System health, data coverage, multi-tier sync pipelines, settings, and V3 execution/risk config APIs."""
import json
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks
from pydantic import BaseModel

from backend.core.market_repo import get_data_coverage
from backend.core.scheduler import auto_scheduler
from backend.core.sentiment import recompute_market_sentiment
from backend.db.sqlite import db_session, get_connection
from backend.ingestion.akshare_sync import run_akshare_enrichment
from backend.ingestion.daily_pipeline import (
    run_official_calibration,
    run_post_market_deep_pipeline,
    run_post_market_main_pipeline,
    run_weekly_meta_sync,
)
from backend.ingestion.kpl_sync import backfill_kpl_recent
from backend.ingestion.local_datas import run_full_local_import
from backend.ingestion.minute_extractor import archive_daily_minutes_free
from backend.ingestion.tushare_sync import DEFAULT_TUSHARE_URL, TushareClient, run_tushare_backfill
from backend.ingestion.weekly_zt_share import sync_weekly_zt_share

router = APIRouter(prefix="/api/system", tags=["system"])


def _run_job_wrapper(job_id: int, fn, *args, **kwargs):
    conn = get_connection()

    def _cb(pct: int, msg: str):
        conn.execute(
            "UPDATE sync_jobs SET status='running', progress=?, message=? WHERE id=?",
            (pct, msg, job_id),
        )
        conn.commit()

    try:
        _cb(2, "任务执行中...")
        res = fn(*args, progress_cb=_cb, **kwargs)
        conn.execute(
            "UPDATE sync_jobs SET status='completed', progress=100, details_json=?, finished_at=CURRENT_TIMESTAMP WHERE id=?",
            (json.dumps(res, ensure_ascii=False), job_id),
        )
        conn.commit()
    except Exception as exc:
        conn.execute(
            "UPDATE sync_jobs SET status='failed', message=?, finished_at=CURRENT_TIMESTAMP WHERE id=?",
            (f"任务失败: {exc}", job_id),
        )
        conn.commit()
    finally:
        conn.close()


def _create_job(job_type: str, init_msg: str) -> int:
    with db_session() as conn:
        cur = conn.execute(
            "INSERT INTO sync_jobs (job_type, status, progress, message) VALUES (?, 'queued', 0, ?)",
            (job_type, init_msg),
        )
        return cur.lastrowid


@router.get("/health")
def api_health():
    from backend.config import STORAGE_DIR

    release = None
    rel_file = STORAGE_DIR / "deploy" / "current_release.json"
    if rel_file.exists():
        try:
            release = json.loads(rel_file.read_text(encoding="utf-8"))
        except Exception:
            release = None
    return {"status": "ok", "app": "AlphaReview", "stage": "V2.6-FULL", "release": release}


@router.get("/coverage")
def api_coverage():
    with db_session() as conn:
        return get_data_coverage(conn)


@router.get("/health-matrix")
def api_health_matrix(days: int = 5):
    """Return per-day data integrity matrix across the last N completed trading days."""
    import datetime

    now = datetime.datetime.now()
    today_iso = now.date().isoformat()
    include_today = now.strftime("%H:%M") >= "15:40"
    days_n = max(1, min(15, int(days)))

    with db_session() as conn:
        cmp_op = "<=" if include_today else "<"
        cal_rows = conn.execute(
            f"SELECT cal_date FROM trade_calendar WHERE is_open=1 AND cal_date {cmp_op} ? ORDER BY cal_date DESC LIMIT ?",
            (today_iso, days_n),
        ).fetchall()
        dates = [r["cal_date"] for r in cal_rows]
        if not dates:
            rows_fb = conn.execute(
                "SELECT DISTINCT trade_date FROM market_daily_stats ORDER BY trade_date DESC LIMIT ?",
                (days_n,),
            ).fetchall()
            dates = [r["trade_date"] for r in rows_fb]

        matrix = []
        gaps = []
        for td in dates:
            bars = conn.execute("SELECT COUNT(*) FROM daily_bars WHERE trade_date=?", (td,)).fetchone()[0]
            st = conn.execute(
                "SELECT total_amount, up_count, down_count, zt_count, broken_count FROM market_daily_stats WHERE trade_date=?",
                (td,),
            ).fetchone()
            zt = conn.execute("SELECT COUNT(*) FROM limit_up_records WHERE trade_date=? AND is_st=0", (td,)).fetchone()[0]
            zt_bt = conn.execute(
                "SELECT COUNT(*) FROM limit_up_records WHERE trade_date=? AND is_st=0 AND board_turnover_amount IS NOT NULL",
                (td,),
            ).fetchone()[0]
            zb = conn.execute("SELECT COUNT(*) FROM broken_board_records WHERE trade_date=?", (td,)).fetchone()[0]
            dt = conn.execute("SELECT COUNT(*) FROM limit_down_records WHERE trade_date=?", (td,)).fetchone()[0]
            mf = conn.execute("SELECT COUNT(*) FROM moneyflow_daily WHERE trade_date=?", (td,)).fetchone()[0]
            lhb = conn.execute("SELECT COUNT(*) FROM dragon_tiger_records WHERE trade_date=?", (td,)).fetchone()[0]
            auc = conn.execute("SELECT COUNT(*) FROM kpl_auction_records WHERE trade_date=?", (td,)).fetchone()[0]

            s_bars = "ok" if bars >= 3000 else ("partial" if bars > 0 else "missing")
            s_stats = (
                "ok"
                if (st and (st["total_amount"] or 0) > 0 and ((st["up_count"] or 0) + (st["down_count"] or 0)) > 0)
                else ("partial" if st else "missing")
            )
            s_zt = "ok" if zt > 0 else "missing"
            s_zbdt = "ok" if (zb > 0 or dt > 0) else "missing"
            s_mf = "ok" if mf >= 1000 else ("partial" if mf > 0 else "missing")
            s_lhb = "ok" if lhb > 0 else "missing"
            s_auc = "ok" if auc > 0 else "missing"
            s_seal = (
                "ok"
                if (zt == 0 or zt_bt >= max(1, int(zt * 0.7)))
                else ("partial" if zt_bt > 0 else "missing")
            )

            layers = {
                "daily_bars": {"status": s_bars, "count": bars, "label": "全A日K"},
                "market_stats": {"status": s_stats, "count": int((st["up_count"] or 0) + (st["down_count"] or 0)) if st else 0, "label": "涨跌概览"},
                "limit_up": {"status": s_zt, "count": zt, "label": "涨停池"},
                "broken_dt": {"status": s_zbdt, "count": zb + dt, "label": "炸板/跌停"},
                "moneyflow": {"status": s_mf, "count": mf, "label": "主力资金"},
                "lhb": {"status": s_lhb, "count": lhb, "label": "龙虎榜"},
                "kpl_auction": {"status": s_auc, "count": auc, "label": "开盘啦竞价"},
                "zt_seal_metrics": {"status": s_seal, "count": zt_bt, "label": "板上成交/封单"},
            }
            missing_keys = [v["label"] for v in layers.values() if v["status"] == "missing"]
            partial_keys = [v["label"] for v in layers.values() if v["status"] == "partial"]
            day_status = "ok" if (not missing_keys and not partial_keys) else ("critical" if s_bars == "missing" or s_zt == "missing" else "degraded")
            if missing_keys or partial_keys:
                gaps.append({"trade_date": td, "missing": missing_keys, "partial": partial_keys})
            matrix.append({"trade_date": td, "status": day_status, "layers": layers})

        ai_rows = dict(
            conn.execute(
                "SELECT key, value FROM app_settings WHERE key IN ('ai_provider_base_url', 'ai_model', 'ai_api_key', 'tushare_token', 'super_l2_api_key', 'super_l2_enabled')"
            ).fetchall()
        )
        overall = "ok"
        if any(m["status"] == "critical" for m in matrix):
            overall = "critical"
        elif any(m["status"] == "degraded" for m in matrix):
            overall = "degraded"

    return {
        "overall": overall,
        "days": days_n,
        "gap_count": len(gaps),
        "gaps": gaps,
        "matrix": matrix,
        "ai_configured": bool((ai_rows.get("ai_api_key") or "").strip()),
        "ai_model": (ai_rows.get("ai_model") or "deepseek-chat").strip() or "deepseek-chat",
        "tushare_configured": bool((ai_rows.get("tushare_token") or "").strip()),
        "super_l2_configured": bool((ai_rows.get("super_l2_api_key") or "").strip()),
        "super_l2_enabled": (ai_rows.get("super_l2_enabled") or "1").strip() != "0",
    }


class BackfillRecentRequest(BaseModel):
    days: int = 3


@router.post("/backfill-recent")
def api_backfill_recent(req: BackfillRecentRequest, background_tasks: BackgroundTasks):
    days_n = max(1, min(10, int(req.days)))
    job_id = _create_job("heal_recent_gaps", f"近 {days_n} 个交易日数据缺口巡检与自愈已启动")
    background_tasks.add_task(_run_job_wrapper, job_id, auto_scheduler.heal_recent_gaps_sync, days=days_n)
    return {"job_id": job_id, "status": "queued"}


class ImportTriggerRequest(BaseModel):
    datas_dir: Optional[str] = None


@router.post("/import/local")
def api_trigger_local_import(req: ImportTriggerRequest, background_tasks: BackgroundTasks):
    with db_session() as conn:
        cur = conn.execute(
            "INSERT INTO sync_jobs (job_type, status, progress, message) VALUES ('local_import', 'queued', 0, '本地导入任务已加入队列')"
        )
        job_id = cur.lastrowid
        if req.datas_dir:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES ('datas_dir', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (req.datas_dir,),
            )
            target_dir = Path(req.datas_dir)
        else:
            row = conn.execute("SELECT value FROM app_settings WHERE key='datas_dir'").fetchone()
            target_dir = Path(row["value"]) if (row and row["value"]) else None

    background_tasks.add_task(run_full_local_import, target_dir, job_id, False)
    return {"job_id": job_id, "status": "queued"}


@router.get("/jobs/{job_id}")
def api_job_status(job_id: int):
    with db_session() as conn:
        row = conn.execute("SELECT * FROM sync_jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else {"error": "not_found"}


class SettingsUpdateRequest(BaseModel):
    tushare_token: Optional[str] = None
    tushare_http_url: Optional[str] = None
    datas_dir: Optional[str] = None
    ai_provider_base_url: Optional[str] = None
    ai_api_key: Optional[str] = None
    ai_model: Optional[str] = None
    emergency_halt: Optional[bool] = None
    risk_max_single_pct: Optional[float] = None
    risk_max_total_pct: Optional[float] = None
    risk_max_daily_loss_pct: Optional[float] = None
    risk_allow_st: Optional[bool] = None
    auto_schedule_enabled: Optional[bool] = None
    weekly_zt_share_url: Optional[str] = None
    super_l2_api_key: Optional[str] = None
    super_l2_enabled: Optional[bool] = None


@router.post("/settings")
def api_update_settings(req: SettingsUpdateRequest):
    updates = []
    str_fields = [
        ("tushare_token", req.tushare_token),
        ("tushare_http_url", req.tushare_http_url),
        ("datas_dir", req.datas_dir),
        ("ai_provider_base_url", req.ai_provider_base_url),
        ("ai_api_key", req.ai_api_key),
        ("ai_model", req.ai_model),
        ("weekly_zt_share_url", req.weekly_zt_share_url),
        ("super_l2_api_key", req.super_l2_api_key),
    ]
    for k, v in str_fields:
        if v is not None:
            updates.append((k, v.strip()))
    if req.emergency_halt is not None:
        updates.append(("emergency_halt", "1" if req.emergency_halt else "0"))
    if req.risk_max_single_pct is not None:
        updates.append(("risk_max_single_pct", str(req.risk_max_single_pct)))
    if req.risk_max_total_pct is not None:
        updates.append(("risk_max_total_pct", str(req.risk_max_total_pct)))
    if req.risk_max_daily_loss_pct is not None:
        updates.append(("risk_max_daily_loss_pct", str(req.risk_max_daily_loss_pct)))
    if req.risk_allow_st is not None:
        updates.append(("risk_allow_st", "1" if req.risk_allow_st else "0"))
    if req.auto_schedule_enabled is not None:
        updates.append(("auto_schedule_enabled", "1" if req.auto_schedule_enabled else "0"))
    if req.super_l2_enabled is not None:
        updates.append(("super_l2_enabled", "1" if req.super_l2_enabled else "0"))

    if updates:
        with db_session() as conn:
            conn.executemany(
                """
                INSERT INTO app_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP
                """,
                updates,
            )
    return {"ok": True}


class SuperL2TestRequest(BaseModel):
    super_l2_api_key: Optional[str] = None


@router.post("/super-l2/test")
def api_test_super_l2(req: SuperL2TestRequest):
    from backend.core.feed.super_l2 import get_super_l2_config, test_super_l2_connection

    key = (req.super_l2_api_key or "").strip()
    if not key:
        with db_session() as conn:
            key = get_super_l2_config(conn).get("api_key") or ""
    return test_super_l2_connection(key)


class TushareTestRequest(BaseModel):
    tushare_token: Optional[str] = None
    tushare_http_url: Optional[str] = None


@router.post("/tushare/test")
def api_test_tushare(req: TushareTestRequest):
    with db_session() as conn:
        rows = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
    token = (req.tushare_token if req.tushare_token else rows.get("tushare_token", "")).strip()
    http_url = (req.tushare_http_url if req.tushare_http_url else rows.get("tushare_http_url", DEFAULT_TUSHARE_URL)).strip()
    client = TushareClient(token=token, http_url=http_url)
    return client.test_connection()


def _bg_akshare_sync(job_id: int):
    conn = get_connection()
    try:
        conn.execute("UPDATE sync_jobs SET status='running', progress=10, message='正在拉取 AkShare 名称/指数/官方炸板与跌停池...' WHERE id=?", (job_id,))
        conn.commit()
        res = run_akshare_enrichment(verbose=False)
        conn.execute("UPDATE sync_jobs SET progress=90, message='正在重算市场情绪与官方炸板率...' WHERE id=?", (job_id,))
        conn.commit()
        res["sentiment_days"] = recompute_market_sentiment(conn)
        conn.execute(
            "UPDATE sync_jobs SET status='completed', progress=100, message=?, details_json=?, finished_at=CURRENT_TIMESTAMP WHERE id=?",
            (f"AkShare 补齐完成：炸板 {res.get('broken_rows', 0)} 条，指数 {res.get('index_daily_rows', 0)} 行", json.dumps(res, ensure_ascii=False), job_id),
        )
        conn.commit()
    except Exception as exc:
        conn.execute("UPDATE sync_jobs SET status='failed', message=?, finished_at=CURRENT_TIMESTAMP WHERE id=?", (f"AkShare 同步失败: {exc}", job_id))
        conn.commit()
    finally:
        conn.close()


@router.post("/sync/akshare")
def api_trigger_akshare_sync(background_tasks: BackgroundTasks):
    job_id = _create_job("akshare_enrich", "AkShare 免费补齐任务已启动")
    background_tasks.add_task(_bg_akshare_sync, job_id)
    return {"job_id": job_id, "status": "queued"}


def _bg_tushare_sync(job_id: int, start_ymd: str, end_ymd: str):
    conn = get_connection()
    try:
        rows = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
        token = rows.get("tushare_token", "").strip()
        http_url = rows.get("tushare_http_url", DEFAULT_TUSHARE_URL).strip()
        if not token:
            raise ValueError("未配置 Tushare Token")
        conn.execute("UPDATE sync_jobs SET status='running', progress=5, message='开始 Tushare 官方指数与历史炸板/跌停池同步...' WHERE id=?", (job_id,))
        conn.commit()
        res = run_tushare_backfill(token=token, http_url=http_url, start_ymd=start_ymd, end_ymd=end_ymd)
        conn.execute("UPDATE sync_jobs SET progress=92, message='正在重算全量情绪与官方炸板率...' WHERE id=?", (job_id,))
        conn.commit()
        res["sentiment_days"] = recompute_market_sentiment(conn)
        conn.execute(
            "UPDATE sync_jobs SET status='completed', progress=100, message=?, details_json=?, finished_at=CURRENT_TIMESTAMP WHERE id=?",
            (f"Tushare 同步完成：指数 {res['index_daily_rows']} 行，炸板 {res['broken_rows']} 条，跌停 {res['limit_down_rows']} 条", json.dumps(res, ensure_ascii=False), job_id),
        )
        conn.commit()
    except Exception as exc:
        conn.execute("UPDATE sync_jobs SET status='failed', message=?, finished_at=CURRENT_TIMESTAMP WHERE id=?", (f"Tushare 同步失败: {exc}", job_id))
        conn.commit()
    finally:
        conn.close()


class TushareSyncRequest(BaseModel):
    start_date: str = "20220101"
    end_date: str = "20261211"


@router.post("/sync/tushare")
def api_trigger_tushare_sync(req: TushareSyncRequest, background_tasks: BackgroundTasks):
    job_id = _create_job("tushare_backfill", "Tushare 同步任务已加入队列")
    background_tasks.add_task(_bg_tushare_sync, job_id, req.start_date.replace("-", ""), req.end_date.replace("-", ""))
    return {"job_id": job_id, "status": "queued"}


class KplSyncRequest(BaseModel):
    days: int = 20


@router.post("/sync/kpl")
def api_trigger_kpl_sync(req: KplSyncRequest, background_tasks: BackgroundTasks):
    job_id = _create_job("kpl_backfill", f"开盘啦近 {req.days} 日 5榜与逻辑小作文同步已启动")
    background_tasks.add_task(_run_job_wrapper, job_id, backfill_kpl_recent, days=req.days, verbose=False)
    return {"job_id": job_id, "status": "queued"}


class PipelineDayRequest(BaseModel):
    trade_date: Optional[str] = None


@router.post("/pipeline/main-1535")
def api_trigger_main_pipeline(req: PipelineDayRequest, background_tasks: BackgroundTasks):
    job_id = _create_job("pipeline_1535", "15:35 盘后主归档流水线已启动")
    background_tasks.add_task(_run_job_wrapper, job_id, run_post_market_main_pipeline, target_date=req.trade_date)
    return {"job_id": job_id, "status": "queued"}


@router.post("/pipeline/deep-1800")
def api_trigger_deep_pipeline(req: PipelineDayRequest, background_tasks: BackgroundTasks):
    job_id = _create_job("pipeline_1800", "18:00 盘后深度归档（逻辑/资金/游资/公告）已启动")
    background_tasks.add_task(_run_job_wrapper, job_id, run_post_market_deep_pipeline, target_date=req.trade_date)
    return {"job_id": job_id, "status": "queued"}


@router.post("/pipeline/weekly-meta")
def api_trigger_weekly_meta(background_tasks: BackgroundTasks):
    job_id = _create_job("weekly_meta", "每周元数据（简称/121游资/可转债）同步已启动")
    background_tasks.add_task(_run_job_wrapper, job_id, run_weekly_meta_sync)
    return {"job_id": job_id, "status": "queued"}


class CalibrationRequest(BaseModel):
    start_date: str = "2026-10-21"
    end_date: str = "2026-12-11"


@router.post("/pipeline/calibrate")
def api_trigger_calibration(req: CalibrationRequest, background_tasks: BackgroundTasks):
    job_id = _create_job("official_calibration", f"官方日K与复权因子校准 ({req.start_date}~{req.end_date}) 已启动")
    background_tasks.add_task(_run_job_wrapper, job_id, run_official_calibration, start_date=req.start_date, end_date=req.end_date)
    return {"job_id": job_id, "status": "queued"}


@router.get("/scheduler/status")
def api_scheduler_status():
    return auto_scheduler.get_status()


def _bg_archive_minutes(trade_date: Optional[str] = None, progress_cb=None):
    conn = get_connection()
    try:
        d = trade_date
        if not d:
            r = conn.execute("SELECT MAX(trade_date) FROM market_daily_stats").fetchone()
            d = r[0] if (r and r[0]) else ""
        return archive_daily_minutes_free(conn, d, max_stocks=100, progress_cb=progress_cb)
    finally:
        conn.close()


@router.post("/pipeline/archive-minutes")
def api_trigger_archive_minutes(req: PipelineDayRequest, background_tasks: BackgroundTasks):
    job_id = _create_job("archive_minutes", "免费 1min 核心股池分时落盘任务已启动")
    background_tasks.add_task(_run_job_wrapper, job_id, _bg_archive_minutes, trade_date=req.trade_date)
    return {"job_id": job_id, "status": "queued"}


@router.post("/pipeline/fast-today")
def api_fast_sync_today(req: PipelineDayRequest):
    """Instant (<3s) synchronous Eastmoney archive of today's official ZT/ZB/DT pools + indices + LHB."""
    import datetime
    from backend.core.automation import run_post_market_automations
    from backend.core.live_market import sync_today_fast_from_eastmoney

    with db_session() as conn:
        d = req.trade_date or datetime.date.today().isoformat()
        res = sync_today_fast_from_eastmoney(conn, d)
    try:
        run_post_market_automations(trade_date=d, backfill_recent_days=1)
    except Exception:
        pass
    return {"ok": True, "trade_date": d, **res}


class WeeklyZtShareRequest(BaseModel):
    share_url: Optional[str] = None
    force: bool = False


@router.post("/pipeline/weekly-zt-share")
def api_trigger_weekly_zt_share(req: WeeklyZtShareRequest, background_tasks: BackgroundTasks):
    job_id = _create_job("weekly_zt_share", "周度涨停库 (xEvUltk-) 拉取校准任务已启动")
    background_tasks.add_task(
        _run_job_wrapper,
        job_id,
        sync_weekly_zt_share,
        share_url=req.share_url,
        force=req.force,
        recompute_sentiment=True,
    )
    return {"job_id": job_id, "status": "queued"}
