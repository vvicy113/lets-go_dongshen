"""
Tushare Pro / Custom Proxy SDK client & sync pipelines.
Calls the JSON-RPC HTTP endpoint directly (zero dependency on `tushare` package).
"""
import datetime
import re
import sqlite3
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from backend.core.stock_utils import parse_board_info
from backend.db.sqlite import get_connection, init_db

DEFAULT_TUSHARE_URL = "https://t.xiaodefa.top/"

MAJOR_INDICES = [
    ("000001.SH", "上证指数"),
    ("399001.SZ", "深证成指"),
    ("399006.SZ", "创业板指"),
    ("000688.SH", "科创50"),
    ("899050.BJ", "北证50"),
    ("000852.SH", "中证1000"),
]


def _fmt_iso_date(ymd: str) -> str:
    s = str(ymd or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s[:10]


def _fmt_hhmmss(raw: object) -> str:
    s = str(raw or "").strip()
    if not s or s.lower() == "none":
        return ""
    if ":" in s:
        return s.split(" ")[-1][:8]
    digits = re.sub(r"\D", "", s).zfill(6)
    return f"{digits[:2]}:{digits[2:4]}:{digits[4:6]}" if len(digits) == 6 else s


def _safe_float(v: object) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except Exception:
        return None


def _safe_int(v: object, default: int = 0) -> int:
    f = _safe_float(v)
    return int(round(f)) if f is not None else default


class TushareClient:
    def __init__(self, token: str, http_url: str = DEFAULT_TUSHARE_URL, timeout: int = 40, max_retries: int = 3):
        self.token = token.strip()
        self.http_url = (http_url or DEFAULT_TUSHARE_URL).strip()
        self.timeout = timeout
        self.max_retries = max(1, int(max_retries))

    def query(
        self,
        api_name: str,
        params: Optional[Dict[str, Any]] = None,
        fields: str = "",
    ) -> Tuple[bool, List[Dict[str, Any]], str, float]:
        t0 = time.time()
        if not self.token:
            return False, [], "未配置 Tushare Token", 0.0
        payload = {
            "api_name": api_name,
            "token": self.token,
            "params": params or {},
            "fields": fields,
        }
        last_err = "unknown error"
        for attempt in range(self.max_retries):
            try:
                resp = requests.post(self.http_url, json=payload, timeout=self.timeout)
                ms = round((time.time() - t0) * 1000, 1)
                if resp.status_code != 200:
                    last_err = f"HTTP {resp.status_code}: {resp.text[:200]}"
                    if attempt + 1 < self.max_retries and (resp.status_code >= 500 or resp.status_code == 429):
                        time.sleep(2.0 * (attempt + 1))
                        continue
                    return False, [], last_err, ms
                body = resp.json()
                if body.get("code") != 0:
                    last_err = f"code={body.get('code')} {body.get('msg', '')}"
                    # Retry transient proxy/rate-limit codes; skip immediate retry on hard permission errors
                    msg_l = str(body.get("msg", "")).lower()
                    if attempt + 1 < self.max_retries and ("权限" not in msg_l and "token" not in msg_l):
                        time.sleep(2.0 * (attempt + 1))
                        continue
                    return False, [], last_err, ms
                data = body.get("data") or {}
                cols = data.get("fields") or []
                items = data.get("items") or []
                records = [dict(zip(cols, row)) for row in items]
                return True, records, "ok", ms
            except Exception as exc:
                last_err = str(exc)
                if attempt + 1 < self.max_retries:
                    time.sleep(2.0 * (attempt + 1))
                    continue
        ms = round((time.time() - t0) * 1000, 1)
        return False, [], last_err, ms

    def test_connection(self) -> Dict[str, Any]:
        ok, rows, msg, ms = self.query(
            "daily", {"ts_code": "000001.SZ", "trade_date": "20260930"}
        )
        return {
            "ok": ok,
            "latency_ms": ms,
            "sample_rows": len(rows),
            "message": "连通成功，接口可正常调用" if ok else msg,
            "http_url": self.http_url,
        }


def _date_chunks(start_ymd: str, end_ymd: str, step_days: int = 60) -> List[Tuple[str, str]]:
    d0 = datetime.date(int(start_ymd[:4]), int(start_ymd[4:6]), int(start_ymd[6:8]))
    d1 = datetime.date(int(end_ymd[:4]), int(end_ymd[4:6]), int(end_ymd[6:8]))
    chunks = []
    cur = d0
    while cur <= d1:
        nxt = min(d1, cur + datetime.timedelta(days=step_days - 1))
        chunks.append((cur.strftime("%Y%m%d"), nxt.strftime("%Y%m%d")))
        cur = nxt + datetime.timedelta(days=1)
    return chunks


def sync_indices_via_tushare(
    conn: sqlite3.Connection,
    client: TushareClient,
    start_ymd: str = "20220101",
    end_ymd: str = "20261231",
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> int:
    total = 0
    for idx, (ts_code, name) in enumerate(MAJOR_INDICES):
        if progress_cb:
            progress_cb(5 + idx * 3, f"Tushare 同步指数日K: {name} ({ts_code})")
        ok, rows, _, _ = client.query(
            "index_daily", {"ts_code": ts_code, "start_date": start_ymd, "end_date": end_ymd}
        )
        if not ok or not rows:
            continue
        batch = []
        for r in rows:
            d = _fmt_iso_date(r.get("trade_date", ""))
            if not d:
                continue
            batch.append(
                (
                    ts_code,
                    name,
                    d,
                    _safe_float(r.get("open")) or 0.0,
                    _safe_float(r.get("high")) or 0.0,
                    _safe_float(r.get("low")) or 0.0,
                    _safe_float(r.get("close")) or 0.0,
                    round(_safe_float(r.get("pct_chg")) or 0.0, 2),
                    round((_safe_float(r.get("amount")) or 0.0) * 1000.0, 2),  # Tushare index amount is in 千元
                )
            )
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
        total += len(batch)
    return total


def backfill_broken_and_dt_via_tushare(
    conn: sqlite3.Connection,
    client: TushareClient,
    start_ymd: str = "20220101",
    end_ymd: str = "20261211",
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Dict[str, int]:
    """Pull 100% official Tushare `limit_list_d(Z)` broken boards & `limit_list_d(D)` limit-downs."""
    # Preload prev_trade_date map and limit_up lianban map for annotating high-board broken stocks
    prev_map = {
        r["cal_date"]: r["pretrade_date"]
        for r in conn.execute("SELECT cal_date, pretrade_date FROM trade_calendar WHERE is_open = 1")
        if r["pretrade_date"]
    }
    lb_lookup: Dict[Tuple[str, str], int] = {
        (r["trade_date"], r["ts_code"]): int(r["lianban_days"] or 1)
        for r in conn.execute("SELECT trade_date, ts_code, lianban_days FROM limit_up_records WHERE is_st = 0")
    }

    chunks = _date_chunks(start_ymd, end_ymd, step_days=55)
    broken_count = 0
    dt_count = 0

    # 1. Broken boards (limit_type='Z')
    for idx, (c_start, c_end) in enumerate(chunks):
        if progress_cb:
            pct = 25 + int((idx / max(len(chunks), 1)) * 45)
            progress_cb(pct, f"Tushare 回补官方炸板池: {c_start} ~ {c_end} ({idx + 1}/{len(chunks)})")
        ok, rows, _, _ = client.query(
            "limit_list_d", {"start_date": c_start, "end_date": c_end, "limit_type": "Z"}
        )
        if not ok or not rows:
            continue

        # Fetch daily highs for dates in this chunk to compute exact drawdown_from_high
        iso_s, iso_e = _fmt_iso_date(c_start), _fmt_iso_date(c_end)
        bar_highs: Dict[Tuple[str, str], Tuple[float, float, float]] = {
            (r["trade_date"], r["ts_code"]): (r["high"], r["low"], r["pre_close"])
            for r in conn.execute(
                "SELECT trade_date, ts_code, high, low, pre_close FROM daily_bars WHERE trade_date BETWEEN ? AND ?",
                (iso_s, iso_e),
            )
        }

        batch = []
        for r in rows:
            d = _fmt_iso_date(r.get("trade_date", ""))
            ts_code = str(r.get("ts_code", "")).strip().upper()
            if not d or not ts_code:
                continue
            name = str(r.get("name", "") or "").strip()
            _, board, _ = parse_board_info(ts_code, name)
            close_p = _safe_float(r.get("close"))
            pct_chg = _safe_float(r.get("pct_chg"))
            amt_yuan = _safe_float(r.get("amount"))
            amt_wan = round(amt_yuan / 1e4, 2) if amt_yuan is not None else None
            mv_yuan = _safe_float(r.get("float_mv"))
            circ_mv = round(mv_yuan / 1e8, 2) if mv_yuan is not None else None
            turnover = _safe_float(r.get("turnover_ratio"))
            first_seal = _fmt_hhmmss(r.get("first_time"))
            last_seal = _fmt_hhmmss(r.get("last_time"))
            open_times = max(1, _safe_int(r.get("open_times"), 1))
            up_stat = str(r.get("up_stat", "") or "").strip()
            if up_stat == "0/0":
                up_stat = ""
            industry = str(r.get("industry", "") or "").strip()

            hlp = bar_highs.get((d, ts_code))
            limit_up_p = hlp[0] if hlp else None
            drawdown = (
                round((close_p / limit_up_p - 1.0) * 100.0, 2)
                if (close_p and limit_up_p and limit_up_p > 0)
                else None
            )
            amp = (
                round((hlp[0] - hlp[1]) / hlp[2] * 100.0, 2)
                if (hlp and hlp[2] and hlp[2] > 0)
                else None
            )
            prev_d = prev_map.get(d, "")
            prev_lb = lb_lookup.get((prev_d, ts_code), 0) if prev_d else 0

            batch.append(
                (
                    d,
                    ts_code,
                    name,
                    close_p,
                    limit_up_p,
                    round(pct_chg, 2) if pct_chg is not None else None,
                    drawdown,
                    amt_wan,
                    circ_mv,
                    round(turnover, 2) if turnover is not None else None,
                    amp,
                    first_seal,
                    last_seal,
                    open_times,
                    up_stat,
                    industry,
                    board,
                    prev_lb,
                    "tushare",
                )
            )

        conn.executemany(
            """
            INSERT INTO broken_board_records (
                trade_date, ts_code, name, close_price, limit_up_price,
                pct_chg, drawdown_from_high, amount_wan, circ_mv,
                turnover_rate, amplitude, first_seal_time, last_seal_time,
                open_times, up_stat, industry, board_type, prev_lianban_days, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                name=excluded.name,
                close_price=COALESCE(excluded.close_price, broken_board_records.close_price),
                limit_up_price=COALESCE(excluded.limit_up_price, broken_board_records.limit_up_price),
                pct_chg=COALESCE(excluded.pct_chg, broken_board_records.pct_chg),
                drawdown_from_high=COALESCE(excluded.drawdown_from_high, broken_board_records.drawdown_from_high),
                amount_wan=COALESCE(excluded.amount_wan, broken_board_records.amount_wan),
                circ_mv=COALESCE(excluded.circ_mv, broken_board_records.circ_mv),
                turnover_rate=COALESCE(excluded.turnover_rate, broken_board_records.turnover_rate),
                amplitude=COALESCE(excluded.amplitude, broken_board_records.amplitude),
                first_seal_time=CASE WHEN excluded.first_seal_time != '' THEN excluded.first_seal_time ELSE broken_board_records.first_seal_time END,
                last_seal_time=CASE WHEN excluded.last_seal_time != '' THEN excluded.last_seal_time ELSE broken_board_records.last_seal_time END,
                open_times=MAX(excluded.open_times, broken_board_records.open_times),
                up_stat=CASE WHEN excluded.up_stat != '' THEN excluded.up_stat ELSE broken_board_records.up_stat END,
                industry=CASE WHEN excluded.industry != '' THEN excluded.industry ELSE broken_board_records.industry END,
                prev_lianban_days=MAX(excluded.prev_lianban_days, broken_board_records.prev_lianban_days),
                source='tushare'
            """,
            batch,
        )
        conn.commit()
        broken_count += len(batch)

    # 2. Limit-downs (limit_type='D') in wider 90-day chunks
    dt_chunks = _date_chunks(start_ymd, end_ymd, step_days=90)
    for idx, (c_start, c_end) in enumerate(dt_chunks):
        if progress_cb:
            pct = 72 + int((idx / max(len(dt_chunks), 1)) * 18)
            progress_cb(pct, f"Tushare 回补官方跌停池: {c_start} ~ {c_end} ({idx + 1}/{len(dt_chunks)})")
        ok, rows, _, _ = client.query(
            "limit_list_d", {"start_date": c_start, "end_date": c_end, "limit_type": "D"}
        )
        if not ok or not rows:
            continue
        batch = []
        for r in rows:
            d = _fmt_iso_date(r.get("trade_date", ""))
            ts_code = str(r.get("ts_code", "")).strip().upper()
            if not d or not ts_code:
                continue
            name = str(r.get("name", "") or "").strip()
            _, board, _ = parse_board_info(ts_code, name)
            close_p = _safe_float(r.get("close"))
            pct_chg = _safe_float(r.get("pct_chg"))
            amt_yuan = _safe_float(r.get("amount"))
            amt_wan = round(amt_yuan / 1e4, 2) if amt_yuan is not None else None
            mv_yuan = _safe_float(r.get("float_mv"))
            circ_mv = round(mv_yuan / 1e8, 2) if mv_yuan is not None else None
            turnover = _safe_float(r.get("turnover_ratio"))
            fd_yuan = _safe_float(r.get("fd_amount"))
            seal_wan = round(fd_yuan / 1e4, 2) if fd_yuan is not None else None
            last_seal = _fmt_hhmmss(r.get("last_time"))
            cont = max(1, _safe_int(r.get("limit_times"), 1))
            open_times = _safe_int(r.get("open_times"), 0)
            industry = str(r.get("industry", "") or "").strip()

            batch.append(
                (
                    d,
                    ts_code,
                    name,
                    close_p,
                    round(pct_chg, 2) if pct_chg is not None else None,
                    amt_wan,
                    circ_mv,
                    round(turnover, 2) if turnover is not None else None,
                    seal_wan,
                    last_seal,
                    None,
                    cont,
                    open_times,
                    industry,
                    board,
                    "tushare",
                )
            )
        conn.executemany(
            """
            INSERT INTO limit_down_records (
                trade_date, ts_code, name, close_price, pct_chg,
                amount_wan, circ_mv, turnover_rate, seal_amount,
                last_seal_time, board_amount_wan, continuous_days,
                open_times, industry, board_type, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                name=excluded.name,
                close_price=COALESCE(excluded.close_price, limit_down_records.close_price),
                pct_chg=COALESCE(excluded.pct_chg, limit_down_records.pct_chg),
                amount_wan=COALESCE(excluded.amount_wan, limit_down_records.amount_wan),
                seal_amount=COALESCE(excluded.seal_amount, limit_down_records.seal_amount),
                last_seal_time=CASE WHEN excluded.last_seal_time != '' THEN excluded.last_seal_time ELSE limit_down_records.last_seal_time END,
                continuous_days=MAX(excluded.continuous_days, limit_down_records.continuous_days),
                open_times=MAX(excluded.open_times, limit_down_records.open_times),
                industry=CASE WHEN excluded.industry != '' THEN excluded.industry ELSE limit_down_records.industry END,
                source='tushare'
            """,
            batch,
        )
        conn.commit()
        dt_count += len(batch)

    return {"broken_rows": broken_count, "limit_down_rows": dt_count}


def run_tushare_backfill(
    token: str,
    http_url: str = DEFAULT_TUSHARE_URL,
    start_ymd: str = "20220101",
    end_ymd: str = "20261211",
    verbose: bool = False,
) -> Dict[str, Any]:
    init_db()
    conn = get_connection()
    client = TushareClient(token=token, http_url=http_url)
    t0 = time.time()

    def _log(pct: int, msg: str):
        if verbose:
            print(f"[{pct:3d}%] ({time.time() - t0:5.1f}s) {msg}", flush=True)

    try:
        idx_rows = sync_indices_via_tushare(conn, client, start_ymd=start_ymd, end_ymd=end_ymd, progress_cb=_log)
        pool_res = backfill_broken_and_dt_via_tushare(conn, client, start_ymd=start_ymd, end_ymd=end_ymd, progress_cb=_log)
        return {
            "index_daily_rows": idx_rows,
            **pool_res,
            "elapsed_seconds": round(time.time() - t0, 2),
        }
    finally:
        conn.close()
