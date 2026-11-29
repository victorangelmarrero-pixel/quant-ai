"""Offline decisions only. The journal commits before an approval is returned."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from math import floor, isfinite
from pathlib import Path

from pydantic import ValidationError

from quant_ai.backtest.costs import AssetCosts, CostModel, stop_budget_notional
from quant_ai.backtest.leverage_math import liquidation_price, stop_within_liquidation_buffer
from quant_ai.config import INSTRUMENT_RULES, LeverageConfig, PortfolioConfig
from quant_ai.data.calendar import age_in_bars, bar_end, expected_bar_starts
from quant_ai.data.models import AssetClass
from quant_ai.modes import TradingMode
from quant_ai.risk.models import (
    EvidenceStatus,
    OrderProposal,
    PortfolioState,
    RiskDecision,
    order_fingerprint,
)
from quant_ai.risk.storage import RiskJournal, engage, switch_status

MIN_SAMPLE = 30
MAX_AGE_BARS = 2
MIN_DOLLAR_VOLUME = 1000
MAX_CONFLICTS = 3
FINGERPRINT_WINDOW = timedelta(hours=24)
RESEARCH_MODES = (TradingMode.RESEARCH, TradingMode.PAPER)


def minimum_notional(order, cost, config, leverage):
    rules = INSTRUMENT_RULES[order.instrument]
    return max(
        config.min_order_usd, cost.min_order_usd, rules.min_order_usd, rules.min_collateral_usd * leverage
    )


def order_cost(cost, instrument):
    taker = INSTRUMENT_RULES[instrument].taker_fee_bps
    return AssetCosts.model_validate(cost.model_dump() | {"fee_bps": cost.fee_bps + taker})


def cash_required(order, cost, collateral, leverage):
    notional = collateral * leverage
    fee_rate = cost.fee_bps / 10_000
    entry_rate = cost.crossing + (1 + order.side * cost.crossing) * fee_rate
    return collateral + notional * entry_rate + 2 * cost.commission_usd


def liquidation_buffer_ok(order, cost, notional, leverage, config):
    if leverage == 1:
        return True
    rules = INSTRUMENT_RULES[order.instrument]
    exit_rate = cost.crossing + (1 - order.side * cost.crossing) * cost.fee_bps / 10_000
    prepaid = (cash_required(order, cost, notional / leverage, leverage) - notional / leverage) / notional
    boundary = liquidation_price(
        order.entry_ref,
        leverage,
        rules.maintenance_margin_rate,
        direction=order.side,
        exit_fee_fraction=exit_rate + rules.liquidation_fee_bps / 10_000,
        prepaid_fraction=prepaid,
    )
    return stop_within_liquidation_buffer(
        order.entry_ref, order.stop, boundary, order.side, cost, config.stop_to_liquidation_buffer
    )


def rejected(*reasons):
    return RiskDecision(status="rejected", reasons=reasons)


def market_reasons(order, at, model_cost):
    """Shared quality/evidence screen before allocation and again at decision time."""
    block = []
    if (
        bar_end(order.asset_class, order.timeframe, order.data_as_of) > at
        or not len(
            expected_bar_starts(order.asset_class, order.timeframe, order.data_as_of, order.data_as_of)
        )
        or age_in_bars(order.asset_class, order.timeframe, order.data_as_of, at) > MAX_AGE_BARS
    ):
        block.append("stale_or_incomplete_data")
    if not order.quality_gate.ok or order.quality_gate.reasons:
        block.append("quality_gate_failed")
    if not isfinite(order.quality_gate.quality) or not 0 < order.quality_gate.quality <= 1:
        block.append("invalid_quality")
    if order.sample_size < MIN_SAMPLE or (
        order.evidence_status is EvidenceStatus.VALIDATED and order.evidence_trades < MIN_SAMPLE
    ):
        block.append("insufficient_sample")
    if order.conflicts >= MAX_CONFLICTS:
        block.append("conflicting_evidence")
    if order.higher_timeframe_trend == -order.side:
        block.append("opposite_higher_timeframe")
    if order.evidence_status is EvidenceStatus.UNVALIDATED and not order.assumed_edge_bps:
        block.append("unvalidated_edge")
    model_spread = 2 * model_cost.half_spread_bps
    if (
        order.spread_proxy_bps > max(model_spread, order.spread_baseline_bps + 4 * order.spread_mad_bps)
        or order.spread_proxy_bps > 4 * model_spread
    ):
        block.append("abnormal_spread_proxy")
    if order.dollar_volume < MIN_DOLLAR_VOLUME:
        block.append("insufficient_liquidity")
    return block


class RiskEngine:
    """Use a data directory for durable account state, or None for an isolated replay."""

    def __init__(
        self,
        data_dir: Path | None,
        *,
        config: PortfolioConfig | None = None,
        costs: CostModel | None = None,
        leverage: LeverageConfig | None = None,
        mode: TradingMode = TradingMode.RESEARCH,
    ):
        self._journal = RiskJournal(data_dir)
        self._config = config if config is not None else PortfolioConfig()
        self._costs = costs if costs is not None else CostModel()
        self._leverage = leverage if leverage is not None else LeverageConfig()
        self._mode = mode

    @property
    def config(self):
        return self._config

    def _loss_reasons(self, state):
        limits = self.config.limits
        return tuple(
            name
            for breach, name in (
                (state.equity <= state.day_start_equity * (1 - limits.daily_loss), "daily_loss_limit"),
                (state.equity <= state.peak_equity * (1 - limits.drawdown), "drawdown_halt"),
                (state.equity <= state.starting_equity * (1 - limits.total_loss), "total_loss_limit"),
            )
            if breach
        )

    def observe(self, state: PortfolioState) -> bool:
        """Latch losses at risk marks even when there is no new entry proposal."""
        try:
            PortfolioConfig.model_validate(self.config.model_dump())
            state = PortfolioState.model_validate(state.model_dump())
            reasons = self._loss_reasons(state)
            if not reasons:
                return False
            with self._journal.transaction() as connection:
                engage(connection, reasons[0])
            return True
        except Exception:
            return True

    def _check(self, order, state, at, connection, fingerprint, *, effective_cost=None):
        limits = self.config.limits
        if self._mode not in RESEARCH_MODES:
            return rejected("mode_unavailable")
        model_cost = self._costs.for_asset(order.asset_class)
        cost = order_cost(model_cost, order.instrument)
        if effective_cost is not None:
            cost = AssetCosts(
                half_spread_bps=max(cost.half_spread_bps, effective_cost.half_spread_bps),
                slippage_bps=max(cost.slippage_bps, effective_cost.slippage_bps),
                commission_usd=max(cost.commission_usd, effective_cost.commission_usd),
                fee_bps=max(cost.fee_bps, effective_cost.fee_bps),
                participation_cap=min(cost.participation_cap, effective_cost.participation_cap),
                min_order_usd=max(cost.min_order_usd, effective_cost.min_order_usd),
                participation_policy="reject"
                if "reject" in (cost.participation_policy, effective_cost.participation_policy)
                else "reduce",
            )
        block = market_reasons(order, at, model_cost)
        if state.trades_today >= limits.max_daily_trades:
            block.append("max_trades_per_day")
        existing = [p for p in state.positions if p.symbol.upper() == order.symbol.upper()]
        if len(state.positions) >= limits.max_positions:
            block.append("max_open_positions")
        if any(p.cluster != order.cluster for p in existing):
            block.append("inconsistent_cluster")
        if connection.execute(
            """SELECT EXISTS(SELECT 1 FROM risk_decisions WHERE accepted AND
                (order_key = ? OR (fingerprint = ? AND evaluated_at BETWEEN ? AND ?)))""",
            [order.idempotency_key, fingerprint, at - FINGERPRINT_WINDOW, at + FINGERPRINT_WINDOW],
        ).fetchone()[0]:
            block.append("duplicate_order")
        rules = INSTRUMENT_RULES[order.instrument]
        eligible = (
            order.instrument == "spot"
            or (order.instrument == "margin" and order.asset_class.is_us_session)
            or (order.instrument == "perp" and order.asset_class is AssetClass.CRYPTO)
        )
        if (
            not eligible
            or (order.instrument != "spot" and not self._leverage.leverage_simulation_enabled)
            or (order.side == -1 and not (rules.shorts_allowed and self._leverage.simulate_shorts))
            or (order.instrument != "spot" and order.leverage == 1)
        ):
            block.append("instrument_unavailable")
        if not (
            order.side * (order.entry_ref - order.stop) > 0
            and order.side * (order.target - order.entry_ref) > 0
        ):
            block.append("invalid_bracket")
        if block:
            return rejected(*block)
        leverage = min(
            order.leverage, limits.max_leverage, rules.max_leverage, self._leverage.max_simulated_leverage
        )
        if order.instrument != "spot" and leverage < 2:
            return rejected("leverage_cap")
        reductions = ["leverage_cap"] if leverage < order.leverage else []
        notional = order.collateral_usd * leverage
        gross = sum(p.notional for p in state.positions)
        net = sum(p.side * p.notional for p in state.positions)
        budget = state.equity * limits.trade_risk
        equity = state.equity
        cash_before = state.cash - equity * limits.reserve
        entry_rate = cash_required(order, cost, 1, leverage) - 2 * cost.commission_usd
        caps = (
            ("max_position", equity * limits.allocation * leverage),
            ("asset_exposure", equity * limits.asset_exposure - sum(p.notional for p in existing)),
            (
                "cluster_exposure",
                equity * limits.cluster_exposure
                - sum(p.notional for p in state.positions if p.cluster == order.cluster),
            ),
            ("gross_exposure", equity * limits.gross_exposure - gross),
            ("net_exposure", equity * limits.net_exposure - order.side * net),
            ("cash_reserve", (cash_before - 2 * cost.commission_usd) / entry_rate * leverage),
            ("participation_cap", order.dollar_volume * cost.participation_cap),
            ("per_trade_risk", stop_budget_notional(order.entry_ref, order.stop, budget, cost, order.side)),
        )
        if any(not isfinite(cap) for _, cap in caps) or not isfinite(notional):
            return rejected("nonfinite_calculation")
        reductions.extend(name for name, cap in caps if cap < notional)
        if cost.participation_policy == "reject" and any(
            name == "participation_cap" and cap < notional for name, cap in caps
        ):
            return rejected(*reductions)
        notional = max(0, min(notional, *(cap for _, cap in caps)))
        if not self.config.fractional_assumed:
            lot = order.share_unit * order.entry_ref
            rounded = floor(notional / lot) * lot
            if rounded < notional:
                reductions.append("whole_share_rounding")
            notional = rounded
        if notional < minimum_notional(order, cost, self.config, leverage):
            return rejected(*reductions, "min_order")
        if abs(net + order.side * notional) > equity * limits.net_exposure + 1e-9:
            return rejected(*reductions, "net_exposure_still_exceeded")
        if not liquidation_buffer_ok(order, cost, notional, leverage, self._leverage):
            return rejected(*reductions, "stop_to_liquidation_buffer")
        reward = order.side * (order.target / order.entry_ref - 1)
        target_cost = cost.round_trip_fraction(notional, order.side, order.target / order.entry_ref)
        if reward <= target_cost or (
            order.assumed_edge_bps and order.assumed_edge_bps / 10_000 <= target_cost
        ):
            return rejected(*reductions, "edge_consumed_by_costs")
        reasons = [*reductions]
        if order.assumed_edge_bps:
            reasons.append("hypothetical_edge")
        return RiskDecision(
            status="reduced" if reductions else "approved",
            collateral_usd=min(order.collateral_usd, notional / leverage),
            leverage=leverage,
            reasons=tuple(reasons or ["within_limits"]),
        )

    def decide(
        self,
        proposal: OrderProposal,
        state: PortfolioState,
        *,
        at: datetime,
        effective_cost: AssetCosts | None = None,
        execution_block: str | None = None,
    ) -> RiskDecision:
        try:
            at_valid = isinstance(at, datetime) and at.utcoffset() is not None
        except Exception:
            at_valid = False
        audit_time = at if at_valid else datetime(1970, 1, 1, tzinfo=UTC)
        order_key = fingerprint = None
        inputs_hash = sha256(b"unserializable risk inputs").hexdigest()
        try:
            with self._journal.transaction() as connection:
                try:
                    inputs_hash = sha256(
                        repr(
                            (
                                proposal,
                                state,
                                at,
                                self.config,
                                self._leverage,
                                self._costs,
                                effective_cost,
                                execution_block,
                                self._mode,
                            )
                        ).encode()
                    ).hexdigest()
                    PortfolioConfig.model_validate(self.config.model_dump())
                    LeverageConfig.model_validate(self._leverage.model_dump())
                    CostModel.model_validate(self._costs.model_dump())
                    state = PortfolioState.model_validate(
                        state.model_dump() if isinstance(state, PortfolioState) else state
                    )
                    engaged = switch_status(connection)[0]
                    losses = self._loss_reasons(state)
                    if losses:
                        engage(connection, losses[0])
                    if engaged or losses:
                        decision = rejected("kill_switch_engaged", *losses)
                    else:
                        if not at_valid:
                            raise ValueError("evaluation time must be timezone-aware")
                        proposal = OrderProposal.model_validate(
                            proposal.model_dump() if isinstance(proposal, OrderProposal) else proposal
                        )
                        order_key = proposal.idempotency_key
                        fingerprint = sha256(repr(order_fingerprint(proposal)).encode()).hexdigest()
                        if effective_cost is not None:
                            effective_cost = AssetCosts.model_validate(effective_cost.model_dump())
                        decision = self._check(
                            proposal, state, at, connection, fingerprint, effective_cost=effective_cost
                        )
                        if execution_block:
                            reasons = decision.reasons if decision.status == "rejected" else ()
                            decision = rejected(execution_block, *reasons)
                except (AttributeError, TypeError, ValueError, ValidationError):
                    decision = rejected("invalid_input_or_state")
                except Exception:
                    decision = rejected("risk_check_error")
                connection.execute(
                    "INSERT INTO risk_decisions VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        audit_time,
                        inputs_hash,
                        order_key,
                        fingerprint,
                        decision.model_dump_json(),
                        decision.status != "rejected",
                    ],
                )
            return decision
        except Exception:
            return rejected("risk_journal_unavailable")
