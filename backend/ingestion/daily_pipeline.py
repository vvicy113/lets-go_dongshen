"""
M3 Two-Tier Post-Market Sync Pipelines + Weekly Metadata + Official Calibration:
  - 15:35 Main Pipeline: trade_cal, daily, adj_factor, daily_basic, index_daily, stk_limit, limit_list_d(Z/D), kpl_list(5 tags) -> recompute sentiment
  - 18:00 Deep Pipeline: kpl_concept, kpl_concept_cons, moneyflow_dc, moneyflow_ind_dc, top_list, top_inst, hm_detail, free announcements
  - Weekly Metadata: stock_basic, hm_list (121 official hot money seats), cb_basic (convertible bonds)
  - Calibration: official daily + adj_factor backfill
"""
import datetime
import sqlite3
import time
from typing import Any, Callable, Dict, List, Optional

from backend.core.pinyin import to_pinyin_initials
from backend.core.sentiment import recompute_market_sentiment
from backend.core.stock_utils import parse_board_info
from backend.db.sqlite import get_connection, init_db
from backend.ingestion.kpl_sync import sync_kpl_day
from backend.ingestion.tushare_sync import (
    DEFAULT_TUSHARE_URL,
    TushareClient,
    _fmt_iso_date,
    _safe_float,
    backfill_broken_and_dt_via_tushare,
    sync_indices_via_tushare,
)


def _get_client(conn: sqlite3.Connection) -> TushareClient:
    cfg = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
    token = cfg.get("tushare_token", "").strip()
    http_url = cfg.get("tushare_http_url", DEFAULT_TUSHARE_URL).strip()
    if not token:
        raise ValueError("未配置 Tushare Token，请先在数据中心保存 Token")
    return TushareClient(token=token, http_url=http_url, timeout=45, max_retries=3)


