"""
Activated PaperBrokerAdapter (V2.5 historical replay & simulated trading)
sharing the exact ExecutionAdapter + RiskGuard contract reserved for V3 QMT/PTrade.
Enforces T+1 available shares, 100-share lots, commission + stamp tax, and idempotency.
"""
import uuid
from typing import List

from backend.core.execution.base import (
    AccountSummary,
    CancelResult,
    ExecutionAdapter,
    OrderRecord,
    OrderRequest,
    OrderResult,
    PositionItem,
)
from backend.core.execution.risk import RiskConfig, RiskGuard
from backend.db.sqlite import db_session


def _load_risk_guard(conn) -> RiskGuard:
    rows = dict(conn.execute("SELECT key, value FROM app_settings").fetchall())
    cfg = RiskConfig(
        emergency_halt=rows.get("emergency_halt", "0") == "1",
        max_single_position_pct=float(rows.get("risk_max_single_pct", "0.30")),
        max_total_position_pct=float(rows.get("risk_max_total_pct", "0.95")),
        max_daily_loss_pct=float(rows.get("risk_max_daily_loss_pct", "0.05")),
        allow_st_buy=rows.get("risk_allow_st", "0") == "1",
    )
    return RiskGuard(cfg)


class PaperBrokerAdapter(ExecutionAdapter):
    adapter_type = "paper"

    async def get_account_summary(self, account_id: str = "default_paper") -> AccountSummary:
        with db_session() as conn:
            acc = conn.execute("SELECT * FROM accounts WHERE account_id=?", (account_id,)).fetchone()
            if not acc:
                return AccountSummary(
                    account_id=account_id, account_type="paper", total_asset=1000000.0, cash=1000000.0, market_value=0.0
                )
            cash = float(acc["current_cash"])
            init_cash = float(acc["initial_cash"] or 1000000.0)
            pos_rows = conn.execute("SELECT ts_code, qty, cost_price FROM paper_positions WHERE account_id=? AND qty > 0", (account_id,)).fetchall()
            mv = 0.0
            for p in pos_rows:
                br = conn.execute("SELECT close FROM daily_bars WHERE ts_code=? ORDER BY trade_date DESC LIMIT 1", (p["ts_code"],)).fetchone()
                lp = float(br["close"]) if br else float(p["cost_price"])
                mv += lp * int(p["qty"])
            total = round(cash + mv, 2)
            return AccountSummary(
                account_id=account_id,
                account_type="paper",
                total_asset=total,
                cash=round(cash, 2),
                market_value=round(mv, 2),
                daily_pnl=round(total - init_cash, 2),
            )

    async def get_positions(self, account_id: str = "default_paper", current_date: str = "") -> List[PositionItem]:
        with db_session() as conn:
            rows = conn.execute(
                "SELECT * FROM paper_positions WHERE account_id=? AND qty > 0 ORDER BY ts_code ASC",
                (account_id,),
            ).fetchall()
            out: List[PositionItem] = []
            for r in rows:
                br = conn.execute("SELECT close FROM daily_bars WHERE ts_code=? ORDER BY trade_date DESC LIMIT 1", (r["ts_code"],)).fetchone()
                lp = float(br["close"]) if br else float(r["cost_price"])
                qty = int(r["qty"])
                # Unlock T+1 available shares if current_date > buy_date
                avail = qty if (current_date and r["buy_date"] and current_date > r["buy_date"]) else int(r["available_qty"])
                cost = float(r["cost_price"])
                mv = round(lp * qty, 2)
                pnl = round((lp - cost) * qty, 2)
                pnl_pct = round((lp / cost - 1.0) * 100.0, 2) if cost > 0 else 0.0
                out.append(
                    PositionItem(
                        ts_code=r["ts_code"],
                        name=r["name"] or r["ts_code"],
                        qty=qty,
                        available_qty=avail,
                        cost_price=round(cost, 2),
                        last_price=round(lp, 2),
                        market_value=mv,
                        pnl=pnl,
                        pnl_pct=pnl_pct,
                    )
                )
            return out

    async def get_orders(self, account_id: str = "default_paper", trade_date: str = "") -> List[OrderRecord]:
        with db_session() as conn:
            if trade_date:
                rows = conn.execute(
                    "SELECT * FROM orders WHERE account_id=? AND trade_date=? ORDER BY created_at DESC LIMIT 100",
                    (account_id, trade_date),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM orders WHERE account_id=? ORDER BY created_at DESC LIMIT 100",
                    (account_id,),
                ).fetchall()
            return [
                OrderRecord(
                    order_id=r["order_id"],
                    client_order_id=r["client_order_id"],
                    account_id=r["account_id"],
                    ts_code=r["ts_code"],
                    side=r["side"],
                    price_type=r["price_type"],
                    limit_price=r["limit_price"],
                    qty=r["qty"],
                    filled_qty=r["filled_qty"],
                    avg_price=r["avg_price"],
                    status=r["status"],
                    risk_reason=r["risk_reason"],
                    trade_date=r["trade_date"],
                )
                for r in rows
            ]

    async def place_order(self, req: OrderRequest) -> OrderResult:
        summary = await self.get_account_summary(req.account_id)
        order_id = f"P{uuid.uuid4().hex[:10].upper()}"
        with db_session() as conn:
            # Idempotency check
            dup = conn.execute("SELECT order_id, status FROM orders WHERE client_order_id=?", (req.client_order_id,)).fetchone()
            if dup:
                return OrderResult(accepted=False, order_id=dup["order_id"], status="duplicate", message="防重单锁触发：重复委托已被拦截")

            sb = conn.execute("SELECT name, is_st FROM stock_basic WHERE ts_code=?", (req.ts_code,)).fetchone()
            name = sb["name"] if (sb and sb["name"]) else req.ts_code
            is_st = bool(sb["is_st"]) if sb else False

            guard = _load_risk_guard(conn)
            decision = guard.check(req, summary, is_st=is_st)
            if not decision.allowed:
                conn.execute(
                    """
                    INSERT INTO orders (order_id, client_order_id, account_id, ts_code, side, price_type, limit_price, qty, status, risk_reason, trade_date)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'rejected', ?, ?)
                    """,
                    (order_id, req.client_order_id, req.account_id, req.ts_code, req.side, req.price_type, req.limit_price, req.qty, decision.reason, req.trade_date),
                )
                return OrderResult(accepted=False, order_id=order_id, status="rejected", message=f"RiskGuard拦截: {decision.reason}")

            exec_price = req.limit_price or 0.0
            if exec_price <= 0:
                br = conn.execute("SELECT close FROM daily_bars WHERE ts_code=? AND trade_date<=? ORDER BY trade_date DESC LIMIT 1", (req.ts_code, req.trade_date)).fetchone()
                exec_price = float(br["close"]) if br else 10.0

            gross = round(exec_price * req.qty, 2)
            fee = round(max(5.0, gross * 0.00025), 2)
            tax = round(gross * 0.0005, 2) if req.side == "sell" else 0.0

            if req.side == "buy":
                need = gross + fee
                if need > summary.cash:
                    return OrderResult(accepted=False, order_id=order_id, status="rejected", message=f"可用资金不足（需要 ¥{need:,.2f}，可用 ¥{summary.cash:,.2f}）")
                conn.execute("UPDATE accounts SET current_cash = current_cash - ? WHERE account_id=?", (need, req.account_id))
                pos = conn.execute("SELECT qty, available_qty, cost_price, buy_date FROM paper_positions WHERE account_id=? AND ts_code=?", (req.account_id, req.ts_code)).fetchone()
                if pos and pos["qty"] > 0:
                    old_qty = int(pos["qty"])
                    new_qty = old_qty + req.qty
                    new_cost = (old_qty * float(pos["cost_price"]) + need) / new_qty
                    avail = old_qty if (req.trade_date > pos["buy_date"]) else int(pos["available_qty"])
                    conn.execute(
                        "UPDATE paper_positions SET qty=?, available_qty=?, cost_price=?, buy_date=?, updated_at=CURRENT_TIMESTAMP WHERE account_id=? AND ts_code=?",
                        (new_qty, avail, round(new_cost, 3), req.trade_date, req.account_id, req.ts_code),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO paper_positions (account_id, ts_code, name, qty, available_qty, cost_price, buy_date)
                        VALUES (?, ?, ?, ?, 0, ?, ?)
                        ON CONFLICT(account_id, ts_code) DO UPDATE SET
                            name=excluded.name, qty=excluded.qty, available_qty=0,
                            cost_price=excluded.cost_price, buy_date=excluded.buy_date, updated_at=CURRENT_TIMESTAMP
                        """,
                        (req.account_id, req.ts_code, name, req.qty, round(need / req.qty, 3), req.trade_date),
                    )
            else:
                pos = conn.execute("SELECT qty, available_qty, buy_date FROM paper_positions WHERE account_id=? AND ts_code=?", (req.account_id, req.ts_code)).fetchone()
                if not pos or int(pos["qty"]) <= 0:
                    return OrderResult(accepted=False, order_id=order_id, status="rejected", message="无可用持仓")
                avail = int(pos["qty"]) if (req.trade_date > pos["buy_date"]) else int(pos["available_qty"])
                if req.qty > avail:
                    return OrderResult(accepted=False, order_id=order_id, status="rejected", message=f"T+1 限制：当日买入不可当日卖出（可卖 {avail} 股）")
                proceeds = gross - fee - tax
                conn.execute("UPDATE accounts SET current_cash = current_cash + ? WHERE account_id=?", (proceeds, req.account_id))
                rem_qty = int(pos["qty"]) - req.qty
                rem_avail = avail - req.qty
                conn.execute(
                    "UPDATE paper_positions SET qty=?, available_qty=?, updated_at=CURRENT_TIMESTAMP WHERE account_id=? AND ts_code=?",
                    (rem_qty, rem_avail, req.account_id, req.ts_code),
                )

            conn.execute(
                """
                INSERT INTO orders (order_id, client_order_id, account_id, ts_code, side, price_type, limit_price, qty, filled_qty, avg_price, status, trade_date)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'filled', ?)
                """,
                (order_id, req.client_order_id, req.account_id, req.ts_code, req.side, req.price_type, exec_price, req.qty, req.qty, exec_price, req.trade_date),
            )
            conn.execute(
                """
                INSERT INTO trade_executions (account_id, order_id, trade_date, ts_code, name, side, price, qty, amount, fee, tax, pattern_tag, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (req.account_id, order_id, req.trade_date, req.ts_code, name, req.side, exec_price, req.qty, gross, fee, tax, req.pattern_tag, req.note),
            )
        return OrderResult(accepted=True, order_id=order_id, status="filled", message=f"模拟成交：{name} {req.side.upper()} {req.qty}股 @ {exec_price:.2f}")

    async def cancel_order(self, account_id: str, order_id: str) -> CancelResult:
        return CancelResult(cancelled=False, order_id=order_id, message="模拟撮合市价/限价即时成交，暂无挂单可撤")


paper_broker = PaperBrokerAdapter()
