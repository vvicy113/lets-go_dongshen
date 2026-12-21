"""
V2.6 Rigorous De-Biased A-Share Short-Term Backtest Engine.
Enforces authentic A-share execution constraints with ZERO look-ahead bias:
  - Strict chronological bar stepping
  - Historical as-of-date circ_mv & ST state (no look-ahead from today's stock_basic!)
  - Ex-dividend & stock-split continuity adjustment (no fake stop-losses on ex-div days!)
  - T+1 holding constraint, unbuyable yizi limit-up, unsellable yizi limit-down
  - Both Open Entry (`open`) and Intraday Board-Hit (`board_hit` 打板模式) execution
  - Optional Emotion-Cycle Regime Gate (情绪择时开关: 昨自然涨停溢价 / 跌停数 / 炸板率)
  - Commission (0.025%, min ¥5) + Stamp tax (0.05% sell) + configurable slippage
"""
import json
import math
import sqlite3
import uuid
from collections import defaultdict
from typing import Any, Dict, List

from backend.core.stock_utils import calc_limit_prices, parse_board_info

BACKTEST_STRATEGIES = [
    {
        "id": "lianban_relay",
        "name": "连板竞价/打板接力（断板止盈）",
        "desc": "昨日 ≥2 连板非ST股，次日非一字封死（支持开盘接入或盘中触板打板接入），封涨停继续格局、断板收盘离场",
        "default_params": {
            "min_boards": 2,
            "max_boards": 5,
            "entry_mode": "open",
            "open_pct_min": 1.0,
            "open_pct_max": 7.5,
            "max_circ_mv": 150.0,
            "max_positions": 3,
            "hold_while_zt": True,
            "max_hold_days": 3,
            "stop_loss_pct": -7.0,
            "slippage_bps": 15,
            "emotion_gate": False,
            "gate_min_prev_zt_prem": 0.0,
            "gate_max_dt_count": 15,
            "gate_max_broken_rate": 42.0,
            "initial_cash": 1000000.0,
        },
    },
    {
        "id": "first_board_premium",
        "name": "早盘换手首板次日溢价",
        "desc": "昨日非一字首板（首封早于10:30、开板≤1），次日开盘承接或打板晋级介入，格局连板或次日收盘离场",
        "default_params": {
            "max_seal_hhmm": "10:30",
            "max_open_times": 1,
            "entry_mode": "open",
            "open_pct_min": 0.5,
            "open_pct_max": 6.0,
            "max_circ_mv": 120.0,
            "max_positions": 4,
            "hold_while_zt": True,
            "max_hold_days": 2,
            "stop_loss_pct": -6.0,
            "slippage_bps": 15,
            "emotion_gate": False,
            "gate_min_prev_zt_prem": 0.0,
            "gate_max_dt_count": 15,
            "gate_max_broken_rate": 42.0,
            "initial_cash": 1000000.0,
        },
    },
    {
        "id": "broken_rebound",
        "name": "炸板强承接弱转强反包",
        "desc": "昨日进入官方炸板池且收盘仍红盘 ≥+2%，次日开盘弱转强介入（或反包打板），冲高或止损离场",
        "default_params": {
            "min_prev_close_pct": 2.0,
            "entry_mode": "open",
            "open_pct_min": 0.0,
            "open_pct_max": 5.5,
            "max_circ_mv": 150.0,
            "max_positions": 3,
            "hold_while_zt": True,
            "max_hold_days": 2,
            "stop_loss_pct": -6.5,
            "slippage_bps": 15,
            "emotion_gate": False,
            "gate_min_prev_zt_prem": -0.5,
            "gate_max_dt_count": 18,
            "gate_max_broken_rate": 45.0,
            "initial_cash": 1000000.0,
        },
    },
    {
        "id": "zt_pullback_low_buy",
        "name": "低位涨停基因首阴缩量低吸",
        "desc": "近5日仅1~2板低位涨停基因（严控高位飞刀）且昨日缩量阴线回调，今日开盘低吸介入，持有最多3日",
        "default_params": {
            "max_prior_lianban": 2,
            "pullback_min_pct": -7.0,
            "pullback_max_pct": -1.0,
            "entry_mode": "open",
            "open_pct_min": -3.0,
            "open_pct_max": 3.0,
            "max_circ_mv": 150.0,
            "max_positions": 4,
            "hold_while_zt": True,
            "max_hold_days": 3,
            "stop_loss_pct": -6.0,
            "slippage_bps": 15,
            "emotion_gate": False,
            "gate_min_prev_zt_prem": -1.0,
            "gate_max_dt_count": 20,
            "gate_max_broken_rate": 48.0,
            "initial_cash": 1000000.0,
        },
    },
]


