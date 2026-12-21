"""Pre-trade RiskGuard middleware shared across PaperBroker (V2.5) and future V3 live execution."""
from pydantic import BaseModel
from backend.core.execution.base import AccountSummary, OrderRequest


class RiskConfig(BaseModel):
    emergency_halt: bool = False
    max_single_position_pct: float = 0.30
    max_total_position_pct: float = 0.95
    max_daily_loss_pct: float = 0.05
    allow_st_buy: bool = False
    min_lot_size: int = 100


class RiskDecision(BaseModel):
    allowed: bool
    reason: str = ""


class RiskGuard:
    def __init__(self, config: RiskConfig):
        self.config = config

    def check(self, req: OrderRequest, summary: AccountSummary, is_st: bool = False) -> RiskDecision:
        if self.config.emergency_halt:
            return RiskDecision(allowed=False, reason="全局急停开关已激活，拦截所有委托")
        if req.side == "buy" and req.qty % self.config.min_lot_size != 0:
            return RiskDecision(allowed=False, reason=f"A股买入数量必须为 {self.config.min_lot_size} 股整数倍")
        if req.side == "buy" and is_st and not self.config.allow_st_buy:
            return RiskDecision(allowed=False, reason="风控配置禁止买入 ST 风险警示标的")
        if summary.total_asset > 0 and req.side == "buy":
            if summary.daily_pnl / summary.total_asset <= -self.config.max_daily_loss_pct:
                return RiskDecision(allowed=False, reason="触发日内最大亏损熔断线，禁止继续开仓")
            est_cost = (req.limit_price or 0.0) * req.qty
            if est_cost > summary.total_asset * self.config.max_single_position_pct:
                return RiskDecision(allowed=False, reason="超过单票最大仓位风控上限")
            if (summary.market_value + est_cost) > summary.total_asset * self.config.max_total_position_pct:
                return RiskDecision(allowed=False, reason="超过总仓位上限")
        return RiskDecision(allowed=True)
