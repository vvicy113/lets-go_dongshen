"""
Read-only importer for /Users/hahaha/Desktop/datas:
1. 交易日历.csv -> trade_calendar
2. 涨停数据/*.xls (2020-2026) -> limit_up_records + limit_up_themes + stock_basic
3. 2022-2025 *_day.zip & 2026/日k.7z -> daily_bars (auto-normalizing volume to lots) + stock_basic
4. Triggers daily market sentiment precomputation.
"""
import csv
import glob
import io
import json
import os
import shutil
import sqlite3
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import pandas as pd

from backend.config import DEFAULT_DATAS_DIR, SEVEN_ZIP_BIN, STORAGE_DIR
from backend.core.pinyin import to_pinyin_initials
from backend.core.sentiment import recompute_market_sentiment
from backend.core.stock_utils import (
    classify_seal_style,
    extract_concept_themes,
    extract_reason_themes,
    normalize_ts_code,
    normalize_volume_to_lots,
    parse_board_info,
)
from backend.db.sqlite import get_connection, init_db


def _fmt_date(val: object) -> str:
    s = str(val).strip()
    if not s or s.lower() == "nan":
        return ""
    if " " in s:
        s = s.split(" ")[0]
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s[:10]


def _safe_float(val: object) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        if pd.isna(val):
            return None
        return float(val)
    s = str(val).strip()
    if not s or s.lower() in ("nan", "none", "--", ""):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _safe_int(val: object, default: int = 0) -> int:
    f = _safe_float(val)
    return int(round(f)) if f is not None else default


def _safe_str(val: object) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and pd.isna(val):
        return ""
    s = str(val).strip()
    return "" if s.lower() == "nan" else s


def import_trade_calendar(conn: sqlite3.Connection, datas_dir: Path) -> int:
    cal_path = datas_dir / "交易日历.csv"
    if not cal_path.exists():
        return 0
    rows = []
    with open(cal_path, "r", encoding="utf-8-sig", errors="replace") as f:
        reader = csv.DictReader(f)
        for r in reader:
            cal_date = _fmt_date(r.get("cal_date", ""))
            if not cal_date:
                continue
            is_open = _safe_int(r.get("is_open", 0), 0)
            pretrade = _fmt_date(r.get("pretrade_date", ""))
            rows.append((cal_date, is_open, pretrade))
    conn.executemany(
        """
        INSERT INTO trade_calendar (cal_date, is_open, pretrade_date)
        VALUES (?, ?, ?)
        ON CONFLICT(cal_date) DO UPDATE SET
            is_open=excluded.is_open,
            pretrade_date=excluded.pretrade_date
        """,
        rows,
    )
    conn.commit()
    return len(rows)


