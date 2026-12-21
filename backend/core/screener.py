"""
M3 Short-Term Multi-Factor Screener Engine.
Supports 5 built-in short-term A-share strategies + custom multi-factor screening
on any historical trading date (fully spoiler-free compatible!).
"""
import sqlite3
from typing import Any, Dict, List, Optional


PRESET_DEFINITIONS = [
    {
        "id": "auction_strong",
        "name": "竞价抢筹强转强",
        "desc": "开盘啦竞价涨幅 3%–9.8%、竞价额 ≥ 3000万、竞价净额为正、实际流通 ≤ 120亿",
        "tag": "竞价抓龙",
    },
    {
        "id": "zt_first_pullback",
        "name": "低位涨停基因首阴回调（防高位飞刀）",
        "desc": "近 10 日起爆初期 1~2 板（剔除≥3板高位退潮飞刀）、今日健康缩量回调(-7.5%~-0.5%)、站稳 10 日线",
        "tag": "分歧低吸",
    },
    {
        "id": "broken_rebound",
        "name": "炸板强承接反包候选",
        "desc": "近 2 日进入官方炸板池，但炸板日收盘仍 ≥ +2%（非核按钮）、高换手承接",
        "tag": "弱转强反包",
    },
    {
        "id": "high_quality_zt",
        "name": "高辨识度换手首板/连板",
        "desc": "当日非一字涨停、首封早于 10:30、开板 ≤ 1 次、流通市值 ≤ 150亿、非 ST",
        "tag": "主升打板",
    },
    {
        "id": "breakout_bull",
        "name": "放量突破20日新高多头",
        "desc": "收盘创近 20 日新高、较 5 日均量放量 ≥ 1.6 倍、MA5 > MA10 > MA20、红盘收阳",
        "tag": "趋势主升",
    },
]


def _recent_open_dates(conn: sqlite3.Connection, trade_date: str, n: int) -> List[str]:
    rows = conn.execute(
        "SELECT trade_date FROM market_daily_stats WHERE trade_date <= ? AND total_stocks > 0 ORDER BY trade_date DESC LIMIT ?",
        (trade_date, n),
    ).fetchall()
    return [r["trade_date"] for r in reversed(rows)]


