"""
On-demand intraday (1min VWAP) & multi-period (5m/15m/30m/60m) minute bar extractor.
Seamlessly reads from all 3 local `datas` layouts WITHOUT bulk extracting gigabytes,
AND automatically falls back to free Tencent / Eastmoney intraday feeds with permanent
local CSV caching for any new trading day beyond local offline archives (e.g. 2026-12-14+):
  1. Cache hit: `storage/lake/minutes/{period}/{year}/{ts_code}_{YYYYMMDD}.csv`
  2. 2026-10-21+: `{datas}/2026/每日数据/{YYYYMMDD}/{period}/{code}.csv`
  3. 2026-01~10-20: `{datas}/2026/每日数据/{YYYYMMDD}.7z` -> `7zz e -so`
  4. 2022-2025: `{datas}/{year}/{year}_{period}.zip` -> in-memory zipfile stream
  5. Recent/Live fallback (free): Tencent `web.ifzq.gtimg.cn` (5-day 1min & mkline) + Eastmoney `trends2` backup
Also aggregates weekly OHLCV bars from `daily_bars` and provides post-market batch 1min archiving.
"""
import csv
import datetime
import io
import sqlite3
import subprocess
import time
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from backend.config import DEFAULT_DATAS_DIR, MINUTES_LAKE_DIR, SEVEN_ZIP_BIN, ensure_dirs
from backend.core.stock_utils import normalize_volume_to_lots


def _ts_to_prefix_code(ts_code: str) -> str:
    symbol, _, exch = ts_code.upper().partition(".")
    prefix = exch.lower() if exch in ("SH", "SZ", "BJ") else ("sh" if symbol.startswith("6") else "sz")
    return f"{prefix}{symbol}"


def _ts_to_prefix_filename(ts_code: str) -> str:
    return f"{_ts_to_prefix_code(ts_code)}.csv"


def _ts_to_em_secid(ts_code: str) -> str:
    symbol, _, exch = ts_code.upper().partition(".")
    mkt = "1" if exch == "SH" or (not exch and symbol.startswith("6")) else "0"
    return f"{mkt}.{symbol}"


def _parse_minute_csv(text: str, target_date: Optional[str] = None) -> List[Dict[str, Any]]:
    """Header-aware parser supporting both `日期,时间,开盘,...` and `时间,开盘,...` formats."""
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header:
        return []
    cols = [c.strip().lstrip("\ufeff") for c in header]
    idx = {name: i for i, name in enumerate(cols)}

    date_i = idx.get("日期", idx.get("date"))
    time_i = idx.get("时间", idx.get("time", idx.get("datetime")))
    open_i = idx.get("开盘", idx.get("开盘价", idx.get("open")))
    high_i = idx.get("最高", idx.get("最高价", idx.get("high")))
    low_i = idx.get("最低", idx.get("最低价", idx.get("low")))
    close_i = idx.get("收盘", idx.get("收盘价", idx.get("close")))
    vol_i = idx.get("成交量", idx.get("vol", idx.get("volume")))
    amt_i = idx.get("成交额", idx.get("amount"))

    if time_i is None or close_i is None:
        return []

    rows: List[Dict[str, Any]] = []
    for r in reader:
        if len(r) <= max(time_i, close_i):
            continue
        raw_t = r[time_i].strip()
        if date_i is not None and date_i < len(r):
            d_str = r[date_i].strip()[:10]
            hhmm = raw_t[:5]
        elif " " in raw_t:
            d_str, t_part = raw_t.split(" ", 1)
            d_str = d_str[:10]
            hhmm = t_part[:5]
        else:
            d_str = target_date or ""
            hhmm = raw_t[:5]

        if target_date and d_str and d_str != target_date:
            continue
        if hhmm > "15:00":
            continue
        try:
            c = float(r[close_i])
            o = float(r[open_i]) if (open_i is not None and open_i < len(r) and r[open_i]) else c
            h = float(r[high_i]) if (high_i is not None and high_i < len(r) and r[high_i]) else max(o, c)
            l = float(r[low_i]) if (low_i is not None and low_i < len(r) and r[low_i]) else min(o, c)
            vol_raw = float(r[vol_i]) if (vol_i is not None and vol_i < len(r) and r[vol_i]) else 0.0
            amt = float(r[amt_i]) if (amt_i is not None and amt_i < len(r) and r[amt_i]) else 0.0
        except ValueError:
            continue

        vol_lots = normalize_volume_to_lots(vol_raw, amt, c)
        rows.append(
            {
                "date": d_str,
                "time": hhmm,
                "datetime": f"{d_str} {hhmm}".strip(),
                "open": round(o, 2),
                "high": round(h, 2),
                "low": round(l, 2),
                "close": round(c, 2),
                "vol": vol_lots,
                "amount": round(amt, 2),
            }
        )
    return rows