def import_limit_up_files(
    conn: sqlite3.Connection,
    datas_dir: Path,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Tuple[int, int]:
    zt_dir = datas_dir / "涨停数据"
    if not zt_dir.exists():
        return 0, 0

    files = sorted(glob.glob(str(zt_dir / "*.xls*")))
    total_records = 0
    total_themes = 0
    latest_stock_meta: Dict[str, Tuple[str, dict]] = {}

    for idx, fpath in enumerate(files):
        fname = os.path.basename(fpath)
        if progress_cb:
            pct = 5 + int((idx / max(len(files), 1)) * 20)
            progress_cb(pct, f"导入涨停数据: {fname} ({idx + 1}/{len(files)})")

        df = pd.read_excel(fpath)
        zt_rows = []
        theme_rows = []

        for row in df.to_dict(orient="records"):
            trade_date = _fmt_date(row.get("日期"))
            raw_code = _safe_str(row.get("股票代码"))
            if not trade_date or not raw_code:
                continue

            ts_code = normalize_ts_code(raw_code)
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
                    "local_xls",
                )
            )

            # Extract theme index rows (non-ST and ST both indexed; queries filter ST as needed)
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
                popularity_rank=excluded.popularity_rank,
                industry=excluded.industry,
                reason=excluded.reason,
                first_seal_time=excluded.first_seal_time,
                last_seal_time=excluded.last_seal_time,
                open_times=excluded.open_times,
                seal_amount=excluded.seal_amount,
                main_net_flow=excluded.main_net_flow,
                close_price=excluded.close_price,
                pct_chg=excluded.pct_chg,
                turnover_amount=excluded.turnover_amount,
                turnover_rate=excluded.turnover_rate,
                circ_mv=excluded.circ_mv,
                auction_pct=excluded.auction_pct,
                auction_amount=excluded.auction_amount,
                activity_score=excluded.activity_score,
                concepts=excluded.concepts,
                board_type=excluded.board_type,
                seal_style=excluded.seal_style,
                is_st=excluded.is_st
            """,
            zt_rows,
        )

        conn.executemany(
            """
            INSERT OR REPLACE INTO limit_up_themes (
                trade_date, theme_name, ts_code, theme_level, lianban_days
            ) VALUES (?, ?, ?, ?, ?)
            """,
            theme_rows,
        )
        conn.commit()
        total_records += len(zt_rows)
        total_themes += len(theme_rows)

    # Upsert stock_basic from latest limit-up metadata
    stock_rows = [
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
            ts_code, symbol, name, pinyin, exchange, board,
            industry, concepts, circ_mv, activity_score, is_st
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ts_code) DO UPDATE SET
            name=CASE WHEN excluded.name != '' THEN excluded.name ELSE stock_basic.name END,
            pinyin=CASE WHEN excluded.pinyin != '' THEN excluded.pinyin ELSE stock_basic.pinyin END,
            exchange=excluded.exchange,
            board=excluded.board,
            industry=CASE WHEN excluded.industry != '' THEN excluded.industry ELSE stock_basic.industry END,
            concepts=CASE WHEN excluded.concepts != '' THEN excluded.concepts ELSE stock_basic.concepts END,
            circ_mv=COALESCE(excluded.circ_mv, stock_basic.circ_mv),
            activity_score=COALESCE(excluded.activity_score, stock_basic.activity_score),
            is_st=excluded.is_st,
            updated_at=CURRENT_TIMESTAMP
        """,
        stock_rows,
    )
    conn.commit()
    return total_records, total_themes


def _parse_daily_csv_stream(text_stream: io.TextIOBase, filename_hint: str) -> Tuple[str, List[tuple]]:
    reader = csv.reader(text_stream)
    header = next(reader, None)
    if not header:
        return "", []
    # Columns: 股票代码,日期,开盘价,最高价,最低价,收盘价,昨收价,涨跌额,涨跌幅,成交量,成交额,...
    ts_code = ""
    rows: List[tuple] = []
    for r in reader:
        if len(r) < 11:
            continue
        if not ts_code:
            ts_code = normalize_ts_code(r[0], filename_hint)
        trade_date = r[1].strip()[:10]
        if not trade_date:
            continue
        try:
            o = float(r[2])
            h = float(r[3])
            l = float(r[4])
            c = float(r[5])
            pre_c = float(r[6]) if r[6] else 0.0
            pct = float(r[8]) if r[8] else 0.0
            vol_raw = float(r[9]) if r[9] else 0.0
            amt = float(r[10]) if r[10] else 0.0
        except ValueError:
            continue
        vol_lots = normalize_volume_to_lots(vol_raw, amt, c)
        rows.append((ts_code, trade_date, o, h, l, c, pre_c, pct, vol_lots, amt, None, "local"))
    return ts_code, rows


def _flush_daily_batch(conn: sqlite3.Connection, batch: List[tuple]) -> None:
    if not batch:
        return
    conn.executemany(
        """
        INSERT INTO daily_bars (
            ts_code, trade_date, open, high, low, close, pre_close,
            pct_chg, vol, amount, adj_factor, source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ts_code, trade_date) DO UPDATE SET
            open=excluded.open,
            high=excluded.high,
            low=excluded.low,
            close=excluded.close,
            pre_close=excluded.pre_close,
            pct_chg=excluded.pct_chg,
            vol=excluded.vol,
            amount=excluded.amount,
            source=excluded.source
        """,
        batch,
    )


