"""Research sizing from explicit evidence, volatility and executable bounds."""

from dataclasses import dataclass
from math import ceil, inf, isfinite, sqrt

from quant_ai.backtest.costs import AssetCosts, stop_budget_notional
from quant_ai.backtest.optimizer import configuration_grid
from quant_ai.config import INSTRUMENT_RULES, LeverageConfig, PortfolioConfig, RiskProfile
from quant_ai.risk.engine import (
    MIN_SAMPLE,
    cash_required,
    liquidation_buffer_ok,
    minimum_notional,
    order_cost,
)
from quant_ai.risk.models import EvidenceStatus, OrderProposal


@dataclass(frozen=True)
class EdgeEstimate:
    mean: float
    variance: float
    stderr: float
    status: EvidenceStatus
    samples: int
    label: str = "HYPOTHETICAL"


def shrink_edge(samples, sample_mean, sample_variance, status, *, prior_strength=30):
    """Shrink an already net return on notional toward a zero-mean prior."""
    if (
        not isinstance(status, EvidenceStatus)
        or type(samples) is not int
        or samples < 0
        or not all(isfinite(x) for x in (sample_mean, sample_variance, prior_strength))
        or sample_variance < 0
        or prior_strength <= 0
    ):
        raise ValueError("invalid evidence statistics")
    stderr = sqrt(sample_variance / samples) if samples else inf
    mean = samples / (samples + prior_strength) * sample_mean
    if status is EvidenceStatus.UNVALIDATED or samples < MIN_SAMPLE:
        mean = 0.0
    return EdgeEstimate(mean, sample_variance, stderr, status, samples)


@dataclass(frozen=True)
class SizeChoice:
    collateral_usd: float
    leverage: int
    stop: float
    expected_net: float
    uncertainty: float
    variance: float
    cost_fraction: float
    score: float
    reasons: tuple[str, ...]
    label: str = "HYPOTHETICAL"


