"""
Daily market sentiment, natural-turnover (excluding yizi) promotion & premium,
intraday scissors (close - open premium), broken-board, limit-down, and big-noodle precomputation engine.
Computes fast aggregate snapshots in `market_daily_stats` from `daily_bars` + `limit_up_records`.
"""
import json
import sqlite3
from collections import defaultdict
from typing import Callable, Dict, List, Optional, Set, Tuple

from backend.core.stock_utils import calc_limit_prices, classify_seal_style, parse_board_info


def _safe_round(val: Optional[float], digits: int = 2) -> Optional[float]:
    if val is None:
        return None
    return round(val, digits)


def recompute_market_sentiment(
    conn: sqlite3.Connection,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> int:
    """Recompute `market_daily_stats` across all dates present in limit_up_records or daily_bars."""
    if progress_cb:
        progress_cb(75, "正在加载交易日历与涨停记录...")

    # 1. Load open trading calendar ordered ascending -> build prev_open_date lookup
    cal_rows = conn.execute(
        "SELECT cal_date, pretrade_date FROM trade_calendar WHERE is_open = 1 ORDER BY cal_date ASC"
    ).fetchall()
    prev_trade_map: Dict[str, str] = {}
    open_dates_list: List[str] = []
    for row in cal_rows:
        d = row["cal_date"]
        open_dates_list.append(d)
        if row["pretrade_date"]:
            prev_trade_map[d] = row["pretrade_date"]
    for i in range(1, len(open_dates_list)):
        if open_dates_list[i] not in prev_trade_map:
            prev_trade_map[open_dates_list[i]] = open_dates_list[i - 1]

    # 2. Load stock_basic board & is_st map
    stock_board: Dict[str, Tuple[str, bool]] = {}
    for row in conn.execute("SELECT ts_code, board, is_st FROM stock_basic"):
        stock_board[row["ts_code"]] = (row["board"] or "main", bool(row["is_st"]))

    # 3. Load all limit_up_records grouped by date
    zt_by_date: Dict[str, List[dict]] = defaultdict(list)
    zt_non_st_codes_by_date: Dict[str, Set[str]] = defaultdict(set)
    zt_nat_codes_by_date: Dict[str, Set[str]] = defaultdict(set)
    zt_non_st_lb_by_date: Dict[str, Dict[str, int]] = defaultdict(dict)
    zt_nat_lb_by_date: Dict[str, Dict[str, int]] = defaultdict(dict)
    zt_all_codes_by_date: Dict[str, Set[str]] = defaultdict(set)

    cur = conn.execute(
        """
        SELECT trade_date, ts_code, name, lianban_days, reason, first_seal_time,
               open_times, auction_pct, pct_chg, board_type, seal_style, is_st
        FROM limit_up_records
        ORDER BY trade_date ASC, lianban_days DESC
        """
    )
    for r in cur:
        d = r["trade_date"]
        rec = dict(r)
        zt_by_date[d].append(rec)
        zt_all_codes_by_date[d].add(rec["ts_code"])
        if not rec["is_st"]:
            lb = int(rec["lianban_days"] or 1)
            zt_non_st_codes_by_date[d].add(rec["ts_code"])
            zt_non_st_lb_by_date[d][rec["ts_code"]] = lb
            if rec["seal_style"] != "yizi":
                zt_nat_codes_by_date[d].add(rec["ts_code"])
                zt_nat_lb_by_date[d][rec["ts_code"]] = lb

    if progress_cb:
        progress_cb(80, "正在扫描日K截面计算涨跌分布、自然换手溢价与剪刀差...")

    # 4. Single streaming pass over daily_bars ordered by trade_date
    bar_stats_by_date: Dict[str, dict] = {}
    seal_updates: List[Tuple[str, str, str]] = []
    # Also dynamically refine yizi detection from actual OHLC on the fly for next-day natural stats
    refined_yizi_by_date: Dict[str, Set[str]] = defaultdict(set)

    current_date: Optional[str] = None
    acc = None

    def _new_acc(d: str) -> dict:
        prev_d = prev_trade_map.get(d, "")
        prev_zt = zt_non_st_codes_by_date.get(prev_d, set())
        prev_yizi = refined_yizi_by_date.get(prev_d, set())
        prev_nat = (zt_nat_codes_by_date.get(prev_d, set()) - prev_yizi) if prev_yizi else zt_nat_codes_by_date.get(prev_d, set())
        return {
            "trade_date": d,
            "prev_d": prev_d,
            "prev_zt_codes": prev_zt,
            "prev_nat_zt_codes": prev_nat,
            "prev_lb_map": zt_non_st_lb_by_date.get(prev_d, {}),
            "today_zt_all": zt_all_codes_by_date.get(d, set()),
            "today_zt_non_st": zt_non_st_codes_by_date.get(d, set()),
            "total_stocks": 0,
            "up_count": 0,
            "down_count": 0,
            "flat_count": 0,
            "up_5_count": 0,
            "down_5_count": 0,
            "total_amount": 0.0,
            "broken_count": 0,
            "dt_count": 0,
            "big_noodle_count": 0,
            "prev_zt_pcts": [],
            "prev_zt_open_pcts": [],
            "nat_prev_zt_pcts": [],
            "nat_prev_zt_open_pcts": [],
            "prev_zt_red": 0,
            "prev_lb_pcts": [],
            "prev_lb_broken": 0,
            "today_zt_ohlc": {},
        }

    bar_cur = conn.execute(
        """
        SELECT trade_date, ts_code, open, high, low, close, pre_close, pct_chg, amount
        FROM daily_bars
        ORDER BY trade_date ASC
        """
    )

    for row in bar_cur:
        d = row[0]
        if d != current_date:
            if acc is not None:
                bar_stats_by_date[current_date] = acc
            current_date = d
            acc = _new_acc(d)

        ts_code = row[1]
        o, h, l, c, pre_c, pct, amt = row[2], row[3], row[4], row[5], row[6], row[7], row[8]

        acc["total_stocks"] += 1
        if pct > 0.0001:
            acc["up_count"] += 1
        elif pct < -0.0001:
            acc["down_count"] += 1
        else:
            acc["flat_count"] += 1

        if pct >= 5.0:
            acc["up_5_count"] += 1
        elif pct <= -5.0:
            acc["down_5_count"] += 1

        acc["total_amount"] += amt or 0.0

        board, is_st = stock_board.get(ts_code, (parse_board_info(ts_code)[1], False))
        in_today_zt = ts_code in acc["today_zt_all"]

        if in_today_zt:
            acc["today_zt_ohlc"][ts_code] = (o, h, l, c)
            if o > 0 and abs(h - l) < 0.005 and abs(o - c) < 0.005:
                refined_yizi_by_date[d].add(ts_code)

        # Inferred broken board & limit-down (skip IPO/no-limit days)
        if pre_c and pre_c > 0 and pct < 35.0:
            up_p, down_p = calc_limit_prices(pre_c, board, is_st)
            max_ratio = 0.30 if board == "bse" else (0.20 if board in ("chinext", "star") else (0.05 if is_st else 0.10))
            if not in_today_zt and not is_st:
                if h >= up_p - 0.005 and c < up_p - 0.005 and (h / pre_c) <= (1.0 + max_ratio + 0.015):
                    acc["broken_count"] += 1
            if not is_st and c <= down_p + 0.005 and pct <= -(max_ratio * 100.0 - 0.6):
                acc["dt_count"] += 1

            # Big noodle check: intraday surge >=7% and pullback from high >=7%, OR prev zt today <= -5%
            is_noodle = False
            if h > 0 and (h / pre_c - 1.0) >= 0.07 and (c / h - 1.0) <= -0.07:
                is_noodle = True
            elif ts_code in acc["prev_zt_codes"] and pct <= -5.0:
                is_noodle = True
            if is_noodle:
                acc["big_noodle_count"] += 1

        # Yesterday's limit-up / natural-turnover limit-up next-day performance
        if ts_code in acc["prev_zt_codes"]:
            acc["prev_zt_pcts"].append(pct)
            open_p = ((o / pre_c - 1.0) * 100.0) if (pre_c and pre_c > 0) else None
            if open_p is not None:
                acc["prev_zt_open_pcts"].append(open_p)
            if pct > 0:
                acc["prev_zt_red"] += 1
            if ts_code in acc["prev_nat_zt_codes"]:
                acc["nat_prev_zt_pcts"].append(pct)
                if open_p is not None:
                    acc["nat_prev_zt_open_pcts"].append(open_p)

        prev_lb = acc["prev_lb_map"].get(ts_code, 0)
        if prev_lb >= 2:
            acc["prev_lb_pcts"].append(pct)
            if ts_code not in acc["today_zt_non_st"]:
                acc["prev_lb_broken"] += 1

    if acc is not None and current_date is not None:
        bar_stats_by_date[current_date] = acc

    if progress_cb:
        progress_cb(90, "正在汇总自然换手晋级率、官方炸板池与封板形态...")

    official_broken_cnt: Dict[str, int] = dict(
        conn.execute("SELECT trade_date, COUNT(*) FROM broken_board_records GROUP BY trade_date").fetchall()
    )
    official_dt_cnt: Dict[str, int] = dict(
        conn.execute("SELECT trade_date, COUNT(*) FROM limit_down_records GROUP BY trade_date").fetchall()
    )

    # 5. Refine seal_style using actual OHLC & assemble market_daily_stats rows
    all_dates = sorted(set(zt_by_date.keys()) | set(bar_stats_by_date.keys()))
    stats_rows = []
    # Track final natural-turnover lianban map per date after OHLC seal refinement
    final_nat_lb_by_date: Dict[str, Dict[str, int]] = {}

    for d in all_dates:
        prev_d = prev_trade_map.get(d, "")
        recs = zt_by_date.get(d, [])
        b = bar_stats_by_date.get(d)
        ohlc_map = b["today_zt_ohlc"] if b else {}

        non_st_recs = []
        zt_st_count = 0
        zt_20cm_count = 0
        yizi_count = 0
        max_board = 0
        lianban_count = 0
        nat_lb_today: Dict[str, int] = {}

        for rec in recs:
            ts_code = rec["ts_code"]
            if ts_code in ohlc_map:
                o, h, l, c = ohlc_map[ts_code]
                refined = classify_seal_style(
                    rec["first_seal_time"],
                    int(rec["open_times"] or 0),
                    rec["auction_pct"],
                    rec["pct_chg"],
                    open_price=o,
                    low_price=l,
                    high_price=h,
                )
                if refined != rec["seal_style"]:
                    rec["seal_style"] = refined
                    seal_updates.append((refined, d, ts_code))

            if rec["is_st"]:
                zt_st_count += 1
            else:
                non_st_recs.append(rec)
                lb = int(rec["lianban_days"] or 1)
                if rec["board_type"] in ("chinext", "star"):
                    zt_20cm_count += 1
                if rec["seal_style"] == "yizi":
                    yizi_count += 1
                else:
                    nat_lb_today[ts_code] = lb
                if lb > max_board:
                    max_board = lb
                if lb >= 2:
                    lianban_count += 1

        final_nat_lb_by_date[d] = nat_lb_today
        zt_count = len(non_st_recs)
        nat_zt_count = len(nat_lb_today)

        max_board_stocks = [
            {
                "ts_code": r["ts_code"],
                "name": r["name"],
                "lianban_days": int(r["lianban_days"] or 1),
                "reason": r["reason"],
            }
            for r in non_st_recs
            if int(r["lianban_days"] or 1) == max_board and max_board > 0
        ][:5]

        # Promotion rates (all non-ST vs pure natural-turnover excluding yesterday's yizi)
        prev_lb_map = zt_non_st_lb_by_date.get(prev_d, {})
        prev_nat_lb_map = final_nat_lb_by_date.get(prev_d, zt_nat_lb_by_date.get(prev_d, {}))
        today_non_st_set = zt_non_st_codes_by_date.get(d, set())

        prev_1 = [c for c, lb in prev_lb_map.items() if lb == 1]
        prev_2 = [c for c, lb in prev_lb_map.items() if lb == 2]
        prev_3p = [c for c, lb in prev_lb_map.items() if lb >= 3]

        p1to2_den = len(prev_1)
        p1to2_num = sum(1 for c in prev_1 if c in today_non_st_set)
        p2to3_den = len(prev_2)
        p2to3_num = sum(1 for c in prev_2 if c in today_non_st_set)
        p3plus_den = len(prev_3p)
        p3plus_num = sum(1 for c in prev_3p if c in today_non_st_set)

        nat_prev_1 = [c for c, lb in prev_nat_lb_map.items() if lb == 1]
        nat_prev_2 = [c for c, lb in prev_nat_lb_map.items() if lb == 2]
        nat_p1to2_den = len(nat_prev_1)
        nat_p1to2_num = sum(1 for c in nat_prev_1 if c in today_non_st_set)
        nat_p2to3_den = len(nat_prev_2)
        nat_p2to3_num = sum(1 for c in nat_prev_2 if c in today_non_st_set)

        total_stocks = b["total_stocks"] if b else 0
        up_count = b["up_count"] if b else 0
        down_count = b["down_count"] if b else 0
        flat_count = b["flat_count"] if b else 0
        up_5_count = b["up_5_count"] if b else 0
        down_5_count = b["down_5_count"] if b else 0
        total_amount = round(b["total_amount"], 2) if b else 0.0
        has_official_zb = d in official_broken_cnt
        broken_count = official_broken_cnt[d] if has_official_zb else (b["broken_count"] if b else 0)
        broken_rate = round(broken_count / (zt_count + broken_count) * 100.0, 2) if (zt_count + broken_count) > 0 else 0.0
        dt_count = official_dt_cnt[d] if d in official_dt_cnt else (b["dt_count"] if b else 0)
        big_noodle_count = b["big_noodle_count"] if b else 0
        stats_src = "official_pool" if has_official_zb else "local_calc"

        prev_zt_avg_pct = (
            _safe_round(sum(b["prev_zt_pcts"]) / len(b["prev_zt_pcts"])) if (b and b["prev_zt_pcts"]) else None
        )
        prev_zt_open_avg_pct = (
            _safe_round(sum(b["prev_zt_open_pcts"]) / len(b["prev_zt_open_pcts"]))
            if (b and b["prev_zt_open_pcts"])
            else None
        )
        nat_prev_zt_avg_pct = (
            _safe_round(sum(b["nat_prev_zt_pcts"]) / len(b["nat_prev_zt_pcts"]))
            if (b and b["nat_prev_zt_pcts"])
            else prev_zt_avg_pct
        )
        nat_prev_zt_open_avg_pct = (
            _safe_round(sum(b["nat_prev_zt_open_pcts"]) / len(b["nat_prev_zt_open_pcts"]))
            if (b and b["nat_prev_zt_open_pcts"])
            else prev_zt_open_avg_pct
        )
        # Intraday scissors: close premium - open premium (negative = high open & dump / 兑现核按钮)
        prev_zt_intraday_scissors = (
            _safe_round(nat_prev_zt_avg_pct - nat_prev_zt_open_avg_pct)
            if (nat_prev_zt_avg_pct is not None and nat_prev_zt_open_avg_pct is not None)
            else None
        )
        prev_zt_red_rate = (
            _safe_round(b["prev_zt_red"] / len(b["prev_zt_pcts"]) * 100.0) if (b and b["prev_zt_pcts"]) else None
        )
        prev_lb_avg_pct = (
            _safe_round(sum(b["prev_lb_pcts"]) / len(b["prev_lb_pcts"])) if (b and b["prev_lb_pcts"]) else None
        )
        prev_lb_broken_count = b["prev_lb_broken"] if b else 0

        stats_rows.append(
            (
                d,
                total_stocks,
                up_count,
                down_count,
                flat_count,
                up_5_count,
                down_5_count,
                total_amount,
                zt_count,
                zt_st_count,
                zt_20cm_count,
                yizi_count,
                nat_zt_count,
                broken_count,
                broken_rate,
                dt_count,
                big_noodle_count,
                max_board,
                json.dumps(max_board_stocks, ensure_ascii=False),
                lianban_count,
                p1to2_num,
                p1to2_den,
                p2to3_num,
                p2to3_den,
                p3plus_num,
                p3plus_den,
                nat_p1to2_num,
                nat_p1to2_den,
                nat_p2to3_num,
                nat_p2to3_den,
                prev_zt_avg_pct,
                prev_zt_open_avg_pct,
                nat_prev_zt_avg_pct,
                nat_prev_zt_open_avg_pct,
                prev_zt_intraday_scissors,
                prev_zt_red_rate,
                prev_lb_avg_pct,
                prev_lb_broken_count,
                stats_src,
            )
        )

    if seal_updates:
        conn.executemany(
            "UPDATE limit_up_records SET seal_style = ? WHERE trade_date = ? AND ts_code = ?",
            seal_updates,
        )

    conn.executemany(
        """
        INSERT INTO market_daily_stats (
            trade_date, total_stocks, up_count, down_count, flat_count,
            up_5_count, down_5_count, total_amount,
            zt_count, zt_st_count, zt_20cm_count, yizi_count, nat_zt_count,
            broken_count, broken_rate, dt_count, big_noodle_count,
            max_board, max_board_stocks_json, lianban_count,
            p1to2_num, p1to2_den, p2to3_num, p2to3_den, p3plus_num, p3plus_den,
            nat_p1to2_num, nat_p1to2_den, nat_p2to3_num, nat_p2to3_den,
            prev_zt_avg_pct, prev_zt_open_avg_pct,
            nat_prev_zt_avg_pct, nat_prev_zt_open_avg_pct, prev_zt_intraday_scissors,
            prev_zt_red_rate, prev_lb_avg_pct, prev_lb_broken_count, stats_source
        ) VALUES (
            ?, ?, ?, ?, ?,
            ?, ?, ?,
            ?, ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?,
            ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?,
            ?, ?, ?,
            ?, ?, ?, ?
        )
        ON CONFLICT(trade_date) DO UPDATE SET
            total_stocks=excluded.total_stocks,
            up_count=excluded.up_count,
            down_count=excluded.down_count,
            flat_count=excluded.flat_count,
            up_5_count=excluded.up_5_count,
            down_5_count=excluded.down_5_count,
            total_amount=excluded.total_amount,
            zt_count=excluded.zt_count,
            zt_st_count=excluded.zt_st_count,
            zt_20cm_count=excluded.zt_20cm_count,
            yizi_count=excluded.yizi_count,
            nat_zt_count=excluded.nat_zt_count,
            broken_count=excluded.broken_count,
            broken_rate=excluded.broken_rate,
            dt_count=excluded.dt_count,
            big_noodle_count=excluded.big_noodle_count,
            max_board=excluded.max_board,
            max_board_stocks_json=excluded.max_board_stocks_json,
            lianban_count=excluded.lianban_count,
            p1to2_num=excluded.p1to2_num,
            p1to2_den=excluded.p1to2_den,
            p2to3_num=excluded.p2to3_num,
            p2to3_den=excluded.p2to3_den,
            p3plus_num=excluded.p3plus_num,
            p3plus_den=excluded.p3plus_den,
            nat_p1to2_num=excluded.nat_p1to2_num,
            nat_p1to2_den=excluded.nat_p1to2_den,
            nat_p2to3_num=excluded.nat_p2to3_num,
            nat_p2to3_den=excluded.nat_p2to3_den,
            prev_zt_avg_pct=excluded.prev_zt_avg_pct,
            prev_zt_open_avg_pct=excluded.prev_zt_open_avg_pct,
            nat_prev_zt_avg_pct=excluded.nat_prev_zt_avg_pct,
            nat_prev_zt_open_avg_pct=excluded.nat_prev_zt_open_avg_pct,
            prev_zt_intraday_scissors=excluded.prev_zt_intraday_scissors,
            prev_zt_red_rate=excluded.prev_zt_red_rate,
            prev_lb_avg_pct=excluded.prev_lb_avg_pct,
            prev_lb_broken_count=excluded.prev_lb_broken_count,
            stats_source=excluded.stats_source,
            updated_at=CURRENT_TIMESTAMP
        """,
        stats_rows,
    )
    conn.commit()

    if progress_cb:
        progress_cb(100, f"情绪与自然换手连板统计预计算完成，共 {len(stats_rows)} 个交易日")
    return len(stats_rows)
