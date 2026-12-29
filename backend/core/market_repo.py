"""Unified MarketDataRepository for post-market review, charting, theme heatmaps, and search."""
import json
import math
import sqlite3
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from backend.core.regulatory import calc_regulatory_status, compute_multi_board_summary
from backend.core.stock_utils import calc_limit_prices, extract_reason_themes, parse_board_info


THEME_CLUSTER_RULES = [
    ("AI与算力", ("DeepSeek", "AI", "人工智能", "算力", "大模型", "智能体", "语料", "智谱", "CPO", "光模块", "服务器", "液冷", "数据中心", "东数西算")),
    ("机器人产业链", ("人形机器人", "机器人", "减速器", "丝杠", "机器视觉", "传感器", "工业母机", "谐波", "灵巧手", "PEEK")),
    ("半导体芯片", ("芯片", "半导体", "光刻机", "光刻胶", "存储", "先进封装", "EDA", "国产替代", "集成电路", "算力芯片")),
    ("华为与消费电子", ("华为", "鸿蒙", "海思", "消费电子", "折叠屏", "果链", "苹果", "AI手机", "AI眼镜", "眼镜")),
    ("商业航天与低空", ("商业航天", "卫星", "低空经济", "飞行汽车", "eVTOL", "无人机", "通航", "军工")),
    ("新能源与固态电池", ("固态电池", "锂电池", "新能源车", "汽车零部件", "储能", "光伏", "风电", "充电桩", "高压快充", "氢能")),
    ("大消费与首发经济", ("消费", "首发经济", "谷子经济", "IP经济", "冰雪经济", "食品", "餐饮", "旅游", "零售", "免税", "预制菜", "电商", "跨境电商")),
    ("并购重组与国企改革", ("并购重组", "资产重组", "股权转让", "实控人变更", "借壳", "国企改革", "央企", "化债", "破净")),
    ("医药医疗", ("医药", "创新药", "中药", "医疗器械", "AI医疗", "减肥药", "流感", "合成生物")),
    ("大金融与互金", ("券商", "证券", "多元金融", "互联网金融", "金融科技", "跨境支付", "数字货币", "稳定币", "保险")),
]


def _cluster_theme_name(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return s
    for group_name, kws in THEME_CLUSTER_RULES:
        for kw in kws:
            if kw.lower() in s.lower():
                return group_name
    return s


def _pct(num: int, den: int) -> Optional[float]:
    if not den:
        return None
    return round(num / den * 100.0, 1)


def get_available_dates(conn: sqlite3.Connection) -> Dict[str, Any]:
    rows = conn.execute(
        """
        SELECT trade_date, total_stocks, zt_count
        FROM market_daily_stats
        ORDER BY trade_date ASC
        """
    ).fetchall()
    all_dates = [r["trade_date"] for r in rows]
    full_dates = [r["trade_date"] for r in rows if (r["total_stocks"] or 0) > 0]
    latest_full = full_dates[-1] if full_dates else (all_dates[-1] if all_dates else "")
    latest_any = all_dates[-1] if all_dates else ""
    return {
        "dates": all_dates,
        "full_bar_dates": full_dates,
        "latest_date": latest_full,
        "latest_any_date": latest_any,
        "min_date": all_dates[0] if all_dates else "",
        "total_days": len(all_dates),
    }


def _adjacent_dates(conn: sqlite3.Connection, trade_date: str) -> Tuple[Optional[str], Optional[str]]:
    prev_row = conn.execute(
        "SELECT trade_date FROM market_daily_stats WHERE trade_date < ? ORDER BY trade_date DESC LIMIT 1",
        (trade_date,),
    ).fetchone()
    next_row = conn.execute(
        "SELECT trade_date FROM market_daily_stats WHERE trade_date > ? ORDER BY trade_date ASC LIMIT 1",
        (trade_date,),
    ).fetchone()
    return (
        prev_row["trade_date"] if prev_row else None,
        next_row["trade_date"] if next_row else None,
    )


def get_daily_overview(conn: sqlite3.Connection, trade_date: str) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM market_daily_stats WHERE trade_date = ?", (trade_date,)
    ).fetchone()
    if not row:
        return None

    data = dict(row)
    prev_date, next_date = _adjacent_dates(conn, trade_date)
    data["prev_trade_date"] = prev_date
    data["next_trade_date"] = next_date

    try:
        data["max_board_stocks"] = json.loads(data.pop("max_board_stocks_json", "[]"))
    except Exception:
        data["max_board_stocks"] = []

    # Previous day amount delta (in Yuan)
    prev_amount = None
    if prev_date:
        pr = conn.execute(
            "SELECT total_amount, zt_count, max_board FROM market_daily_stats WHERE trade_date = ?",
            (prev_date,),
        ).fetchone()
        if pr:
            prev_amount = pr["total_amount"]
            data["prev_zt_count"] = pr["zt_count"]
            data["prev_max_board"] = pr["max_board"]

    data["amount_delta"] = (
        round(data["total_amount"] - prev_amount, 2)
        if (prev_amount and prev_amount > 0 and data["total_amount"] > 0)
        else None
    )

    data["promo_1to2_rate"] = _pct(data["p1to2_num"], data["p1to2_den"])
    data["promo_2to3_rate"] = _pct(data["p2to3_num"], data["p2to3_den"])
    data["promo_3plus_rate"] = _pct(data["p3plus_num"], data["p3plus_den"])
    data["nat_promo_1to2_rate"] = _pct(data.get("nat_p1to2_num") or 0, data.get("nat_p1to2_den") or 0)
    data["nat_promo_2to3_rate"] = _pct(data.get("nat_p2to3_num") or 0, data.get("nat_p2to3_den") or 0)

    rev = conn.execute(
        "SELECT emotion_phase, kaipanla_text, main_themes_note, tomorrow_plan FROM daily_reviews WHERE trade_date = ?",
        (trade_date,),
    ).fetchone()
    data["emotion_phase"] = rev["emotion_phase"] if rev else ""
    data["has_review"] = bool(rev and (rev["kaipanla_text"] or rev["main_themes_note"] or rev["tomorrow_plan"]))

    # Major indices snapshot for trade_date
    idx_rows = conn.execute(
        """
        SELECT ts_code, name, close, pct_chg, amount
        FROM index_daily
        WHERE trade_date = ?
        ORDER BY CASE ts_code
            WHEN '000001.SH' THEN 1
            WHEN '399001.SZ' THEN 2
            WHEN '399006.SZ' THEN 3
            WHEN '000688.SH' THEN 4
            WHEN '899050.BJ' THEN 5
            WHEN '000852.SH' THEN 6
            ELSE 9 END
        """,
        (trade_date,),
    ).fetchall()
    data["indices"] = [dict(r) for r in idx_rows]

    # Broken board summary stats (official pool if synced, else null)
    zb_agg = conn.execute(
        """
        SELECT COUNT(*) AS cnt,
               AVG(pct_chg) AS avg_pct,
               SUM(CASE WHEN prev_lianban_days >= 2 THEN 1 ELSE 0 END) AS high_lb_broken
        FROM broken_board_records
        WHERE trade_date = ?
        """,
        (trade_date,),
    ).fetchone()
    if zb_agg and zb_agg["cnt"] > 0:
        data["broken_source"] = "official"
        data["broken_avg_pct"] = round(zb_agg["avg_pct"], 2) if zb_agg["avg_pct"] is not None else None
        data["high_board_broken_count"] = zb_agg["high_lb_broken"] or 0
    else:
        data["broken_source"] = "inferred"
        data["broken_avg_pct"] = None
        data["high_board_broken_count"] = 0

    return data


