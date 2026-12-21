"""A-share domain utilities: code normalization, board rules, limit prices, seal styles, theme parsing."""
import math
import re
from typing import List, Optional, Tuple


def normalize_ts_code(raw_code: str, filename_hint: str = "") -> str:
    """Normalize 'sh600519', '600519.SH', '920005' (+ filename 'bj920005.csv') -> '600519.SH'."""
    code = str(raw_code).strip().upper()
    if "." in code:
        parts = code.split(".")
        if len(parts) == 2 and parts[1] in ("SH", "SZ", "BJ"):
            return f"{parts[0].zfill(6)}.{parts[1]}"
    m = re.match(r"^(SH|SZ|BJ)(\d{6})$", code)
    if m:
        return f"{m.group(2)}.{m.group(1)}"

    digits = re.sub(r"\D", "", code).zfill(6)
    hint = filename_hint.lower()
    if "/sh" in hint or hint.startswith("sh"):
        return f"{digits}.SH"
    if "/sz" in hint or hint.startswith("sz"):
        return f"{digits}.SZ"
    if "/bj" in hint or hint.startswith("bj"):
        return f"{digits}.BJ"

    if digits.startswith(("60", "68", "900")):
        return f"{digits}.SH"
    if digits.startswith(("00", "30", "200")):
        return f"{digits}.SZ"
    if digits.startswith(("4", "8", "92")):
        return f"{digits}.BJ"
    return f"{digits}.SZ"


def parse_board_info(ts_code: str, name: str = "") -> Tuple[str, str, bool]:
    """Return (exchange, board_type, is_st). board_type in ('main','chinext','star','bse')."""
    symbol, _, exchange = ts_code.partition(".")
    is_st = "ST" in (name or "").upper()
    if exchange == "BJ" or symbol.startswith(("4", "8", "92")):
        return "BJ", "bse", is_st
    if symbol.startswith(("688", "689")):
        return "SH", "star", is_st
    if symbol.startswith(("300", "301", "302")):
        return "SZ", "chinext", is_st
    return exchange or ("SH" if symbol.startswith("6") else "SZ"), "main", is_st


def limit_ratio_for_board(board_type: str, is_st: bool = False) -> float:
    if board_type == "bse":
        return 0.30
    if board_type in ("chinext", "star"):
        return 0.20
    if is_st:
        return 0.05
    return 0.10


def round_half_up_2(val: float) -> float:
    return math.floor(val * 100.0 + 0.5 + 1e-9) / 100.0


def calc_limit_prices(pre_close: float, board_type: str, is_st: bool = False) -> Tuple[float, float]:
    ratio = limit_ratio_for_board(board_type, is_st)
    up = round_half_up_2(pre_close * (1.0 + ratio))
    down = round_half_up_2(pre_close * (1.0 - ratio))
    return up, down


def normalize_volume_to_lots(vol: float, amount: float, close: float) -> float:
    """
    Auto-detect whether CSV volume is in shares (股) or lots (手 = 100 shares),
    and always normalize to lots (手).
    """
    if vol <= 0 or amount <= 0 or close <= 0:
        return vol
    implied_price_per_unit = amount / vol
    ratio = implied_price_per_unit / close
    if 0.3 <= ratio <= 3.0:
        return round(vol / 100.0, 2)
    return round(vol, 2)


def classify_seal_style(
    first_seal_time: str,
    open_times: int,
    auction_pct: Optional[float],
    pct_chg: Optional[float],
    open_price: Optional[float] = None,
    low_price: Optional[float] = None,
    high_price: Optional[float] = None,
) -> str:
    """Classify limit-up seal pattern: yizi / t_board / miao / lan / normal."""
    opened_at_limit = False
    if open_price is not None and high_price is not None and high_price > 0:
        opened_at_limit = abs(open_price - high_price) <= 0.011
    elif auction_pct is not None and pct_chg is not None:
        opened_at_limit = abs(auction_pct - pct_chg) <= 0.25

    if opened_at_limit:
        if open_times == 0 and (low_price is None or high_price is None or abs(low_price - high_price) <= 0.011):
            return "yizi"
        return "t_board"

    if open_times >= 2:
        return "lan"

    t_str = (first_seal_time or "").strip()
    hhmmss = t_str.split(" ")[-1] if " " in t_str else t_str
    if hhmmss and hhmmss <= "09:35:00":
        return "miao"

    return "normal"


_STOP_THEMES = {
    "", "无", "其他", "未知", "业绩预增", "业绩增长", "业绩大增", "扭亏为盈",
    "年报预增", "中报预增", "季报预增", "三季报增长", "半年报增长", "业绩超预期",
    "深股通", "沪股通", "融资融券", "转融券标的", "标普道琼斯A股", "富时罗素概念",
    "富时罗素概念股", "MSCI概念", "央企国企改革", "国企改革", "地方国企改革",
    "专精特新", "新股与次新股", "次新股", "注册制次新股", "核准制次新股",
    "ST板块", "昨日涨停", "昨日连板",
}


def extract_reason_themes(reason: str) -> List[str]:
    """Split '商业航天+卫星遥感+毫米波雷达' into clean theme tags."""
    if not reason:
        return []
    raw_parts = re.split(r"[+＋、，,/|；;]", str(reason))
    seen = set()
    result = []
    for part in raw_parts:
        clean = part.strip()
        if not clean or len(clean) > 22:
            continue
        if clean in _STOP_THEMES:
            continue
        if clean not in seen:
            seen.add(clean)
            result.append(clean)
    return result


def extract_concept_themes(concepts: str) -> List[str]:
    if not concepts:
        return []
    raw_parts = re.split(r"[;；、,，]", str(concepts))
    seen = set()
    result = []
    for part in raw_parts:
        clean = part.strip()
        if not clean or clean in _STOP_THEMES:
            continue
        if clean not in seen:
            seen.add(clean)
            result.append(clean)
    return result[:25]