def _write_1min_csv_cache(ts_code: str, date_iso: str, rows: List[Tuple[str, float, float, float, float, float, float]]) -> str:
    """Persist standardized 1min CSV into `storage/lake/minutes/1min/{year}/` and return CSV text."""
    ensure_dirs()
    year = date_iso[:4]
    ymd = date_iso.replace("-", "")
    day_cache = MINUTES_LAKE_DIR / "1min" / year / f"{ts_code.replace('.', '_')}_{ymd}.csv"
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["日期", "时间", "开盘", "最高", "最低", "收盘", "成交量", "成交额"])
    for hhmm, o, h, l, c, vol_lots, amt in rows:
        w.writerow([date_iso, hhmm, f"{o:.2f}", f"{h:.2f}", f"{l:.2f}", f"{c:.2f}", f"{vol_lots:.2f}", f"{amt:.2f}"])
    text = buf.getvalue()
    # Don't permanently freeze an incomplete intraday tape for today before 15:01
    today_iso = datetime.date.today().isoformat()
    now_hhmm = datetime.datetime.now().strftime("%H:%M")
    if date_iso < today_iso or now_hhmm >= "15:01":
        day_cache.parent.mkdir(parents=True, exist_ok=True)
        day_cache.write_text(text, encoding="utf-8")
    return text


def _write_5min_fallback_csv_cache(
    ts_code: str, date_iso: str, rows: List[Tuple[str, float, float, float, float, float, float]]
) -> str:
    """Persist gap-day 5min fallback CSV separately under `storage/lake/minutes/5min_fallback/{year}/`."""
    ensure_dirs()
    year = date_iso[:4]
    ymd = date_iso.replace("-", "")
    day_cache = MINUTES_LAKE_DIR / "5min_fallback" / year / f"{ts_code.replace('.', '_')}_{ymd}.csv"
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["日期", "时间", "开盘", "最高", "最低", "收盘", "成交量", "成交额"])
    for hhmm, o, h, l, c, vol_lots, amt in rows:
        w.writerow([date_iso, hhmm, f"{o:.2f}", f"{h:.2f}", f"{l:.2f}", f"{c:.2f}", f"{vol_lots:.2f}", f"{amt:.2f}"])
    text = buf.getvalue()
    today_iso = datetime.date.today().isoformat()
    now_hhmm = datetime.datetime.now().strftime("%H:%M")
    if date_iso < today_iso or now_hhmm >= "15:01":
        day_cache.parent.mkdir(parents=True, exist_ok=True)
        day_cache.write_text(text, encoding="utf-8")
    return text


def _fetch_free_5min_day_fallback(ts_code: str, target_date: str) -> Optional[str]:
    """
    31-trading-day free 5min intraday fallback for historical gap days beyond Tencent's 5-day 1min window
    (e.g. uncached dates between offline datas cutoff and the rolling 5-day 1min window):
      0. Disk cache hit in `5min_fallback/{year}/`
      1. Primary: Eastmoney `kline/get?klt=5&lmt=1500` (~150ms, covers ~31 trading days with exact OHLCV+amount!)
      2. Backup: Tencent `mkline?param={tx},m5,,640` (~180ms, covers ~14 trading days)
    """
    year = target_date[:4]
    ymd = target_date.replace("-", "")
    cache_p = MINUTES_LAKE_DIR / "5min_fallback" / year / f"{ts_code.replace('.', '_')}_{ymd}.csv"
    if cache_p.exists():
        return cache_p.read_text(encoding="utf-8", errors="replace")

    sess = requests.Session()
    sess.trust_env = False
    hdr = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}

    # 1. Eastmoney 31-day 5min kline
    try:
        secid = _ts_to_em_secid(ts_code)
        resp = sess.get(
            "https://push2his.eastmoney.com/api/qt/stock/kline/get",
            params={
                "secid": secid,
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
                "klt": 5,
                "fqt": 0,
                "lmt": 1500,
                "end": "20500101",
            },
            headers=hdr,
            timeout=5,
        )
        if resp.status_code == 200:
            klines = ((resp.json() or {}).get("data") or {}).get("klines") or []
            matched_rows: List[Tuple[str, float, float, float, float, float, float]] = []
            for item in klines:
                parts = str(item).split(",")
                if len(parts) < 7:
                    continue
                dt_str = parts[0].strip()
                if " " not in dt_str:
                    continue
                d_iso, hhmm = dt_str.split(" ", 1)
                if d_iso != target_date:
                    continue
                hhmm = hhmm[:5]
                if hhmm > "15:00":
                    continue
                try:
                    o = float(parts[1])
                    c = float(parts[2])
                    h = float(parts[3])
                    l = float(parts[4])
                    vol = float(parts[5])  # 手
                    amt = float(parts[6])  # 元
                except ValueError:
                    continue
                matched_rows.append((hhmm, o, h, l, c, vol, amt))
            if matched_rows:
                return _write_5min_fallback_csv_cache(ts_code, target_date, matched_rows)
    except Exception:
        pass

    # 2. Backup: Tencent 14-day m5 mkline
    try:
        bars = _fetch_free_mkline(ts_code, "5min", [target_date])
        if bars:
            matched_rows = [
                (b["time"], b["open"], b["high"], b["low"], b["close"], b["vol"], b["amount"])
                for b in bars
                if b["time"] <= "15:00"
            ]
            if matched_rows:
                return _write_5min_fallback_csv_cache(ts_code, target_date, matched_rows)
    except Exception:
        pass

    return None


