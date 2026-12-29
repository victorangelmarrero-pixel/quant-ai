"""Offline decisions only. The journal commits before an approval is returned."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from math import floor, isfinite
from pathlib import Path

from quant_ai.backtest.carry import planned_carry_fraction
from quant_ai.backtest.costs import (
    MIN_ORDER_TOLERANCE_USD,
    AssetCosts,
    CostModel,
    fill_economics_ok,
    stop_budget_notional,
)
from quant_ai.backtest.leverage_math import liquidation_price, stop_within_liquidation_buffer
from quant_ai.config import INSTRUMENT_RULES, LeverageConfig, PortfolioConfig
from quant_ai.data.calendar import age_in_bars, bar_end, expected_bar_starts
from quant_ai.data.models import AssetClass
from quant_ai.modes import TradingMode
from quant_ai.risk.assumptions import BROKER_ASSUMPTION, report_assumptions
from quant_ai.risk.models import (
    EvidenceStatus,
    OrderProposal,
    PortfolioState,
    RiskDecision,
    order_fingerprint,
)
from quant_ai.risk.reservations import pending, reserve, snapshot_reason
from quant_ai.risk.storage import (
    POLICY_VERSION,
    RiskJournal,
    append_decision,
    engage,
    switch_status,
    verify_integrity,
)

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


def participation_cost(cost, order, config):
    cap = dict(config.participation_by_timeframe).get(order.timeframe.value)
    return cost if cap is None else cost.model_copy(update={"participation_cap": cap})


def cash_required(order, cost, collateral, leverage):
    notional = collateral * leverage
    fee_rate = cost.fee_bps / 10_000
    entry_rate = cost.crossing + (1 + order.side * cost.crossing) * fee_rate
    return collateral + notional * entry_rate + 2 * cost.commission_usd


def liquidation_buffer_ok(order, cost, notional, leverage, config, carry=0):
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
        prepaid_fraction=prepaid + carry,
    )
    return stop_within_liquidation_buffer(
        order.entry_ref, order.stop, boundary, order.side, cost, config.stop_to_liquidation_buffer
    )


def estimated_carry(order, leverage, at=None):
    if order.instrument == "spot":
        return 0.0
    return planned_carry_fraction(
        INSTRUMENT_RULES[order.instrument],
        leverage,
        order.side,
        order.asset_class,
        order.timeframe,
        at or bar_end(order.asset_class, order.timeframe, order.data_as_of),
        order.holding_bars,
    )


def instrument_eligibility(order, config, leverage_config):
    rules = INSTRUMENT_RULES[order.instrument]
    levered = order.instrument != "spot"
    cap = min(config.limits.max_leverage, rules.max_leverage, leverage_config.max_simulated_leverage)
    eligible = (
        not levered
        or (order.instrument == "margin" and order.asset_class.is_us_session)
        or (order.instrument == "perp" and order.asset_class is AssetClass.CRYPTO)
    )
    return min(cap, order.leverage), [
        name
        for blocked, name in (
            (order.instrument == "leveraged_etf", "instrument_model_unsupported_in_risk_replay"),
            (order.instrument != "leveraged_etf" and not eligible, "instrument_not_eligible_for_asset_class"),
            (levered and not leverage_config.leverage_simulation_enabled, "leverage_simulation_off"),
            (order.side == -1 and not leverage_config.simulate_shorts, "shorts_disabled"),
            (order.side == -1 and not rules.shorts_allowed, "shorts_not_supported_for_instrument_model"),
            (levered and order.leverage == 1, "leverage_must_exceed_1x_for_margin_or_perp"),
            (levered and order.leverage > 1 and cap < 2, "leverage_cap_below_instrument_minimum"),
        )
        if blocked
    ]


def rejected(*reasons):
    return RiskDecision(status="rejected", reasons=reasons)


def cost_identity(cost):
    return "asset-cost-v1:" + sha256(cost.model_dump_json().encode()).hexdigest()


def market_reasons(order, at, model_cost, *, evidence_cost=None, spread_reference_bps=None):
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
    evidence = order.edge_evidence
    if order.sample_size < MIN_SAMPLE or (
        order.evidence_status is EvidenceStatus.VALIDATED
        and (evidence.n if evidence else order.evidence_trades) < MIN_SAMPLE
    ):
        block.append("insufficient_sample")
    if order.evidence_status is EvidenceStatus.VALIDATED:
        if evidence is None:
            block.append("validated_edge_evidence_required")
        else:
            available = min(at, bar_end(order.asset_class, order.timeframe, order.data_as_of))
            if evidence.train_end > available:
                block.append("edge_evidence_not_yet_available")
            if (
                evidence.strategy_id != order.strategy_id
                or evidence.symbol.upper() != order.symbol.upper()
                or evidence.timeframe != order.timeframe
                or evidence.cost_id != cost_identity(evidence_cost or model_cost)
            ):
                block.append("edge_evidence_identity_mismatch")
            if evidence.net_per_trade <= 0:
                block.append("nonpositive_validated_net_edge")
            if order.assumed_edge_bps:
                block.append("ambiguous_edge_evidence")
    elif evidence is not None:
        block.append("inconsistent_edge_evidence_status")
    if order.conflicts >= MAX_CONFLICTS:
        block.append("conflicting_evidence")
    if order.higher_timeframe_trend == -order.side:
        block.append("opposite_higher_timeframe")
    if order.evidence_status is EvidenceStatus.UNVALIDATED and not order.assumed_edge_bps:
        block.append("unvalidated_edge")
    model_spread = 2 * model_cost.half_spread_bps if spread_reference_bps is None else spread_reference_bps
    if None in (order.spread_proxy_bps, order.spread_baseline_bps, order.spread_mad_bps):
        block.append("spread_proxy_unavailable")
    elif (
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
        net_gain_over_loss: bool = False,
        spread_reference_bps: float | None = None,
    ):
        self._journal = RiskJournal(data_dir)
        self._config = config if config is not None else PortfolioConfig()
        self._costs = costs if costs is not None else CostModel()
        self._leverage = leverage if leverage is not None else LeverageConfig()
        self._mode = mode
        self._net_gain_over_loss = net_gain_over_loss
        if spread_reference_bps is not None and not (
            isfinite(spread_reference_bps) and spread_reference_bps > 0
        ):
            raise ValueError("spread reference must be positive and finite")
        self._spread_reference_bps = spread_reference_bps
        self._experiment_switch = None
        policy = repr((self._config, self._costs, self._leverage, self._mode)).encode()
        if net_gain_over_loss:
            policy += b":net_gain_over_loss"
        if spread_reference_bps is not None:
            policy += f":spread_reference_bps={spread_reference_bps}".encode()
        self.policy_version = f"{POLICY_VERSION}:{sha256(policy).hexdigest()}"

    @property
    def config(self):
        return self._config

    def assumptions(self):
        return report_assumptions(self.config, self._costs, self._leverage)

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

    def fork_experiment(self):
        """Reuse policy and the current switch, with independent hypothetical account state."""
        result = RiskEngine(
            None,
            config=self.config,
            costs=self._costs,
            leverage=self._leverage,
            mode=self._mode,
            net_gain_over_loss=self._net_gain_over_loss,
            spread_reference_bps=self._spread_reference_bps,
        )
        try:
            with self._journal.transaction() as source:
                if not verify_integrity(source):
                    raise ValueError("risk journal integrity check failed")
                active, reason = switch_status(source)
            result._experiment_switch = bool(active or self._journal.fault)
            if result._experiment_switch:
                with result._journal.transaction() as target:
                    engage(target, self._journal.fault or reason)
        except Exception:
            result._journal.fault = "risk_journal_unavailable"
        return result

    def observe(self, state: PortfolioState) -> bool:
        """Latch losses at risk marks and report any already engaged switch."""
        try:
            PortfolioConfig.model_validate(self.config.model_dump())
            state = PortfolioState.model_validate(state.model_dump())
        except (AttributeError, TypeError, ValueError):
            return True
        reasons = self._loss_reasons(state)
        if self._experiment_switch is not None and (self._experiment_switch or not reasons):
            return self._experiment_switch or bool(self._journal.fault)
        try:
            with self._journal.transaction() as connection:
                if reasons:
                    engage(connection, reasons[0], at=state.as_of, policy=self.policy_version)
                active = switch_status(connection)[0]
            if self._experiment_switch is not None:
                self._experiment_switch = active
            return active or bool(self._journal.fault)
        except Exception:
            self._journal.fault = reasons[0] if reasons else "risk_journal_unavailable"
            return True

    def reconcile_journal_fault(self):
        """Record the fault durably. Only the manual switch control can then clear it."""
        with self._journal._lock:
            if reason := self._journal.fault:
                with self._journal.transaction() as connection:
                    engage(connection, reason)
                self._journal.fault = None

    def cancel(self, reservation_id, state, *, at):
        return self._settle(reservation_id, state, at, filled=False)

    def finalize(self, reservation_id, state, *, at):
        """Reconcile an observed simulated fill with its subsequent account snapshot."""
        return self._settle(reservation_id, state, at, filled=True)

    def _settle(self, reservation_id, state, at, *, filled):
        state = PortfolioState.model_validate(state.model_dump())
        with self._journal.transaction() as db:
            row = db.execute(
                """SELECT symbol, side, notional FROM risk_reservations
                   WHERE id = ? AND account_id = ? AND session_id = ?
                     AND status = 'pending' AND expires_at > ?""",
                [reservation_id, state.account_id, state.session_id, at],
            ).fetchone()
            if not row:
                return False
            if filled and not any(
                p.symbol.upper() == row[0] and p.side == row[1] and 0 < p.notional <= row[2] + 1e-9
                for p in state.positions
            ):
                return False
            if snapshot_reason(db, state, at, fills=int(filled)):
                return False
            db.execute(
                "UPDATE risk_reservations SET status = ?, settled_at = ? WHERE id = ?",
                ["filled" if filled else "cancelled", at, reservation_id],
            )
            return True

    def preview(self, proposal, state, *, at):
        return self.decide(proposal, state, at=at, _preview=True)

    def _check(self, order, state, at, connection, fingerprint, *, effective_cost=None, preview=False):
        limits = self.config.limits
        if self._mode not in RESEARCH_MODES:
            return rejected("mode_unavailable")
        model_cost = self._costs.for_asset(order.asset_class)
        cost = participation_cost(order_cost(model_cost, order.instrument), order, self.config)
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
        block = market_reasons(
            order, at, model_cost, evidence_cost=cost, spread_reference_bps=self._spread_reference_bps
        )
        reservations = [] if preview else pending(connection, state, at)
        if state.trades_today + len(reservations) >= limits.max_daily_trades:
            block.append("max_trades_per_day")
        existing = [p for p in state.positions if p.symbol.upper() == order.symbol.upper()]
        reserved_asset = [r for r in reservations if r[0] == order.symbol.upper()]
        if len(state.positions) + len(reservations) >= limits.max_positions:
            block.append("max_open_positions")
        if any(p.cluster != order.cluster for p in existing) or any(
            r[1] != order.cluster for r in reserved_asset
        ):
            block.append("inconsistent_cluster")
        if (
            not preview
            and connection.execute(
                """SELECT EXISTS(SELECT 1 FROM risk_decisions WHERE accepted
                AND (account_id = ? OR account_id IS NULL)
                AND (order_key = ? OR (fingerprint = ? AND evaluated_at BETWEEN ? AND ?)))""",
                [state.account_id, order.idempotency_key, fingerprint, at - FINGERPRINT_WINDOW, at],
            ).fetchone()[0]
        ):
            block.append("duplicate_order")
        leverage, instrument_blocks = instrument_eligibility(order, self.config, self._leverage)
        block.extend(instrument_blocks)
        if not (
            order.side * (order.entry_ref - order.stop) > 0
            and order.side * (order.target - order.entry_ref) > 0
        ):
            block.append("invalid_bracket")
        if block:
            return rejected(*block)
        reductions = ["leverage_cap"] if leverage < order.leverage else []
        notional = order.collateral_usd * leverage
        gross = sum(p.notional for p in state.positions) + sum(r[3] for r in reservations)
        net = sum(p.side * p.notional for p in state.positions)
        # Opposite pending entries may never fill, so they cannot make room for this one.
        same_direction = sum(r[3] for r in reservations if r[2] == order.side)
        opposite = sum(r[3] for r in reservations if r[2] != order.side)
        carry = estimated_carry(order, leverage, at)
        budget = state.equity * limits.trade_risk
        equity = state.equity
        cash_before = state.cash - equity * limits.reserve - sum(r[4] for r in reservations)
        entry_rate = cash_required(order, cost, 1, leverage) - 2 * cost.commission_usd
        caps = (
            ("max_position", equity * limits.allocation * leverage),
            (
                "asset_exposure",
                equity * limits.asset_exposure
                - sum(p.notional for p in existing)
                - sum(r[3] for r in reserved_asset),
            ),
            (
                "cluster_exposure",
                equity * limits.cluster_exposure
                - sum(p.notional for p in state.positions if p.cluster == order.cluster)
                - sum(r[3] for r in reservations if r[1] == order.cluster),
            ),
            ("gross_exposure", equity * limits.gross_exposure - gross),
            ("net_exposure", equity * limits.net_exposure - order.side * net - same_direction),
            ("cash_reserve", (cash_before - 2 * cost.commission_usd) / entry_rate * leverage),
            ("participation_cap", order.dollar_volume * cost.participation_cap),
            (
                "per_trade_risk",
                stop_budget_notional(order.entry_ref, order.stop, budget, cost, order.side, carry),
            ),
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
        if notional <= 0 or (
            notional < minimum_notional(order, cost, self.config, leverage) - MIN_ORDER_TOLERANCE_USD
        ):
            return rejected(*reductions, "min_order")
        if opposite - (order.side * net + notional) > equity * limits.net_exposure + 1e-9:
            return rejected(*reductions, "net_exposure_still_exceeded")
        if not liquidation_buffer_ok(order, cost, notional, leverage, self._leverage, carry):
            return rejected(*reductions, "stop_to_liquidation_buffer")
        if self._net_gain_over_loss:
            gain = order.side * (order.target - order.entry_ref) / order.entry_ref
            loss = order.side * (order.entry_ref - order.stop) / order.entry_ref
            gain -= cost.round_trip_fraction(notional, order.side, order.target / order.entry_ref)
            loss += cost.round_trip_fraction(notional, order.side, order.stop / order.entry_ref)
            if not (isfinite(gain) and isfinite(loss) and gain > loss):
                return rejected(*reductions, "net_loss_exceeds_net_gain")
        target_cost = cost.round_trip_fraction(notional, order.side, order.target / order.entry_ref) + carry
        if not fill_economics_ok(
            order.entry_ref,
            order.stop,
            order.target,
            notional,
            cost,
            order.side,
            self.config.max_cost_to_reward,
            carry=carry,
        ) or (order.assumed_edge_bps and order.assumed_edge_bps / 10_000 <= target_cost):
            return rejected(*reductions, "edge_consumed_by_costs")
        reasons = [*reductions]
        if order.assumed_edge_bps:
            reasons.append("hypothetical_edge")
        collateral = min(order.collateral_usd, notional / leverage)
        return RiskDecision(
            reservation_id=None
            if preview
            else reserve(
                connection, order, state, at, notional, cash_required(order, cost, collateral, leverage)
            ),
            status="reduced" if reductions else "approved",
            collateral_usd=collateral,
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
        _preview: bool = False,
    ) -> RiskDecision:
        try:
            at_valid = isinstance(at, datetime) and at.utcoffset() is not None
        except Exception:
            at_valid = False
        audit_time = at if at_valid else datetime(1970, 1, 1, tzinfo=UTC)
        with self._journal._lock:
            return self._decide_locked(
                proposal, state, at, at_valid, audit_time, effective_cost, execution_block, _preview
            )

    def _decide_locked(
        self, proposal, state, at, at_valid, audit_time, effective_cost, execution_block, preview
    ):
        order_key = fingerprint = account_id = None
        inputs_hash = sha256(b"unserializable risk inputs").hexdigest()
        losses = ()
        try:
            PortfolioConfig.model_validate(self.config.model_dump())
            LeverageConfig.model_validate(self._leverage.model_dump())
            CostModel.model_validate(self._costs.model_dump())
            state = PortfolioState.model_validate(
                state.model_dump() if isinstance(state, PortfolioState) else state
            )
            account_id = state.account_id
            losses = self._loss_reasons(state)
        except (AttributeError, TypeError, ValueError):
            state = None
        try:
            if losses:
                with self._journal.transaction() as connection:
                    engage(connection, losses[0], at=state.as_of, policy=self.policy_version)
            with self._journal.transaction() as connection:
                if self._experiment_switch is None and not verify_integrity(connection):
                    self._journal.fault = "risk_journal_integrity"
                    return rejected("risk_journal_integrity")
                if switch_status(connection)[0]:
                    decision = rejected("kill_switch_engaged", *losses)
                elif self._journal.fault:
                    decision = rejected("risk_journal_reconciliation_required")
                elif state is None or not at_valid:
                    decision = rejected("invalid_input_or_state")
                else:
                    try:
                        proposal = OrderProposal.model_validate(
                            proposal.model_dump() if isinstance(proposal, OrderProposal) else proposal
                        )
                        order_key = proposal.idempotency_key
                        fingerprint = sha256(repr(order_fingerprint(proposal)).encode()).hexdigest()
                        if effective_cost is not None:
                            effective_cost = AssetCosts.model_validate(effective_cost.model_dump())
                    except (AttributeError, TypeError, ValueError):
                        decision = rejected("invalid_input_or_state")
                    else:
                        reason = None if preview else snapshot_reason(connection, state, at)
                        if reason:
                            decision = rejected(reason)
                        elif execution_block:
                            check = self._check(
                                proposal,
                                state,
                                at,
                                connection,
                                fingerprint,
                                effective_cost=effective_cost,
                                preview=True,
                            )
                            reasons = check.reasons if check.status == "rejected" else ()
                            decision = rejected(execution_block, *reasons)
                        else:
                            decision = self._check(
                                proposal,
                                state,
                                at,
                                connection,
                                fingerprint,
                                effective_cost=effective_cost,
                                preview=preview,
                            )
                        decision = decision.model_copy(
                            update={
                                "requested_instrument": proposal.instrument,
                                "effective_instrument": proposal.instrument
                                if decision.status != "rejected"
                                else None,
                                "rule_provenance": BROKER_ASSUMPTION,
                            }
                        )
                if not preview:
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
                    append_decision(
                        connection,
                        audit_time,
                        inputs_hash,
                        order_key,
                        fingerprint,
                        decision,
                        account_id,
                        self.policy_version,
                    )
            return decision
        except (ArithmeticError, ValueError, TypeError, AttributeError):
            self._journal.fault = "risk_check_error"
            return rejected("risk_check_error")
        except Exception:
            self._journal.fault = losses[0] if losses else "risk_journal_unavailable"
            return rejected("risk_journal_unavailable")