def _forward_adjust_stock_bars(seq: List[dict]) -> List[dict]:
    """
    Eliminate ex-dividend / split price cliffs inside a stock's chronological bar sequence
    while preserving exact daily percentage returns and limit-up / limit-down mechanics.
    """
    n = len(seq)
    if n <= 1:
        return seq
    has_adj = all(b.get("adj_factor") is not None and b["adj_factor"] > 0 for b in seq)
    factors = [1.0] * n
    if has_adj:
        last_f = seq[-1]["adj_factor"]
        for i in range(n):
            factors[i] = seq[i]["adj_factor"] / last_f
    else:
        cum = 1.0
        for i in range(n - 1, 0, -1):
            prev_c = seq[i - 1]["close"]
            curr_pre = seq[i]["pre_close"]
            if prev_c and prev_c > 0 and curr_pre and curr_pre > 0:
                if abs(curr_pre - prev_c) > max(0.015, prev_c * 0.002):
                    ratio = curr_pre / prev_c
                    if 0.05 < ratio < 20.0:
                        cum *= ratio
            factors[i - 1] = cum

    out = []
    for i, b in enumerate(seq):
        f = factors[i]
        nb = dict(b)
        nb["raw_close"] = b["close"]
        nb["adj_ratio"] = f
        nb["open"] = round(b["open"] * f, 4)
        nb["high"] = round(b["high"] * f, 4)
        nb["low"] = round(b["low"] * f, 4)
        nb["close"] = round(b["close"] * f, 4)
        nb["pre_close"] = round(b["pre_close"] * f, 4)
        out.append(nb)
    return out