def _fetch_free_1min_and_cache(ts_code: str, target_date: str) -> Optional[str]:
    """
    Free 5-day 1min intraday fallback:
      1. Tencent `web.ifzq.gtimg.cn/appstock/app/day/query` (~170ms, returns 5 recent trading days!)
      2. Eastmoney `push2his.eastmoney.com/api/qt/stock/trends2/get` backup (~300ms)
    Caches ALL returned completed days to disk so future loads & V2.5 1min replay are instant.
    """
    tx = _ts_to_prefix_code(ts_code)
    target_ymd = target_date.replace("-", "")
    matched_text: Optional[str] = None
    sess = requests.Session()
    sess.trust_env = False

    # 1. Primary: Tencent 5-day 1min JSON
    try:
        resp = sess.get(
            f"https://web.ifzq.gtimg.cn/appstock/app/day/query?code={tx}",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=5,
        )
        if resp.status_code == 200:
            payload = (resp.json() or {}).get("data", {}).get(tx, {})
            day_list = payload.get("data") or []
            for d_obj in day_list:
                ymd = str(d_obj.get("date") or "").strip()
                if len(ymd) != 8:
                    continue
                d_iso = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
                raw_pts = d_obj.get("data") or []
                parsed_rows = []
                prev_cum_vol = 0.0
                prev_cum_amt = 0.0
                prev_price = None
                for line in raw_pts:
                    parts = str(line).strip().split()
                    if len(parts) < 4:
                        continue
                    t_raw = parts[0]
                    if len(t_raw) < 4:
                        continue
                    hhmm = f"{t_raw[:2]}:{t_raw[2:4]}"
                    if hhmm > "15:00":
                        continue
                    try:
                        price = float(parts[1])
                        cum_vol = float(parts[2])  # 手 (lots)
                        cum_amt = float(parts[3])  # 元
                    except ValueError:
                        continue
                    d_vol = max(0.0, cum_vol - prev_cum_vol)
                    d_amt = max(0.0, cum_amt - prev_cum_amt)
                    o_p = prev_price if prev_price is not None else price
                    h_p = max(o_p, price)
                    l_p = min(o_p, price)
                    parsed_rows.append((hhmm, o_p, h_p, l_p, price, d_vol, d_amt))
                    prev_cum_vol = cum_vol
                    prev_cum_amt = cum_amt
                    prev_price = price

                if parsed_rows:
                    csv_text = _write_1min_csv_cache(ts_code, d_iso, parsed_rows)
                    if ymd == target_ymd:
                        matched_text = csv_text
            if matched_text:
                return matched_text
    except Exception:
        pass

    # 2. Backup: Eastmoney 5-day trends2
    try:
        secid = _ts_to_em_secid(ts_code)
        resp = sess.get(
            "https://push2his.eastmoney.com/api/qt/stock/trends2/get",
            params={
                "secid": secid,
                "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f11",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
                "ndays": 5,
            },
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=5,
        )
        if resp.status_code == 200:
            trends = ((resp.json() or {}).get("data") or {}).get("trends") or []
            by_date: Dict[str, List[Tuple[str, float, float, float, float, float, float]]] = defaultdict(list)
            for item in trends:
                parts = str(item).split(",")
                if len(parts) < 7:
                    continue
                dt_str = parts[0].strip()
                if " " not in dt_str:
                    continue
                d_iso, hhmm = dt_str.split(" ", 1)
                hhmm = hhmm[:5]
                if hhmm > "15:00":
                    continue
                try:
                    o, c, h, l, vol, amt = (
                        float(parts[1]),
                        float(parts[2]),
                        float(parts[3]),
                        float(parts[4]),
                        float(parts[5]),
                        float(parts[6]),
                    )
                except ValueError:
                    continue
                by_date[d_iso].append((hhmm, o, h, l, c, vol, amt))
            for d_iso, rows in by_date.items():
                if rows:
                    csv_text = _write_1min_csv_cache(ts_code, d_iso, rows)
                    if d_iso == target_date:
                        matched_text = csv_text
            if matched_text:
                return matched_text
    except Exception:
        pass

    return None


