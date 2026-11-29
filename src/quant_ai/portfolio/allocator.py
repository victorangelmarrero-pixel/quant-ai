"""Deterministic, cost-aware allocation across simultaneous research candidates."""

from dataclasses import dataclass
from math import isfinite

import numpy as np

from quant_ai.backtest.costs import AssetCosts, fill_economics_ok, net_stop_loss
from quant_ai.config import LeverageConfig, PortfolioConfig
from quant_ai.data.calendar import bar_end
from quant_ai.risk.correlation import Correlations
from quant_ai.risk.engine import (
    cash_required,
    estimated_carry,
    instrument_eligibility,
    liquidation_buffer_ok,
    market_reasons,
    minimum_notional,
    participation_cost,
)
from quant_ai.risk.models import OrderProposal
from quant_ai.risk.sizing import SizeChoice


@dataclass(frozen=True)
class Candidate:
    order: OrderProposal
    size: SizeChoice
    cost: AssetCosts

    @property
    def rank_score(self):
        if not isfinite(self.size.uncertainty) or self.size.expected_net <= 0:
            return 0.0
        return self.size.expected_net / max(1e-12, np.sqrt(self.size.variance) + self.size.uncertainty)


@dataclass(frozen=True)
class Allocation:
    collateral: dict[str, float]
    weights: dict[str, float]
    cash_weight: float
    estimated_volatility: float
    effective_bets: float
    reasons: dict[str, str]
    label: str = "HYPOTHETICAL"


def rank_opportunities(candidates):
    return sorted(
        candidates,
        key=lambda c: (
            -c.rank_score,
            c.order.symbol,
            c.order.style.value,
            c.order.timeframe.value,
            c.order.strategy_id,
            c.order.idempotency_key,
        ),
    )


def _covariance(candidates, correlations):
    indices = {s.upper(): i for i, s in enumerate(correlations.symbols)}
    covariance = np.zeros((len(candidates), len(candidates)))
    source = correlations.observed if correlations.observed is not None else correlations.matrix
    for i, a in enumerate(candidates):
        for j, b in enumerate(candidates[: i + 1]):
            left, right = a.order.symbol.upper(), b.order.symbol.upper()
            rho_pnl = 1.0
            if left != right and left in indices and right in indices:
                rho = source[indices[left], indices[right]]
                if np.isfinite(rho):
                    rho_pnl = a.order.side * b.order.side * rho
            covariance[i, j] = covariance[j, i] = rho_pnl * np.sqrt(a.size.variance * b.size.variance)
    # Add a positive semidefinite correction, so repair can only increase the
    # conservative position-P&L variance bound. Never renormalize downward.
    if len(covariance):
        values, vectors = np.linalg.eigh(covariance)
        covariance += (vectors * (-values).clip(min=0)) @ vectors.T
    return covariance


def portfolio_statistics(candidates, correlations, equity, collateral):
    exposures = np.array([collateral[c.order.idempotency_key] * c.size.leverage / equity for c in candidates])
    covariance = _covariance(candidates, correlations)
    variance = float(exposures @ covariance @ exposures)
    undiversified = float(exposures @ np.sqrt([c.size.variance for c in candidates]))
    count = len(candidates)
    effective = min(count, undiversified**2 / variance) if variance > 0 else float(count)
    return float(np.sqrt(max(0.0, variance))), effective


