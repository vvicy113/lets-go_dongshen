"""
V2 AI Review Playbook & Zero-Hallucination Read-Only SQL Sandbox Assistant.
- Provider-agnostic OpenAI-compatible client (DeepSeek / Qwen / Gemini / OpenAI / local Ollama)
- Strict read-only SQLite URI (`mode=ro`) + single-SELECT validator for NL stock screening
- Graceful local deterministic fallback when no external AI key is configured yet
"""
import json
import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

import requests

from backend.config import DB_PATH

FORBIDDEN_SQL_PATTERNS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|PRAGMA|VACUUM|REINDEX|TRIGGER)\b",
    re.IGNORECASE,
)

SCHEMA_GUIDE = """
SQLite tables available (dates are 'YYYY-MM-DD', ts_code like '002931.SZ' or '600519.SH'):
1. stock_basic(ts_code, symbol, name, pinyin, board, industry, concepts, circ_mv, activity_score, is_st)
2. daily_bars(ts_code, trade_date, open, high, low, close, pre_close, pct_chg, vol, amount)
3. limit_up_records(trade_date, ts_code, name, lianban_days, popularity_rank, industry, reason, first_seal_time, open_times, seal_amount, main_net_flow, close_price, pct_chg, turnover_rate, circ_mv, auction_pct, activity_score, board_type, seal_style, is_st, kpl_status, kpl_theme)
4. broken_board_records(trade_date, ts_code, name, close_price, pct_chg, drawdown_from_high, amount_wan, circ_mv, turnover_rate, first_seal_time, open_time, open_times, industry, kpl_theme, prev_lianban_days)
5. limit_down_records(trade_date, ts_code, name, close_price, pct_chg, amount_wan, continuous_days, industry)
6. market_daily_stats(trade_date, total_amount, up_count, down_count, zt_count, broken_count, broken_rate, dt_count, big_noodle_count, max_board, lianban_count, prev_zt_avg_pct, prev_lb_avg_pct)
7. kpl_auction_records(trade_date, ts_code, name, theme, bid_amount, bid_change, bid_turnover, bid_pct_chg, rt_pct_chg, free_float)
8. kpl_stock_logic(trade_date, concept_name, ts_code, stock_name, logic_desc, hot_num)
9. hot_money_trades(trade_date, ts_code, ts_name, hm_name, buy_amount, sell_amount, net_amount)
10. index_daily(ts_code, name, trade_date, close, pct_chg, amount)
"""


def execute_readonly_sql(sql: str, max_rows: int = 100) -> Dict[str, Any]:
    clean = sql.strip().rstrip(";").strip()
    if not clean:
        raise ValueError("SQL 不能为空")
    if ";" in clean:
        raise ValueError("安全沙盒仅允许单条只读查询语句")
    upper = clean.upper()
    if not (upper.startswith("SELECT ") or upper.startswith("WITH ")):
        raise ValueError("安全沙盒仅允许 SELECT / WITH 只读查询")
    if FORBIDDEN_SQL_PATTERNS.search(clean):
        raise ValueError("检测到禁止的非只读关键字，已拦截")

    if "LIMIT" not in upper:
        clean = f"{clean} LIMIT {max_rows}"

    ro_conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10.0)
    ro_conn.row_factory = sqlite3.Row
    try:
        cur = ro_conn.execute(clean)
        rows = [dict(r) for r in cur.fetchmany(max_rows)]
        cols = [d[0] for d in cur.description] if cur.description else []
        return {"sql": clean, "columns": cols, "rows": rows, "row_count": len(rows)}
    finally:
        ro_conn.close()


def _get_ai_cfg(conn: sqlite3.Connection) -> Dict[str, str]:
    rows = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
    return {
        "base_url": rows.get("ai_provider_base_url", "").strip().rstrip("/"),
        "api_key": rows.get("ai_api_key", "").strip(),
        "model": rows.get("ai_model", "").strip() or "deepseek-chat",
    }