def _fetch_free_mkline(ts_code: str, period: str, target_dates: List[str]) -> List[Dict[str, Any]]:
    """Fetch recent 5m/15m/30m/60m bars from Tencent free mkline endpoint for dates beyond local archive."""
    pmap = {"5min": "m5", "15min": "m15", "30min": "m30", "60min": "m60"}
    t_key = pmap.get(period, "m5")
    tx = _ts_to_prefix_code(ts_code)
    date_set = set(target_dates)
    out: List[Dict[str, Any]] = []
    try:
        sess = requests.Session()
        sess.trust_env = False
        resp = sess.get(
            f"https://ifzq.gtimg.cn/appstock/app/kline/mkline?param={tx},{t_key},,320",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=5,
        )
        if resp.status_code != 200:
            return []
        bars = ((resp.json() or {}).get("data") or {}).get(tx, {}).get(t_key) or []
        for b in bars:
            if not isinstance(b, list) or len(b) < 6:
                continue
            dt_raw = str(b[0])  # YYYYMMDDHHMM
            if len(dt_raw) < 12:
                continue
            d_iso = f"{dt_raw[:4]}-{dt_raw[4:6]}-{dt_raw[6:8]}"
            if date_set and d_iso not in date_set:
                continue
            hhmm = f"{dt_raw[8:10]}:{dt_raw[10:12]}"
            try:
                o = float(b[1])
                c = float(b[2])
                h = float(b[3])
                l = float(b[4])
                vol = float(b[5])  # 手
            except ValueError:
                continue
            out.append(
                {
                    "date": d_iso,
                    "time": hhmm,
                    "datetime": f"{d_iso} {hhmm}",
                    "open": round(o, 2),
                    "high": round(h, 2),
                    "low": round(l, 2),
                    "close": round(c, 2),
                    "vol": round(vol, 2),
                    "amount": round(vol * 100.0 * c, 2),
                }
            )
    except Exception:
        return []
    return out


def _read_day_csv_from_local(
    datas_dir: Path,
    ts_code: str,
    trade_date: str,
    period: str,
) -> Optional[str]:
    """Read raw CSV text for one stock on `trade_date` from cache, unpacked dir, daily .7z, or yearly .zip."""
    ensure_dirs()
    year = trade_date[:4]
    ymd = trade_date.replace("-", "")
    fname = _ts_to_prefix_filename(ts_code)

    day_cache = MINUTES_LAKE_DIR / period / year / f"{ts_code.replace('.', '_')}_{ymd}.csv"
    if day_cache.exists():
        return day_cache.read_text(encoding="utf-8", errors="replace")

    # 1. Unpacked daily directory: `{year}/每日数据/{YYYYMMDD}/{period}/{fname}`
    unpacked_file = datas_dir / year / "每日数据" / ymd / period / fname
    if unpacked_file.exists():
        text = unpacked_file.read_text(encoding="utf-8-sig", errors="replace")
        day_cache.parent.mkdir(parents=True, exist_ok=True)
        day_cache.write_text(text, encoding="utf-8")
        return text

    # 2. Daily .7z archive: `{year}/每日数据/{YYYYMMDD}.7z`
    daily_7z = datas_dir / year / "每日数据" / f"{ymd}.7z"
    if daily_7z.exists():
        inner = f"{period}/{fname}"
        proc = subprocess.run(
            [SEVEN_ZIP_BIN, "e", "-so", str(daily_7z), inner],
            capture_output=True,
            timeout=15,
        )
        if proc.returncode == 0 and proc.stdout:
            text = proc.stdout.decode("utf-8-sig", errors="replace")
            day_cache.parent.mkdir(parents=True, exist_ok=True)
            day_cache.write_text(text, encoding="utf-8")
            return text

    # 3. Yearly .zip archive (2022-2025): `{year}/{year}_{period}.zip`
    year_cache = MINUTES_LAKE_DIR / period / year / f"{ts_code.replace('.', '_')}_full.csv"
    if year_cache.exists():
        return year_cache.read_text(encoding="utf-8", errors="replace")

    yearly_zip = datas_dir / year / f"{year}_{period}.zip"
    if yearly_zip.exists():
        with zipfile.ZipFile(yearly_zip, "r") as zf:
            candidates = [f"{year}/{fname}", f"{period}/{fname}", fname]
            target_member = None
            name_set = set(zf.namelist())
            for cand in candidates:
                if cand in name_set:
                    target_member = cand
                    break
            if not target_member:
                suffix = f"/{fname}"
                for n in name_set:
                    if n.endswith(suffix):
                        target_member = n
                        break
            if target_member:
                with zf.open(target_member) as f:
                    text = f.read().decode("utf-8-sig", errors="replace")
                year_cache.parent.mkdir(parents=True, exist_ok=True)
                year_cache.write_text(text, encoding="utf-8")
                return text

    return None