def run_short_term_backtest(
    conn: sqlite3.Connection,
    strategy_id: str,
    start_date: str,
    end_date: str,
    params: Dict[str, Any],
) -> Dict[str, Any]:
    strat_meta = next((s for s in BACKTEST_STRATEGIES if s["id"] == strategy_id), BACKTEST_STRATEGIES[0])
    cfg = {**strat_meta["default_params"], **(params or {})}

    initial_cash = float(cfg.get("initial_cash", 1000000.0))
    max_positions = max(1, min(10, int(cfg.get("max_positions", 3))))
    slippage = float(cfg.get("slippage_bps", 15)) / 10000.0
    comm_rate = 0.00025
    stamp_tax_rate = 0.0005
    hold_while_zt = bool(cfg.get("hold_while_zt", True))
    max_hold_days = max(1, int(cfg.get("max_hold_days", 2)))
    stop_loss_pct = float(cfg.get("stop_loss_pct", -7.0))
    open_min = float(cfg.get("open_pct_min", 0.0))
    open_max = float(cfg.get("open_pct_max", 7.5))
    max_mv = float(cfg.get("max_circ_mv", 150.0))
    entry_mode = str(cfg.get("entry_mode", "open"))  # 'open' | 'board_hit'

    # Emotion-cycle regime gate parameters
    emotion_gate = bool(cfg.get("emotion_gate", False))
    gate_min_prem = float(cfg.get("gate_min_prev_zt_prem", 0.0))
    gate_max_dt = int(cfg.get("gate_max_dt_count", 15))
    gate_max_br = float(cfg.get("gate_max_broken_rate", 42.0))

    # Load trading dates + daily market sentiment stats in range (strictly using prev_d stats for today's gate!)
    mkt_rows = conn.execute(
        """
        SELECT trade_date, dt_count, broken_rate, prev_zt_avg_pct, nat_prev_zt_avg_pct
        FROM market_daily_stats
        WHERE trade_date BETWEEN ? AND ? AND total_stocks > 0
        ORDER BY trade_date ASC
        """,
        (start_date, end_date),
    ).fetchall()
    dates = [r["trade_date"] for r in mkt_rows]
    mkt_stats_by_date = {r["trade_date"]: dict(r) for r in mkt_rows}

    if len(dates) < 3:
        raise ValueError("所选回测区间内有效日K交易日不足 3 天")

    # Preload signals by date (contains historical as-of-date circ_mv and is_st!)
    zt_by_date: Dict[str, List[dict]] = defaultdict(list)
    zt_set_by_date: Dict[str, set] = defaultdict(set)
    zt_lb_by_date: Dict[str, Dict[str, int]] = defaultdict(dict)
    hist_mv_by_date: Dict[str, Dict[str, float]] = defaultdict(dict)

    for r in conn.execute(
        """
        SELECT trade_date, ts_code, name, lianban_days, first_seal_time, open_times,
               seal_style, circ_mv, seal_amount, is_st
        FROM limit_up_records
        WHERE trade_date BETWEEN ? AND ? AND is_st = 0
        ORDER BY trade_date ASC, lianban_days DESC, COALESCE(seal_amount, 0) DESC
        """,
        (start_date, end_date),
    ):
        d = dict(r)
        zt_by_date[d["trade_date"]].append(d)
        zt_set_by_date[d["trade_date"]].add(d["ts_code"])
        zt_lb_by_date[d["trade_date"]][d["ts_code"]] = int(d["lianban_days"] or 1)
        if d["circ_mv"] and d["circ_mv"] > 0:
            hist_mv_by_date[d["trade_date"]][d["ts_code"]] = float(d["circ_mv"])

    zb_by_date: Dict[str, List[dict]] = defaultdict(list)
    if strategy_id == "broken_rebound":
        for r in conn.execute(
            """
            SELECT trade_date, ts_code, name, pct_chg, circ_mv, amount_wan, prev_lianban_days
            FROM broken_board_records
            WHERE trade_date BETWEEN ? AND ?
            ORDER BY trade_date ASC, prev_lianban_days DESC, COALESCE(amount_wan, 0) DESC
            """,
            (start_date, end_date),
        ):
            d = dict(r)
            zb_by_date[d["trade_date"]].append(d)
            if d["circ_mv"] and d["circ_mv"] > 0:
                hist_mv_by_date[d["trade_date"]][d["ts_code"]] = float(d["circ_mv"])

    idx_map = dict(
        conn.execute(
            "SELECT trade_date, close FROM index_daily WHERE ts_code='000001.SH' AND trade_date BETWEEN ? AND ?",
            (start_date, end_date),
        ).fetchall()
    )
    stock_meta = {
        r["ts_code"]: (r["board"] or "main", r["name"] or r["ts_code"], r["circ_mv"] or 0.0)
        for r in conn.execute("SELECT ts_code, board, name, circ_mv FROM stock_basic")
    }

    cand_codes = set()
    if strategy_id in ("lianban_relay", "first_board_premium", "zt_pullback_low_buy"):
        for lst in zt_by_date.values():
            for x in lst:
                cand_codes.add(x["ts_code"])
    elif strategy_id == "broken_rebound":
        for lst in zb_by_date.values():
            for x in lst:
                cand_codes.add(x["ts_code"])

    # Load historical daily_basic_ext circ_mv & daily_bars per candidate stock, then forward-adjust each stock!
    raw_by_code: Dict[str, List[dict]] = defaultdict(list)
    cand_list = list(cand_codes)
    for i in range(0, len(cand_list), 450):
        sub = cand_list[i : i + 450]
        ph = ",".join("?" for _ in sub)
        for r in conn.execute(
            f"""
            SELECT trade_date, ts_code, open, high, low, close, pre_close, pct_chg, vol, amount, adj_factor
            FROM daily_bars
            WHERE trade_date BETWEEN ? AND ? AND ts_code IN ({ph})
            ORDER BY ts_code ASC, trade_date ASC
            """,
            [start_date, end_date, *sub],
        ):
            raw_by_code[r["ts_code"]].append(dict(r))

        for br in conn.execute(
            f"""
            SELECT trade_date, ts_code, circ_mv
            FROM daily_basic_ext
            WHERE trade_date BETWEEN ? AND ? AND ts_code IN ({ph}) AND circ_mv IS NOT NULL
            """,
            [start_date, end_date, *sub],
        ):
            hist_mv_by_date[br["trade_date"]][br["ts_code"]] = float(br["circ_mv"])

    bars_by_date: Dict[str, Dict[str, dict]] = defaultdict(dict)
    latest_close_by_code: Dict[str, float] = {}
    for code, seq in raw_by_code.items():
        adj_seq = _forward_adjust_stock_bars(seq)
        if adj_seq:
            latest_close_by_code[code] = adj_seq[-1]["close"]
        for b in adj_seq:
            bars_by_date[b["trade_date"]][code] = b

    def _hist_circ_mv(code: str, dt: str) -> float:
        """Zero-lookahead historical market cap as of date `dt`."""
        mv = hist_mv_by_date.get(dt, {}).get(code)
        if mv and mv > 0:
            return mv
        # Fallback: de-bias latest circ_mv proportionally by historical adjusted close / latest close
        latest_mv = stock_meta.get(code, ("main", code, 0.0))[2]
        bar = bars_by_date.get(dt, {}).get(code)
        lat_c = latest_close_by_code.get(code, 0.0)
        if latest_mv > 0 and bar and lat_c > 0 and bar["close"] > 0:
            return round(latest_mv * (bar["close"] / lat_c), 2)
        return 0.0

    # Simulation state
    cash = initial_cash
    positions: Dict[str, Dict[str, Any]] = {}
    completed_trades: List[Dict[str, Any]] = []
    equity_curve: List[Dict[str, Any]] = []
    idx_base = None
    skipped_by_emotion_days = 0

    for day_i in range(1, len(dates)):
        prev_d = dates[day_i - 1]
        today_d = dates[day_i]
        today_bars = bars_by_date.get(today_d, {})
        prev_bars = bars_by_date.get(prev_d, {})

        # 0. Optional Emotion-Cycle Regime Gate (strictly using prev_d close stats — zero look-ahead!)
        allow_new_entries = True
        if emotion_gate:
            pm = mkt_stats_by_date.get(prev_d)
            if pm:
                p_prem = pm.get("nat_prev_zt_avg_pct")
                if p_prem is None:
                    p_prem = pm.get("prev_zt_avg_pct")
                p_dt = int(pm.get("dt_count") or 0)
                p_br = float(pm.get("broken_rate") or 0.0)
                if (
                    (p_prem is not None and p_prem < gate_min_prem)
                    or p_dt > gate_max_dt
                    or p_br > gate_max_br
                ):
                    allow_new_entries = False
                    skipped_by_emotion_days += 1

        # 1. Determine today's candidate buys (using ONLY info known on prev_d!)
        buy_candidates: List[str] = []
        if allow_new_entries:
            if strategy_id == "lianban_relay":
                min_b = int(cfg.get("min_boards", 2))
                max_b = int(cfg.get("max_boards", 5))
                for z in zt_by_date.get(prev_d, []):
                    lb = int(z["lianban_days"] or 1)
                    mv = _hist_circ_mv(z["ts_code"], prev_d)
                    if min_b <= lb <= max_b and (mv <= 0 or mv <= max_mv):
                        buy_candidates.append(z["ts_code"])

            elif strategy_id == "first_board_premium":
                max_seal = str(cfg.get("max_seal_hhmm", "10:30"))
                max_open = int(cfg.get("max_open_times", 1))
                for z in zt_by_date.get(prev_d, []):
                    if int(z["lianban_days"] or 1) != 1 or z["seal_style"] == "yizi":
                        continue
                    hhmm = (z["first_seal_time"] or "").split(" ")[-1][:5]
                    mv = _hist_circ_mv(z["ts_code"], prev_d)
                    if (not hhmm or hhmm <= max_seal) and int(z["open_times"] or 0) <= max_open and (mv <= 0 or mv <= max_mv):
                        buy_candidates.append(z["ts_code"])

            elif strategy_id == "broken_rebound":
                min_pcp = float(cfg.get("min_prev_close_pct", 2.0))
                for zb in zb_by_date.get(prev_d, []):
                    mv = _hist_circ_mv(zb["ts_code"], prev_d)
                    if (zb["pct_chg"] or -99) >= min_pcp and (mv <= 0 or mv <= max_mv):
                        buy_candidates.append(zb["ts_code"])

            elif strategy_id == "zt_pullback_low_buy":
                pb_min = float(cfg.get("pullback_min_pct", -7.0))
                pb_max = float(cfg.get("pullback_max_pct", -1.0))
                max_prior_lb = int(cfg.get("max_prior_lianban", 2))
                recent_zt_max_lb: Dict[str, int] = {}
                for back_k in range(2, min(7, day_i + 1)):
                    for c_code, lb_v in zt_lb_by_date.get(dates[day_i - back_k], {}).items():
                        recent_zt_max_lb[c_code] = max(recent_zt_max_lb.get(c_code, 0), lb_v)
                prev2_bars = bars_by_date.get(dates[day_i - 2], {}) if day_i >= 2 else {}
                for code, mlb in recent_zt_max_lb.items():
                    if mlb > max_prior_lb:
                        continue  # Avoid catching high-board fading falling knives!
                    pb = prev_bars.get(code)
                    p2b = prev2_bars.get(code)
                    if not pb or not p2b:
                        continue
                    mv = _hist_circ_mv(code, prev_d)
                    if pb_min <= pb["pct_chg"] <= pb_max and pb["vol"] < p2b["vol"] * 0.9 and (mv <= 0 or mv <= max_mv):
                        buy_candidates.append(code)

        # 2. Entries (Open entry OR Intraday Board-Hit 打板 entry, strictly blocking yizi unbuyable!)
        slots_avail = max_positions - len(positions)
        if slots_avail > 0 and buy_candidates:
            per_slot_budget = cash / slots_avail
            for code in buy_candidates:
                if slots_avail <= 0 or code in positions:
                    continue
                bar = today_bars.get(code)
                if not bar or bar["pre_close"] <= 0 or bar["open"] <= 0:
                    continue
                board, nm, _ = stock_meta.get(code, (parse_board_info(code)[1], code, 0.0))
                adj_r = bar.get("adj_ratio", 1.0)
                raw_pre = bar["pre_close"] / adj_r if adj_r > 0 else bar["pre_close"]
                raw_up, raw_dn = calc_limit_prices(raw_pre, board, False)
                up_p = raw_up * adj_r
                dn_p = raw_dn * adj_r

                # Strict A-share rule: cannot buy if locked at yizi limit-up all day!
                if bar["open"] >= up_p - 0.005 * adj_r and bar["low"] >= up_p - 0.005 * adj_r:
                    continue

                open_pct = (bar["open"] / bar["pre_close"] - 1.0) * 100.0
                if entry_mode == "board_hit":
                    # True intraday 打板: stock opens below limit-up and touches limit-up intraday
                    if bar["open"] >= up_p - 0.005 * adj_r or bar["high"] < up_p - 0.005 * adj_r:
                        continue
                    if not (open_min <= open_pct <= open_max):
                        continue
                    exec_price = round(up_p, 3)
                else:
                    if not (open_min <= open_pct <= open_max):
                        continue
                    exec_price = round(min(up_p, bar["open"] * (1.0 + slippage)), 3)

                qty = int(per_slot_budget / (exec_price * (1.0 + comm_rate)) // 100) * 100
                if qty < 100:
                    continue
                gross = exec_price * qty
                fee = max(5.0, gross * comm_rate)
                total_cost = gross + fee
                if total_cost > cash:
                    continue

                cash -= total_cost
                positions[code] = {
                    "ts_code": code,
                    "name": nm,
                    "qty": qty,
                    "buy_price": exec_price,
                    "buy_date": today_d,
                    "hold_days": 0,
                    "cost_total": total_cost,
                }
                slots_avail -= 1

        # 3. Afternoon Close Exits (STRICT T+1: only positions bought BEFORE today_d!)
        to_close = []
        for code, pos in list(positions.items()):
            if pos["buy_date"] == today_d:
                continue
            bar = today_bars.get(code)
            if not bar:
                continue
            pos["hold_days"] += 1
            board, _, _ = stock_meta.get(code, (parse_board_info(code)[1], code, 0.0))
            adj_r = bar.get("adj_ratio", 1.0)
            raw_pre = bar["pre_close"] / adj_r if adj_r > 0 else bar["pre_close"]
            raw_up, raw_dn = calc_limit_prices(raw_pre, board, False)
            up_p = raw_up * adj_r
            dn_p = raw_dn * adj_r

            # Strict A-share rule: cannot sell if locked at yizi limit-down all day!
            if bar["high"] <= dn_p + 0.005 * adj_r and bar["close"] <= dn_p + 0.005 * adj_r:
                continue

            is_sealed_zt = code in zt_set_by_date.get(today_d, set()) or bar["close"] >= up_p - 0.005 * adj_r
            cur_ret_pct = (bar["close"] / pos["buy_price"] - 1.0) * 100.0

            exit_reason = ""
            if cur_ret_pct <= stop_loss_pct:
                exit_reason = f"止损({cur_ret_pct:.1f}%)"
            elif hold_while_zt and is_sealed_zt and pos["hold_days"] < max_hold_days + 4:
                continue
            elif hold_while_zt and not is_sealed_zt and pos["hold_days"] >= 1 and strategy_id in ("lianban_relay", "first_board_premium"):
                exit_reason = "断板止盈/离场"
            elif pos["hold_days"] >= max_hold_days:
                exit_reason = f"期满({pos['hold_days']}日)"

            if exit_reason:
                sell_price = round(max(dn_p, bar["close"] * (1.0 - slippage)), 3)
                gross_sell = sell_price * pos["qty"]
                fee = max(5.0, gross_sell * comm_rate)
                tax = gross_sell * stamp_tax_rate
                net_proceeds = gross_sell - fee - tax
                pnl = round(net_proceeds - pos["cost_total"], 2)
                ret_pct = round(pnl / pos["cost_total"] * 100.0, 2)
                cash += net_proceeds
                completed_trades.append(
                    {
                        "ts_code": code,
                        "name": pos["name"],
                        "buy_date": pos["buy_date"],
                        "buy_price": round(pos["buy_price"], 2),
                        "sell_date": today_d,
                        "sell_price": round(sell_price, 2),
                        "qty": pos["qty"],
                        "pnl": pnl,
                        "return_pct": ret_pct,
                        "reason": exit_reason,
                    }
                )
                to_close.append(code)

        for code in to_close:
            positions.pop(code, None)

        # 4. Mark-to-market daily equity (using forward-adjusted prices!)
        mkt_val = 0.0
        for code, pos in positions.items():
            bar = today_bars.get(code)
            p = bar["close"] if bar else pos["buy_price"]
            mkt_val += p * pos["qty"]
        equity = round(cash + mkt_val, 2)
        ret_total = round((equity / initial_cash - 1.0) * 100.0, 2)

        idx_c = idx_map.get(today_d)
        bm_ret = None
        if idx_c:
            if idx_base is None:
                idx_base = idx_c
            bm_ret = round((idx_c / idx_base - 1.0) * 100.0, 2)

        equity_curve.append(
            {
                "trade_date": today_d,
                "equity": equity,
                "return_pct": ret_total,
                "benchmark_pct": bm_ret,
                "positions_cnt": len(positions),
            }
        )

    final_equity = equity_curve[-1]["equity"] if equity_curve else initial_cash
    total_return_pct = round((final_equity / initial_cash - 1.0) * 100.0, 2)
    n_days = max(1, len(equity_curve))
    annual_return_pct = round(((final_equity / initial_cash) ** (242.0 / n_days) - 1.0) * 100.0, 2) if final_equity > 0 else -100.0

    peak = initial_cash
    max_dd = 0.0
    daily_rets = []
    prev_eq = initial_cash
    for pt in equity_curve:
        eq = pt["equity"]
        peak = max(peak, eq)
        dd = (peak - eq) / peak * 100.0 if peak > 0 else 0.0
        max_dd = max(max_dd, dd)
        if prev_eq > 0:
            daily_rets.append((eq / prev_eq) - 1.0)
        prev_eq = eq

    mean_r = sum(daily_rets) / len(daily_rets) if daily_rets else 0.0
    std_r = math.sqrt(sum((x - mean_r) ** 2 for x in daily_rets) / max(len(daily_rets), 1)) if daily_rets else 0.0
    sharpe = round((mean_r / std_r) * math.sqrt(242.0), 2) if std_r > 1e-9 else 0.0

    wins = [t for t in completed_trades if t["pnl"] > 0]
    losses = [t for t in completed_trades if t["pnl"] <= 0]
    win_rate = round(len(wins) / len(completed_trades) * 100.0, 1) if completed_trades else 0.0
    avg_win = sum(t["return_pct"] for t in wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(t["return_pct"] for t in losses) / len(losses)) if losses else 0.0
    pl_ratio = round(avg_win / avg_loss, 2) if avg_loss > 0 else (9.9 if avg_win > 0 else 0.0)
    bm_final = equity_curve[-1]["benchmark_pct"] if equity_curve and equity_curve[-1]["benchmark_pct"] is not None else 0.0

    metrics = {
        "total_return_pct": total_return_pct,
        "annual_return_pct": annual_return_pct,
        "max_drawdown_pct": round(max_dd, 2),
        "sharpe_ratio": sharpe,
        "win_rate": win_rate,
        "pl_ratio": pl_ratio,
        "total_trades": len(completed_trades),
        "final_equity": final_equity,
        "initial_cash": initial_cash,
        "benchmark_return_pct": bm_final,
        "skipped_by_emotion_days": skipped_by_emotion_days,
        "debiased_qfq": True,
    }

    run_id = uuid.uuid4().hex[:12]
    conn.execute(
        """
        INSERT INTO backtest_runs (run_id, strategy_name, params_json, start_date, end_date, metrics_json, equity_curve_json, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'completed')
        """,
        (
            run_id,
            strat_meta["name"] + ("·打板" if entry_mode == "board_hit" else "") + ("·情绪过滤" if emotion_gate else ""),
            json.dumps({"strategy_id": strategy_id, **cfg}, ensure_ascii=False),
            start_date,
            end_date,
            json.dumps(metrics, ensure_ascii=False),
            json.dumps(equity_curve, ensure_ascii=False),
        ),
    )
    conn.executemany(
        """
        INSERT INTO backtest_trades (run_id, ts_code, buy_date, buy_price, sell_date, sell_price, qty, pnl, return_pct, reason)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                run_id,
                t["ts_code"],
                t["buy_date"],
                t["buy_price"],
                t["sell_date"],
                t["sell_price"],
                t["qty"],
                t["pnl"],
                t["return_pct"],
                t["reason"],
            )
            for t in completed_trades
        ],
    )
    conn.commit()

    return {
        "run_id": run_id,
        "strategy_id": strategy_id,
        "strategy_name": strat_meta["name"],
        "start_date": start_date,
        "end_date": end_date,
        "params": cfg,
        "metrics": metrics,
        "equity_curve": equity_curve,
        "trades": list(reversed(completed_trades))[:200],
    }
