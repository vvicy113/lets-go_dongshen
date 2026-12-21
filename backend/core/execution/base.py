"""Abstract execution adapter interface reserved for V1.5 ledger, V2.5 paper, and V3 live brokers."""
from abc import ABC, abstractmethod
from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class OrderRequest(BaseModel):
    client_order_id: str = Field(..., description="Idempotency key to prevent duplicate orders")
    account_id: str
    ts_code: str
    side: Literal["buy", "sell"]
    price_type: Literal["limit", "market", "opponent", "best5"] = "limit"
    limit_price: Optional[float] = None
    qty: int = Field(..., gt=0)
    trade_date: str
    pattern_tag: str = ""
    note: str = ""


class OrderResult(BaseModel):
    accepted: bool
    order_id: Optional[str] = None
    status: str
    message: str = ""


class CancelResult(BaseModel):
    cancelled: bool
    order_id: str
    message: str = ""


class AccountSummary(BaseModel):
    account_id: str
    account_type: Literal["ledger", "paper", "qmt", "ptrade"]
    total_asset: float
    cash: float
    market_value: float
    daily_pnl: float = 0.0
    frozen_cash: float = 0.0


class PositionItem(BaseModel):
    ts_code: str
    name: str = ""
    qty: int
    available_qty: int
    cost_price: float
    last_price: float = 0.0
    market_value: float = 0.0
    pnl: float = 0.0
    pnl_pct: float = 0.0


class OrderRecord(BaseModel):
    order_id: str
    client_order_id: Optional[str] = None
    account_id: str
    ts_code: str
    side: Literal["buy", "sell"]
    price_type: str
    limit_price: Optional[float]
    qty: int
    filled_qty: int = 0
    avg_price: Optional[float] = None
    status: str
    risk_reason: str = ""
    trade_date: str


class ExecutionAdapter(ABC):
    """Unified execution contract for Ledger (V1.5), PaperBroker (V2.5), and QMT/PTrade (V3)."""

    adapter_type: Literal["ledger", "paper", "qmt", "ptrade"]

    @abstractmethod
    async def place_order(self, req: OrderRequest) -> OrderResult:
        raise NotImplementedError

    @abstractmethod
    async def cancel_order(self, account_id: str, order_id: str) -> CancelResult:
        raise NotImplementedError

    @abstractmethod
    async def get_account_summary(self, account_id: str) -> AccountSummary:
        raise NotImplementedError

    @abstractmethod
    async def get_positions(self, account_id: str) -> List[PositionItem]:
        raise NotImplementedError

    @abstractmethod
    async def get_orders(self, account_id: str, trade_date: str) -> List[OrderRecord]:
        raise NotImplementedError
