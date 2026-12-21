"""
Fast free intraday batch quote providers (~185ms/batch):
- Primary: Tencent `qt.gtimg.cn` (5-level bid/ask, open/high/low/price/pre_close, amount, up/down limits)
- Backup: Sina `hq.sinajs.cn`
- 09:25 Burst: Tushare `stk_auction` (1 call for full-A 5,500+ stocks)
"""
import datetime
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

import requests

from backend.core.stock_utils import calc_limit_prices, parse_board_info
from backend.ingestion.tushare_sync import DEFAULT_TUSHARE_URL, TushareClient, _safe_float


def _to_tx_code(ts_code: str) -> str:
    sym, _, exch = ts_code.upper().partition(".")
    prefix = exch.lower() if exch in ("SH", "SZ", "BJ") else ("sh" if sym.startswith("6") else "sz")
    return f"{prefix}{sym}"


def _from_tx_code(tx: str) -> str:
    s = tx.strip().lower()
    if len(s) >= 8 and s[:2] in ("sh", "sz", "bj"):
        return f"{s[2:8]}.{s[:2].upper()}"
    return tx.upper()


def _f(v: str, default: float = 0.0) -> float:
    try:
        return float(v) if v else default
    except ValueError:
        return default


def fetch_tencent_batch(
    ts_codes: List[str],
    limit_map: Optional[Dict[str, Dict[str, float]]] = None,
) -> Dict[str, Any]:
    """Fetch live quotes for up to 240 stocks in chunked ~185ms requests."""
    t0 = time.time()
    quotes: List[Dict[str, Any]] = []
    lim_lookup = limit_map or {}
    uniq_codes = list(dict.fromkeys([c.strip().upper() for c in ts_codes if c.strip()]))
    chunks = [uniq_codes[i : i + 60] for i in range(0, len(uniq_codes), 60)]

    def _fetch_chunk(chunk: List[str]) -> List[Dict[str, Any]]:
        chunk_quotes: List[Dict[str, Any]] = []
        sess = requests.Session()
        sess.trust_env = False
        q_str = ",".join(_to_tx_code(c) for c in chunk)
        try:
            resp = sess.get(f"https://qt.gtimg.cn/q={q_str}", timeout=5)
            resp.encoding = "gbk"
            for line in resp.text.splitlines():
                if '="' not in line:
                    continue
                lhs, rhs = line.split('="', 1)
                raw_tx = lhs.replace("v_", "").strip()
                payload = rhs.rstrip('";')
                parts = payload.split("~")
                if len(parts) < 40:
                    continue
                ts_code = _from_tx_code(raw_tx)
                name = parts[1].strip()
                price = _f(parts[3])
                pre_close = _f(parts[4])
                open_p = _f(parts[5])
                vol = _f(parts[6])  # 手
                outer_vol = _f(parts[7])
                inner_vol = _f(parts[8])
                bids = []
                for bi in range(5):
                    bp = _f(parts[9 + bi * 2]) if len(parts) > 10 + bi * 2 else 0.0
                    bv = _f(parts[10 + bi * 2]) if len(parts) > 10 + bi * 2 else 0.0
                    bids.append({"level": bi + 1, "price": round(bp, 2), "vol": round(bv, 0)})
                asks = []
                for ai in range(5):
                    ap = _f(parts[19 + ai * 2]) if len(parts) > 20 + ai * 2 else 0.0
                    av = _f(parts[20 + ai * 2]) if len(parts) > 20 + ai * 2 else 0.0
                    asks.append({"level": ai + 1, "price": round(ap, 2), "vol": round(av, 0)})
                bid1 = bids[0]["price"]
                bid1_vol = bids[0]["vol"]
                ask1 = asks[0]["price"]
                ask1_vol = asks[0]["vol"]
                sum_b = sum(x["vol"] for x in bids)
                sum_a = sum(x["vol"] for x in asks)
                weibi = round((sum_b - sum_a) / (sum_b + sum_a) * 100.0, 2) if (sum_b + sum_a) > 0 else 0.0

                quote_time = parts[30] if len(parts) > 30 else ""
                change_amt = _f(parts[31]) if len(parts) > 31 else 0.0
                pct_chg = _f(parts[32])
                high = _f(parts[33])
                low = _f(parts[34])
                amount_wan = _f(parts[37])  # 万元
                turnover = _f(parts[38]) if len(parts) > 38 else 0.0
                pe_ttm = _f(parts[39]) if len(parts) > 39 and parts[39] != "" else None
                amplitude = _f(parts[43]) if len(parts) > 43 else 0.0
                circ_mv = _f(parts[44]) if len(parts) > 44 else 0.0
                total_mv = _f(parts[45]) if len(parts) > 45 else 0.0
                pb = _f(parts[46]) if len(parts) > 46 and parts[46] != "" else None
                up_lim = _f(parts[47]) if len(parts) > 47 else 0.0
                dn_lim = _f(parts[48]) if len(parts) > 48 else 0.0
                volume_ratio = _f(parts[49]) if len(parts) > 49 and parts[49] != "" else None
                avg_price = _f(parts[51]) if len(parts) > 51 and parts[51] != "" else None

                # Prefer official preloaded stk_limit if available
                if ts_code in lim_lookup:
                    up_lim = lim_lookup[ts_code].get("up_limit") or up_lim
                    dn_lim = lim_lookup[ts_code].get("down_limit") or dn_lim
                elif (not up_lim or up_lim <= 0) and pre_close > 0:
                    _, board, is_st = parse_board_info(ts_code, name)
                    up_lim, dn_lim = calc_limit_prices(pre_close, board, is_st)

                # If during pre-market auction (price==0 and bid1>0), use bid1 as matched auction price
                eff_price = price if price > 0 else (bid1 if bid1 > 0 else pre_close)
                eff_pct = (
                    round((eff_price / pre_close - 1.0) * 100.0, 2)
                    if (pre_close > 0 and eff_price > 0)
                    else round(pct_chg, 2)
                )
                is_limit_up = bool(up_lim > 0 and eff_price >= up_lim - 0.005)
                is_limit_down = bool(dn_lim > 0 and eff_price > 0 and eff_price <= dn_lim + 0.005)
                touched_up = bool(up_lim > 0 and high >= up_lim - 0.005)
                is_broken = bool(touched_up and not is_limit_up and eff_price > 0)

                hhmmss = (
                    f"{quote_time[8:10]}:{quote_time[10:12]}:{quote_time[12:14]}"
                    if len(quote_time) >= 14
                    else datetime.datetime.now().strftime("%H:%M:%S")
                )
                q_date = (
                    f"{quote_time[:4]}-{quote_time[4:6]}-{quote_time[6:8]}"
                    if len(quote_time) >= 8 and quote_time[:8].isdigit()
                    else datetime.date.today().isoformat()
                )

                chunk_quotes.append(
                    {
                        "ts_code": ts_code,
                        "name": name,
                        "quote_date": q_date,
                        "price": round(eff_price, 2),
                        "pre_close": round(pre_close, 2),
                        "open": round(open_p, 2),
                        "high": round(high, 2),
                        "low": round(low, 2),
                        "change_amt": round(change_amt, 2),
                        "pct_chg": eff_pct,
                        "vol": round(vol, 1),
                        "outer_vol": round(outer_vol, 0),
                        "inner_vol": round(inner_vol, 0),
                        "amount_wan": round(amount_wan, 1),
                        "turnover_rate": round(turnover, 2),
                        "amplitude": round(amplitude, 2),
                        "circ_mv": round(circ_mv, 1),
                        "total_mv": round(total_mv, 1),
                        "pe_ttm": round(pe_ttm, 2) if pe_ttm is not None else None,
                        "pb": round(pb, 2) if pb is not None else None,
                        "volume_ratio": round(volume_ratio, 2) if volume_ratio is not None else None,
                        "avg_price": round(avg_price, 2) if avg_price is not None else None,
                        "weibi": weibi,
                        "bids": bids,
                        "asks": asks,
                        "bid1": round(bid1, 2),
                        "bid1_vol": round(bid1_vol, 0),
                        "bid1_amount_wan": round(bid1 * bid1_vol * 100.0 / 1e4, 1),
                        "ask1": round(ask1, 2),
                        "ask1_vol": round(ask1_vol, 0),
                        "up_limit": round(up_lim, 2),
                        "down_limit": round(dn_lim, 2),
                        "is_limit_up": is_limit_up,
                        "is_limit_down": is_limit_down,
                        "is_broken": is_broken,
                        "quote_time": hhmmss,
                    }
                )
        except Exception:
            pass
        return chunk_quotes

    if len(chunks) <= 1:
        for ch in chunks:
            quotes.extend(_fetch_chunk(ch))
    else:
        with ThreadPoolExecutor(max_workers=min(5, len(chunks))) as ex:
            for part in ex.map(_fetch_chunk, chunks):
                quotes.extend(part)

    return {
        "source": "tencent",
        "latency_ms": round((time.time() - t0) * 1000, 1),
        "timestamp": datetime.datetime.now().strftime("%H:%M:%S"),
        "count": len(quotes),
        "quotes": quotes,
    }