def _get_day_micro(conn: sqlite3.Connection, ts_code: str, trade_date: str, bar_row, zt_row, zb_row) -> Dict[str, Any]:
    """Assemble micro tape header: auction pct/amount, volume ratio, turnover, real free_float."""
    ext = conn.execute(
        "SELECT turnover_rate, turnover_rate_f, volume_ratio, circ_mv, total_mv FROM daily_basic_ext WHERE ts_code=? AND trade_date=?",
        (ts_code, trade_date),
    ).fetchone()
    auc = conn.execute(
        "SELECT bid_pct_chg, bid_amount, bid_turnover, free_float FROM kpl_auction_records WHERE ts_code=? AND trade_date=?",
        (ts_code, trade_date),
    ).fetchone()
    sb = conn.execute("SELECT circ_mv FROM stock_basic WHERE ts_code=?", (ts_code,)).fetchone()

    open_p = float(bar_row["open"]) if (bar_row and bar_row["open"]) else None
    pre_c = float(bar_row["pre_close"]) if (bar_row and bar_row["pre_close"]) else None
    close_p = float(bar_row["close"]) if (bar_row and bar_row["close"]) else None
    pct_chg = float(bar_row["pct_chg"]) if (bar_row and bar_row["pct_chg"] is not None) else None

    auction_pct = None
    if auc and auc["bid_pct_chg"] is not None:
        auction_pct = round(float(auc["bid_pct_chg"]), 2)
    elif zt_row and zt_row["auction_pct"] is not None:
        auction_pct = round(float(zt_row["auction_pct"]), 2)
    elif open_p and pre_c and pre_c > 0:
        auction_pct = round((open_p / pre_c - 1.0) * 100.0, 2)

    auction_amt_wan = None
    if auc and auc["bid_amount"] is not None:
        auction_amt_wan = round(float(auc["bid_amount"]), 1)
    elif zt_row and zt_row["auction_amount"] is not None:
        auction_amt_wan = round(float(zt_row["auction_amount"]), 1)

    free_float = None
    for cand in (
        auc["free_float"] if auc else None,
        zt_row["free_float"] if zt_row else None,
        zb_row["free_float"] if zb_row else None,
    ):
        if cand is not None and float(cand) > 0:
            free_float = round(float(cand), 2)
            break

    circ_mv = None
    if ext and ext["circ_mv"]:
        circ_mv = round(float(ext["circ_mv"]), 2)
    elif zt_row and zt_row["circ_mv"]:
        circ_mv = round(float(zt_row["circ_mv"]), 2)
    elif sb and sb["circ_mv"]:
        circ_mv = round(float(sb["circ_mv"]), 2)

    turnover_rate = None
    if ext and ext["turnover_rate"] is not None:
        turnover_rate = round(float(ext["turnover_rate"]), 2)
    elif zt_row and zt_row["turnover_rate"] is not None:
        turnover_rate = round(float(zt_row["turnover_rate"]), 2)
    elif zb_row and zb_row["turnover_rate"] is not None:
        turnover_rate = round(float(zb_row["turnover_rate"]), 2)

    return {
        "open": open_p,
        "close": close_p,
        "pre_close": pre_c,
        "pct_chg": round(pct_chg, 2) if pct_chg is not None else None,
        "auction_pct": auction_pct,
        "auction_amount_wan": auction_amt_wan,
        "volume_ratio": round(float(ext["volume_ratio"]), 2) if (ext and ext["volume_ratio"] is not None) else None,
        "turnover_rate": turnover_rate,
        "turnover_rate_f": round(float(ext["turnover_rate_f"]), 2) if (ext and ext["turnover_rate_f"] is not None) else None,
        "circ_mv": circ_mv,
        "free_float": free_float,
    }


