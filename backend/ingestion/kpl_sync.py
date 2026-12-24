"""
Kaipanla (开盘啦) automated ingestion via verified Tushare proxy APIs:
- `kpl_list` (all 5 tags: 涨停, 炸板, 跌停, 自然涨停, 竞价)
- `kpl_concept` & `kpl_concept_cons` (official themes + stock logic essays + hot_num)
- `limit_list_ths` (Tonghuashun limit-up reason enrichment for dates newer than local xls)
"""
import re
import sqlite3
import time
from typing import Any, Callable, Dict, List, Optional

from backend.core.stock_utils import (
    classify_seal_style,
    extract_reason_themes,
    parse_board_info,
)
from backend.db.sqlite import get_connection, init_db
from backend.ingestion.tushare_sync import (
    DEFAULT_TUSHARE_URL,
    TushareClient,
    _fmt_hhmmss,
    _fmt_iso_date,
    _safe_float,
    _safe_int,
)


def _parse_lianban_from_status(status: str) -> int:
    if not status:
        return 1
    s = status.strip()
    if "首" in s:
        return 1
    m = re.search(r"(\d+)\s*连板", s)
    if m:
        return max(1, int(m.group(1)))
    m2 = re.search(r"(\d+)\s*天\s*(\d+)\s*板", s)
    if m2:
        # e.g. '8天6板' -> not strictly consecutive, fallback to 1 unless consecutive;
        # keep >=2 only if N天N板
        days, boards = int(m2.group(1)), int(m2.group(2))
        return boards if days == boards else 1
    return 1