def fetch_tushare_auction_burst(conn: sqlite3.Connection, trade_date_iso: str) -> Dict[str, Any]:
    """Single 09:25 call to Tushare `stk_auction` for full-A auction surge ranking."""
    cfg = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
    token = cfg.get("tushare_token", "").strip()
    http_url = cfg.get("tushare_http_url", DEFAULT_TUSHARE_URL).strip()
    if not token:
        return {"ok": False, "message": "未配置 Tushare Token", "items": []}

    client = TushareClient(token=token, http_url=http_url, timeout=25)
    ymd = trade_date_iso.replace("-", "")
    ok, rows, msg, ms = client.query("stk_auction", {"trade_date": ymd})
    if not ok or not rows:
        # Fallback to historical stk_auction_o if intraday stk_auction is empty for past dates
        ok2, rows2, msg2, ms2 = client.query("stk_auction_o", {"trade_date": ymd})
        if not ok2 or not rows2:
            return {"ok": False, "message": msg or msg2, "latency_ms": ms, "items": []}
        rows = rows2
        ms = ms2

    name_map = dict(conn.execute("SELECT ts_code, name FROM stock_basic WHERE name != ''").fetchall())
    items = []
    for r in rows:
        code = str(r.get("ts_code") or "").strip().upper()
        if not code:
            continue
        amt = _safe_float(r.get("amount")) or 0.0
        vol = _safe_float(r.get("vol")) or 0.0
        price = _safe_float(r.get("price") or r.get("close") or r.get("open")) or 0.0
        pre_c = _safe_float(r.get("pre_close")) or 0.0
        pct = round((price / pre_c - 1.0) * 100.0, 2) if (pre_c > 0 and price > 0) else (_safe_float(r.get("pct_chg")) or 0.0)
        items.append(
            {
                "ts_code": code,
                "name": name_map.get(code, code),
                "price": round(price, 2),
                "pre_close": round(pre_c, 2),
                "pct_chg": round(pct, 2),
                "amount_wan": round(amt / 1e4, 1) if amt > 1e5 else round(amt, 1),
                "vol": round(vol, 1),
            }
        )
    items.sort(key=lambda x: -x["amount_wan"])
    return {
        "ok": True,
        "trade_date": trade_date_iso,
        "latency_ms": ms,
        "total": len(items),
        "items": items[:100],
    }


