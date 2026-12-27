"""
Multi-Dimensional Limit-Up Ladder Clustering Engine (`backend/core/ladder_cluster.py`, V3.4.4).

Unravels A-share's hidden daily limit-up echelon relationships across 5 complementary dimensions
strictly using point-in-time data (`<= trade_date`):
  1. 🎯 Theme & Concept Echelons (`theme`): Synonym-fused themes + KPL logic + concepts, with dragon & gap detection.
  2. 🐉 Hot-Money Seat Resonance (`hot_money`): Shared named游资 seats within T-2..T (filtering out T王/拉萨/陆股通 noise),
     plus cross-stock seat rotation ("腾笼换鸟") and separate Institutional / Quant-Board herd cards.
  3. 🔮 Name / 玄学 Keyword Co-Occurrence (`name_meme`): Noise-free 2-char non-corporate tokens & curated A-share
     zodiac / auspicious / numeric / regional-prefix meme clusters (e.g., 东方系, 马字辈, 龙字辈, 恒字辈).
  4. ⚡ Catalyst & Giant-Ecosystem Events (`event`): Extracts M&A/control-change, state-reform, earnings/buyback,
     price-hike, major-order, and giant-supply-chain clusters (华为/英伟达/特斯拉/字节/DeepSeek/宇树/海峡两岸/海南...)
     from limit-up reasons, KPL stock logic, and recent 5-day announcements.
  5. 🌉 Cross-Dimension Bridges, 🔗 Intraday Co-Movement (`stock_anchor_links`), and 🐺 Solo Loner Boards.
"""
from __future__ import annotations

import datetime
import json
import re
import sqlite3
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.core.concept_repo import is_noise_concept, split_concept_text
from backend.core.feed.live_zt_pool import fetch_live_zt_ladder
from backend.core.live_market import get_market_session_info
from backend.core.market_repo import _cluster_theme_name
from backend.core.pattern_special import _get_trading_dates_up_to
from backend.core.stock_utils import extract_reason_themes

# Generic seats excluded from named-游资 clustering (surfaced separately or ignored)
_IGNORE_SEATS = {
    "T王",
    "拉萨系",
    "东方财富拉萨",
    "深股通专用",
    "沪股通专用",
    "深股通",
    "沪股通",
    "北向资金",
    "未知席位",
    "",
}
_SPECIAL_FLOW_SEATS = {"机构专用", "量化打板", "量化基金"}

# Corporate / industry suffixes & generic words stripped when scanning 2-char name memes
_NAME_STOP_2CHAR = {
    "股份", "科技", "集团", "电子", "智能", "精密", "装备", "发展", "实业", "新材",
    "能源", "医药", "生物", "材料", "通信", "软件", "网络", "传媒", "环保", "控股",
    "投资", "建设", "工程", "制造", "电气", "光电", "化工", "食品", "商业", "服务",
    "重工", "汽车", "高科", "中国", "中华", "国际", "时代", "创新", "技术", "产业",
    "设备", "金属", "矿业", "家居", "包装", "服饰", "医疗", "健康", "数字", "信息",
    "文化", "生态", "环境", "园林", "装饰", "建筑", "水泥", "机械", "电机", "工具",
    "仪表", "芯片", "光学", "化学", "物流", "农业", "资源", "药业", "有限", "公司",
    "银行", "证券", "保险", "航空", "铁路", "电力", "热电", "水务", "燃气", "地产",
    "置业", "百货", "零售", "酒店", "旅游", "教育", "出版", "影视", "游戏", "体育",
    "新能", "互联", "数据", "系统", "机电", "精工", "塑业", "纺织", "印务", "造纸",
    "照明", "家居", "电器", "家电", "制药", "基因", "诊断", "器械", "特材", "合金",
    "铜业", "铝业", "钢铁", "煤炭", "石油", "海洋", "高速", "交通", "港口", "机场",
    "航运", "船舶", "军工", "航天", "卫星", "通讯", "微电", "半导", "传感", "激光",
    "电源", "电池", "光伏", "风电", "储能", "氢能", "环保", "洁能", "智慧", "云计",
    "建工", "路桥", "城建", "市政", "建材", "玻璃", "陶瓷", "家具", "乳业", "酒业",
    "饮料", "种业", "牧业", "渔业", "粮油", "商贸", "物流", "快递", "免税", "珠宝",
    "黄金", "有色", "稀土", "锂业", "硅业", "化纤", "橡胶", "塑料", "涂料", "农药",
    "化肥", "精细", "通用", "专用", "自动", "控制", "数控", "动力", "传动", "轴承",
    "齿轮", "阀门", "泵业", "压缩", "制冷", "暖通", "电梯", "线缆", "电缆", "光纤",
    "光缆", "天线", "射频", "显示", "面板", "触控", "声学", "模组", "封装", "测试",
    "设计", "研发", "咨询", "检测", "认证", "安全", "防护", "消防", "安防", "监控",
    "支付", "金融", "租凭", "信托", "期货", "创投", "资产", "管理", "运营", "开发",
    "综合", "贸易", "进出口", "外贸", "跨境", "电商", "社交", "娱乐", "动漫", "广告",
    "营销", "会展", "院线", "广播", "电视", "报业", "印刷", "文具", "玩具", "乐器",
    "日化", "美妆", "个护", "母婴", "宠物", "养老", "康复", "口腔", "眼科", "体检",
    "中药", "西药", "原料", "制剂", "疫苗", "血制", "耗材", "流通", "连锁", "药房",
    "餐饮", "调味", "零食", "烘焙", "茶饮", "咖啡", "预制", "冷链", "生鲜", "果蔬",
    "肉类", "水产", "饲料", "动保", "农机", "农化", "林木", "花卉", "生态", "水利",
    "节能", "减排", "固废", "危废", "再生", "循环", "低碳", "绿色", "清洁", "综合",
    "国资", "央企", "国企", "地方", "城市", "乡村", "振兴", "民生", "幸福", "美好",
    "世纪", "未来", "前沿", "先锋", "领航", "卓越", "宏大", "恒大", "长虹", "长城",
}