def sync_daily_bars_and_adj_for_date(
    conn: sqlite3.Connection, client: TushareClient, trade_date_iso: str
) -> Dict[str, int]:
    ymd = trade_date_iso.replace("-", "")
    res = {"daily_rows": 0, "adj_rows": 0, "basic_rows": 0, "limit_rows": 0}

    ok_d, d_rows, _, _ = client.query("daily", {"trade_date": ymd})
    if ok_d and d_rows:
        batch = []
        for r in d_rows:
            ts_code = str(r.get("ts_code") or "").strip().upper()
            if not ts_code:
                continue
            o = _safe_float(r.get("open")) or 0.0
            h = _safe_float(r.get("high")) or 0.0
            l = _safe_float(r.get("low")) or 0.0
            c = _safe_float(r.get("close")) or 0.0
            pre_c = _safe_float(r.get("pre_close")) or 0.0
            pct = _safe_float(r.get("pct_chg")) or 0.0
            vol = _safe_float(r.get("vol")) or 0.0  # Tushare daily vol is already in 手 (lots)
            amt = (_safe_float(r.get("amount")) or 0.0) * 1000.0  # Tushare amount is in 千元 -> 元
            batch.append((ts_code, trade_date_iso, o, h, l, c, pre_c, round(pct, 4), round(vol, 2), round(amt, 2), "tushare"))
        conn.executemany(
            """
            INSERT INTO daily_bars (
                ts_code, trade_date, open, high, low, close, pre_close, pct_chg, vol, amount, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ts_code, trade_date) DO UPDATE SET
                open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close,
                pre_close=excluded.pre_close, pct_chg=excluded.pct_chg,
                vol=excluded.vol, amount=excluded.amount, source='tushare'
            """,
            batch,
        )
        res["daily_rows"] = len(batch)

    ok_a, a_rows, _, _ = client.query("adj_factor", {"trade_date": ymd})
    if ok_a and a_rows:
        abatch = [
            (_safe_float(r.get("adj_factor")), str(r.get("ts_code") or "").strip().upper(), trade_date_iso)
            for r in a_rows
            if r.get("ts_code") and r.get("adj_factor") is not None
        ]
        conn.executemany(
            "UPDATE daily_bars SET adj_factor = ? WHERE ts_code = ? AND trade_date = ?",
            abatch,
        )
        res["adj_rows"] = len(abatch)

    ok_b, b_rows, _, _ = client.query("daily_basic", {"trade_date": ymd})
    if ok_b and b_rows:
        bbatch = []
        mv_updates = []
        for r in b_rows:
            ts_code = str(r.get("ts_code") or "").strip().upper()
            if not ts_code:
                continue
            tr = _safe_float(r.get("turnover_rate"))
            trf = _safe_float(r.get("turnover_rate_f"))
            vr = _safe_float(r.get("volume_ratio"))
            pe = _safe_float(r.get("pe_ttm"))
            pb = _safe_float(r.get("pb"))
            tmv = _safe_float(r.get("total_mv"))  # 万元
            cmv = _safe_float(r.get("circ_mv"))   # 万元
            tmv_yi = round(tmv / 1e4, 2) if tmv is not None else None
            cmv_yi = round(cmv / 1e4, 2) if cmv is not None else None
            bbatch.append((ts_code, trade_date_iso, tr, trf, vr, pe, pb, tmv_yi, cmv_yi))
            if cmv_yi is not None:
                mv_updates.append((cmv_yi, ts_code))
        conn.executemany(
            """
            INSERT INTO daily_basic_ext (
                ts_code, trade_date, turnover_rate, turnover_rate_f, volume_ratio,
                pe_ttm, pb, total_mv, circ_mv
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ts_code, trade_date) DO UPDATE SET
                turnover_rate=excluded.turnover_rate,
                turnover_rate_f=excluded.turnover_rate_f,
                volume_ratio=excluded.volume_ratio,
                pe_ttm=excluded.pe_ttm,
                pb=excluded.pb,
                total_mv=excluded.total_mv,
                circ_mv=excluded.circ_mv
            """,
            bbatch,
        )
        if mv_updates:
            conn.executemany("UPDATE stock_basic SET circ_mv = ? WHERE ts_code = ?", mv_updates)
        res["basic_rows"] = len(bbatch)

    ok_l, l_rows, _, _ = client.query("stk_limit", {"trade_date": ymd})
    if ok_l and l_rows:
        lbatch = [
            (
                str(r.get("ts_code") or "").strip().upper(),
                trade_date_iso,
                _safe_float(r.get("pre_close")),
                _safe_float(r.get("up_limit")),
                _safe_float(r.get("down_limit")),
            )
            for r in l_rows
            if r.get("ts_code")
        ]
        conn.executemany(
            """
            INSERT INTO stk_limit_daily (ts_code, trade_date, pre_close, up_limit, down_limit)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(ts_code, trade_date) DO UPDATE SET
                pre_close=excluded.pre_close, up_limit=excluded.up_limit, down_limit=excluded.down_limit
            """,
            lbatch,
        )
        res["limit_rows"] = len(lbatch)

    conn.commit()
    return res


def sync_moneyflow_for_date(
    conn: sqlite3.Connection, client: TushareClient, trade_date_iso: str
) -> Dict[str, int]:
    ymd = trade_date_iso.replace("-", "")
    out = {"stock_mf": 0, "ind_mf": 0}

    ok_s, s_rows, _, _ = client.query("moneyflow_dc", {"trade_date": ymd})
    if ok_s and s_rows:
        batch = [
            (
                trade_date_iso,
                str(r.get("ts_code") or "").strip().upper(),
                str(r.get("name") or "").strip(),
                _safe_float(r.get("net_amount")),
                _safe_float(r.get("net_amount_rate")),
                _safe_float(r.get("buy_elg_amount")),
                _safe_float(r.get("buy_lg_amount")),
                _safe_float(r.get("buy_md_amount")),
                _safe_float(r.get("buy_sm_amount")),
            )
            for r in s_rows
            if r.get("ts_code")
        ]
        conn.executemany(
            """
            INSERT INTO moneyflow_daily (
                trade_date, ts_code, name, net_amount, net_amount_rate,
                buy_elg_amount, buy_lg_amount, buy_md_amount, buy_sm_amount
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code) DO UPDATE SET
                net_amount=excluded.net_amount, net_amount_rate=excluded.net_amount_rate,
                buy_elg_amount=excluded.buy_elg_amount, buy_lg_amount=excluded.buy_lg_amount
            """,
            batch,
        )
        out["stock_mf"] = len(batch)

    ok_i, i_rows, _, _ = client.query("moneyflow_ind_dc", {"trade_date": ymd})
    if ok_i and i_rows:
        ibatch = [
            (
                trade_date_iso,
                str(r.get("ts_code") or "").strip(),
                str(r.get("name") or "").strip(),
                str(r.get("content_type") or "行业").strip(),
                _safe_float(r.get("pct_change")),
                _safe_float(r.get("net_amount")),
                _safe_float(r.get("net_amount_rate")),
                str(r.get("buy_elg_amount_stock") or r.get("lead_stock") or "").strip(),
                int(r.get("rank") or 0) if r.get("rank") not in (None, "") else None,
            )
            for r in i_rows
            if r.get("ts_code")
        ]
        conn.executemany(
            """
            INSERT INTO moneyflow_ind_daily (
                trade_date, ts_code, name, content_type, pct_chg,
                net_amount, net_amount_rate, lead_stock, rank_num
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, ts_code, content_type) DO UPDATE SET
                name=excluded.name, pct_chg=excluded.pct_chg,
                net_amount=excluded.net_amount, net_amount_rate=excluded.net_amount_rate,
                rank_num=excluded.rank_num
            """,
            ibatch,
        )
        out["ind_mf"] = len(ibatch)

    conn.commit()
    return out


