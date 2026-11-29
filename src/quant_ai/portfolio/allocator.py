"""Deterministic, cost-aware allocation across simultaneous research candidates."""

from dataclasses import dataclass
from math import isfinite

import numpy as np

from quant_ai.backtest.costs import AssetCosts, net_stop_loss
from quant_ai.config import INSTRUMENT_RULES, LeverageConfig, PortfolioConfig
from quant_ai.risk.correlation import Correlations
from quant_ai.risk.engine import MIN_SAMPLE, cash_required, liquidation_buffer_ok, minimum_notional
from quant_ai.risk.models import EvidenceStatus, OrderProposal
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
    indices = {s: i for i, s in enumerate(correlations.symbols)}
    covariance = np.zeros((len(candidates), len(candidates)))
    for i, a in enumerate(candidates):
        for j, b in enumerate(candidates[: i + 1]):
            rho = 1.0
            if a.order.symbol in indices and b.order.symbol in indices:
                rho = correlations.matrix[indices[a.order.symbol], indices[b.order.symbol]]
            covariance[i, j] = covariance[j, i] = (
                a.order.side * b.order.side * rho * np.sqrt(a.size.variance * b.size.variance)
            )
    return covariance


def portfolio_statistics(candidates, correlations, equity, collateral):
    exposures = np.array([collateral[c.order.idempotency_key] * c.size.leverage / equity for c in candidates])
    covariance = _covariance(candidates, correlations)
    variance = float(exposures @ covariance @ exposures)
    undiversified = float(exposures @ np.sqrt(covariance.diagonal()))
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
) -> Allocation:
    """Water-fill one coordinate at a time, charging marginal covariance and uncertainty.

    Optimize a common holding-period approximation. Collateral weights sum with cash to
    one. The cash constraint separately reserves entry friction and the exit commission.
    """
    if not isfinite(equity) or equity <= 0:
        raise ValueError("equity must be finite and positive")
    leverage = leverage or LeverageConfig()
    ranked = rank_opportunities(candidates)
    keys = [c.order.idempotency_key for c in ranked]
    if len(set(keys)) != len(keys):
        raise ValueError("allocator requires unique candidate keys")
    positions = {}
    reasons = {}
    limits = config.limits
    covariance = _covariance(ranked, correlations)
    exposures = np.zeros(len(ranked))
    cluster_gross = {}
    gross = net = 0.0
    cash = equity * (1 - limits.reserve)
    for i, c in enumerate(ranked):
        order, size, cost = c.order, c.size, c.cost
        key = order.idempotency_key
        multiplier = size.leverage
        rules = INSTRUMENT_RULES[order.instrument]
        supported = order.evidence_status is EvidenceStatus.VALIDATED and order.evidence_trades >= MIN_SAMPLE
        if not supported and not order.assumed_edge_bps:
            reasons[key] = "unvalidated_edge"
            continue
        if not all(
            isfinite(x) for x in (size.expected_net, size.uncertainty, size.variance, size.collateral_usd)
        ):
            reasons[key] = "invalid_or_unavailable_estimate"
            continue
        if size.expected_net <= 0 or size.collateral_usd <= 0:
            reasons[key] = size.reasons[0]
            continue
        if size.variance < 0 or size.uncertainty < 0:
            reasons[key] = "invalid_or_unavailable_estimate"
            continue
        if (
            not 1
            <= multiplier
            <= min(limits.max_leverage, rules.max_leverage, order.leverage, leverage.max_simulated_leverage)
            or (order.instrument != "spot" and (multiplier == 1 or not leverage.leverage_simulation_enabled))
            or (order.side == -1 and not (leverage.simulate_shorts and rules.shorts_allowed))
        ):
            reasons[key] = "leverage_cap"
            continue
        if order.symbol in positions:
            reasons[key] = "merged_same_asset"
            continue
        if len(positions) >= min(limits.max_positions, limits.max_daily_trades):
            reasons[key] = "position_or_trade_limit"
            continue
        cluster = correlations.clusters.get(order.symbol, order.cluster)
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
        if not liquidation_buffer_ok(
            order.model_copy(update={"stop": size.stop}),
            cost,
            notional,
            multiplier,
            leverage,
        ):
            reasons[key] = "stop_to_liquidation_buffer"
            continue
        reward = order.side * (order.target / order.entry_ref - 1)
        if (
            size.expected_net <= additional_cost
            or reward <= size.cost_fraction + additional_cost
            or net_stop_loss(order.entry_ref, size.stop, notional / order.entry_ref, cost, order.side)
            > equity * limits.trade_risk + 1e-9
        ):
            reasons[key] = "cost_or_stop_budget"
            continue
        collateral = float(notional / multiplier)
        positions[order.symbol] = (key, collateral)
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