def _call_openai_compat(cfg: Dict[str, str], system_prompt: str, user_prompt: str) -> Tuple[bool, str, str]:
    base_url = cfg["base_url"]
    api_key = cfg["api_key"]
    model = cfg["model"]
    if not base_url:
        return False, "", "未配置 AI Provider URL"
    is_local = "localhost" in base_url or "127.0.0.1" in base_url
    if not api_key and not is_local:
        return False, "", "未配置 AI API Key"

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        resp = requests.post(
            f"{base_url}/chat/completions",
            headers=headers,
            json={
                "model": model,
                "temperature": 0.2,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=45,
        )
        if resp.status_code != 200:
            return False, "", f"HTTP {resp.status_code}: {resp.text[:200]}"
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        return True, content, model
    except Exception as exc:
        return False, "", str(exc)


def generate_daily_playbook(conn: sqlite3.Connection, trade_date: str) -> Dict[str, Any]:
    """Build real-data context for `trade_date` and synthesize a nightly short-term review & tomorrow playbook."""
    ov = conn.execute("SELECT * FROM market_daily_stats WHERE trade_date=?", (trade_date,)).fetchone()
    if not ov:
        return {"ok": False, "content": f"未找到 {trade_date} 的市场统计数据", "used_llm": False}

    indices = [dict(r) for r in conn.execute("SELECT name, close, pct_chg FROM index_daily WHERE trade_date=?", (trade_date,))]
    top_zt = [
        dict(r)
        for r in conn.execute(
            "SELECT ts_code, name, lianban_days, kpl_status, reason, seal_amount, seal_style FROM limit_up_records WHERE trade_date=? AND is_st=0 ORDER BY lianban_days DESC, COALESCE(seal_amount,0) DESC LIMIT 10",
            (trade_date,),
        )
    ]
    top_zb = [
        dict(r)
        for r in conn.execute(
            "SELECT ts_code, name, pct_chg, drawdown_from_high, open_time, kpl_theme, prev_lianban_days FROM broken_board_records WHERE trade_date=? ORDER BY prev_lianban_days DESC, COALESCE(amount_wan,0) DESC LIMIT 8",
            (trade_date,),
        )
    ]
    top_themes = [
        dict(r)
        for r in conn.execute(
            """
            SELECT theme_name, COUNT(DISTINCT ts_code) AS cnt, MAX(lianban_days) AS max_lb
            FROM limit_up_themes
            WHERE trade_date=? AND theme_level='reason'
            GROUP BY theme_name
            ORDER BY cnt DESC, max_lb DESC LIMIT 8
            """,
            (trade_date,),
        )
    ]
    top_hm = [
        dict(r)
        for r in conn.execute(
            "SELECT hm_name, ts_name, net_amount FROM hot_money_trades WHERE trade_date=? ORDER BY ABS(net_amount) DESC LIMIT 8",
            (trade_date,),
        )
    ]
    rev = conn.execute("SELECT emotion_phase, kaipanla_text, tomorrow_plan FROM daily_reviews WHERE trade_date=?", (trade_date,)).fetchone()

    context_obj = {
        "trade_date": trade_date,
        "indices": indices,
        "market_stats": {
            "total_amount_yi": round((ov["total_amount"] or 0) / 1e8, 1),
            "up_count": ov["up_count"],
            "down_count": ov["down_count"],
            "zt_count": ov["zt_count"],
            "broken_count": ov["broken_count"],
            "broken_rate": ov["broken_rate"],
            "dt_count": ov["dt_count"],
            "big_noodle_count": ov["big_noodle_count"],
            "max_board": ov["max_board"],
            "lianban_count": ov["lianban_count"],
            "p1to2": f"{ov['p1to2_num']}/{ov['p1to2_den']}",
            "p2to3": f"{ov['p2to3_num']}/{ov['p2to3_den']}",
            "prev_zt_avg_pct": ov["prev_zt_avg_pct"],
            "prev_lb_avg_pct": ov["prev_lb_avg_pct"],
        },
        "top_themes": top_themes,
        "top_limit_up": top_zt,
        "top_broken_boards": top_zb,
        "top_hot_money": top_hm,
        "user_notes": dict(rev) if rev else {},
    }

    cfg = _get_ai_cfg(conn)
    sys_prompt = (
        "你是拥有10年A股超短线情绪周期实战经验的复盘军师。请严格基于提供的真实数据库JSON，"
        "用简洁锋利的短线语言输出Markdown复盘简报，严禁编造任何未提供的数字。结构：\n"
        "1. 【情绪周期定调与量能温度】\n"
        "2. 【主线题材与高标梯队格局】\n"
        "3. 【炸板与亏钱效应风险诊断】\n"
        "4. 【明日三大博弈剧本（强转强 / 分歧低吸 / 退潮防核）】"
    )
    ok, content, model_used = _call_openai_compat(cfg, sys_prompt, json.dumps(context_obj, ensure_ascii=False))

    used_llm = ok
    if not ok:
        # High-signal deterministic local playbook so feature is 100% useful even before adding an API key
        amt_yi = context_obj["market_stats"]["total_amount_yi"]
        br = ov["broken_rate"] or 0
        prem = ov["prev_zt_avg_pct"] or 0
        regime = "高潮/发酵" if (ov["zt_count"] >= 60 and prem >= 1.5) else ("分歧退潮风险" if (br >= 35 or ov["dt_count"] >= 15) else "震荡轮动")
        theme_str = "、".join(f"**{t['theme_name']}({t['cnt']}板/高{t['max_lb']}板)**" for t in top_themes[:5]) or "暂无集中主线"
        leader_str = "、".join(f"{s['name']}({s['kpl_status'] or str(s['lianban_days']) + '板'})" for s in top_zt[:4])
        zb_str = "、".join(f"{z['name']}({z['pct_chg']:+.1f}%/回落{z['drawdown_from_high']}%)" for z in top_zb[:4]) or "炸板较少"
        hm_str = "、".join(f"{h['hm_name']}→{h['ts_name']}({h['net_amount']:+.0f}万)" for h in top_hm[:4]) or "当日尚未同步游资明细"

        content = (
            f"### 📊 {trade_date} 短线盘后量化复盘简报（本地规则引擎生成）\n\n"
            f"> 💡 提示：当前未配置外部 AI API Key（{model_used}），以下已基于本地真实数据库自动生成结构化战报；在「数据设置」填入 DeepSeek / 通义 / Gemini 或本地 Ollama 后可解锁深度大模型推演。\n\n"
            f"#### 1. 情绪周期定调：**{regime}**\n"
            f"- 全A成交额 **{amt_yi:.0f}亿**，涨 **{ov['up_count']}** / 跌 **{ov['down_count']}**。\n"
            f"- 非ST涨停 **{ov['zt_count']}家**，炸板 **{ov['broken_count']}家（炸板率 {br:.1f}%）**，跌停 **{ov['dt_count']}家**，大面 **{ov['big_noodle_count']}家**。\n"
            f"- 连板生态：最高 **{ov['max_board']}板**，1→2 晋级 `{ov['p1to2_num']}/{ov['p1to2_den']}`，2→3 晋级 `{ov['p2to3_num']}/{ov['p2to3_den']}`，昨涨停今均溢价 **{prem:+.2f}%**。\n\n"
            f"#### 2. 主线题材与高标梯队\n"
            f"- 核心主线：{theme_str}\n"
            f"- 空间龙头梯队：{leader_str}\n"
            f"- 游资动向：{hm_str}\n\n"
            f"#### 3. 炸板与亏钱效应监测\n"
            f"- 重点炸板观察：{zb_str}\n\n"
            f"#### 4. 明日盘前三大博弈预案\n"
            f"- **剧本 A（强转强）**：若明日 09:25 竞价核心主线前排继续大单顶死且昨日炸板票无大面积核按钮，关注 2→3 换手分歧转一致。\n"
            f"- **剧本 B（分歧低吸）**：若高标开盘分歧回落但未跌停且量能维持，重点跟踪近 10 日主线涨停基因股的首阴缩量回踩 5/10 日线机会。\n"
            f"- **剧本 C（退潮风控）**：若竞价出现昨日连板高标核按钮（<-7%）且早盘 30 分钟炸板率快速冲破 40%，严格控仓观望，禁止盲目接力中位杂毛。"
        )
        model_used = "local_rule_engine"

    conn.execute(
        """
        INSERT INTO ai_reports (trade_date, report_type, prompt_summary, content, sql_used, model_name)
        VALUES (?, 'daily_playbook', ?, ?, '', ?)
        """,
        (trade_date, f"{trade_date} 盘后复盘与明日剧本", content, model_used),
    )
    conn.commit()
    return {"ok": True, "trade_date": trade_date, "used_llm": used_llm, "model": model_used, "content": content}


def _local_nl_to_sql(question: str, trade_date: str) -> Tuple[str, str]:
    """Deterministic fallback NL-to-SQL mapper for common short-term trader queries."""
    q = question.strip()
    # Extract theme keyword if present
    kw_match = re.search(r"(机器人|航天|AI|人工智能|芯片|算力|华为|低空|医药|餐饮|新能源|固态|量子|光刻|军工|消费|化工|农业|金融|券商|黄金)", q, re.IGNORECASE)
    kw = kw_match.group(1) if kw_match else ""

    if "炸板" in q:
        where_kw = f"AND (industry LIKE '%{kw}%' OR kpl_theme LIKE '%{kw}%')" if kw else ""
        sql = f"""
        SELECT ts_code, name, pct_chg, drawdown_from_high, first_seal_time, open_time, open_times, kpl_theme, amount_wan
        FROM broken_board_records
        WHERE trade_date = '{trade_date}' {where_kw}
        ORDER BY prev_lianban_days DESC, amount_wan DESC
        LIMIT 40
        """
        return sql.strip(), f"查询 {trade_date} 官方炸板股池" + (f"（含关键词：{kw}）" if kw else "")

    if "竞价" in q:
        where_kw = f"AND theme LIKE '%{kw}%'" if kw else ""
        sql = f"""
        SELECT ts_code, name, bid_pct_chg, rt_pct_chg, bid_amount, bid_change, bid_turnover, theme
        FROM kpl_auction_records
        WHERE trade_date = '{trade_date}' {where_kw}
        ORDER BY bid_amount DESC
        LIMIT 40
        """
        return sql.strip(), f"查询 {trade_date} 开盘啦竞价抢筹榜"

    if "游资" in q or "龙虎榜" in q:
        sql = f"""
        SELECT ts_code, ts_name AS name, hm_name, buy_amount, sell_amount, net_amount
        FROM hot_money_trades
        WHERE trade_date = '{trade_date}'
        ORDER BY net_amount DESC
        LIMIT 40
        """
        return sql.strip(), f"查询 {trade_date} 游资净买入排行"

    if "跌停" in q:
        sql = f"""
        SELECT ts_code, name, pct_chg, continuous_days, seal_amount, amount_wan, industry
        FROM limit_down_records
        WHERE trade_date = '{trade_date}'
        ORDER BY continuous_days DESC, amount_wan DESC
        LIMIT 40
        """
        return sql.strip(), f"查询 {trade_date} 官方跌停池"

    if "成交额" in q or "放量" in q or "资金" in q:
        sql = f"""
        SELECT b.ts_code, COALESCE(NULLIF(s.name,''), b.ts_code) AS name, b.close, b.pct_chg,
               ROUND(b.amount/1e8, 2) AS amount_yi, s.industry
        FROM daily_bars b
        LEFT JOIN stock_basic s ON b.ts_code = s.ts_code
        WHERE b.trade_date = '{trade_date}'
        ORDER BY b.amount DESC
        LIMIT 30
        """
        return sql.strip(), f"查询 {trade_date} 全市场成交额前 30 名"

    if kw:
        sql = f"""
        SELECT ts_code, name, lianban_days, kpl_status, reason, first_seal_time, seal_amount, turnover_rate, circ_mv
        FROM limit_up_records
        WHERE trade_date = '{trade_date}' AND is_st = 0
          AND (reason LIKE '%{kw}%' OR concepts LIKE '%{kw}%' OR industry LIKE '%{kw}%' OR kpl_theme LIKE '%{kw}%')
        ORDER BY lianban_days DESC, seal_amount DESC
        LIMIT 40
        """
        return sql.strip(), f"查询 {trade_date} 包含「{kw}」的涨停标的"

    # Default: Lianban high boards
    sql = f"""
    SELECT ts_code, name, lianban_days, kpl_status, reason, first_seal_time, open_times, seal_amount, turnover_rate, circ_mv
    FROM limit_up_records
    WHERE trade_date = '{trade_date}' AND is_st = 0 AND lianban_days >= 2
    ORDER BY lianban_days DESC, seal_amount DESC
    LIMIT 40
    """
    return sql.strip(), f"查询 {trade_date} 全部非ST连板股（≥2板）"


def nl_query_stocks(conn: sqlite3.Connection, question: str, trade_date: str) -> Dict[str, Any]:
    cfg = _get_ai_cfg(conn)
    sys_prompt = (
        f"你是A股短线数据库SQL专家。当前默认复盘交易日是 '{trade_date}'。\n"
        f"{SCHEMA_GUIDE}\n"
        "请根据用户的中文自然语言选股/查数问题，严格返回JSON格式："
        '{"explanation": "一句话中文解释查询逻辑", "sql": "单条SQLite SELECT查询语句（尽量包含ts_code和name列以便前端跳转K线，最多返回60行）"}。\n'
        "只输出纯JSON，不要加Markdown代码块外的多余文字。"
    )
    ok, raw, model_used = _call_openai_compat(cfg, sys_prompt, question)
    used_llm = False
    sql = ""
    explanation = ""

    if ok:
        try:
            cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
            parsed = json.loads(cleaned)
            sql = str(parsed.get("sql") or "").strip()
            explanation = str(parsed.get("explanation") or "").strip()
            used_llm = True
        except Exception:
            sql = ""

    if not sql:
        sql, explanation = _local_nl_to_sql(question, trade_date)
        model_used = "local_nl_router"

    result = execute_readonly_sql(sql, max_rows=80)
    conn.execute(
        """
        INSERT INTO ai_reports (trade_date, report_type, prompt_summary, content, sql_used, model_name)
        VALUES (?, 'nl_sql', ?, ?, ?, ?)
        """,
        (trade_date, question[:200], explanation, result["sql"], model_used),
    )
    conn.commit()
    return {
        "ok": True,
        "used_llm": used_llm,
        "model": model_used,
        "explanation": explanation,
        **result,
    }
