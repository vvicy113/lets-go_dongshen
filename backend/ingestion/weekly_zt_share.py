"""
Weekly Limit-Up Excel Share Syncer (`http://39.98.238.239:8080/share/xEvUltk-`)
+ Weekday Multi-Tier Fallback Engine (Tushare Official -> AkShare EM).

Design:
  1. Weekly Sunday Task (权威校准源):
     - Queries FileBrowser public share API (`/api/public/share/{hash}`) to inspect
       file list, size, and `modified` timestamp without downloading unnecessarily.
     - Downloads updated `涨停数据*.xls` into `storage/downloads/weekly_zt/` (never touches
       read-only `/Users/hahaha/Desktop/datas`).
     - Upserts all rows cleanly into `limit_up_records`, `limit_up_themes`, and `stock_basic`
       using the exact same 21-column schema as `local_datas.py`, while PRESERVING any
       KPL enrichment (`kpl_status`, `kpl_theme`, `is_natural_zt`, `lu_limit_order`, `free_float`).
     - Recomputes `market_daily_stats` sentiment automatically.
  2. Weekday Fallback (周一~周六，周度包未更新时):
     - Tier 1 (Primary): Tushare `limit_list_d(U)` + `limit_list_ths(涨停池)` + `kpl_list(5榜)`
       + `stk_auction_o` + `moneyflow_dc` -> fuses ~95% of all fields immediately after close.
     - Tier 2 (Free Backup if Tushare unavailable): AkShare `stock_zt_pool_em` (东财免费涨停池).
     - Come Sunday, the authoritative `.xls` seamlessly overwrites weekday fallback rows with
       exact `人气排名`, `股性评分`, `主力资金流向`, `所属概念`, `竞价金额`.
"""
import datetime
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import pandas as pd
import requests

from backend.config import STORAGE_DIR, ensure_dirs
from backend.core.pinyin import to_pinyin_initials
from backend.core.sentiment import recompute_market_sentiment
from backend.core.stock_utils import (
    classify_seal_style,
    extract_concept_themes,
    extract_reason_themes,
    normalize_ts_code,
    parse_board_info,
)
from backend.db.sqlite import get_connection, init_db
from backend.ingestion.akshare_sync import KNOWN_CODE_RENAMES
from backend.ingestion.local_datas import _fmt_date, _safe_float, _safe_int, _safe_str

DEFAULT_WEEKLY_ZT_SHARE_URL = "http://39.98.238.239:8080/share/xEvUltk-"
WEEKLY_DOWNLOAD_DIR = STORAGE_DIR / "downloads" / "weekly_zt"


def _parse_filebrowser_share(share_url: str) -> Tuple[str, str]:
    """Convert `http://host:port/share/<hash>` into `(origin, share_hash)`."""
    parsed = urlparse(share_url.strip().rstrip("/"))
    origin = f"{parsed.scheme}://{parsed.netloc}"
    parts = [p for p in parsed.path.split("/") if p]
    if "share" in parts:
        idx = parts.index("share")
        if idx + 1 < len(parts):
            return origin, parts[idx + 1]
    if parts:
        return origin, parts[-1]
    raise ValueError(f"无法从链接解析 FileBrowser 分享标识: {share_url}")


