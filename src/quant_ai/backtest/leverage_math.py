"""Local research arithmetic shared by the portfolio replay and scenario reports."""

from dataclasses import dataclass

from quant_ai.backtest.costs import AssetCosts
from quant_ai.config import InstrumentRules, LeverageConfig


@dataclass(frozen=True)
class SimulationTerms:
    rules: InstrumentRules
    config: LeverageConfig
    multiplier: int

    def __post_init__(self):
        if (
            self.config.live_leverage_allowed
            or not self.config.leverage_simulation_enabled
            or isinstance(self.multiplier, bool)
            or not isinstance(self.multiplier, int)
            or not 1 < self.multiplier <= min(self.config.max_simulated_leverage, self.rules.max_leverage)
            or (self.margined and self.multiplier * self.rules.initial_margin_rate > 1)
        ):
            raise ValueError("multiplier exceeds instrument or enabled research limits")

    @property
    def margined(self):
        return self.rules.instrument_type in {"margin", "perp"}

    @property
    def notional_multiplier(self):
        return self.multiplier if self.margined else 1

    @property
    def shorts(self):
        return self.rules.shorts_allowed and self.config.simulate_shorts


def liquidation_price(
    entry, leverage, maintenance_rate, *, direction=1, exit_fee_fraction=0, prepaid_fraction=0
):
    """Trigger when remaining collateral equals maintenance on entry notional.

    prepaid_fraction includes entry costs, accrued financing and any fixed exit fee.
    exit_fee_fraction is assessed on the liquidation mark, including crossing.
    """
    denominator = 1 - direction * exit_fee_fraction
    if denominator <= 0:
        raise ValueError("liquidation exit costs exceed position value")
    return entry * (1 - direction * (1 / leverage - maintenance_rate - prepaid_fraction)) / denominator


def carrying_liquidation(pos, cost: AssetCosts, terms: SimulationTerms, *, planned_carry=0):
    notional = pos.entry.shares * pos.entry.raw_price
    exit_fraction = (
        cost.crossing
        + (1 - pos.bracket.direction * cost.crossing) * cost.fee_bps / 10_000
        + terms.rules.liquidation_fee_bps / 10_000
    )
    prepaid = (pos.entry.costs + cost.commission_usd + pos.funding + pos.borrow) / notional
    return liquidation_price(
        pos.entry.raw_price,
        terms.multiplier,
        terms.rules.maintenance_margin_rate,
        direction=pos.bracket.direction,
        exit_fee_fraction=exit_fraction,
        prepaid_fraction=prepaid + planned_carry,
    )


def stop_within_liquidation_buffer(raw, stop, boundary, direction, cost, buffer):
    entry_price = cost.price(raw, direction)
    stop_price = cost.price(stop, -direction)
    boundary_price = cost.price(boundary, -direction)
    return direction * (entry_price - stop_price) <= buffer * direction * (entry_price - boundary_price)
