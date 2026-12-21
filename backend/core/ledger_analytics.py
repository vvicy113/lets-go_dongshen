"""
V1.5 Broker Statement (交割单) Parser & Short-Term Behavior Attribution Engine:
- Universal CSV / Excel import with column mapping templates
- FIFO round-trip matching -> Win rate, Profit/Loss ratio, Holding days, Equity Curve vs Benchmark
- 2D Attribution Matrix: Emotion Phase x Personal P&L & Win Rate
- Pattern Tag Attribution (打板 / 弱转强 / 半路 / 分歧低吸 / 核按钮割肉)
"""
import hashlib
import io
import sqlite3
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Optional

import pandas as pd

from backend.core.stock_utils import normalize_ts_code


def compute_exec_hash(
    account_id: str,
    trade_date: str,
    trade_time: str,
    ts_code: str,
    side: str,
    price: float,
    qty: int,
) -> str:
    """Deterministic fingerprint to make statement / inbox / OCR imports 100% idempotent."""
    key = f"{account_id.strip()}|{trade_date.strip()}|{trade_time.strip()[:8]}|{ts_code.strip().upper()}|{side.strip().lower()}|{round(float(price), 3):.3f}|{int(qty)}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:24]


def _fmt_date_str(v: object) -> str:
    s = str(v or "").strip()
    if not s or s.lower() == "nan":
        return ""
    s = s.replace("/", "-").split(" ")[0]
    digits = "".join(ch for ch in s if ch.isdigit())
    if len(digits) == 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return s[:10]


def _safe_float(v: object, default: float = 0.0) -> float:
    if v is None:
        return default
    try:
        s = str(v).replace(",", "").strip()
        if not s or s.lower() in ("nan", "--", "none"):
            return default
        return float(s)
    except ValueError:
        return default


def _normalize_side(raw: object) -> Optional[str]:
    s = str(raw or "").strip().lower()
    if any(k in s for k in ("买", "buy", "证券买入", "申购")) or s == "b":
        return "buy"
    if any(k in s for k in ("卖", "sell", "证券卖出")) or s == "s":
        return "sell"
    return None


def parse_broker_file(
    file_bytes: bytes,
    filename: str,
    mapping: Dict[str, str],
) -> List[Dict[str, Any]]:
    lower = filename.lower()
    df = None
    if lower.endswith((".xlsx", ".xls")):
        try:
            df = pd.read_excel(io.BytesIO(file_bytes))
        except Exception:
            # Tonghuashun/broker exports often save GBK tab-separated text with a `.xls` extension
            df = None
    if df is None:
        for enc in ("utf-8-sig", "gb18030", "gbk", "utf-8"):
            try:
                text = file_bytes.decode(enc)
                lines = [ln for ln in text.splitlines() if ln.strip()]
                if not lines:
                    continue
                sep = "\t" if "\t" in lines[0] else ","
                df = pd.read_csv(io.StringIO("\n".join(lines)), sep=sep)
                break
            except Exception:
                continue
        if df is None:
            raise ValueError("无法解析上传的 CSV/Excel 文件编码")

    df.columns = [str(c).strip() for c in df.columns]
    cols = set(df.columns)

    def _pick(row: dict, key: str, fallbacks: List[str]) -> object:
        mapped = mapping.get(key, "")
        if mapped and mapped in cols:
            return row.get(mapped)
        for fb in fallbacks:
            if fb in cols:
                return row.get(fb)
        return None

    parsed: List[Dict[str, Any]] = []
    for row in df.to_dict(orient="records"):
        raw_side = _pick(row, "side", ["买卖标志", "业务名称", "操作", "方向", "side"])
        side = _normalize_side(raw_side)
        if not side:
            continue
        td = _fmt_date_str(_pick(row, "trade_date", ["成交日期", "发生日期", "日期", "trade_date"]))
        raw_code = str(_pick(row, "ts_code", ["证券代码", "股票代码", "代码", "ts_code"]) or "").strip()
        if not td or not raw_code or raw_code.lower() == "nan":
            continue
        ts_code = normalize_ts_code(raw_code)
        name = str(_pick(row, "name", ["证券名称", "股票名称", "名称", "name"]) or "").strip()
        price = abs(_safe_float(_pick(row, "price", ["成交均价", "成交价格", "价格", "price"]), 0.0))
        qty = int(round(abs(_safe_float(_pick(row, "qty", ["成交数量", "数量", "qty"]), 0.0))))
        if price <= 0 or qty <= 0:
            continue
        amt = abs(_safe_float(_pick(row, "amount", ["成交金额", "发生金额", "金额", "amount"]), price * qty))
        fee = abs(_safe_float(_pick(row, "fee", ["佣金", "手续费", "净佣金", "fee"]), 0.0))
        tax = abs(_safe_float(_pick(row, "tax", ["印花税", "税费", "tax"]), 0.0))
        t_time = str(_pick(row, "trade_time", ["成交时间", "时间", "trade_time"]) or "").strip()[:8]
        pattern_tag = str(_pick(row, "pattern_tag", ["模式标签", "标签", "pattern_tag"]) or "").strip()
        note = str(_pick(row, "note", ["备注", "说明", "note"]) or "").strip()

        parsed.append(
            {
                "trade_date": td,
                "trade_time": "" if t_time.lower() == "nan" else t_time,
                "ts_code": ts_code,
                "name": "" if name.lower() == "nan" else name,
                "side": side,
                "price": round(price, 3),
                "qty": qty,
                "amount": round(amt, 2),
                "fee": round(fee, 2),
                "tax": round(tax, 2),
                "pattern_tag": "" if pattern_tag.lower() == "nan" else pattern_tag,
                "note": "" if note.lower() == "nan" else note,
            }
        )
    return parsed


