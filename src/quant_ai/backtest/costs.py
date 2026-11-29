"""ASSUMPTIONS for research fills. Scanner round trips split equally across sides and
between spread and slippage. Fees, minimums and liquidity caps are assumptions too.
"""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from quant_ai.data.models import AssetClass


class AssetCosts(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    half_spread_bps: float = Field(1.25, ge=0)
    slippage_bps: float = Field(1.25, ge=0)
    commission_usd: float = Field(0, ge=0)
    fee_bps: float = Field(0, ge=0)
    participation_cap: float = Field(0.01, gt=0, le=1)
    participation_policy: str = "reduce"
    min_order_usd: float = Field(1.0, gt=0)

    @model_validator(mode="after")
    def _valid_costs(self):
        if self.crossing + self.fee_bps / 10_000 >= 1:
            raise ValueError("one-way costs must be below 100% before fixed commissions")
        if self.participation_policy not in {"reduce", "reject"}:
            raise ValueError("participation_policy must be reduce or reject")
        return self

    @property
    def crossing(self) -> float:
        return (self.half_spread_bps + self.slippage_bps) / 10_000

    @property
    def buy_multiplier(self) -> float:
        return (1 + self.crossing) * (1 + self.fee_bps / 10_000)

    def price(self, raw: float, side: int) -> float:
        return raw * (1 + side * self.crossing)

    def fee(self, filled_notional: float) -> float:
        return self.commission_usd + filled_notional * self.fee_bps / 10_000

    def round_trip_fraction(self, notional: float, direction: int = 1, exit_ratio: float = 1) -> float:
        """Dollar friction relative to entry notional, optionally at a given exit/entry price."""
        entry_cost = self.crossing + self.fee_bps / 10_000 * (1 + direction * self.crossing)
        exit_cost = self.crossing + self.fee_bps / 10_000 * (1 - direction * self.crossing)
        return entry_cost + exit_ratio * exit_cost + 2 * self.commission_usd / notional


class CostModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    equity: AssetCosts = AssetCosts()
    etf: AssetCosts = AssetCosts(half_spread_bps=0.75, slippage_bps=0.75)
    crypto: AssetCosts = AssetCosts(half_spread_bps=15, slippage_bps=15)

    def for_asset(self, asset_class: AssetClass) -> AssetCosts:
        return getattr(self, asset_class.value)


def net_stop_loss(raw, stop, shares, cost, direction=1):
    """4C modeled loss at the stop, including both sides of friction."""
    notional = raw * shares
    return shares * (raw - stop) * direction + notional * cost.round_trip_fraction(
        notional, direction, exit_ratio=stop / raw
    )


def stop_budget_notional(raw, stop, budget, cost, direction=1, carry=0):
    fixed = 2 * cost.commission_usd
    variable_per_share = net_stop_loss(raw, stop, 1, cost, direction) - fixed
    return max(0, budget - fixed) * raw / (variable_per_share + raw * carry)


# Absolute USD tolerance for minimum-order comparisons after fractional arithmetic.
MIN_ORDER_TOLERANCE_USD = 1e-9
DEFAULT_COST_TO_REWARD = 0.25


def fill_economics_ok(raw, stop, target, notional, cost, side, cost_to_reward, *, carry=0):
    reward = side * (target / raw - 1)
    risk = side * (1 - stop / raw)
    friction = cost.round_trip_fraction(notional, side, target / raw) + carry
    return (
        friction < cost_to_reward * reward
        and friction < reward
        and cost.round_trip_fraction(notional, side, stop / raw) + carry < risk
    )
