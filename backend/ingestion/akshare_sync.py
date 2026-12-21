"""
Free AkShare post-market & metadata enricher:
1. Enrich all stock_basic Chinese names, pinyin initials, and BSE industries.
2. Normalize legacy BSE codes (83/87/43xxx.BJ -> 920xxx.BJ) and known renames (300114.SZ -> 302132.SZ)
   across limit_up_records & limit_up_themes so historical markers align with current daily K-lines.
3. Pull official Eastmoney Broken Board Pool (炸板股池) and Limit-Down Pool (跌停股池)
   for the most recent 30 trading days (and daily post-market sync going forward).
4. Pull major A-share index daily bars (上证/深证/创业板/科创50/北证50/中证1000).
"""
import re
import sqlite3
import time
from typing import Callable, Dict, List, Optional, Tuple

import akshare as ak
import pandas as pd

from backend.core.pinyin import to_pinyin_initials
from backend.core.stock_utils import normalize_ts_code, parse_board_info
from backend.db.sqlite import get_connection, init_db

MAJOR_INDICES = [
    ("000001.SH", "sh000001", "上证指数"),
    ("399001.SZ", "sz399001", "深证成指"),
    ("399006.SZ", "sz399006", "创业板指"),
    ("000688.SH", "sh000688", "科创50"),
    ("899050.BJ", "bj899050", "北证50"),
    ("000852.SH", "sh000852", "中证1000"),
]

KNOWN_CODE_RENAMES = {
    "300114.SZ": "302132.SZ",  # 中航电测 -> 中航成飞
}


def _clean_name_for_match(name: str) -> str:
    s = (name or "").strip().upper()
    s = re.sub(r"^(\*?ST|N|C|XD|XR|DR)+", "", s)
    return s.replace(" ", "")


def _fmt_hhmmss(raw: object) -> str:
    s = str(raw or "").strip()
    if not s or s.lower() == "nan":
        return ""
    if ":" in s:
        return s.split(" ")[-1][:8]
    digits = re.sub(r"\D", "", s).zfill(6)
    if len(digits) == 6:
        return f"{digits[:2]}:{digits[2:4]}:{digits[4:6]}"
    return s


def _safe_float(v: object) -> Optional[float]:
    if v is None:
        return None
    try:
        f = float(v)
        return None if pd.isna(f) else f
    except Exception:
        return None


def _safe_int(v: object, default: int = 0) -> int:
    f = _safe_float(v)
    return int(round(f)) if f is not None else default