def _auto_emotion_regime(conn: sqlite3.Connection, trade_date: str) -> str:
    """Use user's marked emotion_phase first; fallback to objective market_daily_stats classification."""
    rev = conn.execute("SELECT emotion_phase FROM daily_reviews WHERE trade_date=?", (trade_date,)).fetchone()
    if rev and rev["emotion_phase"]:
        return rev["emotion_phase"]
    st = conn.execute(
        "SELECT zt_count, broken_rate, dt_count, prev_zt_avg_pct FROM market_daily_stats WHERE trade_date=?",
        (trade_date,),
    ).fetchone()
    if not st:
        return "未知"
    zt = st["zt_count"] or 0
    br = st["broken_rate"] or 0
    dt = st["dt_count"] or 0
    prem = st["prev_zt_avg_pct"] if st["prev_zt_avg_pct"] is not None else 0.0
    if zt >= 85 and prem >= 2.5:
        return "高潮"
    if zt >= 55 and prem >= 1.2 and br < 35:
        return "发酵"
    if dt >= 20 or prem <= -1.0:
        return "退潮"
    if zt <= 30 and dt >= 10:
        return "冰点"
    if br >= 38:
        return "分歧"
    return "混沌"


def compute_ledger_analytics(conn: sqlite3.Connection, account_id: str = "default_ledger") -> Dict[str, Any]:
    rows = conn.execute(
        """
        SELECT id, trade_date, trade_time, ts_code, name, side, price, qty, amount, fee, tax, pattern_tag, note,
               COALESCE(is_planned, 1) AS is_planned
        FROM trade_executions
        WHERE account_id = ?
        ORDER BY trade_date ASC, trade_time ASC, id ASC
        """,
        (account_id,),
    ).fetchall()
    trades = [dict(r) for r in rows]

    # FIFO round-trip matching per stock
    lots: Dict[str, Deque[Dict[str, Any]]] = defaultdict(deque)
    round_trips: List[Dict[str, Any]] = []
    daily_realized_pnl: Dict[str, float] = defaultdict(float)

    for tr in trades:
        code = tr["ts_code"]
        if tr["side"] == "buy":
            lots[code].append(
                {
                    "buy_date": tr["trade_date"],
                    "buy_price": tr["price"],
                    "qty": tr["qty"],
                    "fee_per_share": (tr["fee"] + tr["tax"]) / max(tr["qty"], 1),
                    "pattern_tag": tr["pattern_tag"] or "未分类",
                    "is_planned": int(tr.get("is_planned", 1)),
                    "name": tr["name"] or code,
                }
            )
        elif tr["side"] == "sell":
            rem = tr["qty"]
            sell_fee_per_share = (tr["fee"] + tr["tax"]) / max(tr["qty"], 1)
            while rem > 0 and lots[code]:
                lot = lots[code][0]
                matched = min(rem, lot["qty"])
                buy_cost = (lot["buy_price"] + lot["fee_per_share"]) * matched
                sell_rev = (tr["price"] - sell_fee_per_share) * matched
                pnl = round(sell_rev - buy_cost, 2)
                ret_pct = round(pnl / buy_cost * 100.0, 2) if buy_cost > 0 else 0.0
                round_trips.append(
                    {
                        "ts_code": code,
                        "name": lot["name"] or tr["name"] or code,
                        "buy_date": lot["buy_date"],
                        "sell_date": tr["trade_date"],
                        "buy_price": lot["buy_price"],
                        "sell_price": tr["price"],
                        "qty": matched,
                        "buy_cost": round(buy_cost, 2),
                        "pnl": pnl,
                        "return_pct": ret_pct,
                        "pattern_tag": tr["pattern_tag"] or lot["pattern_tag"] or "未分类",
                        "is_planned": lot["is_planned"],
                        "emotion_phase": _auto_emotion_regime(conn, lot["buy_date"]),
                    }
                )
                daily_realized_pnl[tr["trade_date"]] += pnl
                lot["qty"] -= matched
                rem -= matched
                if lot["qty"] <= 0:
                    lots[code].popleft()

    # Open remaining positions
    open_positions = []
    for code, q in lots.items():
        total_qty = sum(x["qty"] for x in q)
        if total_qty <= 0:
            continue
        total_cost = sum(x["buy_price"] * x["qty"] for x in q)
        avg_cost = round(total_cost / total_qty, 2)
        last_bar = conn.execute(
            "SELECT close, trade_date FROM daily_bars WHERE ts_code=? ORDER BY trade_date DESC LIMIT 1",
            (code,),
        ).fetchone()
        last_p = float(last_bar["close"]) if last_bar else avg_cost
        unrealized = round((last_p - avg_cost) * total_qty, 2)
        open_positions.append(
            {
                "ts_code": code,
                "name": q[0]["name"],
                "qty": total_qty,
                "cost_price": avg_cost,
                "last_price": last_p,
                "market_value": round(last_p * total_qty, 2),
                "unrealized_pnl": unrealized,
                "unrealized_pct": round((last_p / avg_cost - 1.0) * 100.0, 2) if avg_cost > 0 else 0.0,
            }
        )

    # Summary KPIs
    wins = [r for r in round_trips if r["pnl"] > 0]
    losses = [r for r in round_trips if r["pnl"] <= 0]
    total_pnl = round(sum(r["pnl"] for r in round_trips), 2)
    win_rate = round(len(wins) / len(round_trips) * 100.0, 1) if round_trips else 0.0
    avg_win = round(sum(r["pnl"] for r in wins) / len(wins), 2) if wins else 0.0
    avg_loss = round(abs(sum(r["pnl"] for r in losses) / len(losses)), 2) if losses else 0.0
    pl_ratio = round(avg_win / avg_loss, 2) if avg_loss > 0 else (99.0 if avg_win > 0 else 0.0)
    total_fee_tax = round(sum(t["fee"] + t["tax"] for t in trades), 2)

    # Equity curve paired with SH index benchmark
    sorted_dates = sorted(daily_realized_pnl.keys())
    equity_curve = []
    cum_pnl = 0.0
    peak = 0.0
    max_dd = 0.0
    idx_base = None
    for d in sorted_dates:
        cum_pnl = round(cum_pnl + daily_realized_pnl[d], 2)
        peak = max(peak, cum_pnl)
        max_dd = min(max_dd, cum_pnl - peak)
        idx_r = conn.execute(
            "SELECT close FROM index_daily WHERE ts_code='000001.SH' AND trade_date<=? ORDER BY trade_date DESC LIMIT 1",
            (d,),
        ).fetchone()
        sh_ret = None
        if idx_r:
            if idx_base is None:
                idx_base = float(idx_r["close"])
            sh_ret = round((float(idx_r["close"]) / idx_base - 1.0) * 100.0, 2) if idx_base > 0 else 0.0
        equity_curve.append(
            {
                "trade_date": d,
                "daily_pnl": round(daily_realized_pnl[d], 2),
                "cum_pnl": cum_pnl,
                "sh_index_pct": sh_ret,
            }
        )

    # 2D Attribution Matrix: Emotion Phase x P&L / Win Rate
    emo_buckets: Dict[str, List[dict]] = defaultdict(list)
    pat_buckets: Dict[str, List[dict]] = defaultdict(list)
    for rt in round_trips:
        emo_buckets[rt["emotion_phase"]].append(rt)
        pat_buckets[rt["pattern_tag"]].append(rt)

    phase_order = ["冰点", "启动", "发酵", "高潮", "分歧", "退潮", "混沌", "未知"]
    emotion_matrix = []
    for ph in phase_order:
        bl = emo_buckets.get(ph, [])
        if not bl:
            continue
        w = sum(1 for x in bl if x["pnl"] > 0)
        emotion_matrix.append(
            {
                "emotion_phase": ph,
                "count": len(bl),
                "win_rate": round(w / len(bl) * 100.0, 1),
                "total_pnl": round(sum(x["pnl"] for x in bl), 2),
                "avg_return_pct": round(sum(x["return_pct"] for x in bl) / len(bl), 2),
            }
        )

    pattern_matrix = []
    for tag, bl in sorted(pat_buckets.items(), key=lambda kv: -len(kv[1])):
        w = sum(1 for x in bl if x["pnl"] > 0)
        pattern_matrix.append(
            {
                "pattern_tag": tag,
                "count": len(bl),
                "win_rate": round(w / len(bl) * 100.0, 1),
                "total_pnl": round(sum(x["pnl"] for x in bl), 2),
                "avg_return_pct": round(sum(x["return_pct"] for x in bl) / len(bl), 2),
            }
        )

    # Planned vs Impulse (计划内 vs 计划外临时上头) Audit
    planned_audit = []
    for flag, label in ((1, "计划内执行"), (0, "计划外临时上头")):
        bl = [x for x in round_trips if int(x.get("is_planned", 1)) == flag]
        w = sum(1 for x in bl if x["pnl"] > 0)
        planned_audit.append(
            {
                "is_planned": flag,
                "label": label,
                "count": len(bl),
                "win_rate": round(w / len(bl) * 100.0, 1) if bl else 0.0,
                "total_pnl": round(sum(x["pnl"] for x in bl), 2),
                "avg_return_pct": round(sum(x["return_pct"] for x in bl) / len(bl), 2) if bl else 0.0,
            }
        )

    # Position Size Trap Audit (轻仓赚 vs 重仓亏)
    costs = sorted(x["buy_cost"] for x in round_trips if x.get("buy_cost", 0) > 0)
    if len(costs) >= 6:
        t1 = costs[len(costs) // 3]
        t2 = costs[(2 * len(costs)) // 3]
        tiers_def = [
            ("轻仓", 0.0, t1, f"≤{t1 / 1e4:.1f}万"),
            ("中仓", t1, t2, f"{t1 / 1e4:.1f}~{t2 / 1e4:.1f}万"),
            ("重仓", t2, 1e15, f">{t2 / 1e4:.1f}万"),
        ]
    else:
        tiers_def = [
            ("轻仓", 0.0, 30000.0, "≤3万"),
            ("中仓", 30000.0, 100000.0, "3~10万"),
            ("重仓", 100000.0, 1e15, ">10万"),
        ]

    position_size_audit = []
    for name_t, lo, hi, range_lbl in tiers_def:
        bl = [x for x in round_trips if lo < x.get("buy_cost", 0) <= hi]
        w = sum(1 for x in bl if x["pnl"] > 0)
        position_size_audit.append(
            {
                "tier": name_t,
                "range_label": range_lbl,
                "count": len(bl),
                "win_rate": round(w / len(bl) * 100.0, 1) if bl else 0.0,
                "total_pnl": round(sum(x["pnl"] for x in bl), 2),
                "avg_return_pct": round(sum(x["return_pct"] for x in bl) / len(bl), 2) if bl else 0.0,
            }
        )
    light_ret = position_size_audit[0]["avg_return_pct"] if position_size_audit[0]["count"] > 0 else None
    heavy_ret = position_size_audit[2]["avg_return_pct"] if position_size_audit[2]["count"] > 0 else None
    position_trap_warning = bool(
        light_ret is not None and heavy_ret is not None and light_ret > 0 and heavy_ret < 0
    )

    return {
        "account_id": account_id,
        "summary": {
            "total_trades": len(trades),
            "round_trips": len(round_trips),
            "total_realized_pnl": total_pnl,
            "win_rate": win_rate,
            "pl_ratio": pl_ratio,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "max_drawdown_yuan": round(abs(max_dd), 2),
            "total_fee_tax": total_fee_tax,
        },
        "equity_curve": equity_curve,
        "emotion_matrix": emotion_matrix,
        "pattern_matrix": pattern_matrix,
        "planned_audit": planned_audit,
        "position_size_audit": position_size_audit,
        "position_trap_warning": position_trap_warning,
        "open_positions": open_positions,
        "round_trips": list(reversed(round_trips))[:100],
    }