def run_post_market_main_pipeline(
    target_date: Optional[str] = None,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Dict[str, Any]:
    """15:35 Post-Market Main Archive Pipeline: catches up to target_date (or latest open trading day)."""
    init_db()
    conn = get_connection()
    t0 = time.time()
    try:
        client = _get_client(conn)
        today_iso = target_date or datetime.date.today().isoformat()
        max_bar_row = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
        last_bar_date = max_bar_row[0] if (max_bar_row and max_bar_row[0]) else today_iso

        if target_date:
            dates_to_sync = [target_date]
        else:
            rows = conn.execute(
                "SELECT cal_date FROM trade_calendar WHERE is_open=1 AND cal_date > ? AND cal_date <= ? ORDER BY cal_date ASC",
                (last_bar_date, today_iso),
            ).fetchall()
            dates_to_sync = [r["cal_date"] for r in rows]
            if not dates_to_sync:
                dates_to_sync = [last_bar_date]

        summary: Dict[str, Any] = {"dates": dates_to_sync, "daily_rows": 0, "adj_rows": 0, "auction_rows": 0}
        for idx, d in enumerate(dates_to_sync):
            base_pct = 5 + int((idx / max(len(dates_to_sync), 1)) * 75)
            if progress_cb:
                progress_cb(base_pct, f"[15:35主归档] 同步 {d} 日K/复权/基础指标/涨跌停价...")
            dres = sync_daily_bars_and_adj_for_date(conn, client, d)
            summary["daily_rows"] += dres["daily_rows"]
            summary["adj_rows"] += dres["adj_rows"]

            ymd = d.replace("-", "")
            if progress_cb:
                progress_cb(base_pct + 8, f"[15:35主归档] 同步 {d} 指数、官方炸板跌停与开盘啦5榜...")
            sync_indices_via_tushare(conn, client, start_ymd=ymd, end_ymd=ymd)
            backfill_broken_and_dt_via_tushare(conn, client, start_ymd=ymd, end_ymd=ymd)
            kres = sync_kpl_day(conn, client, d, sync_concepts=False)
            summary["auction_rows"] += kres.get("auction_rows", 0)
            # Weekday fallback Tier-2: if Tushare limit-up returned 0 rows, fall back to free AkShare EM zt pool
            zt_day_cnt = conn.execute(
                "SELECT COUNT(*) FROM limit_up_records WHERE trade_date = ?", (d,)
            ).fetchone()[0]
            if zt_day_cnt == 0:
                try:
                    from backend.ingestion.weekly_zt_share import sync_weekday_limit_up_fallback_akshare
                    sync_weekday_limit_up_fallback_akshare(conn, d)
                except Exception:
                    pass
            # Backfill auction_pct, concepts, and activity_score on weekday fallback rows so UI fields stay seamless
            conn.execute(
                """
                UPDATE limit_up_records
                SET auction_pct = COALESCE(auction_pct, (
                        SELECT ROUND((b.open / b.pre_close - 1.0) * 100.0, 2)
                        FROM daily_bars b
                        WHERE b.ts_code = limit_up_records.ts_code
                          AND b.trade_date = limit_up_records.trade_date
                          AND b.pre_close > 0
                    )),
                    concepts = CASE WHEN concepts = '' THEN COALESCE((
                        SELECT s.concepts FROM stock_basic s WHERE s.ts_code = limit_up_records.ts_code
                    ), '') ELSE concepts END,
                    activity_score = COALESCE(activity_score, (
                        SELECT s.activity_score FROM stock_basic s WHERE s.ts_code = limit_up_records.ts_code
                    ))
                WHERE trade_date = ?
                """,
                (d,),
            )
            conn.commit()

        from backend.ingestion.minute_extractor import archive_daily_minutes_free
        from backend.core.zt_metrics import enrich_limit_up_day_metrics
        if dates_to_sync:
            if progress_cb:
                progress_cb(82, f"[15:35主归档] 免费采集落盘 {dates_to_sync[-1]} 全量涨停+核心股池 1min 分时...")
            m_arch = archive_daily_minutes_free(conn, dates_to_sync[-1], max_stocks=240)
            summary["minutes_archived"] = m_arch.get("archived", 0)
            for d in dates_to_sync:
                enrich_limit_up_day_metrics(conn, d, allow_remote_5min=False)

        if progress_cb:
            progress_cb(90, "[15:35主归档] 正在重算全市场情绪与官方炸板统计...")
        summary["sentiment_days"] = recompute_market_sentiment(conn)
        summary["elapsed_seconds"] = round(time.time() - t0, 2)
        if progress_cb:
            progress_cb(100, f"15:35主归档完成 ({len(dates_to_sync)}天, 耗时{summary['elapsed_seconds']}s)")
        return summary
    finally:
        conn.close()


def run_post_market_deep_pipeline(
    target_date: Optional[str] = None,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Dict[str, Any]:
    """18:00 Post-Market Deep Archive Pipeline: KPL concepts/logic + moneyflow + LHB/hot-money + free announcements."""
    from backend.ingestion.lhb_ann_sync import scan_announcements_free, sync_lhb_and_hot_money_day

    init_db()
    conn = get_connection()
    t0 = time.time()
    try:
        client = _get_client(conn)
        d = target_date
        if not d:
            r = conn.execute("SELECT MAX(trade_date) FROM market_daily_stats").fetchone()
            d = r[0] if (r and r[0]) else datetime.date.today().isoformat()

        if progress_cb:
            progress_cb(15, f"[18:00深度归档] 同步 {d} 开盘啦精选题材与个股逻辑小作文...")
        kres = sync_kpl_day(conn, client, d, sync_concepts=True)
        try:
            from backend.core.concept_repo import rebuild_concept_index
            rebuild_concept_index(conn, force=True)
        except Exception:
            pass

        if progress_cb:
            progress_cb(42, f"[18:00深度归档] 同步 {d} 东财个股与板块资金流...")
        mres = sync_moneyflow_for_date(conn, client, d)

        if progress_cb:
            progress_cb(68, f"[18:00深度归档] 同步 {d} 龙虎榜与官方121游资买卖明细...")
        lres = sync_lhb_and_hot_money_day(conn, client, d)

        if progress_cb:
            progress_cb(86, f"[18:00深度归档] 扫描自选/预案/涨停/炸板/跌停 65 股盘后公告扫雷...")
        ares = scan_announcements_free(conn, d, max_stocks=65)

        res = {
            "trade_date": d,
            "kpl_logic_rows": kres.get("logic_rows", 0),
            "moneyflow": mres,
            "lhb": lres,
            "announcements": ares,
            "elapsed_seconds": round(time.time() - t0, 2),
        }
        if progress_cb:
            progress_cb(100, f"18:00深度归档完成 ({d}，耗时{res['elapsed_seconds']}s)")
        return res
    finally:
        conn.close()


def run_weekly_meta_sync(
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Dict[str, Any]:
    """Weekly low-frequency metadata refresh: stock_basic, 121 official hot money seats, convertible bonds."""
    from backend.ingestion.lhb_ann_sync import sync_cb_basic, sync_hm_list

    init_db()
    conn = get_connection()
    t0 = time.time()
    try:
        client = _get_client(conn)
        if progress_cb:
            progress_cb(15, "同步最新全 A 股票基础列表与拼音索引...")
        ok_sb, sb_rows, _, _ = client.query(
            "stock_basic",
            {"list_status": "L"},
            fields="ts_code,symbol,name,industry,exchange",
        )
        sb_cnt = 0
        if ok_sb and sb_rows:
            batch = []
            for r in sb_rows:
                ts_code = str(r.get("ts_code") or "").strip().upper()
                name = str(r.get("name") or "").strip()
                if not ts_code:
                    continue
                exch, board, is_st = parse_board_info(ts_code, name)
                batch.append(
                    (
                        ts_code,
                        str(r.get("symbol") or ts_code.split(".")[0]).zfill(6),
                        name,
                        to_pinyin_initials(name),
                        exch,
                        board,
                        str(r.get("industry") or "").strip(),
                        1 if is_st else 0,
                    )
                )
            conn.executemany(
                """
                INSERT INTO stock_basic (ts_code, symbol, name, pinyin, exchange, board, industry, is_st)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ts_code) DO UPDATE SET
                    name=CASE WHEN excluded.name != '' THEN excluded.name ELSE stock_basic.name END,
                    pinyin=CASE WHEN excluded.pinyin != '' THEN excluded.pinyin ELSE stock_basic.pinyin END,
                    industry=CASE WHEN excluded.industry != '' THEN excluded.industry ELSE stock_basic.industry END,
                    is_st=excluded.is_st,
                    updated_at=CURRENT_TIMESTAMP
                """,
                batch,
            )
            conn.commit()
            sb_cnt = len(batch)

        if progress_cb:
            progress_cb(50, "同步 Tushare 官方 121 位游资名录...")
        hm_cnt = sync_hm_list(conn, client)

        if progress_cb:
            progress_cb(80, "同步正股↔可转债映射库...")
        cb_cnt = sync_cb_basic(conn, client)

        res = {
            "stock_basic_rows": sb_cnt,
            "hot_money_seats": hm_cnt,
            "convertible_bonds": cb_cnt,
            "elapsed_seconds": round(time.time() - t0, 2),
        }
        if progress_cb:
            progress_cb(100, f"每周元数据同步完成：股票 {sb_cnt}，游资 {hm_cnt}，可转债 {cb_cnt}")
        return res
    finally:
        conn.close()


def run_official_calibration(
    start_date: str = "2026-10-21",
    end_date: str = "2026-12-11",
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> Dict[str, Any]:
    """Overwrite synthesized 60min daily_bars with official Tushare daily + adj_factor + daily_basic."""
    init_db()
    conn = get_connection()
    t0 = time.time()
    try:
        client = _get_client(conn)
        rows = conn.execute(
            "SELECT cal_date FROM trade_calendar WHERE is_open=1 AND cal_date BETWEEN ? AND ? ORDER BY cal_date ASC",
            (start_date, end_date),
        ).fetchall()
        dates = [r["cal_date"] for r in rows]
        total_daily = 0
        total_adj = 0
        for idx, d in enumerate(dates):
            pct = 5 + int((idx / max(len(dates), 1)) * 85)
            if progress_cb:
                progress_cb(pct, f"官方校准日K与复权因子: {d} ({idx + 1}/{len(dates)})")
            r = sync_daily_bars_and_adj_for_date(conn, client, d)
            total_daily += r["daily_rows"]
            total_adj += r["adj_rows"]

        if progress_cb:
            progress_cb(94, "校准完成，正在重算市场情绪统计...")
        recompute_market_sentiment(conn)
        elapsed = round(time.time() - t0, 2)
        if progress_cb:
            progress_cb(100, f"官方校准完成：{len(dates)}日，日K {total_daily}行，复权 {total_adj}行 ({elapsed}s)")
        return {
            "days": len(dates),
            "daily_rows": total_daily,
            "adj_rows": total_adj,
            "elapsed_seconds": elapsed,
        }
    finally:
        conn.close()