def size_opportunity(
    order: OrderProposal,
    evidence: EdgeEstimate,
    *,
    equity: float,
    atr: float,
    volatility: float,
    cost: AssetCosts,
    config: PortfolioConfig,
    leverage: LeverageConfig | None = None,
    atr_multiple=2.0,
    holding_bars=24,
) -> SizeChoice:
    """Evaluate the 4D leverage grid with continuous, risk- and Kelly-bounded collateral.

    Evidence estimates 1x net return at the proposed reference collateral and cost model.
    Style assumptions express gross return on notional. Both are evaluated after costs.
    """
    leverage = leverage or LeverageConfig()
    limits = config.limits
    rules = INSTRUMENT_RULES[order.instrument]
    base_cost = cost
    cost = order_cost(cost, order.instrument)

    if type(holding_bars) is not int or holding_bars < 1:
        raise ValueError("holding bars must be a positive integer")
    if not all(isfinite(x) and x > 0 for x in (equity, atr, volatility, atr_multiple)):
        raise ValueError("invalid sizing inputs")
    if (
        evidence.samples != order.evidence_trades
        or evidence.status is not order.evidence_status
        or not isfinite(evidence.mean)
        or not isfinite(evidence.variance)
        or evidence.variance < 0
        or evidence.stderr < 0
        or (evidence.samples and not isfinite(evidence.stderr))
    ):
        raise ValueError("evidence does not match order")
    stop = order.entry_ref - order.side * atr_multiple * atr
    variance = max(evidence.variance, volatility**2)
    uncertainty = volatility if order.assumed_edge_bps else evidence.stderr
    empty = SizeChoice(0, 0, stop, 0, uncertainty, variance, 0, 0, ("no_positive_shrunk_edge",))
    supported = evidence.status is EvidenceStatus.VALIDATED and evidence.samples >= MIN_SAMPLE
    hypothetical = order.assumed_edge_bps > 0
    if not hypothetical and (not supported or evidence.mean <= 0):
        return empty
    if stop <= 0:
        return SizeChoice(0, 0, stop, 0, uncertainty, variance, 0, 0, ("invalid_atr_stop",))
    order = order.model_copy(update={"stop": stop})
    options = configuration_grid(
        (equity * limits.allocation,), SizingProfile(limits), rules, leverage, equity
    )
    best = empty
    failures = set()
    for option in options:
        multiple = option.multiplier
        if multiple > order.leverage or (order.instrument != "spot" and multiple == 1):
            continue
        reward = order.side * (order.target / order.entry_ref - 1)
        minimum = minimum_notional(order, cost, config, multiple)
        holding_seconds = order.timeframe.seconds * holding_bars
        financing = 0.0
        if rules.instrument_type == "margin":
            financing = (1 - 1 / multiple) * rules.borrow_rate_annual * holding_seconds / (365 * 86400)
        elif rules.instrument_type == "perp":
            intervals = ceil(holding_seconds / (rules.funding_interval_hours * 3600))
            financing = max(0, order.side * rules.funding_bps) / 10_000 * intervals
        gross_edge = (
            order.assumed_edge_bps / 10_000
            if hypothetical
            else (
                evidence.mean
                + base_cost.round_trip_fraction(
                    max(order.collateral_usd, minimum),
                    order.side,
                    order.target / order.entry_ref,
                )
            )
        )
        linear_cost = (
            cost.round_trip_fraction(1, order.side, order.target / order.entry_ref) - 2 * cost.commission_usd
        )
        optimistic_edge = gross_edge - linear_cost - financing
        if optimistic_edge <= 0 or reward <= linear_cost + financing:
            failures.add("edge_consumed_by_costs")
            continue
        # Quarter Kelly on notional. Re-check actual fees after competing caps and fixed commissions.
        kelly_cap = equity * min(limits.gross_exposure, 0.25 * optimistic_edge / variance)
        risk_cap = stop_budget_notional(order.entry_ref, stop, equity * limits.trade_risk, cost, order.side)
        liquid_cap = order.dollar_volume * cost.participation_cap
        cash_cap = (
            (equity * (1 - limits.reserve) - 2 * cost.commission_usd)
            * multiple
            / (cash_required(order, cost, 1, multiple) - 2 * cost.commission_usd)
        )
        caps = (
            (option.position_usd * multiple, "max_position"),
            (risk_cap, "per_trade_risk"),
            (liquid_cap, "participation_cap"),
            (kelly_cap, "fractional_kelly"),
            (cash_cap, "cash_reserve"),
            (order.collateral_usd * multiple, "proposal_cap"),
            (
                equity
                * min(
                    limits.asset_exposure, limits.cluster_exposure, limits.gross_exposure, limits.net_exposure
                ),
                "exposure_cap",
            ),
        )
        notional, reason = min(caps)
        if notional < minimum:
            failures.add("min_order")
            continue
        if not liquidation_buffer_ok(order, cost, notional, multiple, leverage):
            failures.add("stop_to_liquidation_buffer")
            continue
        friction = cost.round_trip_fraction(notional, order.side, order.target / order.entry_ref) + financing
        net = gross_edge - friction
        if net <= 0 or reward <= friction or notional > equity * 0.25 * net / variance + 1e-9:
            # A fixed fee can invalidate the optimistic upper bound. Solve the Kelly bound
            # x² - q*x + k = 0 and consider the largest feasible notional.
            q = equity * 0.25 / variance * optimistic_edge
            k = equity * 0.25 / variance * 2 * cost.commission_usd
            if q * q < 4 * k:
                failures.add("edge_consumed_by_costs")
                continue
            root = sqrt(q * q - 4 * k)
            notional = min(notional, (q + root) / 2)
            if notional < max(minimum, 2 * k / (q + root)):
                failures.add("edge_consumed_by_costs")
                continue
            friction = (
                cost.round_trip_fraction(notional, order.side, order.target / order.entry_ref) + financing
            )
            net = gross_edge - friction
            if (
                net <= 0
                or reward <= friction
                or not liquidation_buffer_ok(order, cost, notional, multiple, leverage)
            ):
                failures.add("edge_consumed_by_costs")
                continue
        exposure = notional / equity
        score = exposure * (net - uncertainty) - 0.5 * exposure**2 * variance
        # A positive mean may rank even when its risk-adjusted objective selects cash.
        if score > best.score:
            best = SizeChoice(
                notional / multiple,
                multiple,
                stop,
                net,
                uncertainty,
                variance,
                friction,
                score,
                (reason, "hypothetical_edge") if hypothetical else (reason,),
            )
    if best.collateral_usd:
        return best
    return SizeChoice(
        0,
        0,
        stop,
        0,
        uncertainty,
        variance,
        0,
        0,
        tuple(sorted(failures)) or ("uncertainty_consumes_edge",),
    )


@dataclass(frozen=True)
class SizingProfile:
    limits: RiskProfile

    @property
    def max_leverage(self):
        return self.limits.max_leverage

    @property
    def allocation_pct(self):
        return self.limits.allocation * 100