def get_sentiment_curve(
    conn: sqlite3.Connection, end_date: str, days: int = 60
) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT s.trade_date, s.total_amount, s.up_count, s.down_count,
               s.zt_count, s.zt_20cm_count, s.broken_count, s.broken_rate,
               s.dt_count, s.big_noodle_count, s.max_board, s.lianban_count,
               s.p1to2_num, s.p1to2_den, s.p2to3_num, s.p2to3_den,
               s.prev_zt_avg_pct, s.nat_prev_zt_avg_pct, s.prev_zt_intraday_scissors, s.prev_lb_avg_pct,
               COALESCE(r.emotion_phase, '') AS emotion_phase
        FROM market_daily_stats s
        LEFT JOIN daily_reviews r ON s.trade_date = r.trade_date
        WHERE s.trade_date <= ?
        ORDER BY s.trade_date DESC
        LIMIT ?
        """,
        (end_date, days),
    ).fetchall()
    out = []
    for r in reversed(rows):
        d = dict(r)
        d["promo_1to2_rate"] = _pct(d["p1to2_num"], d["p1to2_den"])
        d["promo_2to3_rate"] = _pct(d["p2to3_num"], d["p2to3_den"])
        d["amount_yi"] = round((d["total_amount"] or 0.0) / 1e8, 1)
        out.append(d)
    return out


def get_limit_up_ladder(
    conn: sqlite3.Connection,
    trade_date: str,
    include_st: bool = False,
    board_filter: str = "all",
    exclude_yizi: bool = False,
    natural_only: bool = False,
    sort_by: str = "first_seal_time",
) -> Dict[str, Any]:
    clauses = ["r.trade_date = ?"]
    params: List[Any] = [trade_date]

    if not include_st:
        clauses.append("r.is_st = 0")
    if board_filter == "20cm":
        clauses.append("r.board_type IN ('chinext', 'star')")
    elif board_filter == "main":
        clauses.append("r.board_type = 'main'")
    elif board_filter == "bse":
        clauses.append("r.board_type = 'bse'")
    if exclude_yizi:
        clauses.append("r.seal_style != 'yizi'")
    if natural_only:
        clauses.append("(r.is_natural_zt = 1 OR r.seal_style != 'yizi')")

    order_map = {
        "first_seal_time": "r.lianban_days DESC, r.first_seal_time ASC, COALESCE(r.seal_amount, 0) DESC",
        "seal_amount": "r.lianban_days DESC, COALESCE(r.seal_amount, 0) DESC, r.first_seal_time ASC",
        "max_seal_amount": "r.lianban_days DESC, COALESCE(r.lu_limit_order, r.seal_amount, 0) DESC, COALESCE(r.seal_amount, 0) DESC",
        "board_turnover": "r.lianban_days DESC, COALESCE(r.board_turnover_amount, 0) DESC, COALESCE(r.turnover_amount, 0) DESC",
        "popularity_rank": "r.lianban_days DESC, COALESCE(r.popularity_rank, 99999) ASC",
        "turnover_amount": "r.lianban_days DESC, COALESCE(r.turnover_amount, 0) DESC",
        "auction_pct": "r.lianban_days DESC, COALESCE(r.auction_pct, -99) DESC",
    }
    order_sql = order_map.get(sort_by, order_map["first_seal_time"])

    rows = conn.execute(
        f"""
        SELECT r.trade_date, r.ts_code, r.name, r.lianban_days, r.popularity_rank,
               COALESCE(NULLIF(r.industry, ''), sb.industry, '') AS industry,
               r.reason, r.first_seal_time, r.last_seal_time, r.open_times, r.seal_amount,
               r.main_net_flow, r.close_price, r.pct_chg, r.turnover_amount, r.turnover_rate,
               r.circ_mv, r.auction_pct, r.auction_amount, r.activity_score,
               COALESCE(NULLIF(r.concepts, ''), sb.concepts, '') AS concepts,
               r.board_type, r.seal_style, r.is_st,
               r.kpl_status, r.kpl_theme, r.is_natural_zt, r.lu_limit_order, r.free_float,
               r.board_turnover_amount, r.post_seal_turnover_amount, r.seal_retain_ratio
        FROM limit_up_records r
        LEFT JOIN stock_basic sb ON r.ts_code = sb.ts_code
        WHERE {' AND '.join(clauses)}
        ORDER BY {order_sql}
        """,
        params,
    ).fetchall()

    from backend.core.concept_repo import is_noise_concept, split_concept_text

    # Build concept heat map across today's limit-up records to rank each stock's concepts
    raw_stock_concepts: Dict[str, List[str]] = {}
    concept_heat: Dict[str, int] = defaultdict(int)
    for r in rows:
        c_order: List[str] = []
        for src_txt in (r["kpl_theme"] or "", r["concepts"] or ""):
            for tag in split_concept_text(src_txt):
                if not is_noise_concept(tag) and tag not in c_order:
                    c_order.append(tag)
        for rt in extract_reason_themes(r["reason"] or ""):
            if not is_noise_concept(rt) and rt not in c_order:
                c_order.insert(0, rt)
        raw_stock_concepts[r["ts_code"]] = c_order
        for tag in set(c_order):
            concept_heat[tag] += 1

    mb_summary = compute_multi_board_summary(conn, trade_date, lookback_days=15)
    mb_tag_map = mb_summary["tag_map"]
    trend_leaders = mb_summary["trend_leaders"]

    from backend.core.zt_metrics import compute_zt_derived_metrics

    tiers_map: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    flat_items: List[Dict[str, Any]] = []

    for r in rows:
        item = dict(r)
        # Shorten HH:MM:SS from full timestamp
        fs = item.get("first_seal_time") or ""
        ls = item.get("last_seal_time") or ""
        item["first_seal_hhmm"] = fs.split(" ")[-1][:5] if fs else ""
        item["last_seal_hhmm"] = ls.split(" ")[-1][:5] if ls else ""
        item["reason_themes"] = extract_reason_themes(item.get("reason") or "")
        kpl_set = set(split_concept_text(item.get("kpl_theme") or "")) | set(item["reason_themes"])
        ranked_concepts = sorted(
            raw_stock_concepts.get(item["ts_code"], []),
            key=lambda c: (0 if c in kpl_set else 1, -concept_heat.get(c, 0), c),
        )
        if item.get("industry") and item["industry"] not in ranked_concepts:
            ranked_concepts.append(item["industry"])
        item["concepts_list"] = ranked_concepts[:8]
        lb_val = int(item["lianban_days"] or 1)
        item["multi_board_tag"] = mb_tag_map.get(item["ts_code"], "") or (
            item["kpl_status"] if ("天" in (item.get("kpl_status") or "")) else ""
        )
        # Attach derived max-seal / board-turnover / seal-ratio quality metrics
        derived = compute_zt_derived_metrics(
            seal_amount=item.get("seal_amount"),
            max_seal_amount=item.get("lu_limit_order"),
            turnover_amount=item.get("turnover_amount"),
            board_turnover_amount=item.get("board_turnover_amount"),
            post_seal_turnover_amount=item.get("post_seal_turnover_amount"),
            circ_mv=item.get("circ_mv"),
            free_float=item.get("free_float"),
            open_times=int(item.get("open_times") or 0),
            seal_style=str(item.get("seal_style") or ""),
        )
        item.update(derived)
        # Compute regulatory deviation countdown for all >=2 boards or multi-board trend leaders
        if lb_val >= 2 or item["multi_board_tag"]:
            item["regulatory"] = calc_regulatory_status(conn, item["ts_code"], trade_date, item.get("board_type"))
        else:
            item["regulatory"] = None
        tiers_map[lb_val].append(item)
        flat_items.append(item)

    tiers = [
        {"lianban_days": lb, "count": len(tiers_map[lb]), "stocks": tiers_map[lb]}
        for lb in sorted(tiers_map.keys(), reverse=True)
    ]
    return {
        "trade_date": trade_date,
        "total": len(flat_items),
        "tiers": tiers,
        "items": flat_items,
        "trend_leaders": trend_leaders,
    }


def get_broken_board_tracker(conn: sqlite3.Connection, trade_date: str) -> Dict[str, Any]:
    prev_date, _ = _adjacent_dates(conn, trade_date)
    prev_lb_broken: List[Dict[str, Any]] = []
    prev_lb_promoted_count = 0

    if prev_date:
        today_zt_set = {
            r["ts_code"]
            for r in conn.execute(
                "SELECT ts_code FROM limit_up_records WHERE trade_date = ? AND is_st = 0",
                (trade_date,),
            )
        }
        prev_lbs = conn.execute(
            """
            SELECT r.ts_code, r.name, r.lianban_days, r.reason, r.industry,
                   r.board_type, r.circ_mv,
                   b.open, b.high, b.low, b.close, b.pre_close, b.pct_chg, b.amount
            FROM limit_up_records r
            LEFT JOIN daily_bars b ON r.ts_code = b.ts_code AND b.trade_date = ?
            WHERE r.trade_date = ? AND r.is_st = 0 AND r.lianban_days >= 2
            ORDER BY r.lianban_days DESC, COALESCE(b.pct_chg, 0) ASC
            """,
            (trade_date, prev_date),
        ).fetchall()

        for r in prev_lbs:
            if r["ts_code"] in today_zt_set:
                prev_lb_promoted_count += 1
                continue
            item = dict(r)
            pre_c = item.get("pre_close") or 0.0
            o = item.get("open") or 0.0
            item["open_pct"] = round((o / pre_c - 1.0) * 100.0, 2) if pre_c > 0 and o > 0 else None
            item["amount_yi"] = round((item.get("amount") or 0.0) / 1e8, 2)
            prev_lb_broken.append(item)

    # Build prev_lb_map to annotate high-board broken stocks
    prev_lb_map: Dict[str, int] = {}
    if prev_date:
        prev_lb_map = {
            r["ts_code"]: int(r["lianban_days"] or 1)
            for r in conn.execute(
                "SELECT ts_code, lianban_days FROM limit_up_records WHERE trade_date = ? AND is_st = 0",
                (prev_date,),
            )
        }

    # Prefer official broken_board_records (from AkShare EM / Tushare) when synced for this date
    official_zb_rows = conn.execute(
        """
        SELECT ts_code, name, close_price, limit_up_price, pct_chg, drawdown_from_high,
               amount_wan, circ_mv, turnover_rate, amplitude, first_seal_time, open_time,
               open_times, up_stat, industry, kpl_theme, net_change, free_float,
               board_type, prev_lianban_days, source
        FROM broken_board_records
        WHERE trade_date = ?
        ORDER BY prev_lianban_days DESC, COALESCE(amount_wan, 0) DESC
        """,
        (trade_date,),
    ).fetchall()

    official_dt_rows = conn.execute(
        """
        SELECT ts_code, name, close_price, pct_chg, amount_wan, circ_mv, turnover_rate,
               seal_amount, last_seal_time, continuous_days, open_times, industry, board_type, source
        FROM limit_down_records
        WHERE trade_date = ?
        ORDER BY continuous_days DESC, COALESCE(amount_wan, 0) DESC
        """,
        (trade_date,),
    ).fetchall()

    intraday_broken: List[Dict[str, Any]] = []
    limit_down_stocks: List[Dict[str, Any]] = []
    broken_source = "official" if official_zb_rows else "inferred"
    dt_source = "official" if official_dt_rows else "inferred"

    if official_zb_rows:
        for r in official_zb_rows:
            plb = int(r["prev_lianban_days"] or 0) or prev_lb_map.get(r["ts_code"], 0)
            intraday_broken.append(
                {
                    "ts_code": r["ts_code"],
                    "name": r["name"],
                    "board_type": r["board_type"],
                    "industry": r["industry"],
                    "close": r["close_price"] or 0.0,
                    "limit_up_price": r["limit_up_price"],
                    "pct_chg": round(r["pct_chg"] or 0.0, 2),
                    "drawdown_from_high": r["drawdown_from_high"] if r["drawdown_from_high"] is not None else 0.0,
                    "amount_yi": round((r["amount_wan"] or 0.0) / 1e4, 2),
                    "circ_mv": r["circ_mv"],
                    "turnover_rate": r["turnover_rate"],
                    "amplitude": r["amplitude"],
                    "first_seal_hhmm": (r["first_seal_time"] or "")[:5],
                    "open_time": r["open_time"] or "",
                    "open_hhmm": (r["open_time"] or "")[:5],
                    "kpl_theme": r["kpl_theme"] or "",
                    "net_change": r["net_change"],
                    "free_float": r["free_float"],
                    "open_times": r["open_times"] or 1,
                    "up_stat": r["up_stat"] or "",
                    "prev_lianban_days": plb,
                    "source": r["source"],
                }
            )

    if official_dt_rows:
        for r in official_dt_rows:
            limit_down_stocks.append(
                {
                    "ts_code": r["ts_code"],
                    "name": r["name"],
                    "board_type": r["board_type"],
                    "industry": r["industry"],
                    "close": r["close_price"] or 0.0,
                    "pct_chg": round(r["pct_chg"] or 0.0, 2),
                    "amount_yi": round((r["amount_wan"] or 0.0) / 1e4, 2),
                    "seal_amount": r["seal_amount"],
                    "last_seal_hhmm": (r["last_seal_time"] or "")[:5],
                    "continuous_days": r["continuous_days"] or 1,
                    "open_times": r["open_times"] or 0,
                    "source": r["source"],
                }
            )

    # Fallback to daily_bars derivation for historical dates without official pool rows
    if not official_zb_rows or not official_dt_rows:
        today_zt_all = {
            r["ts_code"]
            for r in conn.execute("SELECT ts_code FROM limit_up_records WHERE trade_date = ?", (trade_date,))
        }
        bar_rows = conn.execute(
            """
            SELECT b.ts_code, COALESCE(NULLIF(s.name, ''), b.ts_code) AS name,
                   COALESCE(s.board, 'main') AS board, COALESCE(s.is_st, 0) AS is_st,
                   COALESCE(s.industry, '') AS industry, s.circ_mv,
                   b.open, b.high, b.low, b.close, b.pre_close, b.pct_chg, b.amount
            FROM daily_bars b
            LEFT JOIN stock_basic s ON b.ts_code = s.ts_code
            WHERE b.trade_date = ? AND b.pre_close > 0 AND b.pct_chg < 35
            """,
            (trade_date,),
        ).fetchall()

        for r in bar_rows:
            ts_code = r["ts_code"]
            board = r["board"] or parse_board_info(ts_code)[1]
            is_st = bool(r["is_st"])
            pre_c = r["pre_close"]
            h = r["high"]
            c = r["close"]
            pct = r["pct_chg"]
            up_p, down_p = calc_limit_prices(pre_c, board, is_st)
            max_ratio = 0.30 if board == "bse" else (0.20 if board in ("chinext", "star") else (0.05 if is_st else 0.10))

            if not official_zb_rows and ts_code not in today_zt_all and not is_st:
                if h >= up_p - 0.005 and c < up_p - 0.005 and (h / pre_c) <= (1.0 + max_ratio + 0.015):
                    drawdown = round((c / h - 1.0) * 100.0, 2) if h > 0 else 0.0
                    amp = round((h - r["low"]) / pre_c * 100.0, 2) if pre_c > 0 else None
                    intraday_broken.append(
                        {
                            "ts_code": ts_code,
                            "name": r["name"],
                            "board_type": board,
                            "industry": r["industry"],
                            "close": c,
                            "limit_up_price": up_p,
                            "pct_chg": round(pct, 2),
                            "drawdown_from_high": drawdown,
                            "amount_yi": round((r["amount"] or 0.0) / 1e8, 2),
                            "circ_mv": r["circ_mv"],
                            "turnover_rate": None,
                            "amplitude": amp,
                            "first_seal_hhmm": "",
                            "open_times": 1,
                            "up_stat": "",
                            "prev_lianban_days": prev_lb_map.get(ts_code, 0),
                            "source": "inferred",
                        }
                    )
            if not official_dt_rows and not is_st and c <= down_p + 0.005 and pct <= -(max_ratio * 100.0 - 0.6):
                limit_down_stocks.append(
                    {
                        "ts_code": ts_code,
                        "name": r["name"],
                        "board_type": board,
                        "industry": r["industry"],
                        "close": c,
                        "pct_chg": round(pct, 2),
                        "amount_yi": round((r["amount"] or 0.0) / 1e8, 2),
                        "seal_amount": None,
                        "last_seal_hhmm": "",
                        "continuous_days": 1,
                        "open_times": 0,
                        "source": "inferred",
                    }
                )

    if not official_zb_rows:
        intraday_broken.sort(key=lambda x: (-x["prev_lianban_days"], -x["amount_yi"]))
    if not official_dt_rows:
        limit_down_stocks.sort(key=lambda x: -x["amount_yi"])

    broken_avg_pct = (
        round(sum(x["pct_chg"] for x in intraday_broken) / len(intraday_broken), 2)
        if intraday_broken
        else None
    )
    broken_avg_drawdown = (
        round(sum(x["drawdown_from_high"] for x in intraday_broken) / len(intraday_broken), 2)
        if intraday_broken
        else None
    )

    return {
        "trade_date": trade_date,
        "prev_trade_date": prev_date,
        "prev_lb_promoted_count": prev_lb_promoted_count,
        "prev_lb_broken": prev_lb_broken,
        "broken_source": broken_source,
        "broken_avg_pct": broken_avg_pct,
        "broken_avg_drawdown": broken_avg_drawdown,
        "intraday_broken": intraday_broken[:60],
        "intraday_broken_total": len(intraday_broken),
        "dt_source": dt_source,
        "limit_down_stocks": limit_down_stocks[:40],
        "limit_down_total": len(limit_down_stocks),
    }


def get_kpl_auction_list(conn: sqlite3.Connection, trade_date: str, limit: int = 80) -> Dict[str, Any]:
    rows = conn.execute(
        """
        SELECT a.trade_date, a.ts_code, a.name, a.theme, a.bid_amount, a.bid_change,
               a.bid_turnover, a.lu_bid_vol, a.bid_pct_chg, a.rt_pct_chg, a.free_float,
               z.lianban_days, z.kpl_status,
               b.open_time AS zb_open_time
        FROM kpl_auction_records a
        LEFT JOIN limit_up_records z ON a.trade_date = z.trade_date AND a.ts_code = z.ts_code
        LEFT JOIN broken_board_records b ON a.trade_date = b.trade_date AND a.ts_code = b.ts_code
        WHERE a.trade_date = ?
        ORDER BY COALESCE(a.bid_amount, 0) DESC
        LIMIT ?
        """,
        (trade_date, limit),
    ).fetchall()
    items = []
    sealed_cnt = 0
    noodle_cnt = 0
    for r in rows:
        it = dict(r)
        bid_p = it.get("bid_pct_chg")
        rt_p = it.get("rt_pct_chg")
        if it.get("lianban_days"):
            it["result_tag"] = it.get("kpl_status") or (f"{it['lianban_days']}板" if it["lianban_days"] > 1 else "成板")
            sealed_cnt += 1
        elif it.get("zb_open_time") is not None:
            it["result_tag"] = "炸板"
        elif bid_p is not None and rt_p is not None and (rt_p - bid_p) <= -6.0:
            it["result_tag"] = "兑现大面"
            noodle_cnt += 1
        elif bid_p is not None and rt_p is not None and (rt_p - bid_p) >= 4.0:
            it["result_tag"] = "强承接"
        else:
            it["result_tag"] = ""
        items.append(it)
    return {
        "trade_date": trade_date,
        "total": len(items),
        "sealed_count": sealed_cnt,
        "noodle_count": noodle_cnt,
        "items": items,
    }


def get_theme_strength(
    conn: sqlite3.Connection,
    trade_date: str,
    level: str = "reason",
    include_st: bool = False,
    lookback_days: int = 5,
    limit: int = 25,
    cluster: bool = True,
    sort_by: str = "count",
) -> Dict[str, Any]:
    st_clause = "" if include_st else "AND r.is_st = 0"
    rows = conn.execute(
        f"""
        SELECT t.theme_name, t.ts_code, r.name, r.lianban_days,
               COALESCE(r.seal_amount, 0) AS seal_amount,
               COALESCE(b.amount, COALESCE(r.turnover_amount, 0) * 10000.0) AS stock_amount_yuan,
               r.first_seal_time, r.board_type
        FROM limit_up_themes t
        JOIN limit_up_records r
          ON t.trade_date = r.trade_date AND t.ts_code = r.ts_code
        LEFT JOIN daily_bars b
          ON t.trade_date = b.trade_date AND t.ts_code = b.ts_code
        WHERE t.trade_date = ? AND t.theme_level = ? {st_clause}
        ORDER BY r.lianban_days DESC, COALESCE(r.seal_amount, 0) DESC
        """,
        (trade_date, level),
    ).fetchall()

    # Fallback when `limit_up_themes` lacks industry/concept rows (e.g. KPL-only daily syncs)
    if not rows and level == "industry":
        rows = conn.execute(
            f"""
            SELECT COALESCE(NULLIF(r.industry, ''), sb.industry, '') AS theme_name,
                   r.ts_code, r.name, r.lianban_days,
                   COALESCE(r.seal_amount, 0) AS seal_amount,
                   COALESCE(b.amount, COALESCE(r.turnover_amount, 0) * 10000.0) AS stock_amount_yuan,
                   r.first_seal_time, r.board_type
            FROM limit_up_records r
            LEFT JOIN stock_basic sb ON r.ts_code = sb.ts_code
            LEFT JOIN daily_bars b ON r.trade_date = b.trade_date AND r.ts_code = b.ts_code
            WHERE r.trade_date = ? {st_clause}
              AND COALESCE(NULLIF(r.industry, ''), sb.industry, '') != ''
            ORDER BY r.lianban_days DESC, COALESCE(r.seal_amount, 0) DESC
            """,
            (trade_date,),
        ).fetchall()
    elif not rows and level == "concept":
        from backend.core.concept_repo import is_noise_concept

        raw_c = conn.execute(
            f"""
            SELECT sci.concept_name AS theme_name, r.ts_code, r.name, r.lianban_days,
                   COALESCE(r.seal_amount, 0) AS seal_amount,
                   COALESCE(b.amount, COALESCE(r.turnover_amount, 0) * 10000.0) AS stock_amount_yuan,
                   r.first_seal_time, r.board_type
            FROM limit_up_records r
            JOIN stock_concept_index sci ON r.ts_code = sci.ts_code AND sci.source IN ('kpl', 'ths')
            LEFT JOIN daily_bars b ON r.trade_date = b.trade_date AND r.ts_code = b.ts_code
            WHERE r.trade_date = ? {st_clause}
            ORDER BY r.lianban_days DESC, COALESCE(r.seal_amount, 0) DESC
            """,
            (trade_date,),
        ).fetchall()
        rows = [r for r in raw_c if not is_noise_concept(r["theme_name"])]

    # Market total turnover for amount share %
    mkt_row = conn.execute("SELECT total_amount FROM market_daily_stats WHERE trade_date=?", (trade_date,)).fetchone()
    mkt_total_yuan = float(mkt_row["total_amount"]) if (mkt_row and mkt_row["total_amount"]) else 0.0

    # Today's broken & limit-down pools for sector health diagnosis (吸金度 + 炸板/跌停分歧)
    zb_rows = conn.execute(
        "SELECT ts_code, industry, kpl_theme, COALESCE(amount_wan, 0) AS amount_wan FROM broken_board_records WHERE trade_date=?",
        (trade_date,),
    ).fetchall()
    dt_rows = conn.execute(
        "SELECT ts_code, industry FROM limit_down_records WHERE trade_date=?",
        (trade_date,),
    ).fetchall()

    use_cluster = cluster and level == "reason"
    grouped: Dict[str, List[dict]] = defaultdict(list)
    sub_tags_map: Dict[str, set] = defaultdict(set)
    for r in rows:
        raw_name = r["theme_name"]
        bucket = _cluster_theme_name(raw_name) if use_cluster else raw_name
        grouped[bucket].append(dict(r))
        if bucket != raw_name:
            sub_tags_map[bucket].add(raw_name)

    recent_date_rows = conn.execute(
        """
        SELECT trade_date FROM market_daily_stats
        WHERE trade_date <= ?
        ORDER BY trade_date DESC
        LIMIT ?
        """,
        (trade_date, lookback_days),
    ).fetchall()
    recent_dates = [r["trade_date"] for r in reversed(recent_date_rows)]

    # Pre-match broken/dt counts & broken turnover into theme buckets
    zb_by_bucket: Dict[str, Tuple[int, float]] = defaultdict(lambda: (0, 0.0))
    for zr in zb_rows:
        txt = f"{zr['kpl_theme'] or ''} {zr['industry'] or ''}".strip()
        if not txt:
            continue
        matched = set()
        if use_cluster:
            bname = _cluster_theme_name(txt)
            if bname in grouped:
                matched.add(bname)
        for k in grouped.keys():
            if k in txt or (zr["industry"] and zr["industry"] == k):
                matched.add(k)
        for m in matched:
            c0, a0 = zb_by_bucket[m]
            zb_by_bucket[m] = (c0 + 1, a0 + float(zr["amount_wan"] or 0.0) * 1e4)

    dt_by_bucket: Dict[str, int] = defaultdict(int)
    for dr in dt_rows:
        txt = str(dr["industry"] or "").strip()
        if not txt:
            continue
        if use_cluster:
            bname = _cluster_theme_name(txt)
            if bname in grouped:
                dt_by_bucket[bname] += 1
        elif txt in grouped:
            dt_by_bucket[txt] += 1

    ranked = []
    for theme_name, items in grouped.items():
        uniq_map = {}
        for it in items:
            uniq_map[it["ts_code"]] = it
        stocks = list(uniq_map.values())
        stocks.sort(key=lambda x: (-int(x["lianban_days"] or 1), -(x["seal_amount"] or 0)))

        count = len(stocks)
        max_lb = max(int(s["lianban_days"] or 1) for s in stocks)
        lb_count = sum(1 for s in stocks if int(s["lianban_days"] or 1) >= 2)
        first_count = count - lb_count
        total_seal = round(sum(s["seal_amount"] or 0.0 for s in stocks), 1)
        zt_amt_yuan = sum(float(s.get("stock_amount_yuan") or 0.0) for s in stocks)
        zb_cnt, zb_amt_yuan = zb_by_bucket.get(theme_name, (0, 0.0))
        dt_cnt = dt_by_bucket.get(theme_name, 0)
        total_amt_yi = round((zt_amt_yuan + zb_amt_yuan) / 1e8, 1)
        mkt_share_pct = round((zt_amt_yuan + zb_amt_yuan) / mkt_total_yuan * 100.0, 2) if mkt_total_yuan > 0 else 0.0

        # Sector health diagnosis
        zb_ratio = zb_cnt / max(count + zb_cnt, 1)
        if dt_cnt >= 2 or (zb_cnt >= 3 and zb_ratio >= 0.45):
            health_tag = "高炸分歧"
        elif total_amt_yi >= 80 and zb_ratio < 0.3:
            health_tag = "主线吸金"
        elif count >= 4 and zb_ratio < 0.25:
            health_tag = "强一致"
        else:
            health_tag = "轮动活跃"

        leader = stocks[0]
        ranked.append(
            {
                "theme_name": theme_name,
                "sub_themes": sorted(sub_tags_map.get(theme_name, set()))[:5],
                "count": count,
                "max_board": max_lb,
                "lianban_count": lb_count,
                "first_board_count": first_count,
                "total_seal_wan": total_seal,
                "total_amount_yi": total_amt_yi,
                "market_share_pct": mkt_share_pct,
                "broken_count": zb_cnt,
                "dt_count": dt_cnt,
                "health_tag": health_tag,
                "leader": {
                    "ts_code": leader["ts_code"],
                    "name": leader["name"],
                    "lianban_days": int(leader["lianban_days"] or 1),
                },
                "ts_codes": [s["ts_code"] for s in stocks],
            }
        )

    if sort_by == "amount":
        ranked.sort(key=lambda x: (-x["total_amount_yi"], -x["count"], -x["max_board"]))
    else:
        ranked.sort(key=lambda x: (-x["count"], -x["total_amount_yi"], -x["max_board"]))
    top_themes = ranked[:limit]

    # Query 5-day continuity counts for top_themes (supporting clustered theme mapping too)
    if top_themes and recent_dates:
        d_ph = ",".join("?" for _ in recent_dates)
        hist_rows = conn.execute(
            f"""
            SELECT t.theme_name, t.trade_date, t.ts_code, r.lianban_days
            FROM limit_up_themes t
            JOIN limit_up_records r
              ON t.trade_date = r.trade_date AND t.ts_code = r.ts_code
            WHERE t.theme_level = ?
              AND t.trade_date IN ({d_ph})
              {st_clause}
            """,
            [level, *recent_dates],
        ).fetchall()

        hist_stocks: Dict[Tuple[str, str], set] = defaultdict(set)
        hist_max_lb: Dict[Tuple[str, str], int] = defaultdict(int)
        top_name_set = {t["theme_name"] for t in top_themes}
        for hr in hist_rows:
            bname = _cluster_theme_name(hr["theme_name"]) if use_cluster else hr["theme_name"]
            if bname in top_name_set:
                k = (bname, hr["trade_date"])
                hist_stocks[k].add(hr["ts_code"])
                hist_max_lb[k] = max(hist_max_lb[k], int(hr["lianban_days"] or 1))

        for item in top_themes:
            series = []
            active_days = 0
            for d in recent_dates:
                k = (item["theme_name"], d)
                cnt = len(hist_stocks.get(k, set()))
                mlb = hist_max_lb.get(k, 0)
                if cnt > 0:
                    active_days += 1
                series.append({"date": d, "count": cnt, "max_board": mlb})
            item["history"] = series
            item["active_days"] = active_days

    return {
        "trade_date": trade_date,
        "level": level,
        "cluster": use_cluster,
        "sort_by": sort_by,
        "recent_dates": recent_dates,
        "themes": top_themes,
    }


def _compute_forward_adj(bars: List[dict]) -> List[dict]:
    """
    Forward-adjust OHLC prices to the latest bar in `bars`.
    Uses official `adj_factor` if available across bars, otherwise derives exact split/ex-dividend
    adjustments seamlessly from consecutive `pre_close / prev_close` jumps.
    """
    n = len(bars)
    if n == 0:
        return bars

    has_official = all(b.get("adj_factor") is not None and b["adj_factor"] > 0 for b in bars)
    factors = [1.0] * n

    if has_official:
        latest_f = bars[-1]["adj_factor"]
        for i in range(n):
            factors[i] = bars[i]["adj_factor"] / latest_f
    else:
        cum = 1.0
        for i in range(n - 1, 0, -1):
            prev_close = bars[i - 1]["close"]
            curr_pre = bars[i]["pre_close"]
            if prev_close and prev_close > 0 and curr_pre and curr_pre > 0:
                if abs(curr_pre - prev_close) > max(0.015, prev_close * 0.002):
                    ratio = curr_pre / prev_close
                    if 0.05 < ratio < 20.0:
                        cum *= ratio
            factors[i - 1] = cum

    adjusted = []
    for i, b in enumerate(bars):
        f = factors[i]
        nb = dict(b)
        nb["open"] = round(b["open"] * f, 2)
        nb["high"] = round(b["high"] * f, 2)
        nb["low"] = round(b["low"] * f, 2)
        nb["close"] = round(b["close"] * f, 2)
        nb["pre_close"] = round(b["pre_close"] * f, 2)
        adjusted.append(nb)
    return adjusted


def _attach_indicators(bars: List[dict]) -> None:
    closes = [b["close"] for b in bars]
    n = len(closes)

    def _sma(period: int) -> List[Optional[float]]:
        out: List[Optional[float]] = [None] * n
        running = 0.0
        for i, v in enumerate(closes):
            running += v
            if i >= period:
                running -= closes[i - period]
            if i >= period - 1:
                out[i] = round(running / period, 2)
        return out

    ma5 = _sma(5)
    ma10 = _sma(10)
    ma20 = _sma(20)
    ma60 = _sma(60)

    # BOLL(20, 2)
    boll_up: List[Optional[float]] = [None] * n
    boll_dn: List[Optional[float]] = [None] * n
    for i in range(19, n):
        mid = ma20[i]
        window = closes[i - 19 : i + 1]
        var = sum((x - mid) ** 2 for x in window) / 20.0
        std = math.sqrt(var)
        boll_up[i] = round(mid + 2.0 * std, 2)
        boll_dn[i] = round(mid - 2.0 * std, 2)

    # MACD(12, 26, 9)
    ema12 = 0.0
    ema26 = 0.0
    dea = 0.0
    k12 = 2.0 / 13.0
    k26 = 2.0 / 27.0
    k9 = 2.0 / 10.0

    for i, b in enumerate(bars):
        c = closes[i]
        if i == 0:
            ema12 = c
            ema26 = c
            dif = 0.0
            dea = 0.0
        else:
            ema12 = c * k12 + ema12 * (1.0 - k12)
            ema26 = c * k26 + ema26 * (1.0 - k26)
            dif = ema12 - ema26
            dea = dif * k9 + dea * (1.0 - k9)
        macd_hist = (dif - dea) * 2.0

        b["ma5"] = ma5[i]
        b["ma10"] = ma10[i]
        b["ma20"] = ma20[i]
        b["ma60"] = ma60[i]
        b["boll_mid"] = ma20[i]
        b["boll_upper"] = boll_up[i]
        b["boll_lower"] = boll_dn[i]
        b["macd_dif"] = round(dif, 3)
        b["macd_dea"] = round(dea, 3)
        b["macd_hist"] = round(macd_hist, 3)


def get_stock_chart_bundle(
    conn: sqlite3.Connection,
    ts_code: str,
    adj: str = "qfq",
    end_date: Optional[str] = None,
    limit: int = 360,
    freq: str = "daily",
) -> Dict[str, Any]:
    from backend.ingestion.minute_extractor import aggregate_weekly_bars

    basic_row = conn.execute(
        "SELECT * FROM stock_basic WHERE ts_code = ?", (ts_code,)
    ).fetchone()
    basic = dict(basic_row) if basic_row else {"ts_code": ts_code, "symbol": ts_code.split(".")[0], "name": ts_code}

    # Fetch extra warmup bars so MA60 / MACD (and weekly bars) are fully accurate
    fetch_limit = (limit * 5 + 320) if freq == "weekly" else (limit + 70)
    if end_date:
        bar_rows = conn.execute(
            """
            SELECT trade_date, open, high, low, close, pre_close, pct_chg, vol, amount, adj_factor
            FROM daily_bars
            WHERE ts_code = ? AND trade_date <= ?
            ORDER BY trade_date DESC
            LIMIT ?
            """,
            (ts_code, end_date, fetch_limit),
        ).fetchall()
    else:
        bar_rows = conn.execute(
            """
            SELECT trade_date, open, high, low, close, pre_close, pct_chg, vol, amount, adj_factor
            FROM daily_bars
            WHERE ts_code = ?
            ORDER BY trade_date DESC
            LIMIT ?
            """,
            (ts_code, fetch_limit),
        ).fetchall()

    bars = [dict(r) for r in reversed(bar_rows)]
    if adj == "qfq" and bars:
        bars = _compute_forward_adj(bars)
    if freq == "weekly" and bars:
        bars = aggregate_weekly_bars(bars)
    _attach_indicators(bars)
    visible_bars = bars[-limit:] if len(bars) > limit else bars

    # Limit-up gene history (respecting spoiler-free end_date!)
    if end_date:
        zt_rows = conn.execute(
            """
            SELECT trade_date, lianban_days, reason, first_seal_time, open_times,
                   seal_amount, lu_limit_order, turnover_amount, board_turnover_amount,
                   post_seal_turnover_amount, seal_retain_ratio, free_float,
                   seal_style, turnover_rate, circ_mv, auction_pct,
                   popularity_rank, activity_score, industry, concepts
            FROM limit_up_records
            WHERE ts_code = ? AND trade_date <= ?
            ORDER BY trade_date DESC
            """,
            (ts_code, end_date),
        ).fetchall()
    else:
        zt_rows = conn.execute(
            """
            SELECT trade_date, lianban_days, reason, first_seal_time, open_times,
                   seal_amount, lu_limit_order, turnover_amount, board_turnover_amount,
                   post_seal_turnover_amount, seal_retain_ratio, free_float,
                   seal_style, turnover_rate, circ_mv, auction_pct,
                   popularity_rank, activity_score, industry, concepts
            FROM limit_up_records
            WHERE ts_code = ?
            ORDER BY trade_date DESC
            """,
            (ts_code,),
        ).fetchall()

    from backend.core.zt_metrics import compute_zt_derived_metrics

    zt_history = []
    for r in zt_rows:
        rd = dict(r)
        rd.update(
            compute_zt_derived_metrics(
                seal_amount=rd.get("seal_amount"),
                max_seal_amount=rd.get("lu_limit_order"),
                turnover_amount=rd.get("turnover_amount"),
                board_turnover_amount=rd.get("board_turnover_amount"),
                post_seal_turnover_amount=rd.get("post_seal_turnover_amount"),
                circ_mv=rd.get("circ_mv"),
                free_float=rd.get("free_float"),
                open_times=int(rd.get("open_times") or 0),
                seal_style=str(rd.get("seal_style") or ""),
            )
        )
        zt_history.append(rd)
    visible_date_set = {b["trade_date"] for b in visible_bars}
    zt_markers = [
        {
            "time": r["trade_date"],
            "lianban_days": int(r["lianban_days"] or 1),
            "label": "首" if int(r["lianban_days"] or 1) == 1 else f"{int(r['lianban_days'])}板",
            "reason": r["reason"],
            "seal_style": r["seal_style"],
            "seal_amount": r["seal_amount"],
            "lu_limit_order": r.get("lu_limit_order"),
            "turnover_amount": r.get("turnover_amount"),
            "board_turnover_amount": r.get("board_turnover_amount"),
            "seal_retain_ratio": r.get("seal_retain_ratio"),
            "zt_quality_tag": r.get("zt_quality_tag"),
            "first_seal_hhmm": (r["first_seal_time"] or "").split(" ")[-1][:5],
            "open_times": r["open_times"],
        }
        for r in reversed(zt_history)
        if r["trade_date"] in visible_date_set
    ]

    # Broken-board, Limit-down, and LHB/Hot-Money K-line markers (respecting spoiler-free end_date!)
    zb_mk_rows = conn.execute(
        """
        SELECT trade_date, pct_chg, drawdown_from_high, open_times, open_time, kpl_theme
        FROM broken_board_records
        WHERE ts_code = ? AND (? IS NULL OR trade_date <= ?)
        ORDER BY trade_date ASC
        """,
        (ts_code, end_date, end_date),
    ).fetchall()
    broken_markers = [
        {
            "time": r["trade_date"],
            "label": "炸",
            "pct_chg": r["pct_chg"],
            "drawdown": r["drawdown_from_high"],
            "open_times": r["open_times"],
            "open_time": (r["open_time"] or "")[:5],
        }
        for r in zb_mk_rows
        if r["trade_date"] in visible_date_set
    ]

    dt_mk_rows = conn.execute(
        """
        SELECT trade_date, pct_chg, continuous_days
        FROM limit_down_records
        WHERE ts_code = ? AND (? IS NULL OR trade_date <= ?)
        ORDER BY trade_date ASC
        """,
        (ts_code, end_date, end_date),
    ).fetchall()
    dt_markers = [
        {
            "time": r["trade_date"],
            "label": f"{r['continuous_days']}跌" if (r["continuous_days"] or 1) > 1 else "跌",
            "pct_chg": r["pct_chg"],
        }
        for r in dt_mk_rows
        if r["trade_date"] in visible_date_set
    ]

    # LHB / Hot Money markers by date
    hm_by_date: Dict[str, List[str]] = defaultdict(list)
    hm_net_by_date: Dict[str, float] = defaultdict(float)
    for r in conn.execute(
        """
        SELECT trade_date, hm_name, net_amount
        FROM hot_money_trades
        WHERE ts_code = ? AND (? IS NULL OR trade_date <= ?)
        ORDER BY ABS(net_amount) DESC
        """,
        (ts_code, end_date, end_date),
    ).fetchall():
        if r["trade_date"] in visible_date_set:
            if len(hm_by_date[r["trade_date"]]) < 2:
                hm_by_date[r["trade_date"]].append(r["hm_name"])
            hm_net_by_date[r["trade_date"]] += float(r["net_amount"] or 0.0)
    lhb_markers = [
        {
            "time": dt,
            "label": f"游({','.join(names)})" if names else "榜",
            "net_amount": round(hm_net_by_date[dt], 1),
        }
        for dt, names in sorted(hm_by_date.items())
    ]

    # Regulatory 10d/30d deviation countdown at end_date (or latest bar)
    ref_reg_date = end_date or (visible_bars[-1]["trade_date"] if visible_bars else "")
    regulatory = (
        calc_regulatory_status(conn, ts_code, ref_reg_date, basic.get("board"))
        if ref_reg_date
        else None
    )

    # Trade B/S markers (wired upfront for V1.5)
    if end_date:
        exec_rows = conn.execute(
            """
            SELECT trade_date, side, price, qty, pattern_tag
            FROM trade_executions
            WHERE ts_code = ? AND trade_date <= ?
            ORDER BY trade_date ASC
            """,
            (ts_code, end_date),
        ).fetchall()
    else:
        exec_rows = conn.execute(
            """
            SELECT trade_date, side, price, qty, pattern_tag
            FROM trade_executions
            WHERE ts_code = ?
            ORDER BY trade_date ASC
            """,
            (ts_code,),
        ).fetchall()
    trade_markers = [dict(r) for r in exec_rows if r["trade_date"] in visible_date_set]

    # Gene summary
    max_lb = max((int(r["lianban_days"] or 1) for r in zt_history), default=0)
    ref_year_prefix = (end_date[:4] if end_date else (visible_bars[-1]["trade_date"][:4] if visible_bars else ""))
    recent_year_cnt = sum(1 for r in zt_history if r["trade_date"].startswith(ref_year_prefix)) if ref_year_prefix else 0

    concepts_list = [c.strip() for c in (basic.get("concepts") or "").split(";") if c.strip()][:24]

    # KPL official logic essays (latest available for this stock)
    kpl_logic_rows = conn.execute(
        """
        SELECT trade_date, concept_code, concept_name, logic_desc, hot_num
        FROM kpl_stock_logic
        WHERE ts_code = ? AND (? IS NULL OR trade_date <= ?)
        ORDER BY trade_date DESC, COALESCE(hot_num, 0) DESC
        LIMIT 12
        """,
        (ts_code, end_date, end_date),
    ).fetchall()
    seen_concepts = set()
    kpl_logic = []
    for lr in kpl_logic_rows:
        if lr["concept_name"] in seen_concepts:
            continue
        seen_concepts.add(lr["concept_name"])
        kpl_logic.append(dict(lr))

    # Convertible bonds linked to this stock
    cb_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT bond_code, bond_name, premium_rate FROM convertible_bonds WHERE stock_ts_code = ?",
            (ts_code,),
        ).fetchall()
    ]

    # Recent announcements (risk/catalyst radar)
    ann_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, trade_date, title, sentiment, tags_json, url, published_at
            FROM stock_announcements
            WHERE ts_code = ? AND (? IS NULL OR trade_date <= ?)
            ORDER BY trade_date DESC, id DESC
            LIMIT 12
            """,
            (ts_code, end_date, end_date),
        ).fetchall()
    ]

    # Recent hot money trades on this stock
    hm_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT trade_date, hm_name, buy_amount, sell_amount, net_amount, hm_orgs
            FROM hot_money_trades
            WHERE ts_code = ? AND (? IS NULL OR trade_date <= ?)
            ORDER BY trade_date DESC, ABS(net_amount) DESC
            LIMIT 20
            """,
            (ts_code, end_date, end_date),
        ).fetchall()
    ]

    # Watchlist membership & stock notes
    wl_groups = [
        r["group_id"]
        for r in conn.execute(
            "SELECT group_id FROM watchlist_items WHERE ts_code = ?", (ts_code,)
        ).fetchall()
    ]
    note_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT id, trade_date, content, updated_at FROM stock_notes WHERE ts_code = ? ORDER BY (trade_date='') DESC, trade_date DESC",
            (ts_code,),
        ).fetchall()
    ]

    # Stock's own Dragon-Tiger List (buy-5 / sell-5 seats)
    import json as _json

    dt_lhb_rows = conn.execute(
        """
        SELECT d.trade_date, d.reason, d.net_buy, d.buy_amount, d.sell_amount, d.seats_json,
               COALESCE(b.pct_chg, 0) AS pct_chg, COALESCE(b.close, 0) AS close
        FROM dragon_tiger_records d
        LEFT JOIN daily_bars b ON d.ts_code = b.ts_code AND d.trade_date = b.trade_date
        WHERE d.ts_code = ? AND (? IS NULL OR d.trade_date <= ?)
        ORDER BY d.trade_date DESC
        LIMIT 10
        """,
        (ts_code, end_date, end_date),
    ).fetchall()
    dragon_tiger_list = []
    for dr in dt_lhb_rows:
        it = dict(dr)
        try:
            it["seats"] = _json.loads(it.pop("seats_json", "[]"))
        except Exception:
            it["seats"] = []
        dragon_tiger_list.append(it)

    # Latest daily_basic_ext & stk_limit_daily metrics (PE/PB/turnover/volume_ratio/up&down limits)
    ext_row = conn.execute(
        """
        SELECT trade_date, turnover_rate, turnover_rate_f, volume_ratio, pe_ttm, pb, total_mv, circ_mv
        FROM daily_basic_ext
        WHERE ts_code = ? AND (? IS NULL OR trade_date <= ?)
        ORDER BY trade_date DESC LIMIT 1
        """,
        (ts_code, end_date, end_date),
    ).fetchone()
    lim_row = conn.execute(
        """
        SELECT trade_date, pre_close, up_limit, down_limit
        FROM stk_limit_daily
        WHERE ts_code = ? AND (? IS NULL OR trade_date <= ?)
        ORDER BY trade_date DESC LIMIT 1
        """,
        (ts_code, end_date, end_date),
    ).fetchone()
    latest_basic = {
        **(dict(ext_row) if ext_row else {}),
        "up_limit": lim_row["up_limit"] if lim_row else None,
        "down_limit": lim_row["down_limit"] if lim_row else None,
    }

    # Enriched clickable concept tags (member_count + today's zt_count)
    from backend.core.concept_repo import get_stock_concepts_enriched

    ref_concept_date = end_date or (visible_bars[-1]["trade_date"] if visible_bars else None)
    enriched_concepts = get_stock_concepts_enriched(conn, ts_code, trade_date=ref_concept_date).get("items", [])

    return {
        "stock": {
            "ts_code": ts_code,
            "symbol": basic.get("symbol") or ts_code.split(".")[0],
            "name": basic.get("name") or ts_code,
            "board": basic.get("board") or parse_board_info(ts_code)[1],
            "industry": basic.get("industry") or "",
            "circ_mv": (ext_row["circ_mv"] if ext_row and ext_row["circ_mv"] else basic.get("circ_mv")),
            "total_mv": ext_row["total_mv"] if ext_row else None,
            "pe_ttm": ext_row["pe_ttm"] if ext_row else None,
            "pb": ext_row["pb"] if ext_row else None,
            "turnover_rate": ext_row["turnover_rate"] if ext_row else None,
            "volume_ratio": ext_row["volume_ratio"] if ext_row else None,
            "activity_score": basic.get("activity_score"),
            "is_st": bool(basic.get("is_st")),
            "concepts": concepts_list,
            "concept_tags": enriched_concepts[:28],
        },
        "latest_basic": latest_basic,
        "adj": adj,
        "freq": freq,
        "end_date": end_date,
        "bars": visible_bars,
        "zt_markers": zt_markers,
        "broken_markers": broken_markers,
        "dt_markers": dt_markers,
        "lhb_markers": lhb_markers,
        "trade_markers": trade_markers,
        "regulatory": regulatory,
        "gene": {
            "total_zt_count": len(zt_history),
            "year_zt_count": recent_year_cnt,
            "max_lianban": max_lb,
            "history": zt_history[:40],
        },
        "kpl_logic": kpl_logic,
        "convertible_bonds": cb_rows,
        "announcements": ann_rows,
        "hot_money": hm_rows,
        "dragon_tiger": dragon_tiger_list,
        "watchlist_group_ids": wl_groups,
        "notes": note_rows,
    }


def search_stocks(conn: sqlite3.Connection, q: str, limit: int = 20) -> List[Dict[str, Any]]:
    query = q.strip()
    if not query:
        rows = conn.execute(
            """
            SELECT ts_code, symbol, name, pinyin, board, industry, circ_mv, activity_score, is_st
            FROM stock_basic
            WHERE name != ''
            ORDER BY COALESCE(activity_score, 0) DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    q_lower = query.lower()
    q_upper = query.upper()
    rows = conn.execute(
        """
        SELECT ts_code, symbol, name, pinyin, board, industry, circ_mv, activity_score, is_st,
               CASE
                 WHEN symbol = ? OR ts_code = ? OR name = ? THEN 0
                 WHEN symbol LIKE ? OR name LIKE ? OR pinyin LIKE ? THEN 1
                 ELSE 2
               END AS rank_score
        FROM stock_basic
        WHERE symbol LIKE ? OR ts_code LIKE ? OR name LIKE ? OR pinyin LIKE ?
        ORDER BY rank_score ASC, (name != '') DESC, COALESCE(activity_score, 0) DESC
        LIMIT ?
        """,
        (
            query,
            q_upper,
            query,
            f"{query}%",
            f"{query}%",
            f"{q_lower}%",
            f"%{query}%",
            f"%{q_upper}%",
            f"%{query}%",
            f"%{q_lower}%",
            limit,
        ),
    ).fetchall()
    return [
        {k: v for k, v in dict(r).items() if k != "rank_score"}
        for r in rows
    ]