def get_intraday_1min(
    conn: sqlite3.Connection,
    ts_code: str,
    trade_date: str,
    datas_dir: Optional[Path] = None,
    allow_remote_fallback: bool = True,
    force_live: bool = False,
) -> Dict[str, Any]:
    target_dir = datas_dir or DEFAULT_DATAS_DIR
    row_cfg = conn.execute("SELECT value FROM app_settings WHERE key='datas_dir'").fetchone()
    if row_cfg and row_cfg["value"]:
        target_dir = Path(row_cfg["value"])

    bar_row = conn.execute(
        "SELECT open, high, low, close, pre_close, pct_chg, vol, amount FROM daily_bars WHERE ts_code=? AND trade_date=?",
        (ts_code, trade_date),
    ).fetchone()
    pre_close = float(bar_row["pre_close"]) if bar_row and bar_row["pre_close"] else None
    if not pre_close:
        prev_bar = conn.execute(
            "SELECT close FROM daily_bars WHERE ts_code=? AND trade_date < ? ORDER BY trade_date DESC LIMIT 1",
            (ts_code, trade_date),
        ).fetchone()
        if prev_bar and prev_bar["close"]:
            pre_close = float(prev_bar["close"])

    zt_row = conn.execute(
        """
        SELECT first_seal_time, last_seal_time, lianban_days, reason, seal_style,
               auction_pct, auction_amount, turnover_rate, circ_mv, free_float
        FROM limit_up_records WHERE ts_code=? AND trade_date=?
        """,
        (ts_code, trade_date),
    ).fetchone()
    zb_row = conn.execute(
        """
        SELECT first_seal_time, open_time, open_times, kpl_theme, turnover_rate, free_float
        FROM broken_board_records WHERE ts_code=? AND trade_date=?
        """,
        (ts_code, trade_date),
    ).fetchone()

    source = "local"
    resolution = "1min"
    today_iso = datetime.date.today().isoformat()
    now_hhmm = datetime.datetime.now().strftime("%H:%M")
    is_live_today = bool(trade_date >= today_iso and "09:15" <= now_hhmm <= "15:02")
    want_live = bool((force_live and trade_date >= today_iso) or is_live_today)
    points: List[Dict[str, Any]] = []
    if not want_live:
        raw_text = _read_day_csv_from_local(target_dir, ts_code, trade_date, "1min")
        points = _parse_minute_csv(raw_text, target_date=trade_date) if raw_text else []

    if not points and (allow_remote_fallback or want_live):
        remote_text = _fetch_free_1min_and_cache(ts_code, trade_date)
        if remote_text:
            points = _parse_minute_csv(remote_text, target_date=trade_date)
            source = "tencent_live" if want_live else "tencent_cached"

    # Gap-day seamless fallback (dates between local archive cutoff & rolling 5-day 1min window):
    # Fetch 31-day free Eastmoney/Tencent 5min bars so intraday review NEVER goes blank!
    if not points and allow_remote_fallback:
        fallback_5m = _fetch_free_5min_day_fallback(ts_code, trade_date)
        if fallback_5m:
            points = _parse_minute_csv(fallback_5m, target_date=trade_date)
            if points:
                source = "eastmoney_5min"
                resolution = "5min"

    if not pre_close and points:
        pre_close = points[0]["open"]

    day_micro = _get_day_micro(conn, ts_code, trade_date, bar_row, zt_row, zb_row)
    # Fill live day_micro fields from intraday points when today's daily_bar is not archived yet
    if points:
        if day_micro["open"] is None:
            day_micro["open"] = points[0]["open"]
        if day_micro["close"] is None or want_live:
            day_micro["close"] = points[-1]["close"]
        if day_micro["pre_close"] is None:
            day_micro["pre_close"] = pre_close
        if pre_close and pre_close > 0:
            if day_micro["pct_chg"] is None or want_live:
                day_micro["pct_chg"] = round((points[-1]["close"] / pre_close - 1.0) * 100.0, 2)
            if day_micro["auction_pct"] is None and day_micro["open"]:
                day_micro["auction_pct"] = round((day_micro["open"] / pre_close - 1.0) * 100.0, 2)
    # Infer opening auction amount from 09:30 minute bar if auction_amount_wan missing
    if day_micro["auction_amount_wan"] is None and points and points[0]["time"] <= "09:31":
        if points[0]["amount"] > 0:
            day_micro["auction_amount_wan"] = round(points[0]["amount"] / 1e4, 1)

    # Compute cumulative VWAP (yellow average price line)
    cum_amt = 0.0
    cum_shares = 0.0
    enriched = []
    for p in points:
        cum_amt += p["amount"]
        cum_shares += p["vol"] * 100.0
        vwap = round(cum_amt / cum_shares, 2) if cum_shares > 0 else p["close"]
        pct = round((p["close"] / pre_close - 1.0) * 100.0, 2) if (pre_close and pre_close > 0) else 0.0
        enriched.append(
            {
                "time": p["time"],
                "price": p["close"],
                "open": p["open"],
                "high": p["high"],
                "low": p["low"],
                "vwap": vwap,
                "vol": p["vol"],
                "amount": p["amount"],
                "pct_chg": pct,
            }
        )

    def _hhmm(s: Optional[str]) -> str:
        if not s:
            return ""
        part = s.strip().split(" ")[-1]
        hhmm = part[:5] if len(part) >= 5 else part
        return "" if hhmm in ("00:00", "00:0") else hhmm

    events = []
    if zt_row:
        fs = _hhmm(zt_row["first_seal_time"])
        if fs:
            events.append({"time": fs, "type": "first_seal", "label": f"首封 {fs}"})
        ls = _hhmm(zt_row["last_seal_time"])
        if ls and ls != fs:
            events.append({"time": ls, "type": "last_seal", "label": f"回封 {ls}"})
    if zb_row:
        fs = _hhmm(zb_row["first_seal_time"])
        if fs:
            events.append({"time": fs, "type": "first_seal", "label": f"首封 {fs}"})
        ot = _hhmm(zb_row["open_time"])
        if ot:
            events.append({"time": ot, "type": "board_break", "label": f"炸板 {ot}"})

    return {
        "ts_code": ts_code,
        "trade_date": trade_date,
        "pre_close": pre_close,
        "source": source,
        "resolution": resolution,
        "day_micro": day_micro,
        "points": enriched,
        "events": events,
        "available": len(enriched) > 0,
    }