# Curated A-share 玄学 (zodiac / mythical / auspicious / numeric) single characters
_RARE_ZODIAC_MEME = {"龙", "凤", "马", "蛇", "虎", "羊", "兔", "鸿", "麒", "麟", "鹤", "鹏", "鹰", "圣", "皇", "仙"}
_AUSPICIOUS_MEME = {"宝", "祥", "福", "顺", "富", "恒", "旺", "发", "盛", "瑞", "泰", "禧", "锦", "喜", "和", "合", "安", "康", "兴", "天", "星"}
_NUMERIC_MEME = {"一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "百", "千", "万"}

# Event / Catalyst & Giant-Ecosystem Regex Rules
_EVENT_RULES: List[Tuple[str, str, str]] = [
    # (label, category, regex)
    ("华为/鸿蒙/海思链", "巨链", r"华为|鸿蒙|海思|昇腾|鲲鹏|问界|智界|尊界|赛力斯"),
    ("英伟达/海外算力链", "巨链", r"英伟达|NVIDIA|GB200|GB300|铜缆|光模块|CPO|液冷|算力租赁|数据中心"),
    ("字节/豆包/AI应用链", "巨链", r"字节|豆包|火山引擎|AI智能体|AI Agent|AI应用|AI安全|词元|语料|数字人"),
    ("特斯拉/马斯克/SpaceX链", "巨链", r"特斯拉|Tesla|马斯克|SpaceX|星链|Optimus|物理AI|自动驾驶|无人驾驶|FSD"),
    ("宇树/人形机器人链", "巨链", r"宇树|人形机器人|具身智能|灵巧手|丝杠|减速器|谐波|机器人"),
    ("DeepSeek/国产大模型", "巨链", r"DeepSeek|深度求索|智谱|Kimi|大模型|国产算力|信创"),
    ("苹果/小米/消费电子链", "巨链", r"苹果|果链|小米|AI眼镜|智能眼镜|折叠屏|AI手机|消费电子"),
    ("海峡两岸/福建自贸", "区域事件", r"海峡两岸|福建|厦门|平潭|对台|两岸"),
    ("海南自贸/封关", "区域事件", r"海南|自贸港|封关|离岛免税"),
    ("西部陆海/一带一路", "区域事件", r"西部陆海|一带一路|新疆|西藏|雅下|水电站"),
    ("并购重组/实控人变更", "重大事件", r"并购|重组|收购|股权转让|控制权|实控人变更|借壳|资产注入|拟购买|重大资产"),
    ("地方国资/央国企改革", "政策事件", r"地方国资|国企改革|国资委|央企|市国资|省国资|混改|市值管理"),
    ("业绩预增/扭亏/回购", "财务事件", r"业绩预增|业绩大增|扭亏|翻倍|净利增|股份回购|回购|高送转|分红"),
    ("大额订单/中标/定点", "业务事件", r"中标|大额订单|重大合同|签约|战略合作|定点|核心供应商|取证|注册证"),
    ("产品涨价/供给紧缺", "周期事件", r"涨价|提价|缺货|供不应求|景气回升|价格上涨|反内卷"),
    ("破产重整/摘帽反转", "困境事件", r"破产重整|重整|摘帽|撤销风险|债务重组"),
]

# Extra theme normalization on top of `_cluster_theme_name`
_EXTRA_THEME_MAP: List[Tuple[str, Tuple[str, ...]]] = [
    ("海峡两岸/区域", ("海峡两岸", "福建", "厦门", "平潭", "海南自贸", "西部陆海")),
    ("网络安全与信创", ("网络安全", "AI安全", "信息安全", "信创", "数据安全", "量子")),
    ("AI与算力", ("词元概念", "物理AI", "数字人", "智谱", "算力", "AI应用", "大模型")),
]


def _normalize_theme(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    for gname, kws in _EXTRA_THEME_MAP:
        for kw in kws:
            if kw.lower() in s.lower():
                return gname
    return _cluster_theme_name(s)


def _clean_stock_name(name: str) -> str:
    s = re.sub(r"^\*?ST|^[NCU](?=[\u4e00-\u9fff])|[ABＡＢ]$", "", (name or "").strip())
    return s.strip()


def _resolve_date(conn: sqlite3.Connection, trade_date: Optional[str]) -> Tuple[str, bool]:
    sess = get_market_session_info(conn)
    if trade_date:
        is_live = bool(trade_date == sess["today"] and sess["should_use_live"])
        return trade_date, is_live
    if sess["today_active"] and sess["should_use_live"]:
        return sess["today"], True
    row = conn.execute("SELECT MAX(trade_date) FROM limit_up_records").fetchone()
    latest = str(row[0]) if (row and row[0]) else sess["today"]
    return latest, False


def _build_ladder_member(st: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = {
        "ts_code": st["ts_code"],
        "name": st["name"],
        "lianban_days": st["lianban_days"],
        "industry": st["industry"],
        "board_type": st["board_type"],
        "is_20cm": st["board_type"] in ("chinext", "star"),
        "first_seal_hhmm": st["first_seal_hhmm"],
        "seal_style": st["seal_style"],
        "seal_amount_wan": st["seal_amount_wan"],
        "circ_mv": st["circ_mv"],
        "reason": st["reason"],
    }
    if extra:
        out.update(extra)
    return out


def _detect_echelon_gaps(members: List[Dict[str, Any]]) -> List[str]:
    lbs = sorted({int(m["lianban_days"]) for m in members if int(m["lianban_days"]) >= 1}, reverse=True)
    if not lbs or lbs[0] <= 2:
        return []
    present = set(lbs)
    gaps = [f"缺{k}板中继" for k in range(lbs[0] - 1, 1, -1) if k not in present]
    return gaps


def get_multidim_ladder_clusters(
    conn: sqlite3.Connection,
    trade_date: Optional[str] = None,
    live: Optional[bool] = None,
    include_st: bool = False,
    lookback_lhb_days: int = 3,
) -> Dict[str, Any]:
    """
    Build a comprehensive 5-dimension limit-up ladder clustering graph for `trade_date` (zero look-ahead).
    """
    t0 = time.time()
    td, auto_live = _resolve_date(conn, trade_date)
    use_live = auto_live if live is None else bool(live)

    # 1. Load today's limit-up universe (live or archived DB)
    raw_zt: List[Dict[str, Any]] = []
    if use_live:
        try:
            lres = fetch_live_zt_ladder(conn, include_st=include_st)
            raw_zt = lres.get("items") or []
        except Exception:
            raw_zt = []

    if not raw_zt:
        st_sql = "" if include_st else "AND r.is_st = 0"
        raw_zt = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT r.ts_code,
                       COALESCE(NULLIF(r.name, ''), sb.name, r.ts_code) AS name,
                       COALESCE(r.lianban_days, 1) AS lianban_days,
                       COALESCE(NULLIF(r.industry, ''), sb.industry, '') AS industry,
                       COALESCE(r.reason, '') AS reason,
                       COALESCE(r.kpl_theme, '') AS kpl_theme,
                       COALESCE(r.concepts, sb.concepts, '') AS concepts,
                       COALESCE(r.first_seal_time, '') AS first_seal_time,
                       COALESCE(r.seal_style, 'normal') AS seal_style,
                       COALESCE(r.open_times, 0) AS open_times,
                       r.seal_amount,
                       COALESCE(r.circ_mv, sb.circ_mv) AS circ_mv,
                       COALESCE(NULLIF(r.board_type, ''), sb.board, 'main') AS board_type,
                       COALESCE(r.is_st, sb.is_st, 0) AS is_st
                FROM limit_up_records r
                LEFT JOIN stock_basic sb ON r.ts_code = sb.ts_code
                WHERE r.trade_date = ? {st_sql}
                ORDER BY r.lianban_days DESC, r.first_seal_time ASC
                """,
                (td,),
            ).fetchall()
        ]

    if not raw_zt:
        return {
            "trade_date": td,
            "is_live": use_live,
            "total_zt": 0,
            "summary": {},
            "theme_clusters": [],
            "hot_money_clusters": [],
            "seat_rotations": [],
            "name_meme_clusters": [],
            "event_clusters": [],
            "intraday_co_moves": [],
            "bridge_stocks": [],
            "loner_stocks": [],
            "stock_profiles": {},
            "elapsed_ms": round((time.time() - t0) * 1000, 1),
        }

    # Normalize stock records
    stocks: Dict[str, Dict[str, Any]] = {}
    for r in raw_zt:
        tc = str(r.get("ts_code") or "").upper()
        if not tc:
            continue
        name = str(r.get("name") or tc)
        if not include_st and ("ST" in name.upper() or int(r.get("is_st") or 0) == 1):
            continue
        fst = str(r.get("first_seal_time") or "")
        hhmm = fst.split(" ")[-1][:5] if fst else ""
        stocks[tc] = {
            "ts_code": tc,
            "name": name,
            "clean_name": _clean_stock_name(name),
            "lianban_days": max(1, int(r.get("lianban_days") or 1)),
            "industry": str(r.get("industry") or "").strip(),
            "reason": str(r.get("reason") or "").strip(),
            "kpl_theme": str(r.get("kpl_theme") or "").strip(),
            "concepts_raw": str(r.get("concepts") or ""),
            "first_seal_hhmm": hhmm,
            "seal_style": str(r.get("seal_style") or "normal"),
            "open_times": int(r.get("open_times") or 0),
            "seal_amount_wan": round(float(r["seal_amount"]), 1) if r.get("seal_amount") else None,
            "circ_mv": round(float(r["circ_mv"]), 1) if r.get("circ_mv") else None,
            "board_type": str(r.get("board_type") or "main"),
        }

    codes = list(stocks.keys())
    c_ph = ",".join("?" for _ in codes)

    # 2. Batch enrich from local knowledge tables strictly <= td
    # 2a. KPL stock logic: same-day concepts for accurate TODAY theme clustering, plus recent logic_desc
    min_kpl_d = (datetime.date.fromisoformat(td) - datetime.timedelta(days=10)).isoformat()
    kpl_today_concepts: Dict[str, List[str]] = defaultdict(list)
    kpl_logic_by_code: Dict[str, List[str]] = defaultdict(list)
    for r in conn.execute(
        f"""
        SELECT trade_date, ts_code, concept_name, logic_desc
        FROM kpl_stock_logic
        WHERE trade_date >= ? AND trade_date <= ? AND ts_code IN ({c_ph})
        ORDER BY trade_date DESC, COALESCE(hot_num, 0) DESC
        """,
        [min_kpl_d, td, *codes],
    ).fetchall():
        tc = r["ts_code"]
        cn = (r["concept_name"] or "").strip()
        ld = (r["logic_desc"] or "").strip()
        if r["trade_date"] == td and cn and cn not in kpl_today_concepts[tc] and len(kpl_today_concepts[tc]) < 4:
            kpl_today_concepts[tc].append(cn)
        if ld and len(kpl_logic_by_code[tc]) < 2:
            kpl_logic_by_code[tc].append(ld[:160])

    # 2b. Concept index (clean non-noise concepts)
    conc_by_code: Dict[str, List[str]] = defaultdict(list)
    for r in conn.execute(
        f"SELECT ts_code, concept_name FROM stock_concept_index WHERE ts_code IN ({c_ph})",
        codes,
    ).fetchall():
        cn = (r["concept_name"] or "").strip()
        if cn and not is_noise_concept(cn) and cn not in conc_by_code[r["ts_code"]]:
            conc_by_code[r["ts_code"]].append(cn)

    # 2c. Recent announcements (past 7 calendar days strictly <= td)
    min_ann_d = (datetime.date.fromisoformat(td) - datetime.timedelta(days=7)).isoformat()
    ann_by_code: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    for r in conn.execute(
        f"""
        SELECT ts_code, trade_date, title, tags_json
        FROM stock_announcements
        WHERE trade_date >= ? AND trade_date <= ? AND ts_code IN ({c_ph})
        ORDER BY trade_date DESC
        """,
        [min_ann_d, td, *codes],
    ).fetchall():
        title = (r["title"] or "").strip()
        tags = (r["tags_json"] or "").strip()
        if title and len(ann_by_code[r["ts_code"]]) < 4:
            ann_by_code[r["ts_code"]].append((title, tags))

    # 2d. Hot-money seat trades (past `lookback_lhb_days` trading days strictly <= td)
    lhb_dates = _get_trading_dates_up_to(conn, td, limit=max(1, lookback_lhb_days))
    hm_by_seat: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)  # hm_name -> {ts_code -> best trade info}
    hm_sells_today: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    hm_buys_today: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if lhb_dates:
        d_ph = ",".join("?" for _ in lhb_dates)
        # Trades on today's ZT stocks within T-2..T
        for r in conn.execute(
            f"""
            SELECT trade_date, ts_code, ts_name, hm_name, buy_amount, sell_amount, net_amount
            FROM hot_money_trades
            WHERE trade_date IN ({d_ph}) AND ts_code IN ({c_ph})
            ORDER BY trade_date DESC, buy_amount DESC
            """,
            [*lhb_dates, *codes],
        ).fetchall():
            hm = str(r["hm_name"] or "").strip()
            if not hm or hm in _IGNORE_SEATS:
                continue
            tc = r["ts_code"]
            buy_w = float(r["buy_amount"] or 0.0)
            sell_w = float(r["sell_amount"] or 0.0)
            net_w = float(r["net_amount"] or 0.0)
            if buy_w < 300.0 and net_w < 300.0:
                continue
            prev = hm_by_seat[hm].get(tc)
            if not prev or buy_w > prev["buy_wan"]:
                hm_by_seat[hm][tc] = {
                    "trade_date": r["trade_date"],
                    "is_today": r["trade_date"] == td,
                    "buy_wan": round(buy_w, 1),
                    "sell_wan": round(sell_w, 1),
                    "net_wan": round(net_w, 1),
                }

        # For seat rotations ("腾笼换鸟"): check today's ALL LHB trades for named游资
        for r in conn.execute(
            """
            SELECT ts_code, ts_name, hm_name, buy_amount, sell_amount, net_amount
            FROM hot_money_trades
            WHERE trade_date = ?
            """,
            (td,),
        ).fetchall():
            hm = str(r["hm_name"] or "").strip()
            if not hm or hm in _IGNORE_SEATS or hm in _SPECIAL_FLOW_SEATS:
                continue
            buy_w = float(r["buy_amount"] or 0.0)
            sell_w = float(r["sell_amount"] or 0.0)
            if sell_w >= 800.0 and buy_w < sell_w * 0.4:
                hm_sells_today[hm].append({"ts_code": r["ts_code"], "name": r["ts_name"], "sell_wan": round(sell_w, 1)})
            elif buy_w >= 800.0 and sell_w < buy_w * 0.4 and r["ts_code"] in stocks:
                hm_buys_today[hm].append({"ts_code": r["ts_code"], "name": stocks[r["ts_code"]]["name"], "buy_wan": round(buy_w, 1)})

    # 2e. Empirical intraday co-movement links among today's ZT stocks (`stock_anchor_links`)
    co_moves: List[Dict[str, Any]] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    for r in conn.execute(
        f"""
        SELECT ts_code, anchor_code, daily_corr, leadlag_score, lead_mins, shared_tags_json
        FROM stock_anchor_links
        WHERE ts_code IN ({c_ph}) AND anchor_code IN ({c_ph})
          AND (COALESCE(daily_corr, 0) >= 0.45 OR COALESCE(leadlag_score, 0) >= 0.45)
        ORDER BY COALESCE(leadlag_score, 0) + COALESCE(daily_corr, 0) DESC
        LIMIT 40
        """,
        [*codes, *codes],
    ).fetchall():
        a, b = r["ts_code"], r["anchor_code"]
        if a == b:
            continue
        key = (min(a, b), max(a, b))
        if key in seen_pairs:
            continue
        seen_pairs.add(key)
        sa, sb = stocks[a], stocks[b]
        shared = []
        try:
            shared = json.loads(r["shared_tags_json"] or "[]")[:4]
        except Exception:
            pass
        co_moves.append(
            {
                "stock_a": {"ts_code": a, "name": sa["name"], "lb": sa["lianban_days"], "industry": sa["industry"]},
                "stock_b": {"ts_code": b, "name": sb["name"], "lb": sb["lianban_days"], "industry": sb["industry"]},
                "cross_industry": bool(sa["industry"] and sb["industry"] and sa["industry"] != sb["industry"]),
                "daily_corr": round(float(r["daily_corr"] or 0.0), 2),
                "leadlag_score": round(float(r["leadlag_score"] or 0.0), 2),
                "lead_mins": round(float(r["lead_mins"]), 1) if r["lead_mins"] is not None else None,
                "shared_tags": shared,
            }
        )

    # Track per-stock memberships across ALL dimensions
    stock_memberships: Dict[str, List[Dict[str, str]]] = defaultdict(list)

    # =========================================================================
    # DIMENSION 1: 🎯 主线题材 / 概念大梯队 (`theme_clusters`)
    # =========================================================================
    theme_buckets: Dict[str, Set[str]] = defaultdict(set)
    for tc, st in stocks.items():
        raw_tags: List[str] = []
        # Priority 1: reason & kpl_theme
        for t in extract_reason_themes(st["reason"]):
            raw_tags.append(t)
        if st["kpl_theme"]:
            for t in split_concept_text(st["kpl_theme"]):
                raw_tags.append(t)
        # Priority 2: Same-day KPL hot concepts only (prevents stale peripheral concepts polluting today's ladder)
        for cn in kpl_today_concepts.get(tc, [])[:2]:
            raw_tags.append(cn)
        # Priority 3: industry fallback if reason had few tags
        if st["industry"]:
            raw_tags.append(st["industry"])

        norm_tags: Set[str] = set()
        for rt in raw_tags:
            nt = _normalize_theme(rt)
            if nt and not is_noise_concept(nt) and len(nt) >= 2:
                norm_tags.add(nt)
        for nt in norm_tags:
            theme_buckets[nt].add(tc)

    # Prune redundant pure-subset buckets (e.g., if sub-tag is exact subset of a broader cluster with <=2 stocks)
    theme_clusters: List[Dict[str, Any]] = []
    for tname, tcodes in theme_buckets.items():
        if len(tcodes) < 2:
            continue
        m_list = sorted(
            [_build_ladder_member(stocks[c]) for c in tcodes],
            key=lambda x: (-x["lianban_days"], x["first_seal_hhmm"] or "99:99", -(x["seal_amount_wan"] or 0.0)),
        )
        max_lb = m_list[0]["lianban_days"]
        total_seal = round(sum(float(x["seal_amount_wan"] or 0.0) for x in m_list), 1)
        cnt_20cm = sum(1 for x in m_list if x["is_20cm"])
        gaps = _detect_echelon_gaps(m_list)
        # Tier breakdown string
        tier_cnts: Dict[int, int] = defaultdict(int)
        for x in m_list:
            tier_cnts[x["lianban_days"]] += 1
        tier_str = " · ".join(f"{k}板×{tier_cnts[k]}" for k in sorted(tier_cnts.keys(), reverse=True))
        theme_clusters.append(
            {
                "id": f"theme:{tname}",
                "dimension": "theme",
                "name": tname,
                "count": len(m_list),
                "max_lb": max_lb,
                "dragon": {"ts_code": m_list[0]["ts_code"], "name": m_list[0]["name"], "lb": max_lb},
                "cnt_20cm": cnt_20cm,
                "total_seal_wan": total_seal,
                "tier_summary": tier_str,
                "echelon_gaps": gaps,
                "members": m_list,
            }
        )

    theme_clusters.sort(key=lambda c: (-c["count"], -c["max_lb"], -c["total_seal_wan"]))
    theme_clusters = theme_clusters[:18]
    for cl in theme_clusters:
        for m in cl["members"]:
            stock_memberships[m["ts_code"]].append({"dim": "theme", "label": f"🎯 {cl['name']}"})

    # =========================================================================
    # DIMENSION 2: 🐉 游资席位暗线共振 (`hot_money_clusters` + `seat_rotations`)
    # =========================================================================
    hot_money_clusters: List[Dict[str, Any]] = []
    for hm, tc_map in hm_by_seat.items():
        if hm in _SPECIAL_FLOW_SEATS:
            # Higher quality bar for 机构专用 / 量化打板 so only strong herds surface
            if hm == "机构专用":
                filtered = {c: info for c, info in tc_map.items() if info["net_wan"] >= 1500.0}
                min_cnt = 2
                seat_kind = "机构净买"
            else:
                filtered = {c: info for c, info in tc_map.items() if info["buy_wan"] >= 1000.0 and info["is_today"]}
                min_cnt = 3
                seat_kind = "量化抱团"
        else:
            filtered = tc_map
            min_cnt = 2
            seat_kind = "知名游资"

        if len(filtered) < min_cnt:
            continue

        m_list = sorted(
            [
                _build_ladder_member(
                    stocks[c],
                    {
                        "hm_buy_wan": info["buy_wan"],
                        "hm_net_wan": info["net_wan"],
                        "hm_date": info["trade_date"],
                        "hm_is_today": info["is_today"],
                    },
                )
                for c, info in filtered.items()
            ],
            key=lambda x: (-x["lianban_days"], -(x["hm_buy_wan"] or 0.0)),
        )
        total_buy = round(sum(float(x["hm_buy_wan"] or 0.0) for x in m_list), 1)
        cross_ind = len({x["industry"] for x in m_list if x["industry"]}) >= 2
        hot_money_clusters.append(
            {
                "id": f"hm:{hm}",
                "dimension": "hot_money",
                "name": hm,
                "seat_kind": seat_kind,
                "count": len(m_list),
                "max_lb": m_list[0]["lianban_days"],
                "total_buy_wan": total_buy,
                "cross_industry": cross_ind,
                "tip": (
                    f"{seat_kind}近{len(lhb_dates)}日同步介入 {len(m_list)} 只当日涨停股（合买 {round(total_buy / 1e4, 2)}亿"
                    + ("，跨行业联动！" if cross_ind else "")
                    + "）"
                ),
                "members": m_list,
            }
        )

    hot_money_clusters.sort(
        key=lambda c: (0 if c["seat_kind"] == "知名游资" else 1, -c["count"], -c["total_buy_wan"])
    )
    for cl in hot_money_clusters:
        prefix = "🐉" if cl["seat_kind"] == "知名游资" else ("🏛️" if cl["seat_kind"] == "机构净买" else "🤖")
        for m in cl["members"]:
            stock_memberships[m["ts_code"]].append({"dim": "hot_money", "label": f"{prefix} {cl['name']}"})

    seat_rotations: List[Dict[str, Any]] = []
    for hm, buys in hm_buys_today.items():
        sells = hm_sells_today.get(hm)
        if not sells:
            continue
        buy_codes = {b["ts_code"] for b in buys}
        pure_sells = [s for s in sells if s["ts_code"] not in buy_codes]
        if pure_sells:
            seat_rotations.append(
                {
                    "hm_name": hm,
                    "sold": sorted(pure_sells, key=lambda x: -x["sell_wan"])[:3],
                    "bought_zt": sorted(buys, key=lambda x: -x["buy_wan"])[:3],
                }
            )
    seat_rotations.sort(key=lambda r: -(r["bought_zt"][0]["buy_wan"] if r["bought_zt"] else 0.0))

    # =========================================================================
    # DIMENSION 3: 🔮 玄学 / 名称关键字共现 (`name_meme_clusters`)
    # =========================================================================
    # 3A: Exact 2-char non-corporate substrings shared by >=2 ZT stocks
    token2_map: Dict[str, Set[str]] = defaultdict(set)
    for tc, st in stocks.items():
        cn = st["clean_name"]
        if len(cn) < 2:
            continue
        seen_sub = set()
        for idx in range(len(cn) - 1):
            sub = cn[idx : idx + 2]
            if not re.match(r"^[\u4e00-\u9fff]{2}$", sub):
                continue
            if sub in _NAME_STOP_2CHAR:
                continue
            if sub not in seen_sub:
                seen_sub.add(sub)
                token2_map[sub].add(tc)

    # 3B: Curated 1-char A-share 玄学 tokens (strict bar: >=3 stocks, OR >=2 with rare zodiac/prefix + >=2B leader)
    char1_map: Dict[str, Set[str]] = defaultdict(set)
    prefix1_map: Dict[str, Set[str]] = defaultdict(set)
    for tc, st in stocks.items():
        cn = st["clean_name"]
        if not cn:
            continue
        if cn[0] in (_RARE_ZODIAC_MEME | _AUSPICIOUS_MEME | _NUMERIC_MEME):
            prefix1_map[cn[0]].add(tc)
        for ch in set(cn):
            if ch in (_RARE_ZODIAC_MEME | _AUSPICIOUS_MEME | _NUMERIC_MEME):
                char1_map[ch].add(tc)

    name_meme_clusters: List[Dict[str, Any]] = []
    used_meme_sets: List[Set[str]] = []

    # Add 2-char exact memes first (highest precision!)
    for tok, tcodes in sorted(token2_map.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(tcodes) < 2:
            continue
        m_list = sorted(
            [_build_ladder_member(stocks[c]) for c in tcodes],
            key=lambda x: (-x["lianban_days"], x["first_seal_hhmm"] or "99:99"),
        )
        name_meme_clusters.append(
            {
                "id": f"meme2:{tok}",
                "dimension": "name_meme",
                "name": f"「{tok}」字辈",
                "keyword": tok,
                "meme_kind": "双字共现",
                "count": len(m_list),
                "max_lb": m_list[0]["lianban_days"],
                "tip": f"名称共含「{tok}」共 {len(m_list)} 只涨停（最高 {m_list[0]['lianban_days']} 板 {m_list[0]['name']}）",
                "members": m_list,
            }
        )
        used_meme_sets.append(set(tcodes))

    # Add 1-char curated memes (skip exact subsets of already-added 2-char memes)
    for ch, tcodes in sorted(char1_map.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        cnt = len(tcodes)
        max_lb_c = max(stocks[c]["lianban_days"] for c in tcodes)
        is_zodiac = ch in _RARE_ZODIAC_MEME
        is_num = ch in _NUMERIC_MEME
        is_prefix_pair = len(prefix1_map.get(ch, set())) >= 2 and max_lb_c >= 2
        if not (cnt >= 3 or (cnt >= 2 and is_zodiac) or is_prefix_pair):
            continue
        if any(tcodes.issubset(prev) for prev in used_meme_sets):
            continue
        m_kind = "生肖/瑞兽玄学" if is_zodiac else ("数字玄学" if is_num else ("同首字玄学" if is_prefix_pair and cnt == 2 else "吉祥字玄学"))
        m_list = sorted(
            [_build_ladder_member(stocks[c]) for c in tcodes],
            key=lambda x: (-x["lianban_days"], x["first_seal_hhmm"] or "99:99"),
        )
        name_meme_clusters.append(
            {
                "id": f"meme1:{ch}",
                "dimension": "name_meme",
                "name": f"「{ch}」字玄学",
                "keyword": ch,
                "meme_kind": m_kind,
                "count": len(m_list),
                "max_lb": m_list[0]["lianban_days"],
                "tip": f"{m_kind}：当日 {len(m_list)} 只涨停股带「{ch}」字（领涨 {m_list[0]['lianban_days']} 板 {m_list[0]['name']}）",
                "members": m_list,
            }
        )
        used_meme_sets.append(set(tcodes))

    name_meme_clusters.sort(key=lambda c: (-c["count"], -c["max_lb"]))
    name_meme_clusters = name_meme_clusters[:12]
    for cl in name_meme_clusters:
        for m in cl["members"]:
            stock_memberships[m["ts_code"]].append({"dim": "name_meme", "label": f"🔮 {cl['name']}"})

    # =========================================================================
    # DIMENSION 4: ⚡ 重大事件 / 巨链生态催化 (`event_clusters`)
    # =========================================================================
    event_buckets: Dict[Tuple[str, str], Dict[str, str]] = defaultdict(dict)  # (ev_name, ev_cat) -> {ts_code: evidence}
    for tc, st in stocks.items():
        # Focus strictly on TODAY's reason + kpl_theme + same-day KPL concepts + recent announcements + top KPL logic
        kpl_txt = " | ".join(kpl_today_concepts.get(tc, [])[:3] + kpl_logic_by_code.get(tc, [])[:1])
        ann_txt = " | ".join(f"{t} {tg}" for t, tg in ann_by_code.get(tc, []))
        full_blob = f"{st['reason']} || {st['kpl_theme']} || {ann_txt} || {kpl_txt}"

        for ev_name, ev_cat, pattern in _EVENT_RULES:
            m_obj = re.search(pattern, full_blob, re.IGNORECASE)
            if not m_obj:
                continue
            # Build concise verifiable evidence
            ev_hit = m_obj.group(0)
            if re.search(pattern, st["reason"], re.IGNORECASE):
                evidence = f"涨停主因命中「{ev_hit}」: {st['reason'][:42]}"
            elif ann_txt and re.search(pattern, ann_txt, re.IGNORECASE):
                first_ann = next((t for t, tg in ann_by_code.get(tc, []) if re.search(pattern, f"{t} {tg}", re.IGNORECASE)), "")
                evidence = f"近期公告「{ev_hit}」: {first_ann[:44]}"
            elif kpl_txt and re.search(pattern, kpl_txt, re.IGNORECASE):
                evidence = f"开盘啦逻辑命中「{ev_hit}」"
            else:
                evidence = f"概念生态命中「{ev_hit}」"
            event_buckets[(ev_name, ev_cat)][tc] = evidence

    event_clusters: List[Dict[str, Any]] = []
    for (ev_name, ev_cat), ev_map in event_buckets.items():
        if len(ev_map) < 2:
            continue
        m_list = sorted(
            [_build_ladder_member(stocks[c], {"evidence": ev_txt}) for c, ev_txt in ev_map.items()],
            key=lambda x: (-x["lianban_days"], x["first_seal_hhmm"] or "99:99"),
        )
        event_clusters.append(
            {
                "id": f"event:{ev_name}",
                "dimension": "event",
                "name": ev_name,
                "event_category": ev_cat,
                "count": len(m_list),
                "max_lb": m_list[0]["lianban_days"],
                "tip": f"{ev_cat}催化共振：{len(m_list)} 只涨停（最高 {m_list[0]['lianban_days']} 板 {m_list[0]['name']}）",
                "members": m_list,
            }
        )
    event_clusters.sort(key=lambda c: (-c["count"], -c["max_lb"]))
    event_clusters = event_clusters[:15]
    for cl in event_clusters:
        for m in cl["members"]:
            stock_memberships[m["ts_code"]].append({"dim": "event", "label": f"⚡ {cl['name']}"})

    # =========================================================================
    # DIMENSION 5: 🌉 跨维度桥梁股 (`bridge_stocks`) & 🐺 独立孤狼板 (`loner_stocks`)
    # =========================================================================
    bridge_stocks: List[Dict[str, Any]] = []
    loner_stocks: List[Dict[str, Any]] = []
    stock_profiles: Dict[str, Dict[str, Any]] = {}

    for tc, st in stocks.items():
        mems = stock_memberships.get(tc) or []
        dims = sorted({m["dim"] for m in mems})
        theme_cnt = sum(1 for m in mems if m["dim"] == "theme")
        has_named_hm = any(m["dim"] == "hot_money" and m["label"].startswith("🐉") for m in mems)
        labels = [m["label"] for m in mems]
        # True cross-dimension / cross-theme bridge: >=3 dims, OR (>=2 themes & >=2 dims), OR (named游资 + theme + event/meme)
        is_bridge = bool(len(dims) >= 3 or (theme_cnt >= 2 and len(dims) >= 2) or (has_named_hm and theme_cnt >= 1 and len(labels) >= 3))
        is_loner = len(labels) == 0
        stock_profiles[tc] = {
            "memberships": labels[:6],
            "dimensions": dims,
            "cluster_count": len(labels),
            "dim_count": len(dims),
            "is_bridge": is_bridge,
            "is_loner": is_loner,
        }
        if is_bridge:
            bridge_stocks.append(
                _build_ladder_member(
                    st,
                    {
                        "memberships": labels[:6],
                        "dimensions": dims,
                        "dim_count": len(dims),
                        "cluster_count": len(labels),
                    },
                )
            )
        elif is_loner:
            ann_hint = ann_by_code.get(tc, [("", "")])[0][0][:45] if ann_by_code.get(tc) else ""
            loner_stocks.append(
                _build_ladder_member(
                    st,
                    {
                        "solo_hint": ann_hint or st["reason"] or st["industry"] or "独立个股板（无明显板块/席位共振）",
                    },
                )
            )

    bridge_stocks.sort(key=lambda x: (-x["dim_count"], -x["lianban_days"], -x["cluster_count"]))
    loner_stocks.sort(key=lambda x: (-x["lianban_days"], x["first_seal_hhmm"] or "99:99"))

    return {
        "trade_date": td,
        "is_live": use_live,
        "total_zt": len(stocks),
        "lhb_window_dates": lhb_dates,
        "summary": {
            "total_zt": len(stocks),
            "theme_cluster_count": len(theme_clusters),
            "hot_money_cluster_count": len(hot_money_clusters),
            "seat_rotation_count": len(seat_rotations),
            "name_meme_count": len(name_meme_clusters),
            "event_cluster_count": len(event_clusters),
            "co_move_count": len(co_moves),
            "bridge_count": len(bridge_stocks),
            "loner_count": len(loner_stocks),
            "covered_rate_pct": round((len(stocks) - len(loner_stocks)) / len(stocks) * 100.0, 1) if stocks else 0.0,
        },
        "theme_clusters": theme_clusters,
        "hot_money_clusters": hot_money_clusters,
        "seat_rotations": seat_rotations[:10],
        "name_meme_clusters": name_meme_clusters,
        "event_clusters": event_clusters,
        "intraday_co_moves": co_moves[:20],
        "bridge_stocks": bridge_stocks[:20],
        "loner_stocks": loner_stocks,
        "stock_profiles": stock_profiles,
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
    }
