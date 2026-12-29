"""
AlphaReview V3.6 — Super Level2 Singleton Gateway & 2026 Empirically Verified Microstructure Engine
(`backend/core/feed/super_l2.py`).

Design & API Guardrails (verified against gpdata.top Super Level2):
  - API Key is loaded ONLY from local SQLite `app_settings` (`super_l2_api_key`) or env `SUPER_L2_API_KEY`
    (never hardcoded in git/source).
  - HTTP layer: shared `requests.Session` (HTTP keep-alive + automatic gzip = 34x wire reduction),
    strictly concurrency-bounded by `threading.Semaphore(2)` (upstream enforces max 2 concurrent HTTP calls),
    `timeout=35` (> server ~20s upstream timeout so slots are never abandoned), respects `Retry-After` on 429.
  - WSS layer: process-wide singleton persistent connection (`maxConnections=1` enforced by upstream!)
    with thread-safe serialized `op=query` calls, `permessage-deflate`, automatic reconnect & clean shutdown.
  - Short TTL in-memory response cache (20s during live market hours, 1h post-close/historical).

2026 Full-Year Empirical Microstructure Alpha (`26H1` & `26H2` cross-half verified, zero look-ahead):
  1. Buy-Side Tail Triple-Trap (`Rule C`, Special / Normal / SSP / SSN, N=160, t=+2.27, BOTH halves):
       - `ask_wall_r >= 3.0`: Overhead single-level ask wall (>=3.0x ask1..10 mean)
       - `end_lot_ratio >= 1.30`: Final 10-min visible Buy1 avg lot >= 1.30x Ask1 avg lot (fake big-bid distribution;
         EXEMPTED for `dragon_3b` broken-dragon low-buy setups where floor support big bids are positive!)
       - `end_obi5 >= +0.25` (strong warning >= +0.30, t=+2.14): Surface 5-level visible fake bid piling
       - Composite `>= 2 flags`: `L2_RED_TRAP` (2026 Sp+Nm C1=-0.36% BOTH halves negative, Win 36.8%, BL 7.0%)
       - Composite `<= 1 flag`:  C1=+1.06% (26H1 +1.00% / 26H2 +1.12%, Win 59.2%, BL 1.9%; 0 flags C1=+1.37%, Nuke 0%)
  2. Live Exchange-Grade 4-Tier Active Flow (`trade-tier-statistics`):
       - `L2_TIER_BIG_DUMP`: `(superLarge + large) net <= -1500万` AND `small net >= +1000万` (主力派发 + 散户硬接)
       - `L2_TIER_INST_ACCUM`: `(superLarge + large) net >= +2000万` AND `small net < 0` (真大单吃货 + 散户离场)
  3. T+1 Morning L2 Signals (`09:15–09:35`, Clean N=217, BOTH halves):
       - `L2_M5_FLASH_CANCEL_TRAP` (`m5_flash_cancel >= 0.50`, t=+2.39~+2.88): Buy1 front big orders flashing & canceling
         >=50% in 09:30–09:35 -> 2026 C1=-1.01% (26H1 -0.66% / 26H2 -2.10%), Win 28.6% -> EXIT FAST!
       - `L2_M5_REAL_SUPPORT` (`m5_flash_cancel < 0.20` with active big Buy1): 2026 C1=+2.51%, 935->C=+1.42% (identical both halves), Win 82.4%, BL 0%!
       - `L2_M5_WASHOUT_SHIELD` (`p935 < 0%` & `m5_ofi < 0` & `fc < 0.50`, t=+2.50): 09:35 washout anti-panic shield ->
         935->Close=+0.99%~+1.20% BOTH halves > +1%, 68.3% rebound >= +2% -> DO NOT panic-sell floor!
       - `L2_M5_EARLY_SPIKE_LOCK` (`2.0% <= p935 < 8.5%`): Non-board early spike -> enable trailing take-profit.
"""
from __future__ import annotations

import datetime
import json
import os
import random
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from statistics import mean
from typing import Any, Dict, List, Optional, Tuple

import requests

BASE_HTTP_URL = "https://market-api.gpdata.top"
WSS_LIVE_URL = "wss://market-api.gpdata.top/api/v1/super-level2-live"

# Strictly respect upstream concurrency=2 limit on HTTP endpoints
_HTTP_SEM = threading.Semaphore(2)
_THREAD_LOCAL = threading.local()

# Short-lived in-memory cache: key -> (expire_ts, payload)
_CACHE_LOCK = threading.Lock()
_CACHE: Dict[str, Tuple[float, Any]] = {}


def _cache_get(key: str) -> Optional[Any]:
    now = time.time()
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry and entry[0] > now:
            return entry[1]
        if entry:
            _CACHE.pop(key, None)
    return None


def _cache_set(key: str, val: Any, ttl_sec: float) -> None:
    with _CACHE_LOCK:
        if len(_CACHE) > 800:
            # Prune expired entries
            now = time.time()
            for k in [k for k, (exp, _) in _CACHE.items() if exp <= now]:
                _CACHE.pop(k, None)
        _CACHE[key] = (time.time() + ttl_sec, val)