def sync_kpl_day(
    conn: sqlite3.Connection,
    client: TushareClient,
    trade_date_iso: str,
    sync_concepts: bool = False,
) -> Dict[str, int]:
    ymd = trade_date_iso.replace("-", "")
    counts = {
        "zt_enriched": 0,
        "natural_zt": 0,
        "zb_enriched": 0,
        "dt_enriched": 0,
        "auction_rows": 0,
        "concept_rows": 0,
        "logic_rows": 0,
    }

    # Preload THS limit-up reasons + official limit_list_d(U) so brand-new days
    # always get complete limit-up records even before kpl_list publishes
    ths_reason_map: Dict[str, Dict[str, Any]] = {}
    ok_ths, ths_rows, _, _ = client.query("limit_list_ths", {"trade_date": ymd, "limit_type": "涨停池"})
    if ok_ths and ths_rows:
        for r in ths_rows:
            code = str(r.get("ts_code") or "").strip().upper()
            if code:
                ths_reason_map[code] = r

    existing_zt_check = conn.execute(
        "SELECT COUNT(*) FROM limit_up_records WHERE trade_date = ?", (trade_date_iso,)
    ).fetchone()[0]
    if existing_zt_check == 0:
        ok_u, u_rows, _, _ = client.query("limit_list_d", {"trade_date": ymd, "limit_type": "U"})
        u_map: Dict[str, Dict[str, Any]] = {}
        if ok_u and u_rows:
            for r in u_rows:
                code = str(r.get("ts_code") or "").strip().upper()
                if code:
                    u_map[code] = r
        merged_codes = list(dict.fromkeys(list(u_map.keys()) + list(ths_reason_map.keys())))
        if merged_codes:
            off_batch = []
            off_themes = []
            for ts_code in merged_codes:
                u = u_map.get(ts_code, {})
                ths = ths_reason_map.get(ts_code, {})
                name = str(u.get("name") or ths.get("name") or "").strip()
                _, board_type, is_st = parse_board_info(ts_code, name)
                industry = str(u.get("industry") or "").strip()
                reason = str(ths.get("lu_desc") or "").strip() or industry
                tag_str = str(ths.get("tag") or "").strip()
                lb = _safe_int(u.get("limit_times"), 0)
                if lb <= 0:
                    lb = _parse_lianban_from_status(tag_str)
                first_t = _fmt_hhmmss(u.get("first_time"))
                last_t = _fmt_hhmmss(u.get("last_time"))
                open_times = _safe_int(u.get("open_times"), _safe_int(ths.get("open_num"), 0))
                seal_amt = _safe_float(u.get("fd_amount")) or _safe_float(ths.get("limit_amount"))
                close_p = _safe_float(u.get("close")) or _safe_float(ths.get("price"))
                pct_chg = _safe_float(u.get("pct_chg")) or _safe_float(ths.get("pct_chg")) or (
                    20.0 if board_type in ("chinext", "star") else 10.0
                )
                amt = _safe_float(u.get("amount")) or _safe_float(ths.get("turnover"))
                turnover = _safe_float(u.get("turnover_ratio")) or _safe_float(ths.get("turnover_rate"))
                float_mv = _safe_float(u.get("float_mv")) or _safe_float(ths.get("free_float"))
                ths_status = str(ths.get("status") or "")
                seal_style = (
                    "yizi"
                    if "一字" in ths_status
                    else ("t_board" if "T" in ths_status.upper() else classify_seal_style(first_t, open_times, None, pct_chg))
                )
                off_batch.append(
                    (
                        trade_date_iso,
                        ts_code,
                        name,
                        max(1, lb),
                        None,
                        industry,
                        reason,
                        f"{trade_date_iso} {first_t}" if first_t else "",
                        f"{trade_date_iso} {last_t}" if last_t else "",
                        open_times,
                        round(seal_amt / 1e4, 2) if seal_amt is not None else None,
                        None,
                        close_p,
                        round(pct_chg, 2),
                        round(amt / 1e4, 2) if amt is not None else None,
                        round(turnover, 2) if turnover is not None else None,
                        round(float_mv / 1e8, 2) if float_mv is not None else None,
                        None,
                        None,
                        None,
                        "",
                        board_type,
                        seal_style,
                        1 if is_st else 0,
                        "tushare_official",
                        tag_str,
                        "",
                        0 if seal_style == "yizi" else 1,
                        None,
                        round(float_mv / 1e8, 2) if float_mv is not None else None,
                    )
                )
                for t in extract_reason_themes(reason):
                    off_themes.append((trade_date_iso, t, ts_code, "reason", max(1, lb)))
                if industry:
                    off_themes.append((trade_date_iso, industry, ts_code, "industry", max(1, lb)))
            conn.executemany(
                """
                INSERT OR IGNORE INTO limit_up_records (
                    trade_date, ts_code, name, lianban_days, popularity_rank,
                    industry, reason, first_seal_time, last_seal_time, open_times,
                    seal_amount, main_net_flow, close_price, pct_chg,
                    turnover_amount, turnover_rate, circ_mv, auction_pct,
                    auction_amount, activity_score, concepts,
                    board_type, seal_style, is_st, source,
                    kpl_status, kpl_theme, is_natural_zt, lu_limit_order, free_float
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                off_batch,
            )
            if off_themes:
                conn.executemany(
                    "INSERT OR IGNORE INTO limit_up_themes (trade_date, theme_name, ts_code, theme_level, lianban_days) VALUES (?, ?, ?, ?, ?)",
                    off_themes,
                )
            counts["zt_enriched"] += len(off_batch)

    # 1. kpl_list(tag='涨停')
    ok_zt, zt_rows, _, _ = client.query("kpl_list", {"trade_date": ymd, "tag": "涨停"})
    if ok_zt and zt_rows:
        existing_zt = {
            r[0]
            for r in conn.execute(
                "SELECT ts_code FROM limit_up_records WHERE trade_date = ?", (trade_date_iso,)
            )
        }
        update_batch = []
        insert_batch = []
        theme_batch = []

        for r in zt_rows:
            ts_code = str(r.get("ts_code") or "").strip().upper()
            if not ts_code:
                continue
            name = str(r.get("name") or "").strip()
            kpl_status = str(r.get("status") or "").strip()
            kpl_theme = str(r.get("theme") or "").strip()
            lu_desc = str(r.get("lu_desc") or "").strip()
            lu_time = _fmt_hhmmss(r.get("lu_time"))
            last_time = _fmt_hhmmss(r.get("last_time"))
            net_change = _safe_float(r.get("net_change"))
            limit_order = _safe_float(r.get("limit_order"))
            lu_limit_order = _safe_float(r.get("lu_limit_order"))
            amount = _safe_float(r.get("amount"))
            turnover_rate = _safe_float(r.get("turnover_rate"))
            free_float = _safe_float(r.get("free_float"))

            if ts_code in existing_zt:
                update_batch.append(
                    (
                        kpl_status,
                        kpl_theme,
                        round(lu_limit_order / 1e4, 2) if lu_limit_order is not None else None,
                        round(free_float / 1e8, 2) if free_float is not None else None,
                        round(limit_order / 1e4, 2) if limit_order is not None else None,
                        round(amount / 1e4, 2) if amount is not None else None,
                        trade_date_iso,
                        ts_code,
                    )
                )
            else:
                ths = ths_reason_map.get(ts_code, {})
                reason = str(ths.get("lu_desc") or "").strip() or (
                    f"{lu_desc}+{kpl_theme}" if (lu_desc and kpl_theme) else (lu_desc or kpl_theme)
                )
                _, board_type, is_st = parse_board_info(ts_code, name)
                lb = _parse_lianban_from_status(kpl_status)
                pct_chg = _safe_float(ths.get("pct_chg")) or (20.0 if board_type in ("chinext", "star") else 10.0)
                seal_style = "yizi" if "一字" in str(ths.get("status") or "") else classify_seal_style(lu_time, 0, None, pct_chg)
                insert_batch.append(
                    (
                        trade_date_iso,
                        ts_code,
                        name,
                        lb,
                        None,
                        lu_desc,
                        reason,
                        f"{trade_date_iso} {lu_time}" if lu_time else "",
                        f"{trade_date_iso} {last_time}" if last_time else "",
                        0,
                        round(limit_order / 1e4, 2) if limit_order is not None else None,
                        round(net_change / 1e4, 2) if net_change is not None else None,
                        None,
                        pct_chg,
                        round(amount / 1e4, 2) if amount is not None else None,
                        turnover_rate,
                        round(free_float / 1e8, 2) if free_float is not None else None,
                        None,
                        None,
                        None,
                        kpl_theme.replace("、", ";"),
                        board_type,
                        seal_style,
                        1 if is_st else 0,
                        "tushare_kpl",
                        kpl_status,
                        kpl_theme,
                        0,
                        round(lu_limit_order / 1e4, 2) if lu_limit_order is not None else None,
                        round(free_float / 1e8, 2) if free_float is not None else None,
                    )
                )
                for t in extract_reason_themes(reason):
                    theme_batch.append((trade_date_iso, t, ts_code, "reason", lb))

        if update_batch:
            conn.executemany(
                """
                UPDATE limit_up_records
                SET kpl_status = CASE WHEN ? != '' THEN ? ELSE kpl_status END,
                    kpl_theme = CASE WHEN ? != '' THEN ? ELSE kpl_theme END,
                    lu_limit_order = COALESCE(?, lu_limit_order),
                    free_float = COALESCE(?, free_float),
                    seal_amount = COALESCE(NULLIF(seal_amount, 0), ?),
                    turnover_amount = COALESCE(NULLIF(turnover_amount, 0), ?)
                WHERE trade_date = ? AND ts_code = ?
                """,
                [(a, a, b, b, c, d, s_amt, t_amt, dt, sc) for (a, b, c, d, s_amt, t_amt, dt, sc) in update_batch],
            )
        if insert_batch:
            conn.executemany(
                """
                INSERT OR IGNORE INTO limit_up_records (
                    trade_date, ts_code, name, lianban_days, popularity_rank,
                    industry, reason, first_seal_time, last_seal_time, open_times,
                    seal_amount, main_net_flow, close_price, pct_chg,
                    turnover_amount, turnover_rate, circ_mv, auction_pct,
                    auction_amount, activity_score, concepts,
                    board_type, seal_style, is_st, source,
                    kpl_status, kpl_theme, is_natural_zt, lu_limit_order, free_float
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                insert_batch,
            )
        if theme_batch:
            conn.executemany(
                "INSERT OR IGNORE INTO limit_up_themes (trade_date, theme_name, ts_code, theme_level, lianban_days) VALUES (?, ?, ?, ?, ?)",
                theme_batch,
            )
        counts["zt_enriched"] = len(update_batch) + len(insert_batch)

    # 2. kpl_list(tag='自然涨停')
    ok_nat, nat_rows, _, _ = client.query("kpl_list", {"trade_date": ymd, "tag": "自然涨停"})
    if ok_nat and nat_rows:
        nat_codes = [(trade_date_iso, str(r.get("ts_code") or "").strip().upper()) for r in nat_rows if r.get("ts_code")]
        conn.executemany(
            "UPDATE limit_up_records SET is_natural_zt = 1 WHERE trade_date = ? AND ts_code = ?",
            nat_codes,
        )
        counts["natural_zt"] = len(nat_codes)

    # 3. kpl_list(tag='炸板') -> adds exact `open_time`, `kpl_theme`, `net_change`, `free_float`
    ok_zb, zb_rows, _, _ = client.query("kpl_list", {"trade_date": ymd, "tag": "炸板"})
    if ok_zb and zb_rows:
        zb_batch = []
        for r in zb_rows:
            ts_code = str(r.get("ts_code") or "").strip().upper()
            if not ts_code:
                continue
            name = str(r.get("name") or "").strip()
            _, board_type, _ = parse_board_info(ts_code, name)
            lu_time = _fmt_hhmmss(r.get("lu_time"))
            open_time = _fmt_hhmmss(r.get("open_time"))
            kpl_theme = str(r.get("theme") or "").strip()
            net_change = _safe_float(r.get("net_change"))
            net_change_wan = round(net_change / 1e4, 2) if net_change is not None else None
            pct_chg = _safe_float(r.get("pct_chg"))
            amt = _safe_float(r.get("amount"))
            amt_wan = round(amt / 1e4, 2) if amt is not None else None
            turnover = _safe_float(r.get("turnover_rate"))
            ff = _safe_float(r.get("free_float"))
            ff_yi = round(ff / 1e8, 2) if ff is not None else None

            zb_batch.append(
                (
                    trade_date_iso,
                    ts_code,
                    name,
                    round(pct_chg, 2) if pct_chg is not None else None,
                    amt_wan,
                    ff_yi,
                    round(turnover, 2) if turnover is not None else None,
                    lu_time,
                    open_time,
                    kpl_theme,
                    net_change_wan,
                    ff_yi,
                    board_type,
                    "tushare_kpl",
                )
            )
        conn.executemany(
            """
            INSERT INTO broken_board_records (
                trade_date, ts_code, name, pct_chg, amount_wan, circ_mv,
                turnover_rate, first_seal_time, open_time, kpl_theme,
                net_change, free_float, board_type, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                open_time = CASE WHEN excluded.open_time != '' THEN excluded.open_time ELSE broken_board_records.open_time END,
                first_seal_time = CASE WHEN broken_board_records.first_seal_time = '' THEN excluded.first_seal_time ELSE broken_board_records.first_seal_time END,
                kpl_theme = CASE WHEN excluded.kpl_theme != '' THEN excluded.kpl_theme ELSE broken_board_records.kpl_theme END,
                net_change = COALESCE(excluded.net_change, broken_board_records.net_change),
                free_float = COALESCE(excluded.free_float, broken_board_records.free_float)
            """,
            zb_batch,
        )
        counts["zb_enriched"] = len(zb_batch)

    # 4. kpl_list(tag='跌停')
    ok_dt, dt_rows, _, _ = client.query("kpl_list", {"trade_date": ymd, "tag": "跌停"})
    if ok_dt and dt_rows:
        dt_batch = []
        for r in dt_rows:
            ts_code = str(r.get("ts_code") or "").strip().upper()
            if not ts_code:
                continue
            name = str(r.get("name") or "").strip()
            _, board_type, _ = parse_board_info(ts_code, name)
            ld_time = _fmt_hhmmss(r.get("ld_time"))
            theme = str(r.get("theme") or "").strip()
            seal = _safe_float(r.get("limit_order"))
            amt = _safe_float(r.get("amount"))
            turnover = _safe_float(r.get("turnover_rate"))
            ff = _safe_float(r.get("free_float"))
            dt_batch.append(
                (
                    trade_date_iso,
                    ts_code,
                    name,
                    round(amt / 1e4, 2) if amt is not None else None,
                    round(ff / 1e8, 2) if ff is not None else None,
                    round(turnover, 2) if turnover is not None else None,
                    round(seal / 1e4, 2) if seal is not None else None,
                    ld_time,
                    theme,
                    board_type,
                    "tushare_kpl",
                )
            )
        conn.executemany(
            """
            INSERT INTO limit_down_records (
                trade_date, ts_code, name, amount_wan, circ_mv, turnover_rate,
                seal_amount, last_seal_time, industry, board_type, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                seal_amount = COALESCE(excluded.seal_amount, limit_down_records.seal_amount),
                last_seal_time = CASE WHEN limit_down_records.last_seal_time = '' THEN excluded.last_seal_time ELSE limit_down_records.last_seal_time END,
                industry = CASE WHEN limit_down_records.industry = '' THEN excluded.industry ELSE limit_down_records.industry END
            """,
            dt_batch,
        )
        counts["dt_enriched"] = len(dt_batch)

    # 5. kpl_list(tag='竞价') -> kpl_auction_records
    ok_auc, auc_rows, _, _ = client.query("kpl_list", {"trade_date": ymd, "tag": "竞价"})
    if ok_auc and auc_rows:
        auc_batch = []
        for r in auc_rows:
            ts_code = str(r.get("ts_code") or "").strip().upper()
            if not ts_code:
                continue
            bid_amt = _safe_float(r.get("bid_amount"))
            bid_chg = _safe_float(r.get("bid_change"))
            lu_bid = _safe_float(r.get("lu_bid_vol"))
            ff = _safe_float(r.get("free_float"))
            auc_batch.append(
                (
                    trade_date_iso,
                    ts_code,
                    str(r.get("name") or "").strip(),
                    str(r.get("theme") or "").strip(),
                    round(bid_amt / 1e4, 2) if bid_amt is not None else None,  # 万元
                    round(bid_chg / 1e4, 2) if bid_chg is not None else None,  # 万元
                    _safe_float(r.get("bid_turnover")),
                    round(lu_bid / 1e4, 2) if lu_bid is not None else None,    # 万元
                    round(_safe_float(r.get("bid_pct_chg")), 2) if _safe_float(r.get("bid_pct_chg")) is not None else None,
                    round(_safe_float(r.get("rt_pct_chg")), 2) if _safe_float(r.get("rt_pct_chg")) is not None else None,
                    round(ff / 1e8, 2) if ff is not None else None,            # 亿元
                    "tushare_kpl",
                )
            )
        conn.executemany(
            """
            INSERT INTO kpl_auction_records (
                trade_date, ts_code, name, theme, bid_amount, bid_change,
                bid_turnover, lu_bid_vol, bid_pct_chg, rt_pct_chg, free_float, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                name=excluded.name,
                theme=excluded.theme,
                bid_amount=excluded.bid_amount,
                bid_change=excluded.bid_change,
                bid_turnover=excluded.bid_turnover,
                lu_bid_vol=excluded.lu_bid_vol,
                bid_pct_chg=excluded.bid_pct_chg,
                rt_pct_chg=excluded.rt_pct_chg,
                free_float=excluded.free_float
            """,
            auc_batch,
        )
        counts["auction_rows"] = len(auc_batch)

    # 6. Optional: kpl_concept & kpl_concept_cons (stock official logic essays + hot_num)
    if sync_concepts:
        ok_c, c_rows, _, _ = client.query("kpl_concept", {"trade_date": ymd})
        if ok_c and c_rows:
            c_batch = [
                (
                    trade_date_iso,
                    str(r.get("ts_code") or "").strip(),
                    str(r.get("name") or "").strip(),
                    _safe_int(r.get("z_t_num"), 0) if r.get("z_t_num") not in (None, "") else None,
                    _safe_int(r.get("up_num"), 0) if r.get("up_num") not in (None, "") else None,
                )
                for r in c_rows
                if r.get("ts_code")
            ]
            conn.executemany(
                """
                INSERT INTO kpl_concepts (trade_date, concept_code, name, z_t_num, up_num)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(trade_date, concept_code) DO UPDATE SET
                    name=excluded.name, z_t_num=excluded.z_t_num, up_num=excluded.up_num
                """,
                c_batch,
            )
            counts["concept_rows"] = len(c_batch)

        ok_cons, cons_rows, _, _ = client.query("kpl_concept_cons", {"trade_date": ymd})
        if ok_cons and cons_rows:
            cons_batch = []
            for r in cons_rows:
                c_code = str(r.get("ts_code") or "").strip()
                s_code = str(r.get("con_code") or "").strip().upper()
                if not c_code or not s_code:
                    continue
                cons_batch.append(
                    (
                        trade_date_iso,
                        c_code,
                        str(r.get("name") or "").strip(),
                        s_code,
                        str(r.get("con_name") or "").strip(),
                        str(r.get("desc") or "").strip(),
                        _safe_float(r.get("hot_num")),
                    )
                )
            conn.executemany(
                """
                INSERT INTO kpl_stock_logic (
                    trade_date, concept_code, concept_name, ts_code, stock_name, logic_desc, hot_num
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trade_date, concept_code, ts_code) DO UPDATE SET
                    concept_name=excluded.concept_name,
                    stock_name=excluded.stock_name,
                    logic_desc=excluded.logic_desc,
                    hot_num=excluded.hot_num
                """,
                cons_batch,
            )
            counts["logic_rows"] = len(cons_batch)

    try:
        from backend.core.zt_metrics import enrich_limit_up_day_metrics
        enrich_limit_up_day_metrics(conn, trade_date_iso, allow_remote_5min=False)
    except Exception:
        pass

    conn.commit()
    return counts


def backfill_kpl_recent(
    days: int = 20,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    verbose: bool = False,
) -> Dict[str, Any]:
    init_db()
    conn = get_connection()
    t0 = time.time()
    try:
        cfg = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
        token = cfg.get("tushare_token", "").strip()
        http_url = cfg.get("tushare_http_url", DEFAULT_TUSHARE_URL).strip()
        if not token:
            raise ValueError("未配置 Tushare Token")
        client = TushareClient(token=token, http_url=http_url, timeout=30)

        date_rows = conn.execute(
            "SELECT trade_date FROM market_daily_stats ORDER BY trade_date DESC LIMIT ?",
            (days,),
        ).fetchall()
        dates = [r["trade_date"] for r in reversed(date_rows)]

        totals = {
            "days_synced": 0,
            "zt_enriched": 0,
            "zb_enriched": 0,
            "auction_rows": 0,
            "concept_rows": 0,
            "logic_rows": 0,
        }

        for idx, d in enumerate(dates):
            is_last = idx == len(dates) - 1
            pct = 5 + int((idx / max(len(dates), 1)) * 90)
            msg = f"同步开盘啦5榜 ({d}) [{idx + 1}/{len(dates)}]" + (" + 个股逻辑小作文" if is_last else "")
            if progress_cb:
                progress_cb(pct, msg)
            if verbose:
                print(f"[{pct:3d}%] ({time.time() - t0:5.1f}s) {msg}", flush=True)
            res = sync_kpl_day(conn, client, d, sync_concepts=is_last)
            totals["days_synced"] += 1
            for k in ("zt_enriched", "zb_enriched", "auction_rows", "concept_rows", "logic_rows"):
                totals[k] += res.get(k, 0)

        totals["elapsed_seconds"] = round(time.time() - t0, 2)
        if progress_cb:
            progress_cb(100, f"开盘啦同步完成：{totals['days_synced']}日，竞价 {totals['auction_rows']}条，逻辑 {totals['logic_rows']}条")
        return totals
    finally:
        conn.close()


if __name__ == "__main__":
    import json
    print(json.dumps(backfill_kpl_recent(days=15, verbose=True), ensure_ascii=False, indent=2))