def get_minute_kline_bars(
    conn: sqlite3.Connection,
    ts_code: str,
    end_date: str,
    period: str = "5min",
    days: int = 8,
) -> Dict[str, Any]:
    if period not in ("5min", "15min", "30min", "60min"):
        period = "5min"
    row_cfg = conn.execute("SELECT value FROM app_settings WHERE key='datas_dir'").fetchone()
    target_dir = Path(row_cfg["value"]) if (row_cfg and row_cfg["value"]) else DEFAULT_DATAS_DIR

    date_rows = conn.execute(
        "SELECT trade_date FROM daily_bars WHERE ts_code=? AND trade_date<=? ORDER BY trade_date DESC LIMIT ?",
        (ts_code, end_date, days),
    ).fetchall()
    target_dates = [r["trade_date"] for r in reversed(date_rows)]

    all_bars: List[Dict[str, Any]] = []
    found_dates = set()
    year_cache_text: Dict[str, Optional[str]] = {}
    for d in target_dates:
        yr = d[:4]
        if int(yr) <= 2025:
            if yr not in year_cache_text:
                year_cache_text[yr] = _read_day_csv_from_local(target_dir, ts_code, d, period)
            raw_text = year_cache_text[yr]
        else:
            raw_text = _read_day_csv_from_local(target_dir, ts_code, d, period)
        if raw_text:
            parsed = _parse_minute_csv(raw_text, target_date=d)
            if parsed:
                all_bars.extend(parsed)
                found_dates.add(d)

    missing_dates = [d for d in target_dates if d not in found_dates]
    if missing_dates:
        remote_bars = _fetch_free_mkline(ts_code, period, missing_dates)
        if remote_bars:
            all_bars.extend(remote_bars)
            all_bars.sort(key=lambda x: x["datetime"])

    # Attach MA5/MA10/MA20
    closes = [b["close"] for b in all_bars]
    for i, b in enumerate(all_bars):
        for p in (5, 10, 20):
            b[f"ma{p}"] = round(sum(closes[i - p + 1 : i + 1]) / p, 2) if i >= p - 1 else None
        prev_c = closes[i - 1] if i > 0 else b["open"]
        b["pct_chg"] = round((b["close"] / prev_c - 1.0) * 100.0, 2) if prev_c > 0 else 0.0

    return {
        "ts_code": ts_code,
        "period": period,
        "end_date": end_date,
        "bars": all_bars,
        "available": len(all_bars) > 0,
    }