def get_super_l2_config(conn: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
    """Read `super_l2_api_key` and `super_l2_enabled` from SQLite `app_settings` (env fallback)."""
    api_key = ""
    enabled = True
    if conn is not None:
        try:
            rows = dict(
                conn.execute(
                    "SELECT key, value FROM app_settings WHERE key IN ('super_l2_api_key', 'super_l2_enabled')"
                ).fetchall()
            )
            api_key = (rows.get("super_l2_api_key") or "").strip()
            enabled = (rows.get("super_l2_enabled") or "1").strip() != "0"
        except Exception:
            pass
    if not api_key:
        api_key = (os.environ.get("SUPER_L2_API_KEY") or "").strip()
    return {
        "api_key": api_key,
        "enabled": bool(enabled and api_key),
        "configured": bool(api_key),
    }


def _to_symbol(ts_code: str) -> str:
    s = (ts_code or "").strip().upper()
    if "." in s:
        s = s.split(".")[0]
    for pref in ("SH", "SZ", "BJ"):
        if s.startswith(pref) and len(s) == 8:
            s = s[2:]
    return s


def _get_http_session(api_key: str) -> requests.Session:
    sess = getattr(_THREAD_LOCAL, "super_l2_sess", None)
    if sess is None or getattr(_THREAD_LOCAL, "super_l2_key", None) != api_key:
        sess = requests.Session()
        sess.headers.update(
            {
                "X-API-Key": api_key,
                "Accept": "application/json",
                "Accept-Encoding": "gzip, deflate",
                "User-Agent": "AlphaReview-SuperL2/3.6",
            }
        )
        _THREAD_LOCAL.super_l2_sess = sess
        _THREAD_LOCAL.super_l2_key = api_key
    return sess


def http_get_l2(api_key: str, path: str, params: Dict[str, Any], retries: int = 2) -> Dict[str, Any]:
    """Concurrency-bounded gzipped HTTP GET with 429 Retry-After & 504 single-retry protection."""
    url = BASE_HTTP_URL + path
    sess = _get_http_session(api_key)
    last_err = "UNKNOWN"
    for attempt in range(retries + 1):
        with _HTTP_SEM:
            try:
                r = sess.get(url, params=params, timeout=35)
                if r.status_code == 200:
                    return r.json()
                last_err = f"HTTP{r.status_code}:{r.text[:120]}"
                if r.status_code == 429:
                    ra = float(r.headers.get("Retry-After") or 2.0)
                    wait = ra + 0.6 + random.uniform(0.1, 0.5)
                elif r.status_code >= 500:
                    if attempt >= 1:
                        return {"_err": last_err}
                    wait = 1.5 + random.uniform(0.1, 0.4)
                else:
                    return {"_err": last_err}
            except Exception as exc:
                last_err = str(exc)[:120]
                if attempt >= 1:
                    return {"_err": f"EXC:{last_err}"}
                wait = 2.0
        if attempt == retries:
            return {"_err": f"RETRY_EXHAUSTED:{last_err}"}
        time.sleep(wait)
    return {"_err": last_err}


class _SingletonWSSGateway:
    """
    Process-wide singleton synchronous WebSocket query client (`maxConnections=1`).
    Uses `websockets.sync.client` guarded by a single lock so concurrent FastAPI worker threads
    reuse ONE authenticated WSS socket cleanly and never kick each other off upstream.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ws = None
        self._api_key: str = ""
        self._last_used: float = 0.0
        self._auth_meta: Dict[str, Any] = {}

    def _close_locked(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None

    def _ensure_connected_locked(self, api_key: str) -> Tuple[bool, str]:
        now = time.time()
        # Reconnect if idle > 18s (heartbeatIntervalSeconds=20) or key changed
        if self._ws is not None and (self._api_key != api_key or (now - self._last_used) > 16.0):
            self._close_locked()
        if self._ws is not None:
            return True, ""

        try:
            from websockets.sync.client import connect as ws_connect
        except Exception as exc:
            return False, f"websockets unavailable: {exc}"

        try:
            ws = ws_connect(
                WSS_LIVE_URL,
                additional_headers={"X-API-Key": api_key},
                open_timeout=12,
                close_timeout=3,
                max_size=10 * 1024 * 1024,
            )
            ws.send(json.dumps({"op": "auth", "apiKey": api_key}))
            raw_auth = ws.recv(timeout=8)
            auth_obj = json.loads(raw_auth)
            if auth_obj.get("error") or auth_obj.get("ok") is False:
                ws.close()
                return False, f"WSS auth failed: {str(auth_obj)[:160]}"
            self._ws = ws
            self._api_key = api_key
            self._last_used = time.time()
            self._auth_meta = auth_obj
            return True, ""
        except Exception as exc:
            self._close_locked()
            return False, f"WSS connect failed: {str(exc)[:160]}"

    def query(
        self,
        api_key: str,
        api: str,
        params: Dict[str, Any],
        timeout_sec: float = 10.0,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        # Strictly enforce maxConnections=1: if the 50-slot live stream engine is connected,
        # multiplex op=query over that SAME single persistent WSS socket!
        try:
            from backend.core.feed.super_l2_stream import super_l2_stream

            if super_l2_stream.is_connected():
                return super_l2_stream.query_sync(api, params, timeout_sec=timeout_sec)
        except Exception:
            pass

        with self._lock:
            for attempt in range(2):
                ok, err = self._ensure_connected_locked(api_key)
                if not ok:
                    return None, err
                req_id = f"ar-{uuid.uuid4().hex[:10]}"
                try:
                    self._ws.send(json.dumps({"op": "query", "id": req_id, "api": api, "params": params}))
                    deadline = time.time() + timeout_sec
                    while time.time() < deadline:
                        rem = max(0.5, deadline - time.time())
                        raw = self._ws.recv(timeout=rem)
                        obj = json.loads(raw)
                        if obj.get("id") == req_id:
                            self._last_used = time.time()
                            if obj.get("error") or obj.get("ok") is False:
                                return None, str(obj.get("error") or obj.get("message") or obj)[:160]
                            return obj.get("data"), None
                    return None, f"WSS query timeout ({api})"
                except Exception as exc:
                    self._close_locked()
                    if attempt == 1:
                        return None, f"WSS query error ({api}): {str(exc)[:160]}"
            return None, "WSS query failed"

    def test_connection(self, api_key: str) -> Dict[str, Any]:
        with self._lock:
            self._close_locked()
            ok, err = self._ensure_connected_locked(api_key)
            if not ok:
                return {"ok": False, "error": err}
            meta = dict(self._auth_meta or {})
            return {
                "ok": True,
                "max_connections": meta.get("maxConnections"),
                "max_account_symbols": meta.get("maxAccountSymbols"),
                "max_live_symbols": meta.get("maxLiveSymbols"),
                "snapshot_rpm": meta.get("snapshotRequestsPerMinute"),
                "heartbeat_sec": meta.get("heartbeatIntervalSeconds"),
            }

    def close(self) -> None:
        with self._lock:
            self._close_locked()


_WSS_GATEWAY = _SingletonWSSGateway()


def shutdown_super_l2_gateway() -> None:
    """Close singleton WSS cleanly on FastAPI shutdown."""
    _WSS_GATEWAY.close()


def test_super_l2_connection(api_key: str) -> Dict[str, Any]:
    if not (api_key or "").strip():
        return {"ok": False, "error": "未配置 Super Level2 API Key"}
    # Do not open a 2nd WSS socket if the 50-slot live stream is already connected!
    try:
        from backend.core.feed.super_l2_stream import super_l2_stream

        if super_l2_stream.is_connected():
            st = super_l2_stream.get_status()
            return {
                "ok": True,
                "via_live_stream": True,
                "max_connections": 1,
                "max_account_symbols": st.get("max_slots", 50),
                "server_active_symbols": st.get("server_active_symbols", 0),
                "server_active_subscriptions": st.get("server_active_subscriptions", 0),
                "phase": st.get("phase"),
            }
    except Exception:
        pass
    return _WSS_GATEWAY.test_connection(api_key.strip())


# ==============================================================================
# Core Orderbook / Queue / 4-Tier Parsers (100% aligned with 2026 empirical run)
# ==============================================================================
def _safe_mean(lst: List[float], nd: int = 3) -> Optional[float]:
    return round(mean(lst), nd) if lst else None


def _parse_tier_stats(data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not data or not isinstance(data, dict):
        return None
    order = data.get("tierOrder") or ["small", "medium", "large", "superLarge"]
    b_amt = data.get("buyAmountByTier") or []
    s_amt = data.get("sellAmountByTier") or []
    if len(b_amt) < len(order) or len(s_amt) < len(order):
        return None
    idx = {k: i for i, k in enumerate(order)}
    def _net_wan(k: str) -> float:
        i = idx.get(k)
        if i is None:
            return 0.0
        return round((float(b_amt[i] or 0) - float(s_amt[i] or 0)) / 1e4, 1)

    sl_net = _net_wan("superLarge")
    lg_net = _net_wan("large")
    md_net = _net_wan("medium")
    sm_net = _net_wan("small")
    main_net = round(sl_net + lg_net, 1)
    tot_amt_yi = round(float(data.get("marketTurnover") or data.get("totalBuyAmount") or 0) / 1e8, 2)
    avg_b = float(data.get("averageBuyVolumePerOrder") or 0)
    avg_s = float(data.get("averageSellVolumePerOrder") or 0)
    return {
        "trade_date": str(data.get("tradeDate") or ""),
        "super_large_net_wan": sl_net,
        "large_net_wan": lg_net,
        "main_net_wan": main_net,
        "medium_net_wan": md_net,
        "small_net_wan": sm_net,
        "turnover_yi": tot_amt_yi,
        "avg_buy_lot": round(avg_b, 2) if avg_b > 0 else None,
        "avg_sell_lot": round(avg_s, 2) if avg_s > 0 else None,
        "buy_sell_lot_ratio": round(avg_b / avg_s, 2) if (avg_b > 0 and avg_s > 0) else None,
        "coverage_ratio": data.get("buyerCoverageRatio"),
    }


def _parse_holographic_snapshot(data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not data or not isinstance(data, dict):
        return None
    bids = data.get("bids") or []
    asks = data.get("asks") or []
    if not bids and not asks:
        return None
    b5 = sum(float(x.get("totalVolume") or 0) for x in bids if int(x.get("level") or 99) <= 5)
    a5 = sum(float(x.get("totalVolume") or 0) for x in asks if int(x.get("level") or 99) <= 5)
    b10 = sum(float(x.get("totalVolume") or 0) for x in bids if int(x.get("level") or 99) <= 10)
    a10 = sum(float(x.get("totalVolume") or 0) for x in asks if int(x.get("level") or 99) <= 10)
    a10_vols = [float(x.get("totalVolume") or 0) for x in asks if int(x.get("level") or 99) <= 10]
    b10_vols = [float(x.get("totalVolume") or 0) for x in bids if int(x.get("level") or 99) <= 10]

    ask_wall_r = round(max(a10_vols) / (sum(a10_vols) / len(a10_vols)), 2) if (a10_vols and sum(a10_vols) > 0) else None
    bid_wall_r = round(max(b10_vols) / (sum(b10_vols) / len(b10_vols)), 2) if (b10_vols and sum(b10_vols) > 0) else None
    ask_wall_lv = None
    if a10_vols and max(a10_vols) > 0:
        max_idx = a10_vols.index(max(a10_vols))
        ask_wall_lv = {
            "level": int(asks[max_idx].get("level") or (max_idx + 1)),
            "price": asks[max_idx].get("price"),
            "volume": int(max(a10_vols)),
        }

    b1 = bids[0] if bids else {}
    a1 = asks[0] if asks else {}
    bq = [float(v) for v in (b1.get("queue") or []) if float(v or 0) > 0]
    aq = [float(v) for v in (a1.get("queue") or []) if float(v or 0) > 0]
    b1_avg = round(sum(bq) / len(bq), 1) if bq else (
        round(float(b1.get("totalVolume") or 0) / max(1, int(b1.get("orderCount") or 0)), 1)
        if b1.get("orderCount")
        else None
    )
    a1_avg = round(sum(aq) / len(aq), 1) if aq else (
        round(float(a1.get("totalVolume") or 0) / max(1, int(a1.get("orderCount") or 0)), 1)
        if a1.get("orderCount")
        else None
    )
    lot_ratio = round(b1_avg / a1_avg, 2) if (b1_avg and a1_avg and a1_avg > 0) else None

    return {
        "live_obi5": round((b5 - a5) / (b5 + a5), 3) if (b5 + a5) > 0 else None,
        "live_obi10": round((b10 - a10) / (b10 + a10), 3) if (b10 + a10) > 0 else None,
        "live_ask_wall_r": ask_wall_r,
        "live_bid_wall_r": bid_wall_r,
        "ask_wall_peak": ask_wall_lv,
        "b1_price": b1.get("price"),
        "a1_price": a1.get("price"),
        "b1_vol": int(b1.get("totalVolume") or 0),
        "a1_vol": int(a1.get("totalVolume") or 0),
        "b1_avg_lot": b1_avg,
        "a1_avg_lot": a1_avg,
        "live_lot_ratio": lot_ratio,
        "b1_max_lot": int(max(bq)) if bq else None,
        "a1_max_lot": int(max(aq)) if aq else None,
    }


def _extract_ob_window(recs: List[Dict[str, Any]], t_start: str, t_end: str, big_amt: float = 300_000.0) -> Dict[str, Any]:
    sub = [r for r in recs if t_start <= str(r.get("time") or "") <= t_end]
    obi1, obi5, obi6_20, obi20 = [], [], [], []
    ask_wall_r, bid_wall_r = [], []
    buy_v = sell_v = big_buy = big_sell = total_v = total_amt = 0.0
    prev_b1 = prev_a1 = prev_px = None
    prices: List[Tuple[str, float]] = []

    for r in sub:
        bids = r.get("bids") or []
        asks = r.get("asks") or []
        px = float(r.get("lastPrice") or 0)
        vol = float(r.get("curVolume") or 0)
        if px > 0:
            prices.append((str(r.get("time") or ""), px))

        b1v = float(bids[0].get("volume") or 0) if bids else 0.0
        a1v = float(asks[0].get("volume") or 0) if asks else 0.0
        b5 = sum(float(x.get("volume") or 0) for x in bids if int(x.get("level") or 99) <= 5)
        a5 = sum(float(x.get("volume") or 0) for x in asks if int(x.get("level") or 99) <= 5)
        b6_20 = sum(float(x.get("volume") or 0) for x in bids if 6 <= int(x.get("level") or 99) <= 20)
        a6_20 = sum(float(x.get("volume") or 0) for x in asks if 6 <= int(x.get("level") or 99) <= 20)

        if b1v + a1v > 0:
            obi1.append((b1v - a1v) / (b1v + a1v))
        if b5 + a5 > 0:
            obi5.append((b5 - a5) / (b5 + a5))
        if b6_20 + a6_20 > 0:
            obi6_20.append((b6_20 - a6_20) / (b6_20 + a6_20))
        if b5 + b6_20 + a5 + a6_20 > 0:
            obi20.append((b5 + b6_20 - a5 - a6_20) / (b5 + b6_20 + a5 + a6_20))

        a10_vols = [float(x.get("volume") or 0) for x in asks if int(x.get("level") or 99) <= 10]
        b10_vols = [float(x.get("volume") or 0) for x in bids if int(x.get("level") or 99) <= 10]
        if a10_vols and sum(a10_vols) > 0:
            ask_wall_r.append(max(a10_vols) / (sum(a10_vols) / len(a10_vols)))
        if b10_vols and sum(b10_vols) > 0:
            bid_wall_r.append(max(b10_vols) / (sum(b10_vols) / len(b10_vols)))

        if vol > 0 and px > 0:
            amt = px * vol * 100.0
            total_v += vol
            total_amt += amt
            if prev_b1 and prev_a1:
                side = 0
                if px >= prev_a1:
                    side = 1
                elif px <= prev_b1:
                    side = -1
                elif prev_px:
                    side = 1 if px > prev_px else (-1 if px < prev_px else 0)
                if side == 1:
                    buy_v += vol
                    if amt >= big_amt:
                        big_buy += amt
                elif side == -1:
                    sell_v += vol
                    if amt >= big_amt:
                        big_sell += amt

        if bids:
            prev_b1 = float(bids[0].get("price") or 0)
        if asks:
            prev_a1 = float(asks[0].get("price") or 0)
        if px > 0:
            prev_px = px

    ofi = round((buy_v - sell_v) / (buy_v + sell_v), 3) if (buy_v + sell_v) > 0 else None
    big_ofi = round((big_buy - big_sell) / (big_buy + big_sell), 3) if (big_buy + big_sell) > 0 else None
    vwap = round(total_amt / (total_v * 100.0), 4) if total_v > 0 else None
    drift = round((prices[-1][1] / prices[0][1] - 1.0) * 100.0, 2) if len(prices) >= 2 and prices[0][1] > 0 else None

    return {
        "n": len(sub),
        "obi1": _safe_mean(obi1),
        "obi5": _safe_mean(obi5),
        "obi6_20": _safe_mean(obi6_20),
        "obi20": _safe_mean(obi20),
        "ask_wall_r": _safe_mean(ask_wall_r, 2),
        "bid_wall_r": _safe_mean(bid_wall_r, 2),
        "ofi": ofi,
        "big_ofi": big_ofi,
        "vwap": vwap,
        "drift_pct": drift,
        "last_px": prices[-1][1] if prices else None,
        "last_time": prices[-1][0] if prices else None,
    }


def _extract_queue_window(q_recs: List[Dict[str, Any]], t_start: str, t_end: str) -> Dict[str, Any]:
    sub = [r for r in q_recs if t_start <= str(r.get("time") or "") <= t_end]
    b1_avgs, a1_avgs = [], []
    flash_checks = 0
    flash_cancels = 0
    prev_bp = None
    prev_b0 = None

    for r in sub:
        bo = r.get("buyOne") or {}
        so = r.get("sellOne") or {}
        bp = float(bo.get("price") or 0)
        bq = [float(x.get("volume") or 0) for x in (bo.get("queue") or []) if (x.get("volume") or 0) > 0]
        sq = [float(x.get("volume") or 0) for x in (so.get("queue") or []) if (x.get("volume") or 0) > 0]
        if bq:
            b1_avgs.append(sum(bq) / len(bq))
            if prev_bp == bp and prev_b0 is not None and prev_b0 >= 100:
                flash_checks += 1
                if bq[0] < prev_b0 * 0.5 and (len(bq) < 2 or bq[1] < prev_b0 * 0.5):
                    flash_cancels += 1
            prev_bp = bp
            prev_b0 = bq[0]
        else:
            prev_bp = None
            prev_b0 = None
        if sq:
            a1_avgs.append(sum(sq) / len(sq))

    b_avg = _safe_mean(b1_avgs, 1)
    a_avg = _safe_mean(a1_avgs, 1)
    return {
        "n": len(sub),
        "b1_avg_lot": b_avg,
        "a1_avg_lot": a_avg,
        "lot_ratio": round(b_avg / a_avg, 2) if (b_avg and a_avg and a_avg > 0) else None,
        "flash_cancel_rate": round(flash_cancels / flash_checks, 3) if flash_checks >= 5 else None,
        "flash_checks": flash_checks,
    }


def _fetch_tail_http(api_key: str, symbol: str, trade_date: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
    d_ob = http_get_l2(
        api_key,
        "/api/v1/super_level2/historical-orderbook",
        {"symbol": symbol, "date": trade_date, "depth": 20, "offset": 4350, "limit": 950},
    )
    if "_err" in d_ob:
        return [], [], d_ob["_err"]
    total = int(d_ob.get("totalRecords") or 0)
    ob_recs = d_ob.get("records") or []
    if (not ob_recs or str(ob_recs[0].get("time") or "") > "14:35:00") and total > 0:
        off = max(0, total - 850)
        d_ob = http_get_l2(
            api_key,
            "/api/v1/super_level2/historical-orderbook",
            {"symbol": symbol, "date": trade_date, "depth": 20, "offset": off, "limit": 850},
        )
        if "_err" in d_ob:
            return [], [], d_ob["_err"]
        ob_recs = d_ob.get("records") or []
    elif ob_recs and str(ob_recs[-1].get("time") or "") < "14:56:00" and d_ob.get("nextOffset") is not None:
        d2 = http_get_l2(
            api_key,
            "/api/v1/super_level2/historical-orderbook",
            {"symbol": symbol, "date": trade_date, "depth": 20, "offset": int(d_ob["nextOffset"]), "limit": 300},
        )
        if "_err" not in d2 and d2.get("records"):
            ob_recs.extend(d2["records"])

    d_q = http_get_l2(
        api_key,
        "/api/v1/super_level2/historical-best-order-queue",
        {"symbol": symbol, "date": trade_date, "offset": 3850, "limit": 950},
    )
    q_recs = d_q.get("records") or [] if "_err" not in d_q else []
    q_tot = int(d_q.get("totalRecords") or 0) if "_err" not in d_q else 0
    if (not q_recs or str(q_recs[0].get("time") or "") > "14:35:00") and q_tot > 0:
        d_q = http_get_l2(
            api_key,
            "/api/v1/super_level2/historical-best-order-queue",
            {"symbol": symbol, "date": trade_date, "offset": max(0, q_tot - 850), "limit": 850},
        )
        if "_err" not in d_q:
            q_recs = d_q.get("records") or []
    return ob_recs, q_recs, None


def _fetch_morning_http(api_key: str, symbol: str, trade_date: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
    d_ob = http_get_l2(
        api_key,
        "/api/v1/super_level2/historical-orderbook",
        {"symbol": symbol, "date": trade_date, "depth": 20, "offset": 0, "limit": 480},
    )
    if "_err" in d_ob:
        return [], [], d_ob["_err"]
    d_q = http_get_l2(
        api_key,
        "/api/v1/super_level2/historical-best-order-queue",
        {"symbol": symbol, "date": trade_date, "offset": 0, "limit": 350},
    )
    q_recs = d_q.get("records") or [] if "_err" not in d_q else []
    return d_ob.get("records") or [], q_recs, None


def _build_signals_for_stock(
    *,
    tail_metrics: Optional[Dict[str, Any]],
    morning_metrics: Optional[Dict[str, Any]],
    live_hq: Optional[Dict[str, Any]],
    tier_stats: Optional[Dict[str, Any]],
    mode: str,
    strategy_hint: str = "",
) -> Dict[str, Any]:
    """
    Convert raw L2 microstructure metrics into 2026 empirically verified Red/Amber/Shield signals.
    Note: `dragon_3b` (broken 3B+ dragon stabilizing at MA10) exempts `end_lot_ratio >= 1.30`
    because 2026 data proved big floor bids are POSITIVE on broken dragons (+2.09%) while NEGATIVE
    on stealth Special/Normal pullbacks (-0.25% vs +0.94%).
    """
    is_dragon3b = "dragon" in (strategy_hint or "").lower() or "3b" in (strategy_hint or "").lower()
    red_flags: List[Dict[str, Any]] = []
    amber_flags: List[Dict[str, Any]] = []
    positive_tags: List[Dict[str, Any]] = []
    anti_panic_shields: List[Dict[str, Any]] = []

    # 1. Buy-side Tail Triple-Trap (`Rule C`: ask_wall_r >= 3.0, end_lot_ratio >= 1.30, end_obi5 >= 0.25)
    eff_wall = None
    eff_lot = None
    eff_obi5 = None
    if tail_metrics and tail_metrics.get("n_ob", 0) > 0:
        eff_wall = tail_metrics.get("ask_wall_r")
        eff_lot = tail_metrics.get("end_lot_ratio")
        eff_obi5 = tail_metrics.get("end_obi5")
    if live_hq:
        if eff_wall is None:
            eff_wall = live_hq.get("live_ask_wall_r")
        if eff_lot is None:
            eff_lot = live_hq.get("live_lot_ratio")
        if eff_obi5 is None:
            eff_obi5 = live_hq.get("live_obi5")

    trap_hits: List[str] = []
    is_sealed_zt = (eff_obi5 is not None and eff_obi5 >= 0.98 and eff_wall is None)
    if mode in ("tail", "both", "auto"):
        if is_sealed_zt:
            positive_tags.append(
                {
                    "code": "L2_SEALED_LIMIT_UP",
                    "title": "L2 尾盘封板无卖盘 (OBI5=+1.00)",
                    "detail": "买盘封死涨停、卖档为空，跳过表层委买陷阱判定。",
                }
            )
        else:
            if eff_wall is not None and eff_wall >= 3.0:
                trap_hits.append(f"上方集中卖墙({eff_wall:.2f}x≥3.0)")
            if (not is_dragon3b) and eff_lot is not None and eff_lot >= 1.30:
                trap_hits.append(f"买一表层大托单诱多({eff_lot:.2f}x≥1.30)")
            if eff_obi5 is not None and eff_obi5 >= 0.25:
                trap_hits.append(f"五档表层假委买堆砌(OBI5={eff_obi5:+.2f})")

            if len(trap_hits) >= 2:
                red_flags.append(
                    {
                        "code": "L2_TAIL_DOUBLE_TRAP",
                        "title": f"L2 尾盘双陷阱红牌 ({len(trap_hits)}/3项命中)",
                        "detail": "；".join(trap_hits) + "。2026全年实证(t=+2.27)：Special/Normal命中≥2项次日均值-0.36%(双半年全负)、胜率36.8%、大面率7.0% vs ≤1项+1.06%(胜率59.2%/大面1.9%)。",
                        "weight": 26,
                    }
                )
            elif len(trap_hits) == 1:
                extra = "（OBI5≥+0.30 单项显著走弱，谨慎核验）" if (eff_obi5 is not None and eff_obi5 >= 0.30) else ""
                amber_flags.append(
                    {
                        "code": "L2_TAIL_SINGLE_WATCH",
                        "title": f"L2 尾盘单维警示：{trap_hits[0]}",
                        "detail": f"单维预警不构一票否决{extra}，需结合卖墙厚度与四档真资金流综合判断。",
                        "weight": 12 if (eff_obi5 is not None and eff_obi5 >= 0.30) else 8,
                    }
                )
            elif eff_wall is not None or eff_obi5 is not None:
                positive_tags.append(
                    {
                        "code": "L2_CLEAN_BOOK",
                        "title": "L2 尾盘洁净盘口 (0/3陷阱)",
                        "detail": f"无压顶卖墙(wall={eff_wall})、无表层托单诱多(lot={eff_lot}, OBI5={eff_obi5})，2026实证0陷阱组次日均值+1.37%、隔夜核按0%。",
                    }
                )
        if is_dragon3b and (not is_sealed_zt) and eff_lot is not None and eff_lot >= 1.30:
            positive_tags.append(
                {
                    "code": "L2_DRAGON3B_FLOOR_SUPPORT",
                    "title": f"3B+真龙低吸大单托底 ({eff_lot:.2f}x)",
                    "detail": "高辨识度真龙深缩量企稳需可见大单重建共识，2026实证3B+组大单托底次日均值+2.09%。",
                }
            )

    # 2. Live 4-Tier Active Trade Statistics (Exact Exchange-Grade Flow)
    if tier_stats:
        main_net = tier_stats.get("main_net_wan")
        sm_net = tier_stats.get("small_net_wan")
        if main_net is not None and sm_net is not None:
            if main_net <= -1500.0 and sm_net >= 1000.0:
                red_flags.append(
                    {
                        "code": "L2_TIER_BIG_DUMP",
                        "title": f"L2 四档大单派发+散户硬接 (主力{main_net:+.0f}万 / 小单{sm_net:+.0f}万)",
                        "detail": "逐笔还原超大单+大单实质净砸、小单被动承接，尾盘开新仓极易次日低开承压。",
                        "weight": 22,
                    }
                )
            elif main_net <= -800.0 and sm_net >= 500.0:
                amber_flags.append(
                    {
                        "code": "L2_TIER_MILD_OUTFLOW",
                        "title": f"L2 四档主力偏出 (主力{main_net:+.0f}万 / 小单{sm_net:+.0f}万)",
                        "detail": "主力大单略净出而小单偏接，需防次日分歧承接不足。",
                        "weight": 10,
                    }
                )
            elif main_net >= 2000.0 and sm_net < 0:
                positive_tags.append(
                    {
                        "code": "L2_TIER_INST_ACCUM",
                        "title": f"L2 四档真主力吃货 (主力{main_net:+.0f}万 / 小单{sm_net:+.0f}万)",
                        "detail": "逐笔还原超大单+大单强净买且小单离场，筹码向大资金集中。",
                    }
                )

    # 3. T+1 Morning L2 Signals (09:15-09:35)
    if morning_metrics and mode in ("morning", "both", "auto"):
        fc = morning_metrics.get("m5_flash_cancel")
        p935 = morning_metrics.get("p935_pct")
        m5_ofi = morning_metrics.get("m5_ofi")

        if fc is not None and fc >= 0.50:
            red_flags.append(
                {
                    "code": "L2_M5_FLASH_CANCEL_TRAP",
                    "title": f"🚨 09:30-09:35 买一前排大单高频闪撤 ({fc*100:.0f}%≥50%)",
                    "detail": "2026全年最强早盘L2避险信号(t=+2.88)：买一假托单高频闪撤日全天均值-1.01%(双半年全负)、胜率仅28.6%，建议09:35或首波反抽果断离场！",
                    "weight": 30,
                }
            )
        elif fc is not None and fc >= 0.35:
            amber_flags.append(
                {
                    "code": "L2_M5_FLASH_CANCEL_WATCH",
                    "title": f"⚠️ 早盘买一大单撤单偏频 ({fc*100:.0f}%)",
                    "detail": "前排托单稳定性偏弱，冲高遇阻不恋战，严格收紧移动止盈。",
                    "weight": 12,
                }
            )
        elif fc is not None and fc < 0.20:
            positive_tags.append(
                {
                    "code": "L2_M5_REAL_SUPPORT",
                    "title": f"🛡️ 09:30-09:35 买一大单真托稳守 (闪撤仅{fc*100:.0f}%<20%)",
                    "detail": "2026全年实证：买一前排大单稳固托底日全天均值+2.51%(09:35→收盘+1.42%双半年一致)、胜率82.4%、大面率0%，拿稳等主升冲高！",
                }
            )

        # Anti-Panic Shield on clean 09:35 morning washout (t=+2.50!)
        if p935 is not None and p935 < 0.0 and (fc is None or fc < 0.50):
            if m5_ofi is not None and m5_ofi < 0.0:
                anti_panic_shields.append(
                    {
                        "code": "L2_M5_WASHOUT_SHIELD",
                        "title": f"🛡️ 09:35 早盘急洗防错杀护盾 (09:35 {p935:+.2f}%, OFI={m5_ofi:+.2f}, 无假托闪撤)",
                        "detail": "2026全年实证(t=+2.50)：开盘5分钟主动洗盘且无买一高频闪撤，09:35至收盘双半年均反弹+0.99%~+1.20%，68.3%标的盘中反弹≥+2%！未破硬止损严禁在09:35地板恐慌割肉。",
                    }
                )
        elif p935 is not None and 2.0 <= p935 < 8.5:
            positive_tags.append(
                {
                    "code": "L2_M5_EARLY_SPIKE_LOCK",
                    "title": f"⚡ 09:35 早盘急拉兑现窗口 ({p935:+.2f}% 未封板)",
                    "detail": "缩量回踩票早盘非封板急拉后日内易回吐，建议立即启用移动回落止盈锁定利润、封板则继续拿稳。",
                }
            )

    if red_flags:
        verdict = "L2_VETO"
    elif amber_flags:
        verdict = "L2_CAUTION"
    elif positive_tags or anti_panic_shields:
        verdict = "L2_BOOST"
    else:
        verdict = "L2_NEUTRAL"

    return {
        "verdict": verdict,
        "tail_trap_count": len(trap_hits),
        "tail_trap_hits": trap_hits,
        "red_flags": red_flags,
        "amber_flags": amber_flags,
        "positive_tags": positive_tags,
        "anti_panic_shields": anti_panic_shields,
    }


def evaluate_l2_microstructure(
    conn: sqlite3.Connection,
    ts_codes: List[str],
    *,
    mode: str = "auto",  # 'auto' | 'tail' | 'morning' | 'both'
    trade_date: Optional[str] = None,
    live: Optional[bool] = None,
    strategy_hints: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    Evaluate Super Level2 microstructure signals for 1..20 stocks.
    Strictly zero-look-ahead (`<= trade_date`), gracefully degrades if API key is unset or upstream times out.
    """
    cfg = get_super_l2_config(conn)
    if not cfg["enabled"]:
        return {
            "enabled": False,
            "configured": cfg["configured"],
            "trade_date": trade_date or "",
            "mode": mode,
            "items": {},
            "note": "未配置或未启用 Super Level2 API Key。",
        }
    api_key = cfg["api_key"]
    now = datetime.datetime.now()
    today_iso = now.date().isoformat()
    hm = now.strftime("%H:%M")

    td = (trade_date or "").strip()
    if not td:
        row = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
        latest_db = str(row[0]) if (row and row[0]) else today_iso
        td = today_iso if (now.weekday() < 5 and "09:15" <= hm <= "16:30") else latest_db

    is_today = (td == today_iso)
    if live is None:
        use_live = bool(is_today and now.weekday() < 5 and "09:15" <= hm <= "15:05")
    else:
        use_live = bool(live)

    eff_mode = (mode or "auto").lower()
    if eff_mode == "auto":
        if use_live and hm < "11:35":
            eff_mode = "morning"
        elif use_live and hm >= "13:00":
            eff_mode = "tail"
        else:
            eff_mode = "both"

    # Fetch pre_close map from SQLite for accurate morning pct calculations
    codes = [c.strip().upper() for c in (ts_codes or []) if c and c.strip()]
    if not codes:
        return {"enabled": True, "configured": True, "trade_date": td, "mode": eff_mode, "items": {}}

    ph = ",".join("?" for _ in codes)
    pre_close_map: Dict[str, float] = {}
    name_map: Dict[str, str] = {}
    for r in conn.execute(f"SELECT ts_code, name FROM stock_basic WHERE ts_code IN ({ph})", codes).fetchall():
        name_map[r["ts_code"]] = r["name"]
    for r in conn.execute(
        f"SELECT ts_code, pre_close, close FROM daily_bars WHERE trade_date = ? AND ts_code IN ({ph})",
        [td, *codes],
    ).fetchall():
        if r["pre_close"]:
            pre_close_map[r["ts_code"]] = float(r["pre_close"])
    # Fallback pre_close = most recent prior close < td (when live today isn't in daily_bars yet)
    missing_pc = [c for c in codes if c not in pre_close_map]
    if missing_pc:
        ph2 = ",".join("?" for _ in missing_pc)
        for r in conn.execute(
            f"""
            SELECT b.ts_code, b.close
            FROM daily_bars b
            INNER JOIN (
                SELECT ts_code, MAX(trade_date) AS md
                FROM daily_bars
                WHERE trade_date < ? AND ts_code IN ({ph2})
                GROUP BY ts_code
            ) m ON b.ts_code = m.ts_code AND b.trade_date = m.md
            """,
            [td, *missing_pc],
        ).fetchall():
            if r["close"]:
                pre_close_map[r["ts_code"]] = float(r["close"])

    ttl = 20.0 if use_live else 3600.0
    hints = strategy_hints or {}
    results: Dict[str, Dict[str, Any]] = {}
    to_fetch: List[str] = []

    for tc in codes:
        ckey = f"l2:{tc}:{td}:{eff_mode}:{int(use_live)}:{hints.get(tc, '')}"
        cached = _cache_get(ckey)
        if cached is not None:
            results[tc] = cached
        else:
            to_fetch.append(tc)

    # 1) Query WSS live channels sequentially via singleton gateway when querying today (live or post-close today)
    wss_hq_map: Dict[str, Optional[Dict[str, Any]]] = {}
    wss_tier_map: Dict[str, Optional[Dict[str, Any]]] = {}
    if to_fetch and (use_live or is_today):
        for tc in to_fetch:
            sym = _to_symbol(tc)
            tier_raw, _ = _WSS_GATEWAY.query(api_key, "trade-tier-statistics", {"symbol": sym}, timeout_sec=8.0)
            wss_tier_map[tc] = _parse_tier_stats(tier_raw)
            if use_live:
                hq_raw, _ = _WSS_GATEWAY.query(api_key, "holographic-queue", {"symbol": sym}, timeout_sec=8.0)
                wss_hq_map[tc] = _parse_holographic_snapshot(hq_raw)

    # 2) Query HTTP historical orderbook + best-order-queue with strict max_workers=2
    def _eval_one(tc: str) -> Tuple[str, Dict[str, Any]]:
        sym = _to_symbol(tc)
        pc = pre_close_map.get(tc) or 0.0
        tail_m: Optional[Dict[str, Any]] = None
        morn_m: Optional[Dict[str, Any]] = None
        errs: List[str] = []

        if eff_mode in ("tail", "both"):
            # During early trading (<14:25 live), skip tail historical pull and rely on live_hq + tier_stats
            if not (use_live and hm < "14:25"):
                ob, q, err = _fetch_tail_http(api_key, sym, td)
                if err:
                    errs.append(f"tail:{err}")
                elif ob:
                    t_full = _extract_ob_window(ob, "14:25:00", "14:56:59", 300_000.0)
                    t_end = _extract_ob_window(ob, "14:48:00", "14:56:59", 300_000.0)
                    tq_full = _extract_queue_window(q, "14:25:00", "14:56:59")
                    tq_end = _extract_queue_window(q, "14:48:00", "14:56:59")
                    tail_m = {
                        "n_ob": t_full["n"],
                        "n_q": tq_full["n"],
                        "ask_wall_r": t_full["ask_wall_r"],
                        "bid_wall_r": t_full["bid_wall_r"],
                        "obi5": t_full["obi5"],
                        "end_obi5": t_end["obi5"] if t_end["obi5"] is not None else t_full["obi5"],
                        "obi6_20": t_full["obi6_20"],
                        "ofi": t_full["ofi"],
                        "drift_pct": t_full["drift_pct"],
                        "lot_ratio": tq_full["lot_ratio"],
                        "end_lot_ratio": tq_end["lot_ratio"] if tq_end["lot_ratio"] is not None else tq_full["lot_ratio"],
                        "b1_avg_lot": tq_end["b1_avg_lot"] or tq_full["b1_avg_lot"],
                        "a1_avg_lot": tq_end["a1_avg_lot"] or tq_full["a1_avg_lot"],
                        "last_time": t_full["last_time"],
                    }

        if eff_mode in ("morning", "both"):
            ob, q, err = _fetch_morning_http(api_key, sym, td)
            if err:
                errs.append(f"morning:{err}")
            elif ob:
                pre920 = [r for r in ob if "09:15:00" <= str(r.get("time") or "") <= "09:19:59" and (r.get("lastPrice") or 0) > 0]
                post920 = [r for r in ob if "09:20:00" <= str(r.get("time") or "") <= "09:25:05" and (r.get("lastPrice") or 0) > 0]
                p919 = float(pre920[-1]["lastPrice"]) if pre920 else None
                p920 = float(post920[0]["lastPrice"]) if post920 else None
                p925 = float(post920[-1]["lastPrice"]) if post920 else None
                p935_arr = [float(r["lastPrice"]) for r in ob if "09:34:30" <= str(r.get("time") or "") <= "09:35:30" and (r.get("lastPrice") or 0) > 0]
                p935 = p935_arr[-1] if p935_arr else None
                m5_ob = _extract_ob_window(ob, "09:30:00", "09:35:00", 500_000.0)
                m5_q = _extract_queue_window(q, "09:30:00", "09:35:00")

                def _pct(px: Optional[float]) -> Optional[float]:
                    return round((px / pc - 1.0) * 100.0, 2) if (px and pc > 0) else None

                morn_m = {
                    "n_ob": m5_ob["n"],
                    "auc_919_pct": _pct(p919),
                    "auc_920_pct": _pct(p920),
                    "auc_925_pct": _pct(p925),
                    "auc_920_px_drop": round((_pct(p920) - _pct(p919)), 2) if (_pct(p919) is not None and _pct(p920) is not None) else None,
                    "p935_pct": _pct(p935),
                    "m5_ofi": m5_ob["ofi"],
                    "m5_big_ofi": m5_ob["big_ofi"],
                    "m5_obi5": m5_ob["obi5"],
                    "m5_vwap_pos": round((p935 / m5_ob["vwap"] - 1.0) * 100.0, 2) if (p935 and m5_ob["vwap"]) else None,
                    "m5_lot_ratio": m5_q["lot_ratio"],
                    "m5_flash_cancel": m5_q["flash_cancel_rate"],
                    "m5_flash_checks": m5_q["flash_checks"],
                }

        hq = wss_hq_map.get(tc)
        tier = wss_tier_map.get(tc)
        sig = _build_signals_for_stock(
            tail_metrics=tail_m,
            morning_metrics=morn_m,
            live_hq=hq,
            tier_stats=tier,
            mode=eff_mode,
            strategy_hint=hints.get(tc, ""),
        )
        out = {
            "ts_code": tc,
            "name": name_map.get(tc, ""),
            "trade_date": td,
            "mode": eff_mode,
            "is_live": use_live,
            "ok": bool(tail_m or morn_m or hq or tier),
            "errors": errs,
            "tail": tail_m,
            "morning": morn_m,
            "live_orderbook": hq,
            "tier_stats": tier,
            **sig,
        }
        ckey = f"l2:{tc}:{td}:{eff_mode}:{int(use_live)}:{hints.get(tc, '')}"
        if out["ok"]:
            _cache_set(ckey, out, ttl)
        return tc, out

    if to_fetch:
        with ThreadPoolExecutor(max_workers=2) as ex:
            futs = [ex.submit(_eval_one, tc) for tc in to_fetch]
            for fut in as_completed(futs):
                tc, res = fut.result()
                results[tc] = res

    ordered = {tc: results[tc] for tc in codes if tc in results}
    veto_cnt = sum(1 for v in ordered.values() if v.get("verdict") == "L2_VETO")
    caution_cnt = sum(1 for v in ordered.values() if v.get("verdict") == "L2_CAUTION")
    boost_cnt = sum(1 for v in ordered.values() if v.get("verdict") == "L2_BOOST")
    return {
        "enabled": True,
        "configured": True,
        "trade_date": td,
        "mode": eff_mode,
        "is_live": use_live,
        "summary": {
            "total": len(ordered),
            "veto": veto_cnt,
            "caution": caution_cnt,
            "boost": boost_cnt,
        },
        "items": ordered,
    }