def fetch_live_market_movers(limit: int = 24) -> List[str]:
    """
    Free market-wide intraday dynamic scanner (direct HTTP, proxy-free):
      1. Eastmoney `push2ex.eastmoney.com/getTopicZTPool` (~50ms) for today's live limit-up leaders
      2. Sina `Market_Center.getHQNodeData` (~250ms) for top surging A-shares
    """
    codes: List[str] = []
    seen = set()
    headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}
    sess = requests.Session()
    sess.trust_env = False

    # 1. Fast Eastmoney live ZT pool (100% reliable, ~50ms)
    try:
        ymd = datetime.date.today().strftime("%Y%m%d")
        r_zt = sess.get(
            "https://push2ex.eastmoney.com/getTopicZTPool",
            params={"ut": "7eea3edcaed734bea9cbfc24409ed989", "dpt": "wz.ztzt", "Pageindex": 0, "pagesize": limit, "sort": "fbt:asc", "date": ymd},
            headers=headers,
            timeout=3.5,
        )
        if r_zt.status_code == 200:
            pool = ((r_zt.json() or {}).get("data") or {}).get("pool") or []
            for row in pool:
                sym = str(row.get("c") or "").strip().zfill(6)
                nm = str(row.get("n") or "")
                mkt = int(row.get("m") or 0)
                if not sym or "ST" in nm.upper():
                    continue
                exch = "BJ" if sym.startswith(("4", "8", "92")) else ("SH" if mkt == 1 or sym.startswith("6") else "SZ")
                ts_code = f"{sym}.{exch}"
                if ts_code not in seen:
                    seen.add(ts_code)
                    codes.append(ts_code)
    except Exception:
        pass

    # 2. Sina top pct_chg movers across all A-shares (fills remaining slots with surging non-ZT movers)
    if len(codes) < limit:
        try:
            r = sess.get(
                "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData",
                params={"page": 1, "num": limit, "sort": "changepercent", "asc": 0, "node": "hs_a"},
                headers=headers,
                timeout=4,
            )
            if r.status_code == 200:
                for row in r.json() or []:
                    sym_raw = str(row.get("symbol") or "").lower()
                    nm = str(row.get("name") or "")
                    if len(sym_raw) >= 8 and "ST" not in nm.upper():
                        ts_code = f"{sym_raw[2:8]}.{sym_raw[:2].upper()}"
                        if ts_code not in seen:
                            seen.add(ts_code)
                            codes.append(ts_code)
        except Exception:
            pass
    return codes[:limit]