def check_remote_share_meta(share_url: str = DEFAULT_WEEKLY_ZT_SHARE_URL, timeout: int = 12) -> Dict[str, Any]:
    """Query FileBrowser public share JSON metadata without downloading the file."""
    origin, shash = _parse_filebrowser_share(share_url)
    api_url = f"{origin}/api/public/share/{shash}"
    resp = requests.get(api_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    items = [
        it
        for it in (data.get("items") or [])
        if not it.get("isDir") and str(it.get("name", "")).lower().endswith((".xls", ".xlsx"))
    ]
    items.sort(key=lambda x: str(x.get("modified") or ""), reverse=True)
    return {
        "origin": origin,
        "hash": shash,
        "api_url": api_url,
        "files": items,
        "latest": items[0] if items else None,
    }


def import_zt_excel_file(
    conn: sqlite3.Connection,
    xls_path: Path,
    source_tag: str = "weekly_share_xls",
    min_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Import a 21-column `涨停数据*.xls` into `limit_up_records`, `limit_up_themes`, `stock_basic`.
    Preserves existing KPL enrichment columns (`kpl_status`, `kpl_theme`, `is_natural_zt`, etc.).
    """
    df = pd.read_excel(xls_path)
    zt_rows = []
    theme_rows = []
    latest_stock_meta: Dict[str, Tuple[str, dict]] = {}
    dates_seen = set()

    for row in df.to_dict(orient="records"):
        trade_date = _fmt_date(row.get("日期"))
        raw_code = _safe_str(row.get("股票代码"))
        if not trade_date or not raw_code:
            continue
        if min_date and trade_date < min_date:
            continue

        ts_code = normalize_ts_code(raw_code)
        ts_code = KNOWN_CODE_RENAMES.get(ts_code, ts_code)
        name = _safe_str(row.get("股票简称"))
        exchange, board_type, is_st = parse_board_info(ts_code, name)
        lianban_days = max(1, _safe_int(row.get("连续涨停天数"), 1))
        popularity_rank = _safe_float(row.get("人气排名"))
        pop_int = int(popularity_rank) if popularity_rank is not None else None
        industry = _safe_str(row.get("所属行业"))
        reason = _safe_str(row.get("涨停原因"))
        first_seal = _safe_str(row.get("首次涨停时间"))
        last_seal = _safe_str(row.get("最终涨停时间"))
        open_times = _safe_int(row.get("涨停开板次数"), 0)
        seal_amount = _safe_float(row.get("封单额（万元）"))
        main_net_flow = _safe_float(row.get("主力资金流向（万元）"))
        close_price = _safe_float(row.get("收盘价不复权"))
        pct_chg = _safe_float(row.get("收盘涨跌幅"))
        turnover_amount = _safe_float(row.get("成交额（万元）"))
        turnover_rate = _safe_float(row.get("换手率"))
        circ_mv = _safe_float(row.get("流通市值（亿）"))
        auction_pct = _safe_float(row.get("竞价涨幅"))
        auction_amount = _safe_float(row.get("竞价金额（万元）"))
        activity_score = _safe_float(row.get("股性评分"))
        concepts = _safe_str(row.get("所属概念"))
        seal_style = classify_seal_style(first_seal, open_times, auction_pct, pct_chg)

        dates_seen.add(trade_date)
        zt_rows.append(
            (
                trade_date,
                ts_code,
                name,
                lianban_days,
                pop_int,
                industry,
                reason,
                first_seal,
                last_seal,
                open_times,
                seal_amount,
                main_net_flow,
                close_price,
                pct_chg,
                turnover_amount,
                turnover_rate,
                circ_mv,
                auction_pct,
                auction_amount,
                activity_score,
                concepts,
                board_type,
                seal_style,
                1 if is_st else 0,
                source_tag,
            )
        )

        for t in extract_reason_themes(reason):
            theme_rows.append((trade_date, t, ts_code, "reason", lianban_days))
        if industry:
            theme_rows.append((trade_date, industry, ts_code, "industry", lianban_days))
        for c in extract_concept_themes(concepts):
            theme_rows.append((trade_date, c, ts_code, "concept", lianban_days))

        prev_meta = latest_stock_meta.get(ts_code)
        if prev_meta is None or trade_date >= prev_meta[0]:
            latest_stock_meta[ts_code] = (
                trade_date,
                {
                    "ts_code": ts_code,
                    "symbol": ts_code.split(".")[0],
                    "name": name,
                    "pinyin": to_pinyin_initials(name),
                    "exchange": exchange,
                    "board": board_type,
                    "industry": industry,
                    "concepts": concepts,
                    "circ_mv": circ_mv,
                    "activity_score": activity_score,
                    "is_st": 1 if is_st else 0,
                },
            )

    if zt_rows:
        conn.executemany(
            """
            INSERT INTO limit_up_records (
                trade_date, ts_code, name, lianban_days, popularity_rank,
                industry, reason, first_seal_time, last_seal_time, open_times,
                seal_amount, main_net_flow, close_price, pct_chg,
                turnover_amount, turnover_rate, circ_mv, auction_pct,
                auction_amount, activity_score, concepts,
                board_type, seal_style, is_st, source
            ) VALUES (
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?
            )
            ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                name=excluded.name,
                lianban_days=excluded.lianban_days,
                popularity_rank=COALESCE(excluded.popularity_rank, limit_up_records.popularity_rank),
                industry=CASE WHEN excluded.industry != '' THEN excluded.industry ELSE limit_up_records.industry END,
                reason=CASE WHEN excluded.reason != '' THEN excluded.reason ELSE limit_up_records.reason END,
                first_seal_time=CASE WHEN excluded.first_seal_time != '' THEN excluded.first_seal_time ELSE limit_up_records.first_seal_time END,
                last_seal_time=CASE WHEN excluded.last_seal_time != '' THEN excluded.last_seal_time ELSE limit_up_records.last_seal_time END,
                open_times=excluded.open_times,
                seal_amount=COALESCE(excluded.seal_amount, limit_up_records.seal_amount),
                main_net_flow=COALESCE(excluded.main_net_flow, limit_up_records.main_net_flow),
                close_price=COALESCE(excluded.close_price, limit_up_records.close_price),
                pct_chg=COALESCE(excluded.pct_chg, limit_up_records.pct_chg),
                turnover_amount=COALESCE(excluded.turnover_amount, limit_up_records.turnover_amount),
                turnover_rate=COALESCE(excluded.turnover_rate, limit_up_records.turnover_rate),
                circ_mv=COALESCE(excluded.circ_mv, limit_up_records.circ_mv),
                auction_pct=COALESCE(excluded.auction_pct, limit_up_records.auction_pct),
                auction_amount=COALESCE(excluded.auction_amount, limit_up_records.auction_amount),
                activity_score=COALESCE(excluded.activity_score, limit_up_records.activity_score),
                concepts=CASE WHEN excluded.concepts != '' THEN excluded.concepts ELSE limit_up_records.concepts END,
                board_type=excluded.board_type,
                seal_style=excluded.seal_style,
                is_st=excluded.is_st,
                source=excluded.source
            """,
            zt_rows,
        )

    if theme_rows:
        conn.executemany(
            """
            INSERT OR IGNORE INTO limit_up_themes (trade_date, theme_name, ts_code, theme_level, lianban_days)
            VALUES (?, ?, ?, ?, ?)
            """,
            theme_rows,
        )

    if latest_stock_meta:
        sb_rows = [
            (
                m["ts_code"],
                m["symbol"],
                m["name"],
                m["pinyin"],
                m["exchange"],
                m["board"],
                m["industry"],
                m["concepts"],
                m["circ_mv"],
                m["activity_score"],
                m["is_st"],
            )
            for _, m in latest_stock_meta.values()
        ]
        conn.executemany(
            """
            INSERT INTO stock_basic (
                ts_code, symbol, name, pinyin, exchange, board, industry, concepts, circ_mv, activity_score, is_st
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ts_code) DO UPDATE SET
                name=CASE WHEN excluded.name != '' THEN excluded.name ELSE stock_basic.name END,
                pinyin=CASE WHEN excluded.pinyin != '' THEN excluded.pinyin ELSE stock_basic.pinyin END,
                industry=CASE WHEN excluded.industry != '' THEN excluded.industry ELSE stock_basic.industry END,
                concepts=CASE WHEN excluded.concepts != '' THEN excluded.concepts ELSE stock_basic.concepts END,
                circ_mv=COALESCE(excluded.circ_mv, stock_basic.circ_mv),
                activity_score=COALESCE(excluded.activity_score, stock_basic.activity_score),
                is_st=excluded.is_st,
                updated_at=CURRENT_TIMESTAMP
            """,
            sb_rows,
        )

    conn.commit()
    sorted_dates = sorted(dates_seen)
    return {
        "rows_upserted": len(zt_rows),
        "themes_indexed": len(theme_rows),
        "stocks_updated": len(latest_stock_meta),
        "min_date": sorted_dates[0] if sorted_dates else None,
        "max_date": sorted_dates[-1] if sorted_dates else None,
        "days_covered": len(sorted_dates),
    }


def sync_weekly_zt_share(
    share_url: Optional[str] = None,
    force: bool = False,
    recompute_sentiment: bool = True,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Dict[str, Any]:
    """
    Download & upsert the weekly limit-up Excel from the configured FileBrowser share URL.
    Automatically skips download when remote `modified` + `size` matches the last synced version
    unless `force=True`.
    """
    init_db()
    ensure_dirs()
    WEEKLY_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    conn = get_connection()
    try:
        cfg = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
        url = (share_url or cfg.get("weekly_zt_share_url") or DEFAULT_WEEKLY_ZT_SHARE_URL).strip()
        last_sig = cfg.get("weekly_zt_last_sig", "").strip()

        if progress_cb:
            progress_cb(10, f"检查远端周度涨停分享目录 ({url})...")
        meta = check_remote_share_meta(url)
        latest = meta.get("latest")
        if not latest:
            return {"ok": False, "skipped": False, "message": "远端分享目录未找到 .xls/.xlsx 涨停文件"}

        fname = str(latest["name"])
        remote_sig = f"{fname}|{latest.get('modified','')}|{latest.get('size',0)}"
        if not force and remote_sig == last_sig:
            if progress_cb:
                progress_cb(100, f"远端文件 {fname} 未更新（已同步过 {latest.get('modified','')[:16]}）")
            return {
                "ok": True,
                "skipped": True,
                "file": fname,
                "modified": latest.get("modified", ""),
                "message": "远端文件与上次同步一致，无需重复导入",
                "elapsed_seconds": round(time.time() - t0, 2),
            }

        dl_url = f"{meta['origin']}/api/public/dl/{meta['hash']}/{quote(fname)}"
        if progress_cb:
            progress_cb(25, f"正在下载 {fname} ({round(int(latest.get('size', 0)) / 1048576, 2)} MB)...")
        resp = requests.get(dl_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
        resp.raise_for_status()

        local_file = WEEKLY_DOWNLOAD_DIR / fname
        local_file.write_bytes(resp.content)

        if progress_cb:
            progress_cb(55, f"正在解析并增量校准入库 {fname}（保留开盘啦字段）...")
        # Full-file upsert is fast (~2s for 18k rows) and ensures any historical revisions are calibrated too
        imp_res = import_zt_excel_file(conn, local_file, source_tag="weekly_share_xls")

        # Save signature so subsequent checks skip until Sunday's next update
        conn.executemany(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP
            """,
            [
                ("weekly_zt_last_sig", remote_sig),
                ("weekly_zt_last_sync_at", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            ],
        )
        conn.commit()

        sent_days = 0
        if recompute_sentiment:
            if progress_cb:
                progress_cb(82, "正在重算全市场情绪周期与自然换手指标...")
            sent_days = recompute_market_sentiment(conn)

        elapsed = round(time.time() - t0, 2)
        out = {
            "ok": True,
            "skipped": False,
            "file": fname,
            "modified": latest.get("modified", ""),
            "saved_path": str(local_file),
            **imp_res,
            "sentiment_days": sent_days,
            "elapsed_seconds": elapsed,
        }
        if progress_cb:
            progress_cb(
                100,
                f"周度涨停库同步完成：{fname}（{imp_res['rows_upserted']}条，截至 {imp_res['max_date']}，耗时{elapsed}s）",
            )
        return out
    finally:
        conn.close()


def sync_weekday_limit_up_fallback_akshare(conn: sqlite3.Connection, trade_date_iso: str) -> Dict[str, Any]:
    """
    Free Tier-2 fallback when BOTH weekly share xls AND Tushare are unavailable:
    Pulls Eastmoney official daily limit-up pool via `ak.stock_zt_pool_em`.
    """
    import akshare as ak

    ymd = trade_date_iso.replace("-", "")
    df = ak.stock_zt_pool_em(date=ymd)
    if df is None or df.empty:
        return {"ok": False, "rows": 0, "source": "akshare_em"}

    zt_rows = []
    theme_rows = []
    for row in df.to_dict(orient="records"):
        code_raw = _safe_str(row.get("代码"))
        name = _safe_str(row.get("名称"))
        if not code_raw:
            continue
        ts_code = KNOWN_CODE_RENAMES.get(normalize_ts_code(code_raw), normalize_ts_code(code_raw))
        _, board_type, is_st = parse_board_info(ts_code, name)
        lb = max(1, _safe_int(row.get("连板数"), 1))
        industry = _safe_str(row.get("所属行业"))
        first_t = _safe_str(row.get("首次封板时间"))
        last_t = _safe_str(row.get("最后封板时间"))
        if len(first_t) == 6 and first_t.isdigit():
            first_t = f"{first_t[:2]}:{first_t[2:4]}:{first_t[4:6]}"
        if len(last_t) == 6 and last_t.isdigit():
            last_t = f"{last_t[:2]}:{last_t[2:4]}:{last_t[4:6]}"
        open_times = _safe_int(row.get("炸板次数"), 0)
        seal_amt = _safe_float(row.get("封板资金"))
        close_p = _safe_float(row.get("最新价"))
        pct_chg = _safe_float(row.get("涨跌幅"))
        amt = _safe_float(row.get("成交额"))
        turnover = _safe_float(row.get("换手率"))
        circ_mv = _safe_float(row.get("流通市值"))
        seal_style = classify_seal_style(first_t, open_times, None, pct_chg)

        zt_rows.append(
            (
                trade_date_iso,
                ts_code,
                name,
                lb,
                None,
                industry,
                industry,
                f"{trade_date_iso} {first_t}" if first_t else "",
                f"{trade_date_iso} {last_t}" if last_t else "",
                open_times,
                round(seal_amt / 1e4, 2) if seal_amt is not None else None,
                None,
                close_p,
                round(pct_chg, 2) if pct_chg is not None else None,
                round(amt / 1e4, 2) if amt is not None else None,
                round(turnover, 2) if turnover is not None else None,
                round(circ_mv / 1e8, 2) if circ_mv is not None else None,
                None,
                None,
                None,
                "",
                board_type,
                seal_style,
                1 if is_st else 0,
                "akshare_em_fallback",
            )
        )
        if industry:
            theme_rows.append((trade_date_iso, industry, ts_code, "industry", lb))

    if zt_rows:
        conn.executemany(
            """
            INSERT OR IGNORE INTO limit_up_records (
                trade_date, ts_code, name, lianban_days, popularity_rank,
                industry, reason, first_seal_time, last_seal_time, open_times,
                seal_amount, main_net_flow, close_price, pct_chg,
                turnover_amount, turnover_rate, circ_mv, auction_pct,
                auction_amount, activity_score, concepts,
                board_type, seal_style, is_st, source
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            zt_rows,
        )
    if theme_rows:
        conn.executemany(
            "INSERT OR IGNORE INTO limit_up_themes (trade_date, theme_name, ts_code, theme_level, lianban_days) VALUES (?, ?, ?, ?, ?)",
            theme_rows,
        )
    conn.commit()
    return {"ok": True, "rows": len(zt_rows), "source": "akshare_em_fallback"}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="AlphaReview Weekly Limit-Up Share Syncer")
    parser.add_argument("--url", default=None, help="Override FileBrowser share URL")
    parser.add_argument("--force", action="store_true", help="Force re-download and re-import")
    parser.add_argument("--no-sentiment", action="store_true", help="Skip sentiment recompute")
    args = parser.parse_args()
    res = sync_weekly_zt_share(
        share_url=args.url,
        force=args.force,
        recompute_sentiment=not args.no_sentiment,
        progress_cb=lambda pct, msg: print(f"[{pct:3d}%] {msg}", flush=True),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