def import_daily_archives(
    conn: sqlite3.Connection,
    datas_dir: Path,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> int:
    """Import 2022-2025 *_day.zip and 2026/日k.7z into daily_bars."""
    # Drop secondary index during bulk load for massive speedup, then recreate
    conn.execute("DROP INDEX IF EXISTS idx_daily_bars_date;")
    conn.execute("PRAGMA synchronous=OFF;")

    seen_codes = set()
    batch: List[tuple] = []
    total_rows = 0
    BATCH_SIZE = 50000

    # 1. ZIP archives (2022-2025)
    zip_paths = sorted(glob.glob(str(datas_dir / "*" / "*_day.zip")))
    seven_z_paths = sorted(glob.glob(str(datas_dir / "*" / "日k.7z")))
    total_archives = len(zip_paths) + len(seven_z_paths)
    archive_idx = 0

    for zp in zip_paths:
        archive_idx += 1
        zname = os.path.basename(zp)
        if progress_cb:
            pct = 26 + int(((archive_idx - 1) / max(total_archives, 1)) * 45)
            progress_cb(pct, f"导入历史日K归档: {zname} ({archive_idx}/{total_archives})")

        with zipfile.ZipFile(zp, "r") as zf:
            csv_names = [n for n in zf.namelist() if n.endswith(".csv") and not n.startswith("__MACOSX")]
            for cname in csv_names:
                with zf.open(cname) as raw_f:
                    text_f = io.TextIOWrapper(raw_f, encoding="utf-8-sig", errors="replace", newline="")
                    ts_code, rows = _parse_daily_csv_stream(text_f, os.path.basename(cname))
                if ts_code:
                    seen_codes.add(ts_code)
                if rows:
                    batch.extend(rows)
                    total_rows += len(rows)
                    if len(batch) >= BATCH_SIZE:
                        _flush_daily_batch(conn, batch)
                        batch.clear()
        _flush_daily_batch(conn, batch)
        batch.clear()
        conn.commit()

    # 2. 7z archives (e.g. 2026/日k.7z) via temp extraction inside project storage
    for p7 in seven_z_paths:
        archive_idx += 1
        label = f"{Path(p7).parent.name}/{os.path.basename(p7)}"
        if progress_cb:
            pct = 26 + int(((archive_idx - 1) / max(total_archives, 1)) * 45)
            progress_cb(pct, f"解压并导入日K归档: {label} ({archive_idx}/{total_archives})")

        tmp_dir = STORAGE_DIR / "_tmp_7z_daily"
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir)
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(
                [SEVEN_ZIP_BIN, "x", "-y", f"-o{tmp_dir}", p7],
                check=True,
                capture_output=True,
            )
            for root, _, files in os.walk(tmp_dir):
                for fn in files:
                    if not fn.endswith(".csv") or fn.startswith("._"):
                        continue
                    fp = os.path.join(root, fn)
                    with open(fp, "r", encoding="utf-8-sig", errors="replace", newline="") as text_f:
                        ts_code, rows = _parse_daily_csv_stream(text_f, fn)
                    if ts_code:
                        seen_codes.add(ts_code)
                    if rows:
                        batch.extend(rows)
                        total_rows += len(rows)
                        if len(batch) >= BATCH_SIZE:
                            _flush_daily_batch(conn, batch)
                            batch.clear()
            _flush_daily_batch(conn, batch)
            batch.clear()
            conn.commit()
        finally:
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir, ignore_errors=True)

    # Ensure every stock seen in daily_bars exists in stock_basic
    extra_stocks = []
    for ts_code in seen_codes:
        symbol = ts_code.split(".")[0]
        exchange, board, _ = parse_board_info(ts_code, "")
        extra_stocks.append((ts_code, symbol, "", "", exchange, board))
    conn.executemany(
        """
        INSERT OR IGNORE INTO stock_basic (ts_code, symbol, name, pinyin, exchange, board)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        extra_stocks,
    )
    conn.commit()

    if progress_cb:
        progress_cb(72, "正在重建日K日期索引...")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_daily_bars_date ON daily_bars(trade_date);")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.commit()
    return total_rows


def import_daily_from_60min_folders(
    conn: sqlite3.Connection,
    datas_dir: Path,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Tuple[int, int]:
    """
    Aggregate daily OHLCV bars from unpacked `2026/每日数据/YYYYMMDD/60min/*.csv` folders
    for trading dates missing from yearly `*_day.zip` / `日k.7z` archives (e.g. 2026-10-21 ~ 2026-12-11).
    Chains `pre_close` from the previous trading day's `close` and cross-checks ex-dividend days
    against `limit_up_records`.
    """
    daily_folders: List[Tuple[str, Path]] = []
    for base in sorted(glob.glob(str(datas_dir / "*" / "每日数据"))):
        base_p = Path(base)
        if not base_p.is_dir():
            continue
        for entry in sorted(base_p.iterdir()):
            if entry.is_dir() and len(entry.name) == 8 and entry.name.isdigit():
                p60 = entry / "60min"
                if p60.is_dir():
                    iso_d = f"{entry.name[:4]}-{entry.name[4:6]}-{entry.name[6:8]}"
                    daily_folders.append((iso_d, p60))

    if not daily_folders:
        return 0, 0

    # Only synthesize dates that do NOT already have full `source='local'` daily_bars
    existing_full = {
        r[0]
        for r in conn.execute(
            "SELECT trade_date FROM daily_bars WHERE source IN ('local', 'tushare') GROUP BY trade_date HAVING COUNT(*) > 3000"
        )
    }
    target_folders = [(d, p) for d, p in daily_folders if d not in existing_full]
    if not target_folders:
        return 0, 0

    first_target_date = target_folders[0][0]
    # Seed latest known close per stock prior to first_target_date
    last_close_map: Dict[str, float] = {}
    for r in conn.execute(
        """
        SELECT d.ts_code, d.close
        FROM daily_bars d
        JOIN (
            SELECT ts_code, MAX(trade_date) AS mx
            FROM daily_bars
            WHERE trade_date < ?
            GROUP BY ts_code
        ) latest ON d.ts_code = latest.ts_code AND d.trade_date = latest.mx
        """,
        (first_target_date,),
    ):
        last_close_map[r[0]] = r[1]

    # Load limit_up pct_chg reference for target dates to detect rare ex-dividend pre_close jumps
    zt_pct_map: Dict[Tuple[str, str], float] = {}
    for r in conn.execute(
        "SELECT trade_date, ts_code, pct_chg FROM limit_up_records WHERE trade_date >= ? AND pct_chg IS NOT NULL",
        (first_target_date,),
    ):
        zt_pct_map[(r[0], r[1])] = r[2]

    total_rows = 0
    seen_codes = set()

    for idx, (trade_date, p60) in enumerate(target_folders):
        if progress_cb:
            pct = 66 + int((idx / max(len(target_folders), 1)) * 8)
            progress_cb(pct, f"从60min合成最新日K: {trade_date} ({idx + 1}/{len(target_folders)})")

        batch: List[tuple] = []
        for entry in os.scandir(p60):
            if not entry.name.endswith(".csv") or entry.name.startswith("._"):
                continue
            ts_code = normalize_ts_code(entry.name[:-4], entry.name)
            try:
                with open(entry.path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
                    reader = csv.reader(f)
                    header = next(reader, None)
                    if not header:
                        continue
                    o = None
                    h = -1e18
                    l = 1e18
                    c = None
                    vol_sum = 0.0
                    amt_sum = 0.0
                    for r in reader:
                        if len(r) < 8:
                            continue
                        bo = float(r[2])
                        bh = float(r[3])
                        bl = float(r[4])
                        bc = float(r[5])
                        bv = float(r[6]) if r[6] else 0.0
                        ba = float(r[7]) if r[7] else 0.0
                        if o is None:
                            o = bo
                        if bh > h:
                            h = bh
                        if bl < l:
                            l = bl
                        c = bc
                        vol_sum += bv
                        amt_sum += ba
            except Exception:
                continue

            if o is None or c is None or c <= 0:
                continue

            pre_c = last_close_map.get(ts_code, o)
            # Cross-check ex-dividend against limit_up pct_chg if present
            zt_pct = zt_pct_map.get((trade_date, ts_code))
            if zt_pct is not None and pre_c > 0:
                est_pct = (c / pre_c - 1.0) * 100.0
                if abs(est_pct - zt_pct) > 1.5 and (1.0 + zt_pct / 100.0) > 0:
                    pre_c = round(c / (1.0 + zt_pct / 100.0), 2)

            pct_chg = round((c / pre_c - 1.0) * 100.0, 4) if pre_c > 0 else 0.0
            vol_lots = normalize_volume_to_lots(vol_sum, amt_sum, c)

            batch.append((ts_code, trade_date, o, h, l, c, pre_c, pct_chg, vol_lots, round(amt_sum, 2), None, "local_60min"))
            last_close_map[ts_code] = c
            seen_codes.add(ts_code)

        if batch:
            _flush_daily_batch(conn, batch)
            conn.commit()
            total_rows += len(batch)

    if seen_codes:
        extra = []
        for ts_code in seen_codes:
            symbol = ts_code.split(".")[0]
            exchange, board, _ = parse_board_info(ts_code, "")
            extra.append((ts_code, symbol, "", "", exchange, board))
        conn.executemany(
            "INSERT OR IGNORE INTO stock_basic (ts_code, symbol, name, pinyin, exchange, board) VALUES (?, ?, ?, ?, ?, ?)",
            extra,
        )
        conn.commit()

    return len(target_folders), total_rows


def run_full_local_import(
    datas_dir: Optional[Path] = None,
    job_id: Optional[int] = None,
    verbose: bool = False,
) -> Dict[str, object]:
    """End-to-end read-only import of local datas + sentiment precomputation."""
    init_db()
    target_dir = Path(datas_dir) if datas_dir else DEFAULT_DATAS_DIR
    t0 = time.time()
    conn = get_connection()

    def _update_job(progress: int, msg: str, status: str = "running", details: Optional[dict] = None):
        if verbose:
            print(f"[{progress:3d}%] ({time.time() - t0:5.1f}s) {msg}", flush=True)
        if job_id is not None:
            if details is not None:
                conn.execute(
                    """
                    UPDATE sync_jobs
                    SET status=?, progress=?, message=?, details_json=?,
                        finished_at=CASE WHEN ? IN ('completed','failed') THEN CURRENT_TIMESTAMP ELSE finished_at END
                    WHERE id=?
                    """,
                    (status, progress, msg, json.dumps(details, ensure_ascii=False), status, job_id),
                )
            else:
                conn.execute(
                    "UPDATE sync_jobs SET status=?, progress=?, message=? WHERE id=?",
                    (status, progress, msg, job_id),
                )
            conn.commit()

    try:
        if not target_dir.exists():
            raise FileNotFoundError(f"本地数据目录不存在: {target_dir}")

        _update_job(2, f"开始扫描本地目录: {target_dir}")
        cal_cnt = import_trade_calendar(conn, target_dir)
        _update_job(5, f"交易日历导入完成: {cal_cnt} 条")

        zt_cnt, theme_cnt = import_limit_up_files(conn, target_dir, progress_cb=lambda p, m: _update_job(p, m))
        _update_job(25, f"涨停基因库导入完成: {zt_cnt} 条涨停记录, {theme_cnt} 条题材索引")

        daily_cnt = import_daily_archives(conn, target_dir, progress_cb=lambda p, m: _update_job(p, m))
        syn_days, syn_rows = import_daily_from_60min_folders(conn, target_dir, progress_cb=lambda p, m: _update_job(p, m))
        _update_job(74, f"历史日K导入完成: {daily_cnt} 行 + 60min合成 {syn_days}天/{syn_rows} 行")

        stats_days = recompute_market_sentiment(conn, progress_cb=lambda p, m: _update_job(p, m))

        elapsed = round(time.time() - t0, 2)
        summary = {
            "datas_dir": str(target_dir),
            "calendar_rows": cal_cnt,
            "limit_up_rows": zt_cnt,
            "theme_rows": theme_cnt,
            "daily_bar_rows": daily_cnt,
            "synthesized_60min_days": syn_days,
            "synthesized_60min_rows": syn_rows,
            "sentiment_days": stats_days,
            "elapsed_seconds": elapsed,
        }
        _update_job(100, f"全量本地导入完成，耗时 {elapsed}s", status="completed", details=summary)
        return summary
    except Exception as exc:
        _update_job(0, f"导入失败: {exc}", status="failed", details={"error": str(exc)})
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    result = run_full_local_import(verbose=True)
    print("IMPORT SUMMARY:", json.dumps(result, ensure_ascii=False, indent=2))