def archive_daily_minutes_free(
    conn: sqlite3.Connection,
    trade_date: str,
    max_stocks: int = 240,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Dict[str, Any]:
    """
    Post-market batch 1min archiver: persists 5-day 1min CSV tapes for ALL non-ST limit-up stocks,
    Special/SSP pools, watchlist, broken boards, limit-downs, and top-turnover leaders into
    `storage/lake/minutes/1min/` so future trading days never lose ZT intraday charts or 1min replay data.
    """
    t0 = time.time()
    codes: List[str] = []
    seen = set()

    def _add(rows):
        for r in rows:
            c = r[0]
            if c and c not in seen:
                seen.add(c)
                codes.append(c)

    # 1. Prioritize 100% of today's non-ST limit-up stocks so ZT intraday tapes are NEVER missing!
    _add(
        conn.execute(
            "SELECT ts_code FROM limit_up_records WHERE trade_date=? AND is_st=0 ORDER BY lianban_days DESC, COALESCE(seal_amount,0) DESC",
            (trade_date,),
        ).fetchall()
    )
    # 2. Active Special & SSP pattern surveillance stocks
    try:
        _add(
            conn.execute(
                "SELECT DISTINCT ts_code FROM special_pool_entries WHERE status IN ('active', 'breakout')"
            ).fetchall()
        )
    except Exception:
        pass
    _add(conn.execute("SELECT DISTINCT ts_code FROM trade_plans WHERE trade_date=?", (trade_date,)).fetchall())
    _add(
        conn.execute(
            "SELECT ts_code FROM broken_board_records WHERE trade_date=? ORDER BY prev_lianban_days DESC, COALESCE(amount_wan,0) DESC LIMIT 35",
            (trade_date,),
        ).fetchall()
    )
    _add(
        conn.execute(
            "SELECT ts_code FROM limit_down_records WHERE trade_date=? ORDER BY continuous_days DESC, COALESCE(amount_wan,0) DESC LIMIT 15",
            (trade_date,),
        ).fetchall()
    )
    _add(conn.execute("SELECT DISTINCT ts_code FROM watchlist_items").fetchall())
    _add(
        conn.execute(
            "SELECT ts_code FROM daily_bars WHERE trade_date=? ORDER BY amount DESC LIMIT 15",
            (trade_date,),
        ).fetchall()
    )

    target_codes = codes[:max_stocks]
    archived = 0
    skipped = 0
    year = trade_date[:4]
    ymd = trade_date.replace("-", "")
    for idx, code in enumerate(target_codes):
        cache_p = MINUTES_LAKE_DIR / "1min" / year / f"{code.replace('.', '_')}_{ymd}.csv"
        if cache_p.exists():
            skipped += 1
            continue
        if progress_cb and idx % 10 == 0:
            pct = 10 + int((idx / max(len(target_codes), 1)) * 85)
            progress_cb(pct, f"免费落盘 {trade_date} 1min分时 ({idx + 1}/{len(target_codes)})")
        txt = _fetch_free_1min_and_cache(code, trade_date)
        if txt:
            archived += 1

    return {
        "trade_date": trade_date,
        "target_stocks": len(target_codes),
        "archived": archived,
        "already_cached": skipped,
        "elapsed_seconds": round(time.time() - t0, 2),
    }


def aggregate_weekly_bars(daily_bars: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Aggregate already forward-adjusted daily bars into ISO weekly candles."""
    buckets: Dict[Tuple[int, int], List[Dict[str, Any]]] = defaultdict(list)
    order_keys: List[Tuple[int, int]] = []
    for b in daily_bars:
        d = b["trade_date"]
        dt = datetime.date(int(d[:4]), int(d[5:7]), int(d[8:10]))
        iso = dt.isocalendar()
        key = (iso[0], iso[1])
        if key not in buckets:
            order_keys.append(key)
        buckets[key].append(b)

    weekly: List[Dict[str, Any]] = []
    prev_close = None
    for k in order_keys:
        grp = buckets[k]
        o = grp[0]["open"]
        h = max(x["high"] for x in grp)
        l = min(x["low"] for x in grp)
        c = grp[-1]["close"]
        vol = round(sum(x["vol"] for x in grp), 2)
        amt = round(sum(x["amount"] for x in grp), 2)
        pre_c = prev_close if prev_close else grp[0]["pre_close"]
        pct = round((c / pre_c - 1.0) * 100.0, 2) if pre_c and pre_c > 0 else 0.0
        weekly.append(
            {
                "trade_date": grp[-1]["trade_date"],
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "pre_close": pre_c,
                "pct_chg": pct,
                "vol": vol,
                "amount": amt,
            }
        )
        prev_close = c
    return weekly