def allocate(
    candidates: list[Candidate],
    correlations: Correlations,
    equity: float,
    config: PortfolioConfig,
    *,
    leverage: LeverageConfig | None = None,
    at=None,
    costs=None,
) -> Allocation:
    """Water-fill one coordinate at a time, charging marginal covariance and uncertainty.

    Optimize a common holding-period approximation. Collateral weights sum with cash to
    one. The cash constraint separately reserves entry friction and the exit commission.
    """
    if not isfinite(equity) or equity <= 0:
        raise ValueError("equity must be finite and positive")
    leverage = leverage or LeverageConfig()
    ranked = rank_opportunities(
        [Candidate(c.order, c.size, participation_cost(c.cost, c.order, config)) for c in candidates]
    )
    keys = [c.order.idempotency_key for c in ranked]
    if len(set(keys)) != len(keys):
        raise ValueError("allocator requires unique candidate keys")
    positions = {}
    reasons = {}
    limits = config.limits
    eligible = []
    for c in ranked:
        order, size, cost = c.order, c.size, c.cost
        key = order.idempotency_key
        if (
            not all(
                isfinite(x) for x in (size.expected_net, size.uncertainty, size.variance, size.collateral_usd)
            )
            or size.variance < 0
            or size.uncertainty < 0
        ):
            reasons[key] = "invalid_or_unavailable_estimate"
            continue
        maximum, blocked = instrument_eligibility(order, config, leverage)
        base_cost = costs.for_asset(order.asset_class) if costs is not None else cost
        evaluation = at or bar_end(order.asset_class, order.timeframe, order.data_as_of)
        blocked = market_reasons(order, evaluation, base_cost, evidence_cost=cost) + blocked
        if blocked:
            reasons[key] = blocked[0]
            continue
        if size.expected_net <= 0 or size.collateral_usd <= 0:
            reasons[key] = size.reasons[0]
            continue
        if not 1 <= size.leverage <= maximum or (order.instrument != "spot" and size.leverage == 1):
            reasons[key] = "leverage_cap"
            continue
        if (
            cost.participation_policy == "reject"
            and size.collateral_usd * size.leverage > order.dollar_volume * cost.participation_cap
        ):
            reasons[key] = "participation_cap"
            continue
        eligible.append(c)
    covariance = _covariance(eligible, correlations)
    exposures = np.zeros(len(eligible))
    cluster_gross = {}
    gross = net = 0.0
    cash = equity * (1 - limits.reserve)
    canonical_clusters = {key.upper(): value for key, value in correlations.clusters.items()}
    for i, c in enumerate(eligible):
        order, size, cost = c.order, c.size, c.cost
        key = order.idempotency_key
        asset = order.symbol.upper()
        multiplier = size.leverage
        if asset in positions:
            reasons[key] = "merged_same_asset"
            continue
        if len(positions) >= min(limits.max_positions, limits.max_daily_trades):
            reasons[key] = "position_or_trade_limit"
            continue
        cluster = canonical_clusters.get(asset, order.cluster)
        marginal = size.expected_net - size.uncertainty - float(covariance[i] @ exposures)
        risk_optimum = equity * max(0, marginal) / max(covariance[i, i], 1e-12)
        cash_rate = (cash_required(order, cost, 1, multiplier) - 2 * cost.commission_usd) / multiplier
        notional, limit = min(
            (
                (size.collateral_usd * multiplier, "sizing_cap"),
                (order.collateral_usd * multiplier, "proposal_cap"),
                (equity * limits.allocation * multiplier, "max_position"),
                (equity * limits.asset_exposure, "asset_exposure"),
                (equity * limits.cluster_exposure - cluster_gross.get(cluster, 0), "cluster_exposure"),
                (equity * limits.gross_exposure - gross, "gross_exposure"),
                (equity * limits.net_exposure - order.side * net, "net_exposure"),
                ((cash - 2 * cost.commission_usd) / cash_rate, "cash_reserve"),
                (risk_optimum, "marginal_uncertainty_adjusted_edge"),
                (order.dollar_volume * cost.participation_cap, "participation_cap"),
            )
        )
        if not config.fractional_assumed:
            lot = order.share_unit * order.entry_ref
            notional = np.floor(max(0, notional) / lot) * lot
        if notional < minimum_notional(order, cost, config, multiplier):
            reasons[key] = f"min_order:{limit}"
            continue
        # Downsizing can concentrate fixed commissions. Re-evaluate trade economics at this size.
        additional_cost = (
            2 * cost.commission_usd * max(0, 1 / notional - 1 / (size.collateral_usd * multiplier))
        )
        carry = estimated_carry(order, multiplier, at)
        if not liquidation_buffer_ok(
            order.model_copy(update={"stop": size.stop}),
            cost,
            notional,
            multiplier,
            leverage,
            carry,
        ):
            reasons[key] = "stop_to_liquidation_buffer"
            continue
        if (
            size.expected_net <= additional_cost
            or not fill_economics_ok(
                order.entry_ref,
                size.stop,
                order.target,
                notional,
                cost,
                order.side,
                config.max_cost_to_reward,
                carry=carry,
            )
            or net_stop_loss(order.entry_ref, size.stop, notional / order.entry_ref, cost, order.side)
            + notional * carry
            > equity * limits.trade_risk + 1e-9
        ):
            reasons[key] = "cost_or_stop_budget"
            continue
        collateral = float(notional / multiplier)
        positions[asset] = (key, collateral)
        reasons[key] = limit
        exposures[i] = notional / equity
        cluster_gross[cluster] = cluster_gross.get(cluster, 0) + notional
        gross += notional
        net += order.side * notional
        cash -= cash_required(order, cost, collateral, multiplier)
    collateral = {key: amount for key, amount in positions.values()}
    weights = {key: amount / equity for key, amount in collateral.items()}
    vol, effective = portfolio_statistics(
        [c for c in ranked if c.order.idempotency_key in collateral],
        correlations,
        equity,
        collateral,
    )
    return Allocation(
        collateral,
        weights,
        max(0.0, 1 - sum(weights.values())),
        vol,
        effective,
        reasons,
    )