def get_data_coverage(conn: sqlite3.Connection) -> Dict[str, Any]:
    def _range(table: str, col: str) -> Dict[str, Any]:
        r = conn.execute(f"SELECT COUNT(*) AS cnt, MIN({col}) AS mn, MAX({col}) AS mx FROM {table}").fetchone()
        return {"count": r["cnt"], "min_date": r["mn"], "max_date": r["mx"]}

    stock_stats = conn.execute(
        "SELECT COUNT(*) AS total, SUM(CASE WHEN name != '' THEN 1 ELSE 0 END) AS named FROM stock_basic"
    ).fetchone()
    settings = {
        r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings")
    }
    jobs = [
        dict(r)
        for r in conn.execute("SELECT * FROM sync_jobs ORDER BY id DESC LIMIT 10")
    ]
    return {
        "trade_calendar": _range("trade_calendar", "cal_date"),
        "daily_bars": _range("daily_bars", "trade_date"),
        "limit_up_records": _range("limit_up_records", "trade_date"),
        "broken_board_records": _range("broken_board_records", "trade_date"),
        "limit_down_records": _range("limit_down_records", "trade_date"),
        "index_daily": _range("index_daily", "trade_date"),
        "kpl_auction_records": _range("kpl_auction_records", "trade_date"),
        "kpl_stock_logic": _range("kpl_stock_logic", "trade_date"),
        "dragon_tiger_records": _range("dragon_tiger_records", "trade_date"),
        "hot_money_trades": _range("hot_money_trades", "trade_date"),
        "stock_announcements": _range("stock_announcements", "trade_date"),
        "convertible_bonds": {"count": conn.execute("SELECT COUNT(*) FROM convertible_bonds").fetchone()[0], "min_date": None, "max_date": None},
        "hot_money_seats": {"count": conn.execute("SELECT COUNT(*) FROM hot_money_seats").fetchone()[0], "min_date": None, "max_date": None},
        "trade_executions": _range("trade_executions", "trade_date"),
        "adj_factor_filled": conn.execute("SELECT COUNT(*) FROM daily_bars WHERE adj_factor IS NOT NULL").fetchone()[0],
        "market_daily_stats": _range("market_daily_stats", "trade_date"),
        "stocks": {"total": stock_stats["total"], "named": stock_stats["named"] or 0},
        "settings": {
            "datas_dir": settings.get("datas_dir", ""),
            "has_tushare_token": bool(settings.get("tushare_token")),
            "tushare_http_url": settings.get("tushare_http_url", "https://t.xiaodefa.top/"),
            "ai_provider_base_url": settings.get("ai_provider_base_url", "https://api.deepseek.com/v1"),
            "ai_model": settings.get("ai_model", "deepseek-chat"),
            "has_ai_api_key": bool(settings.get("ai_api_key")),
            "execution_adapter": settings.get("execution_adapter", "paper"),
            "emergency_halt": settings.get("emergency_halt", "0") == "1",
            "risk_max_single_pct": float(settings.get("risk_max_single_pct", "0.30")),
            "risk_max_total_pct": float(settings.get("risk_max_total_pct", "0.95")),
            "risk_max_daily_loss_pct": float(settings.get("risk_max_daily_loss_pct", "0.05")),
            "risk_allow_st": settings.get("risk_allow_st", "0") == "1",
            "auto_schedule_enabled": settings.get("auto_schedule_enabled", "1") != "0",
            "weekly_zt_share_url": settings.get("weekly_zt_share_url", "http://39.98.238.239:8080/share/xEvUltk-"),
            "weekly_zt_last_sync_at": settings.get("weekly_zt_last_sync_at", ""),
            "has_super_l2_api_key": bool(settings.get("super_l2_api_key")),
            "super_l2_enabled": settings.get("super_l2_enabled", "1") != "0",
        },
        "recent_jobs": jobs,
    }