def enrich_stock_names_and_migrate_codes(
    conn: sqlite3.Connection,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Dict[str, int]:
    if progress_cb:
        progress_cb(10, "正在通过 AkShare 拉取全 A 股与北交所最新简称...")

    rows_to_upsert: List[tuple] = []
    bj_name_to_new_code: Dict[str, str] = {}

    # 1. Full A-share code + name (SH/SZ/BJ)
    df_all = ak.stock_info_a_code_name()
    for r in df_all.to_dict(orient="records"):
        code_raw = str(r.get("code", "")).strip()
        name = str(r.get("name", "")).strip()
        if not code_raw or not name:
            continue
        ts_code = normalize_ts_code(code_raw)
        symbol = ts_code.split(".")[0]
        exchange, board, is_st = parse_board_info(ts_code, name)
        rows_to_upsert.append(
            (ts_code, symbol, name, to_pinyin_initials(name), exchange, board, "", 1 if is_st else 0)
        )
        if ts_code.endswith(".BJ") and symbol.startswith("92"):
            bj_name_to_new_code[_clean_name_for_match(name)] = ts_code

    # 2. BSE detailed list (adds exact industry + guarantees 920xxx name mapping)
    try:
        df_bj = ak.stock_info_bj_name_code()
        for r in df_bj.to_dict(orient="records"):
            code_raw = str(r.get("证券代码", "")).strip()
            name = str(r.get("证券简称", "")).strip()
            ind = str(r.get("所属行业", "") or "").strip()
            if not code_raw or not name:
                continue
            ts_code = normalize_ts_code(code_raw)
            symbol = ts_code.split(".")[0]
            exchange, board, is_st = parse_board_info(ts_code, name)
            rows_to_upsert.append(
                (ts_code, symbol, name, to_pinyin_initials(name), exchange, board, ind, 1 if is_st else 0)
            )
            if ts_code.endswith(".BJ") and symbol.startswith("92"):
                bj_name_to_new_code[_clean_name_for_match(name)] = ts_code
    except Exception:
        pass

    conn.executemany(
        """
        INSERT INTO stock_basic (ts_code, symbol, name, pinyin, exchange, board, industry, is_st)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ts_code) DO UPDATE SET
            name=excluded.name,
            pinyin=excluded.pinyin,
            exchange=excluded.exchange,
            board=excluded.board,
            industry=CASE WHEN excluded.industry != '' THEN excluded.industry ELSE stock_basic.industry END,
            is_st=excluded.is_st,
            updated_at=CURRENT_TIMESTAMP
        """,
        rows_to_upsert,
    )
    conn.commit()

    if progress_cb:
        progress_cb(25, "正在建立北交所旧码 (83/87/43 -> 920) 及更名股票映射...")

    # 3. Build legacy code -> new code mapping
    legacy_rows = conn.execute(
        """
        SELECT DISTINCT ts_code, name FROM limit_up_records
        WHERE (ts_code LIKE '83%.BJ' OR ts_code LIKE '87%.BJ' OR ts_code LIKE '43%.BJ')
        """
    ).fetchall()

    code_map: Dict[str, str] = dict(KNOWN_CODE_RENAMES)
    for r in legacy_rows:
        old_code = r["ts_code"]
        cleaned = _clean_name_for_match(r["name"])
        if cleaned in bj_name_to_new_code:
            code_map[old_code] = bj_name_to_new_code[cleaned]

    # Apply migration to limit_up_records & limit_up_themes
    migrated_zt = 0
    for old_code, new_code in code_map.items():
        # Avoid PK conflict if both old and new already exist on same date
        conn.execute(
            """
            DELETE FROM limit_up_records
            WHERE ts_code = ? AND trade_date IN (
                SELECT trade_date FROM limit_up_records WHERE ts_code = ?
            )
            """,
            (old_code, new_code),
        )
        cur = conn.execute(
            "UPDATE limit_up_records SET ts_code = ? WHERE ts_code = ?",
            (new_code, old_code),
        )
        migrated_zt += cur.rowcount

        conn.execute(
            """
            DELETE FROM limit_up_themes
            WHERE ts_code = ? AND (trade_date, theme_name, theme_level) IN (
                SELECT trade_date, theme_name, theme_level FROM limit_up_themes WHERE ts_code = ?
            )
            """,
            (old_code, new_code),
        )
        conn.execute(
            "UPDATE limit_up_themes SET ts_code = ? WHERE ts_code = ?",
            (new_code, old_code),
        )

        # Copy circ_mv/activity_score/concepts if target stock_basic lacks them, then drop orphan old stock_basic
        old_sb = conn.execute("SELECT * FROM stock_basic WHERE ts_code = ?", (old_code,)).fetchone()
        if old_sb:
            conn.execute(
                """
                UPDATE stock_basic
                SET concepts = CASE WHEN concepts = '' THEN ? ELSE concepts END,
                    industry = CASE WHEN industry = '' THEN ? ELSE industry END,
                    circ_mv = COALESCE(circ_mv, ?),
                    activity_score = COALESCE(activity_score, ?)
                WHERE ts_code = ?
                """,
                (old_sb["concepts"], old_sb["industry"], old_sb["circ_mv"], old_sb["activity_score"], new_code),
            )
            # Only delete old stock_basic if it has no daily_bars
            has_bars = conn.execute("SELECT 1 FROM daily_bars WHERE ts_code = ? LIMIT 1", (old_code,)).fetchone()
            if not has_bars:
                conn.execute("DELETE FROM stock_basic WHERE ts_code = ?", (old_code,))

    conn.commit()
    return {
        "names_upserted": len(rows_to_upsert),
        "codes_mapped": len(code_map),
        "limit_up_migrated": migrated_zt,
    }


def sync_major_indices(
    conn: sqlite3.Connection,
    start_date: str = "20220101",
    end_date: str = "20261231",
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> int:
    total_rows = 0
    for idx, (ts_code, em_sym, name) in enumerate(MAJOR_INDICES):
        if progress_cb:
            progress_cb(30 + idx * 3, f"同步大盘指数日K: {name} ({ts_code})")
        try:
            df = ak.stock_zh_index_daily_em(symbol=em_sym, start_date=start_date, end_date=end_date)
        except Exception:
            continue
        if df is None or df.empty:
            continue
        df = df.sort_values("date")
        prev_close = None
        batch = []
        for r in df.to_dict(orient="records"):
            d = str(r.get("date", ""))[:10]
            o = _safe_float(r.get("open")) or 0.0
            h = _safe_float(r.get("high")) or 0.0
            l = _safe_float(r.get("low")) or 0.0
            c = _safe_float(r.get("close")) or 0.0
            amt = _safe_float(r.get("amount")) or 0.0
            pct = round((c / prev_close - 1.0) * 100.0, 2) if (prev_close and prev_close > 0) else 0.0
            prev_close = c
            batch.append((ts_code, name, d, o, h, l, c, pct, amt))

        conn.executemany(
            """
            INSERT INTO index_daily (ts_code, name, trade_date, open, high, low, close, pct_chg, amount)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ts_code, trade_date) DO UPDATE SET
                name=excluded.name, open=excluded.open, high=excluded.high,
                low=excluded.low, close=excluded.close, pct_chg=excluded.pct_chg,
                amount=excluded.amount
            """,
            batch,
        )
        conn.commit()
        total_rows += len(batch)
    return total_rows


def sync_recent_broken_and_limit_down(
    conn: sqlite3.Connection,
    max_days: int = 30,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Dict[str, int]:
    """Pull official Eastmoney broken board pool (炸板池) & limit-down pool (跌停池) for recent trading days."""
    # Get latest open trading dates up to max date in limit_up_records / daily_bars
    date_rows = conn.execute(
        """
        SELECT trade_date FROM market_daily_stats
        ORDER BY trade_date DESC
        LIMIT ?
        """,
        (max_days,),
    ).fetchall()
    target_dates = [r["trade_date"] for r in reversed(date_rows)]

    # Build prev_trade_date map to annotate high-board broken stocks!
    cal_rows = conn.execute(
        "SELECT cal_date, pretrade_date FROM trade_calendar WHERE is_open = 1"
    ).fetchall()
    prev_map = {r["cal_date"]: r["pretrade_date"] for r in cal_rows if r["pretrade_date"]}

    broken_total = 0
    dt_total = 0
    synced_days = 0

    for idx, trade_date in enumerate(target_dates):
        ymd = trade_date.replace("-", "")
        if progress_cb:
            pct = 50 + int((idx / max(len(target_dates), 1)) * 40)
            progress_cb(pct, f"同步官方炸板/跌停池: {trade_date} ({idx + 1}/{len(target_dates)})")

        prev_d = prev_map.get(trade_date, "")
        prev_lb_map: Dict[str, int] = {}
        if prev_d:
            prev_lb_map = {
                r["ts_code"]: int(r["lianban_days"] or 1)
                for r in conn.execute(
                    "SELECT ts_code, lianban_days FROM limit_up_records WHERE trade_date = ? AND is_st = 0",
                    (prev_d,),
                )
            }

        # Pull daily bars for this date to compute exact drawdown_from_high
        high_map = {
            r["ts_code"]: (r["high"], r["close"])
            for r in conn.execute(
                "SELECT ts_code, high, close FROM daily_bars WHERE trade_date = ?",
                (trade_date,),
            )
        }

        # 1. Broken board pool (炸板池)
        try:
            df_zb = ak.stock_zt_pool_zbgc_em(date=ymd)
            if df_zb is not None and len(df_zb) >= 0:
                synced_days += 1
                zb_rows = []
                for r in df_zb.to_dict(orient="records"):
                    ts_code = normalize_ts_code(str(r.get("代码", "")))
                    name = str(r.get("名称", "") or "").strip()
                    _, board, _ = parse_board_info(ts_code, name)
                    close_p = _safe_float(r.get("最新价"))
                    zt_p = _safe_float(r.get("涨停价"))
                    pct_chg = _safe_float(r.get("涨跌幅"))
                    amt_yuan = _safe_float(r.get("成交额"))
                    amt_wan = round(amt_yuan / 1e4, 2) if amt_yuan is not None else None
                    mv_yuan = _safe_float(r.get("流通市值"))
                    circ_mv = round(mv_yuan / 1e8, 2) if mv_yuan is not None else None
                    turnover = _safe_float(r.get("换手率"))
                    amp = _safe_float(r.get("振幅"))
                    first_seal = _fmt_hhmmss(r.get("首次封板时间"))
                    open_times = max(1, _safe_int(r.get("炸板次数"), 1))
                    up_stat = str(r.get("涨停统计", "") or "").strip()
                    industry = str(r.get("所属行业", "") or "").strip()

                    # Drawdown from intraday limit-up high
                    ref_high = high_map.get(ts_code, (zt_p, close_p))[0] or zt_p
                    drawdown = (
                        round((close_p / ref_high - 1.0) * 100.0, 2)
                        if (close_p and ref_high and ref_high > 0)
                        else None
                    )
                    prev_lb = prev_lb_map.get(ts_code, 0)

                    zb_rows.append(
                        (
                            trade_date,
                            ts_code,
                            name,
                            close_p,
                            zt_p,
                            round(pct_chg, 2) if pct_chg is not None else None,
                            drawdown,
                            amt_wan,
                            circ_mv,
                            round(turnover, 2) if turnover is not None else None,
                            round(amp, 2) if amp is not None else None,
                            first_seal,
                            "",
                            open_times,
                            up_stat,
                            industry,
                            board,
                            prev_lb,
                            "akshare_em",
                        )
                    )

                conn.execute(
                    "DELETE FROM broken_board_records WHERE trade_date = ? AND source = 'akshare_em'",
                    (trade_date,),
                )
                if zb_rows:
                    conn.executemany(
                        """
                        INSERT INTO broken_board_records (
                            trade_date, ts_code, name, close_price, limit_up_price,
                            pct_chg, drawdown_from_high, amount_wan, circ_mv,
                            turnover_rate, amplitude, first_seal_time, last_seal_time,
                            open_times, up_stat, industry, board_type, prev_lianban_days, source
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                            name=excluded.name, close_price=excluded.close_price,
                            limit_up_price=excluded.limit_up_price, pct_chg=excluded.pct_chg,
                            drawdown_from_high=excluded.drawdown_from_high, amount_wan=excluded.amount_wan,
                            circ_mv=excluded.circ_mv, turnover_rate=excluded.turnover_rate,
                            amplitude=excluded.amplitude, first_seal_time=excluded.first_seal_time,
                            open_times=excluded.open_times, up_stat=excluded.up_stat,
                            industry=excluded.industry, board_type=excluded.board_type,
                            prev_lianban_days=excluded.prev_lianban_days, source=excluded.source
                        """,
                        zb_rows,
                    )
                    broken_total += len(zb_rows)
                conn.commit()
        except Exception:
            pass

        # 2. Limit-down pool (跌停池)
        try:
            df_dt = ak.stock_zt_pool_dtgc_em(date=ymd)
            if df_dt is not None and len(df_dt) >= 0:
                dt_rows = []
                for r in df_dt.to_dict(orient="records"):
                    ts_code = normalize_ts_code(str(r.get("代码", "")))
                    name = str(r.get("名称", "") or "").strip()
                    _, board, _ = parse_board_info(ts_code, name)
                    close_p = _safe_float(r.get("最新价"))
                    pct_chg = _safe_float(r.get("涨跌幅"))
                    amt_yuan = _safe_float(r.get("成交额"))
                    amt_wan = round(amt_yuan / 1e4, 2) if amt_yuan is not None else None
                    mv_yuan = _safe_float(r.get("流通市值"))
                    circ_mv = round(mv_yuan / 1e8, 2) if mv_yuan is not None else None
                    turnover = _safe_float(r.get("换手率"))
                    seal_yuan = _safe_float(r.get("封单资金"))
                    seal_wan = round(seal_yuan / 1e4, 2) if seal_yuan is not None else None
                    last_seal = _fmt_hhmmss(r.get("最后封板时间"))
                    board_amt_yuan = _safe_float(r.get("板上成交额"))
                    board_amt_wan = round(board_amt_yuan / 1e4, 2) if board_amt_yuan is not None else None
                    cont_days = max(1, _safe_int(r.get("连续跌停"), 1))
                    open_times = _safe_int(r.get("开板次数"), 0)
                    industry = str(r.get("所属行业", "") or "").strip()

                    dt_rows.append(
                        (
                            trade_date,
                            ts_code,
                            name,
                            close_p,
                            round(pct_chg, 2) if pct_chg is not None else None,
                            amt_wan,
                            circ_mv,
                            round(turnover, 2) if turnover is not None else None,
                            seal_wan,
                            last_seal,
                            board_amt_wan,
                            cont_days,
                            open_times,
                            industry,
                            board,
                            "akshare_em",
                        )
                    )
                conn.execute(
                    "DELETE FROM limit_down_records WHERE trade_date = ? AND source = 'akshare_em'",
                    (trade_date,),
                )
                if dt_rows:
                    conn.executemany(
                        """
                        INSERT INTO limit_down_records (
                            trade_date, ts_code, name, close_price, pct_chg,
                            amount_wan, circ_mv, turnover_rate, seal_amount,
                            last_seal_time, board_amount_wan, continuous_days,
                            open_times, industry, board_type, source
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                            name=excluded.name, close_price=excluded.close_price,
                            pct_chg=excluded.pct_chg, amount_wan=excluded.amount_wan,
                            circ_mv=excluded.circ_mv, turnover_rate=excluded.turnover_rate,
                            seal_amount=excluded.seal_amount, last_seal_time=excluded.last_seal_time,
                            board_amount_wan=excluded.board_amount_wan,
                            continuous_days=excluded.continuous_days,
                            open_times=excluded.open_times, industry=excluded.industry,
                            source=excluded.source
                        """,
                        dt_rows,
                    )
                    dt_total += len(dt_rows)
                conn.commit()
        except Exception:
            pass

        time.sleep(0.08)

    return {
        "synced_days": synced_days,
        "broken_rows": broken_total,
        "limit_down_rows": dt_total,
    }


def run_akshare_enrichment(verbose: bool = False) -> Dict[str, object]:
    init_db()
    conn = get_connection()
    t0 = time.time()

    def _log(pct: int, msg: str):
        if verbose:
            print(f"[{pct:3d}%] ({time.time() - t0:5.1f}s) {msg}", flush=True)

    try:
        name_res = enrich_stock_names_and_migrate_codes(conn, progress_cb=_log)
        idx_rows = sync_major_indices(conn, progress_cb=_log)
        pool_res = sync_recent_broken_and_limit_down(conn, max_days=30, progress_cb=_log)
        return {
            **name_res,
            "index_daily_rows": idx_rows,
            **pool_res,
            "elapsed_seconds": round(time.time() - t0, 2),
        }
    finally:
        conn.close()


if __name__ == "__main__":
    import json
    print(json.dumps(run_akshare_enrichment(verbose=True), ensure_ascii=False, indent=2))
