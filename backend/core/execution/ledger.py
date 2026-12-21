"""Read-only LedgerAdapter stub for V1.5 broker statement imports."""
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


class LedgerAdapter(ExecutionAdapter):
    adapter_type = "ledger"

    async def place_order(self, req: OrderRequest) -> OrderResult:
        return OrderResult(accepted=False, status="rejected", message="交割单账本模式不支持主动下单，请通过交割单导入")

    async def cancel_order(self, account_id: str, order_id: str) -> CancelResult:
        return CancelResult(cancelled=False, order_id=order_id, message="交割单账本模式不支持撤单")

    async def get_account_summary(self, account_id: str) -> AccountSummary:
        return AccountSummary(account_id=account_id, account_type="ledger", total_asset=0.0, cash=0.0, market_value=0.0)

    async def get_positions(self, account_id: str) -> List[PositionItem]:
        return []

    async def get_orders(self, account_id: str, trade_date: str) -> List[OrderRecord]:
        return []