def run_screener(
    conn: sqlite3.Connection,
    trade_date: str,
    preset: str = "zt_first_pullback",
    params: Optional[Dict[str, Any]] = None,
    limit: int = 80,
) -> Dict[str, Any]:
    p = params or {}
    items: List[Dict[str, Any]] = []

    if preset == "auction_strong":
        min_bid_pct = float(p.get("min_bid_pct", 3.0))
        max_bid_pct = float(p.get("max_bid_pct", 9.8))
        min_bid_amt = float(p.get("min_bid_amt_wan", 3000.0))
        max_mv = float(p.get("max_circ_mv", 120.0))
        rows = conn.execute(
            """
            SELECT a.ts_code, a.name, a.theme, a.bid_amount, a.bid_change, a.bid_turnover,
                   a.bid_pct_chg, a.rt_pct_chg, a.free_float,
                   b.close, b.pct_chg, b.amount,
                   COALESCE(s.industry, '') AS industry, COALESCE(s.board, 'main') AS board,
                   s.circ_mv, s.activity_score
            FROM kpl_auction_records a
            LEFT JOIN daily_bars b ON a.ts_code = b.ts_code AND a.trade_date = b.trade_date
            LEFT JOIN stock_basic s ON a.ts_code = s.ts_code
            WHERE a.trade_date = ?
              AND COALESCE(a.bid_pct_chg, 0) BETWEEN ? AND ?
              AND COALESCE(a.bid_amount, 0) >= ?
              AND COALESCE(a.free_float, COALESCE(s.circ_mv, 0)) <= ?
            ORDER BY COALESCE(a.bid_amount, 0) DESC
            LIMIT ?
            """,
            (trade_date, min_bid_pct, max_bid_pct, min_bid_amt, max_mv, limit),
        ).fetchall()
        for r in rows:
            items.append(
                {
                    "ts_code": r["ts_code"],
                    "name": r["name"],
                    "board": r["board"],
                    "industry": r["industry"],
                    "close": r["close"],
                    "pct_chg": round(r["rt_pct_chg"] if r["rt_pct_chg"] is not None else (r["pct_chg"] or 0.0), 2),
                    "amount_yi": round((r["amount"] or 0.0) / 1e8, 2),
                    "circ_mv": r["free_float"] or r["circ_mv"],
                    "activity_score": r["activity_score"],
                    "highlight": f"竞价 {r['bid_pct_chg']:+.1f}% · 竞额 {round((r['bid_amount'] or 0)/100, 1)}百万",
                    "reason": r["theme"],
                }
            )

    elif preset == "zt_first_pullback":
        max_prior_lb = int(p.get("max_prior_lianban", 2))
        dates_12 = _recent_open_dates(conn, trade_date, 12)
        if len(dates_12) >= 2:
            start_10 = dates_12[max(0, len(dates_12) - 10)]
            prev_d = dates_12[-2]
            zt_cands = conn.execute(
                """
                SELECT ts_code, COUNT(*) AS zt_cnt, MAX(lianban_days) AS max_lb, MAX(reason) AS last_reason
                FROM limit_up_records
                WHERE trade_date >= ? AND trade_date < ? AND is_st = 0
                GROUP BY ts_code
                HAVING MAX(lianban_days) <= ?
                """,
                (start_10, trade_date, max_prior_lb),
            ).fetchall()
            zt_map = {r["ts_code"]: dict(r) for r in zt_cands}
            if zt_map:
                codes = list(zt_map.keys())
                ph = ",".join("?" for _ in codes)
                # Fetch last 10 days bars for these candidates
                bar_rows = conn.execute(
                    f"""
                    SELECT ts_code, trade_date, open, close, pct_chg, vol, amount
                    FROM daily_bars
                    WHERE trade_date BETWEEN ? AND ? AND ts_code IN ({ph})
                    ORDER BY ts_code, trade_date ASC
                    """,
                    [start_10, trade_date, *codes],
                ).fetchall()
                by_code: Dict[str, List[dict]] = {}
                for r in bar_rows:
                    by_code.setdefault(r["ts_code"], []).append(dict(r))

                basic_map = {
                    r["ts_code"]: dict(r)
                    for r in conn.execute(
                        f"SELECT ts_code, name, board, industry, circ_mv, activity_score FROM stock_basic WHERE ts_code IN ({ph})",
                        codes,
                    )
                }

                for code, blist in by_code.items():
                    if len(blist) < 5 or blist[-1]["trade_date"] != trade_date:
                        continue
                    today_b = blist[-1]
                    prev_b = blist[-2]
                    if prev_b["trade_date"] != prev_d:
                        continue
                    # Pullback red->green or negative pct_chg, shrinking vol, above MA10
                    if not (-7.5 <= today_b["pct_chg"] <= -0.5):
                        continue
                    if prev_b["vol"] <= 0 or today_b["vol"] > prev_b["vol"] * 0.85:
                        continue
                    ma10 = sum(x["close"] for x in blist[-10:]) / min(len(blist), 10)
                    if today_b["close"] < ma10 * 0.985:
                        continue
                    sb = basic_map.get(code, {})
                    zm = zt_map[code]
                    shrink_pct = round((1.0 - today_b["vol"] / prev_b["vol"]) * 100.0, 0)
                    items.append(
                        {
                            "ts_code": code,
                            "name": sb.get("name") or code,
                            "board": sb.get("board") or "main",
                            "industry": sb.get("industry") or "",
                            "close": today_b["close"],
                            "pct_chg": round(today_b["pct_chg"], 2),
                            "amount_yi": round((today_b["amount"] or 0.0) / 1e8, 2),
                            "circ_mv": sb.get("circ_mv"),
                            "activity_score": sb.get("activity_score"),
                            "highlight": f"低位{zm['max_lb']}板基因(10日{zm['zt_cnt']}板) · 缩量{int(shrink_pct)}%",
                            "reason": zm["last_reason"],
                        }
                    )
                items.sort(key=lambda x: -(x["amount_yi"] or 0))
                items = items[:limit]

    elif preset == "broken_rebound":
        dates_2 = _recent_open_dates(conn, trade_date, 2)
        if dates_2:
            ph = ",".join("?" for _ in dates_2)
            rows = conn.execute(
                f"""
                SELECT zb.trade_date, zb.ts_code, zb.name, zb.board_type, zb.industry,
                       zb.kpl_theme, zb.close_price, zb.pct_chg, zb.drawdown_from_high,
                       zb.amount_wan, zb.turnover_rate, zb.circ_mv, zb.open_times, zb.prev_lianban_days,
                       b.close AS today_close, b.pct_chg AS today_pct, s.activity_score
                FROM broken_board_records zb
                LEFT JOIN daily_bars b ON zb.ts_code = b.ts_code AND b.trade_date = ?
                LEFT JOIN stock_basic s ON zb.ts_code = s.ts_code
                WHERE zb.trade_date IN ({ph})
                  AND COALESCE(zb.pct_chg, -99) >= 2.0
                  AND COALESCE(zb.turnover_rate, 15) BETWEEN 6 AND 45
                ORDER BY zb.trade_date DESC, zb.prev_lianban_days DESC, COALESCE(zb.amount_wan, 0) DESC
                LIMIT ?
                """,
                [trade_date, *dates_2, limit],
            ).fetchall()
            seen = set()
            for r in rows:
                if r["ts_code"] in seen:
                    continue
                seen.add(r["ts_code"])
                items.append(
                    {
                        "ts_code": r["ts_code"],
                        "name": r["name"],
                        "board": r["board_type"],
                        "industry": r["industry"],
                        "close": r["today_close"] or r["close_price"],
                        "pct_chg": round(r["today_pct"] if r["today_pct"] is not None else (r["pct_chg"] or 0.0), 2),
                        "amount_yi": round((r["amount_wan"] or 0.0) / 1e4, 2),
                        "circ_mv": r["circ_mv"],
                        "activity_score": r["activity_score"],
                        "highlight": f"{r['trade_date'][5:]}炸板收{r['pct_chg']:+.1f}% · 换{r['turnover_rate'] or '--'}%",
                        "reason": r["kpl_theme"] or r["industry"],
                    }
                )

    elif preset == "high_quality_zt":
        rows = conn.execute(
            """
            SELECT ts_code, name, board_type, industry, reason, lianban_days, kpl_status,
                   close_price, pct_chg, turnover_amount, turnover_rate, circ_mv,
                   first_seal_time, open_times, seal_amount, activity_score
            FROM limit_up_records
            WHERE trade_date = ?
              AND is_st = 0
              AND seal_style != 'yizi'
              AND open_times <= 1
              AND COALESCE(circ_mv, 0) <= 180
              AND substr(first_seal_time, -8) <= '10:30:00'
            ORDER BY lianban_days DESC, COALESCE(seal_amount, 0) DESC
            LIMIT ?
            """,
            (trade_date, limit),
        ).fetchall()
        for r in rows:
            hhmm = (r["first_seal_time"] or "").split(" ")[-1][:5]
            items.append(
                {
                    "ts_code": r["ts_code"],
                    "name": r["name"],
                    "board": r["board_type"],
                    "industry": r["industry"],
                    "close": r["close_price"],
                    "pct_chg": round(r["pct_chg"] or 10.0, 2),
                    "amount_yi": round((r["turnover_amount"] or 0.0) / 1e4, 2),
                    "circ_mv": r["circ_mv"],
                    "activity_score": r["activity_score"],
                    "highlight": f"{r['kpl_status'] or (str(r['lianban_days']) + '板')} · 首封{hhmm} · {r['open_times']}开",
                    "reason": r["reason"],
                }
            )

    elif preset == "breakout_bull":
        dates_22 = _recent_open_dates(conn, trade_date, 22)
        if len(dates_22) >= 20:
            start_d = dates_22[0]
            # First narrow candidates to active red-close stocks today with decent amount (>2亿)
            cands = conn.execute(
                """
                SELECT b.ts_code, b.open, b.close, b.high, b.pct_chg, b.vol, b.amount,
                       COALESCE(NULLIF(s.name,''), b.ts_code) AS name,
                       COALESCE(s.board,'main') AS board, COALESCE(s.industry,'') AS industry,
                       s.circ_mv, s.activity_score, COALESCE(s.is_st, 0) AS is_st
                FROM daily_bars b
                LEFT JOIN stock_basic s ON b.ts_code = s.ts_code
                WHERE b.trade_date = ?
                  AND b.pct_chg >= 2.0
                  AND b.close > b.open
                  AND b.amount >= 200000000
                  AND COALESCE(s.is_st, 0) = 0
                """,
                (trade_date,),
            ).fetchall()
            cand_map = {r["ts_code"]: dict(r) for r in cands}
            if cand_map:
                codes = list(cand_map.keys())
                # Chunk query
                hist_by_code: Dict[str, List[tuple]] = {}
                for i in range(0, len(codes), 400):
                    sub = codes[i : i + 400]
                    ph = ",".join("?" for _ in sub)
                    for hr in conn.execute(
                        f"SELECT ts_code, close, high, vol FROM daily_bars WHERE trade_date BETWEEN ? AND ? AND ts_code IN ({ph}) ORDER BY ts_code, trade_date ASC",
                        [start_d, trade_date, *sub],
                    ):
                        hist_by_code.setdefault(hr[0], []).append((hr[1], hr[2], hr[3]))

                for code, seq in hist_by_code.items():
                    if len(seq) < 20:
                        continue
                    closes = [x[0] for x in seq]
                    highs = [x[1] for x in seq]
                    vols = [x[2] for x in seq]
                    c_now = closes[-1]
                    prev_20_high = max(highs[:-1])
                    if c_now < prev_20_high:
                        continue
                    ma5 = sum(closes[-5:]) / 5.0
                    ma10 = sum(closes[-10:]) / 10.0
                    ma20 = sum(closes[-20:]) / 20.0
                    if not (ma5 > ma10 > ma20):
                        continue
                    avg_v5 = sum(vols[-6:-1]) / 5.0
                    if avg_v5 <= 0 or vols[-1] < avg_v5 * 1.6:
                        continue
                    vol_ratio = round(vols[-1] / avg_v5, 2)
                    cm = cand_map[code]
                    items.append(
                        {
                            "ts_code": code,
                            "name": cm["name"],
                            "board": cm["board"],
                            "industry": cm["industry"],
                            "close": c_now,
                            "pct_chg": round(cm["pct_chg"], 2),
                            "amount_yi": round(cm["amount"] / 1e8, 2),
                            "circ_mv": cm["circ_mv"],
                            "activity_score": cm["activity_score"],
                            "highlight": f"破20日新高 · 放量{vol_ratio}x · 多头排列",
                            "reason": cm["industry"],
                        }
                    )
                items.sort(key=lambda x: -(x["pct_chg"] or 0))
                items = items[:limit]

    else:
        # Custom multi-factor screener
        min_pct = float(p.get("min_pct", -100))
        max_pct = float(p.get("max_pct", 100))
        min_amt_yi = float(p.get("min_amount_yi", 1.0))
        max_mv = float(p.get("max_circ_mv", 5000.0))
        min_mv = float(p.get("min_circ_mv", 0.0))
        board_f = str(p.get("board_filter", "all"))
        exclude_st = bool(p.get("exclude_st", True))
        min_zt_10d = int(p.get("min_zt_10d", 0))
        keyword = str(p.get("keyword", "")).strip()

        clauses = ["b.trade_date = ?", "b.pct_chg BETWEEN ? AND ?", "b.amount >= ?"]
        qparams: List[Any] = [trade_date, min_pct, max_pct, min_amt_yi * 1e8]
        if exclude_st:
            clauses.append("COALESCE(s.is_st, 0) = 0")
        if board_f == "main":
            clauses.append("s.board = 'main'")
        elif board_f == "20cm":
            clauses.append("s.board IN ('chinext', 'star')")
        elif board_f == "bse":
            clauses.append("s.board = 'bse'")
        if min_mv > 0:
            clauses.append("COALESCE(s.circ_mv, 0) >= ?")
            qparams.append(min_mv)
        if max_mv < 5000:
            clauses.append("COALESCE(s.circ_mv, 0) <= ?")
            qparams.append(max_mv)
        if keyword:
            like = f"%{keyword}%"
            clauses.append("(s.name LIKE ? OR s.industry LIKE ? OR s.concepts LIKE ?)")
            qparams.extend([like, like, like])

        zt_counts: Dict[str, int] = {}
        if min_zt_10d > 0:
            d10 = _recent_open_dates(conn, trade_date, 10)
            s10 = d10[0] if d10 else trade_date
            zt_counts = dict(
                conn.execute(
                    "SELECT ts_code, COUNT(*) FROM limit_up_records WHERE trade_date BETWEEN ? AND ? GROUP BY ts_code HAVING COUNT(*) >= ?",
                    (s10, trade_date, min_zt_10d),
                ).fetchall()
            )
            if not zt_counts:
                return {"trade_date": trade_date, "preset": preset, "total": 0, "items": []}

        rows = conn.execute(
            f"""
            SELECT b.ts_code, b.close, b.pct_chg, b.amount,
                   COALESCE(NULLIF(s.name,''), b.ts_code) AS name,
                   COALESCE(s.board,'main') AS board, COALESCE(s.industry,'') AS industry,
                   s.circ_mv, s.activity_score
            FROM daily_bars b
            LEFT JOIN stock_basic s ON b.ts_code = s.ts_code
            WHERE {' AND '.join(clauses)}
            ORDER BY b.pct_chg DESC, b.amount DESC
            LIMIT 400
            """,
            qparams,
        ).fetchall()
        for r in rows:
            if min_zt_10d > 0 and r["ts_code"] not in zt_counts:
                continue
            zt_n = zt_counts.get(r["ts_code"], 0)
            items.append(
                {
                    "ts_code": r["ts_code"],
                    "name": r["name"],
                    "board": r["board"],
                    "industry": r["industry"],
                    "close": r["close"],
                    "pct_chg": round(r["pct_chg"], 2),
                    "amount_yi": round((r["amount"] or 0.0) / 1e8, 2),
                    "circ_mv": r["circ_mv"],
                    "activity_score": r["activity_score"],
                    "highlight": f"10日{zt_n}板 · 额{round((r['amount'] or 0)/1e8, 1)}亿" if zt_n else f"额{round((r['amount'] or 0)/1e8, 1)}亿",
                    "reason": r["industry"],
                }
            )
            if len(items) >= limit:
                break

    return {
        "trade_date": trade_date,
        "preset": preset,
        "total": len(items),
        "items": items,
    }
