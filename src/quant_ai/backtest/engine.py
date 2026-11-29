"""Portfolio simulation. Timestamp batches process closes before simultaneous opens."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime
from math import floor, isfinite, prod
from numbers import Integral

import pandas as pd

from quant_ai.anomaly.base import QualityGate, SeriesContext
from quant_ai.anomaly.detectors import RegimeTransition
from quant_ai.backtest import HISTORICAL, HYPOTHETICAL, NO_CLAIM, SURVIVORSHIP, SYNTHETIC
from quant_ai.backtest.costs import CostModel
from quant_ai.backtest.leverage_math import SimulationTerms, carrying_liquidation
from quant_ai.config import CapitalConfig
from quant_ai.data.calendar import NY, bar_end_times, completed_bars, expected_bar_starts
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.data.validation import utc_timestamps, validate_ohlcv
from quant_ai.strategies import Strategy

SPLIT_ADJUSTED = "split-adjusted-as-fetched-v1"
RAW = "raw-v1"


@dataclass
class MarketSeries:
    symbol: str
    asset_class: AssetClass
    timeframe: Timeframe
    bars: pd.DataFrame
    daily_actions: pd.DataFrame | None = None
    price_basis: str = field(kw_only=True)
    split_vintage: tuple[tuple[datetime, float], ...] | None = field(default=None, kw_only=True)

    def splits(self):
        if self.price_basis not in {SPLIT_ADJUSTED, RAW}:
            raise ValueError("require a supported versioned price basis")
        if self.split_vintage is not None:
            return self.split_vintage
        daily = self.bars if self.timeframe is Timeframe.D1 else self.daily_actions
        if daily is None or "split_ratio" not in daily:
            return ()
        splits = daily.loc[daily["split_ratio"].notna(), ["ts", "split_ratio"]]
        return tuple(
            (at, float(ratio)) for at, ratio in splits.itertuples(index=False) if ratio > 0 and ratio != 1
        )

    def snapshot(self, as_of: datetime | None) -> "MarketSeries":
        bars = _visible(self.bars, self.asset_class, self.timeframe, as_of)
        daily = self.daily_actions
        if daily is not None:
            daily = _visible(daily, self.asset_class, Timeframe.D1, as_of)
        return replace(self, bars=bars, daily_actions=daily, split_vintage=self.splits())

    def execution_opens(self, as_of):
        bars = self.bars if as_of is None else self.bars.loc[self.bars["ts"] < as_of]
        opens = bars[["ts", "open"]].reset_index(drop=True)
        if len(opens):
            expected = expected_bar_starts(
                self.asset_class, self.timeframe, opens.ts.iloc[0], opens.ts.iloc[-1]
            )
            if (
                not opens.ts.is_monotonic_increasing
                or opens.ts.duplicated().any()
                or not opens.ts.isin(expected).all()
                or not opens.open.map(lambda price: isfinite(price) and price > 0).all()
            ):
                raise ValueError("invalid execution open")
        return opens


def validate_holding_bars(value):
    if isinstance(value, bool) or not isinstance(value, Integral) or value < 1:
        raise ValueError("holding bars must be a positive integer")


def _visible(bars, asset, timeframe, as_of):
    if "ts" not in bars or not utc_timestamps(bars["ts"]) or bars["ts"].isna().any():
        raise ValueError("bar starts must be non-null UTC timestamps")
    if as_of is not None:
        bars = completed_bars(bars[bars["ts"] < as_of], asset, timeframe, as_of)
    if not bars.empty:
        end = bar_end_times(bars, asset, timeframe).max()
        report = validate_ohlcv(bars, asset, timeframe, end)
        if report.errors:
            raise ValueError(f"invalid series: {sorted(issue.code for issue in report.errors)}")
    return bars.reset_index(drop=True)


@dataclass(frozen=True)
class Fill:
    symbol: str
    at: datetime
    side: str
    shares: float
    raw_price: float
    price: float
    fee: float
    reason: str
    phase: str

    @property
    def costs(self) -> float:
        return self.shares * abs(self.price - self.raw_price) + self.fee


@dataclass(frozen=True)
class Trade:
    symbol: str
    asset_class: AssetClass
    strategy: str
    timeframe: Timeframe
    regime: str
    entry_at: datetime
    exit_at: datetime
    holding_bars: int
    exit_reason: str
    gross_pnl: float
    costs: float
    net_pnl: float
    initial_risk: float
    gap_loss_beyond_stop: float = 0


@dataclass(frozen=True)
class Audit:
    at: datetime
    symbol: str
    action: str
    reason: str
    stop: float | None = None
    target: float | None = None
    amount: float | None = None


@dataclass(frozen=True)
class Ledger:
    at: datetime
    cash: float
    market_value: float
    equity: float
    gross_equity: float
    costs: float
    committed: float
    halted: bool
    exposed: bool = False
    receivables: float = 0


@dataclass
class BacktestResult:
    starting_capital: float
    timeframe: Timeframe
    asset_classes: tuple[AssetClass, ...]
    label: str
    span: dict
    survivorship_bias: str = SURVIVORSHIP
    claim: str = NO_CLAIM
    trades: list[Trade] = field(default_factory=list)
    fills: list[Fill] = field(default_factory=list)
    ledger: list[Ledger] = field(default_factory=list)
    audit: list[Audit] = field(default_factory=list)
    rejections: Counter = field(default_factory=Counter)
    dividends: float = 0
    halted: bool = False
    pending_orders: tuple[str, ...] = ()
    risk_marks: list[Ledger] = field(default_factory=list)
    benchmark_status: str | None = None
    expected_return_times: tuple[datetime, ...] = ()
    bar_coverage: float = 1.0


@dataclass(frozen=True)
class LeveragedTrade(Trade):
    collateral: float = 0
    funding: float = 0
    borrow: float = 0
    liquidation_fee: float = 0
    shortfall_beyond_collateral: float = 0
    direction: int = 1


@dataclass(frozen=True)
class LeveragedLedger(Ledger):
    collateral: float = 0
    borrowed_notional: float = 0
    marked_pnl: float = 0
    liabilities: float = 0
    funding: float = 0
    borrow: float = 0
    liquidation_fees: float = 0
    shortfall_writeoff: float = 0


@dataclass
class LeveragedResult(BacktestResult):
    simulation_label: str = HYPOTHETICAL
    instrument_type: str = ""
    multiplier: int = 1
    funding_bps_hypothetical: float = 0
    liquidation_count: int = 0
    shortfall_beyond_collateral: float = 0
    ruin: bool = False
    gap_stress: dict[int, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Entry:
    stop: float
    target: float
    prior_dollar_volume: float
    regime: str
    direction: int = 1


@dataclass
class Position:
    entry: Fill
    bracket: Entry
    initial_risk: float
    bars: int = 0
    dividends: float = 0
    trade_index: int | None = None
    collateral: float = 0
    debt: float = 0
    funding: float = 0
    borrow: float = 0
    financed_at: datetime | None = None


def _bracket_exit(bar, bracket, *, opening):
    direction = bracket.direction
    if opening:
        if direction * (bar.open - bracket.stop) <= 0:
            return bar.open, "stop_gap"
        if direction * (bar.open - bracket.target) >= 0:
            return bracket.target, "target_gap"
    else:
        adverse, favorable = (bar.low, bar.high) if direction > 0 else (bar.high, bar.low)
        if direction * (adverse - bracket.stop) <= 0:
            return bracket.stop, "stop"
        if direction * (favorable - bracket.target) >= 0:
            return bracket.target, "target"
    return None


def _stop_loss(raw, stop, shares, cost, direction=1):
    notional = raw * shares
    return shares * (raw - stop) * direction + notional * cost.round_trip_fraction(
        notional, direction, exit_ratio=stop / raw
    )


def _size(
    raw,
    bracket,
    cash,
    equity,
    capital,
    cost,
    position_usd,
    risk_pct,
    max_cost_to_reward,
    share_unit=1,
    terms=None,
):
    direction = bracket.direction
    multiplier = terms.notional_multiplier if terms else 1
    if risk_pct is not None and direction * (raw - bracket.stop) <= 0:
        return 0, "invalid_risk_distance"
    request = position_usd
    if risk_pct is not None:
        budget = equity * risk_pct / 100 - 2 * cost.commission_usd
        variable_loss = _stop_loss(raw, bracket.stop, 1, cost, direction) - 2 * cost.commission_usd
        request = max(0, budget) * raw / variable_loss
    cap = equity * capital.max_position_pct_of_equity / 100 * multiplier
    reserve = equity * capital.min_cash_reserve_pct / 100
    entry_dollars_per_notional = cost.buy_multiplier
    if terms and terms.margined:
        entry_dollars_per_notional = (
            1 / multiplier + cost.crossing + (1 + direction * cost.crossing) * cost.fee_bps / 10_000
        )
    cash_cap = max(0, (cash - reserve - 2 * cost.commission_usd) / entry_dollars_per_notional)
    liquid_cap = bracket.prior_dollar_volume * cost.participation_cap
    minimum = max(capital.min_order_usd, cost.min_order_usd)
    if terms:
        minimum = max(minimum, terms.rules.min_order_usd, multiplier * terms.rules.min_collateral_usd)
    intended = min(request * multiplier if risk_pct is None else request, cap, cash_cap)
    if intended < minimum:
        return 0, "reserve" if cash_cap < min(request, cap, minimum) else "min_order"
    if liquid_cap < intended and (cost.participation_policy == "reject" or liquid_cap < minimum):
        return 0, "participation"
    notional = min(intended, liquid_cap)
    shares = notional / raw
    if not capital.fractional_assumed:
        shares = floor(shares / share_unit) * share_unit
    if shares * raw < minimum - 1e-12:
        return 0, "min_order"
    reward = direction * (bracket.target / raw - 1)
    risk = direction * (1 - bracket.stop / raw)
    round_trip = cost.round_trip_fraction(shares * raw, direction, exit_ratio=bracket.target / raw)
    if max_cost_to_reward is not None and (
        round_trip >= max_cost_to_reward * reward
        or reward <= round_trip
        or risk <= cost.round_trip_fraction(shares * raw, direction, exit_ratio=bracket.stop / raw)
    ):
        return 0, "edge_consumed_by_costs"
    return float(shares), "participation_reduced" if liquid_cap < intended else "entry"


def run_backtest(
    series: list[MarketSeries],
    strategy: Strategy,
    *,
    capital: CapitalConfig | None = None,
    costs: CostModel | None = None,
    position_usd: float | None = None,
    risk_pct: float | None = None,
    max_holding_bars: int = 24,
    max_cost_to_reward: float | None = 0.25,
    as_of: datetime | None = None,
    trade_start: datetime | None = None,
    entry_cutoffs: dict[str, datetime] | None = None,
    label: str = SYNTHETIC,
    brackets_enabled: bool = True,
    _simulation: SimulationTerms | None = None,
) -> BacktestResult:
    """Use prior completed dollar volume for entry caps. Risk exits take priority over caps.

    Execution at a missing next expected open cannot be reconstructed: cancel the entry.
    Open positions and unfilled orders are reported at cutoff without artificial liquidation.
    Intrabar fills carry the bar-close timestamp because the precise fill time is unknown.
    """
    capital = capital or CapitalConfig()
    terms = _simulation
    costs = costs or CostModel()
    if not brackets_enabled and max_cost_to_reward is not None:
        raise ValueError("bracket-free benchmarks require no target-based edge filter")
    if brackets_enabled and max_cost_to_reward is None:
        raise ValueError("strategies with brackets require a target-based edge filter")
    if (
        not series
        or len({s.symbol for s in series}) != len(series)
        or len({s.timeframe for s in series}) != 1
    ):
        raise ValueError("require unique symbols on one timeframe")
    if label not in {SYNTHETIC, HISTORICAL}:
        raise ValueError("invalid provenance label")
    if capital.leverage_enabled or capital.allow_shorts:
        raise ValueError("leverage and short selling are unavailable")
    entry_cutoffs = entry_cutoffs or {}
    for cutoff in (as_of, trade_start, *entry_cutoffs.values()):
        if cutoff is not None and cutoff.utcoffset() is None:
            raise ValueError("cutoffs must be timezone-aware")
    validate_holding_bars(max_holding_bars)
    if position_usd is not None and risk_pct is not None:
        raise ValueError("choose one sizing method")
    if position_usd is None:
        position_usd = capital.position_sizes_usd[2 if len(capital.position_sizes_usd) > 2 else 0]
    for amount in (position_usd, risk_pct, max_cost_to_reward):
        if amount is not None and (not isfinite(amount) or amount <= 0):
            raise ValueError("sizing and cost-to-reward inputs must be finite and positive")
    if risk_pct is not None and risk_pct > 100:
        raise ValueError("risk_pct cannot exceed 100")
    markets = {s.symbol: s.snapshot(as_of) for s in sorted(series, key=lambda s: s.symbol)}
    result_class = LeveragedResult if terms else BacktestResult
    result = result_class(
        capital.starting_capital_usd,
        series[0].timeframe,
        tuple(sorted({s.asset_class for s in series})),
        label,
        {},
    )
    if terms:
        result.instrument_type = terms.rules.instrument_type
        result.multiplier = terms.multiplier
        result.funding_bps_hypothetical = (
            terms.rules.funding_bps if terms.rules.instrument_type == "perp" else 0
        )
    opens, closes, actions = defaultdict(list), defaultdict(list), defaultdict(list)
    entitlement_opens, payments = defaultdict(list), defaultdict(list)
    expected_returns = set()
    expected_count = observed_count = 0
    observed_opens = {s.symbol: s.execution_opens(as_of) for s in series}
    features, regimes, contiguous = {}, {}, {}
    asset_costs = {}
    active_assets = set()
    for symbol, s in markets.items():
        bars = s.bars
        ends = bar_end_times(bars, s.asset_class, s.timeframe)
        result.span[symbol] = {
            "bars": len(bars),
            "start": bars["ts"].iloc[0] if len(bars) else None,
            "end": ends.iloc[-1] if len(bars) else None,
        }
        asset_costs[symbol] = costs.for_asset(s.asset_class)
        if terms:
            asset_costs[symbol] = type(asset_costs[symbol]).model_validate(
                asset_costs[symbol].model_dump()
                | {"fee_bps": asset_costs[symbol].fee_bps + terms.rules.taker_fee_bps}
            )
        if s.asset_class is AssetClass.CRYPTO:
            asset_costs[symbol] = asset_costs[symbol].model_copy(
                update={
                    "min_order_usd": max(asset_costs[symbol].min_order_usd, capital.crypto_min_notional_usd)
                }
            )
        execution = observed_opens[symbol]
        if (
            s.price_basis == RAW
            and s.splits()
            and len(execution)
            and any(execution.ts.iloc[0] <= at <= execution.ts.iloc[-1] for at, _ in s.splits())
        ):
            raise ValueError(f"{symbol}: raw split series is unsupported")
        if len(execution):
            schedule = expected_bar_starts(
                s.asset_class, s.timeframe, execution.ts.iloc[0], execution.ts.iloc[-1]
            )
            contiguous[symbol] = pd.DatetimeIndex(execution.ts).isin(schedule)
            slots = schedule.get_indexer(execution.ts)
            contiguous[symbol][1:] = slots[1:] - slots[:-1] == 1
            for index, bar in enumerate(execution.itertuples(index=False)):
                opens[bar.ts].append((symbol, index, bar))
        if bars.empty:
            continue
        clock = bar_end_times(pd.DataFrame({"ts": schedule}), s.asset_class, s.timeframe)
        due = [
            t for t in clock if (trade_start is None or t >= trade_start) and (as_of is None or t <= as_of)
        ]
        expected_returns.update(due)
        expected_count += len(due)
        observed_count += len(ends[ends >= trade_start]) if trade_start is not None else len(ends)
        if trade_start is None or ends.iloc[-1] >= trade_start:
            active_assets.add(s.asset_class)
        bars.attrs["backtest_symbol"] = symbol
        features[symbol] = strategy.compute(bars)
        ctx = SeriesContext(symbol, s.timeframe, s.asset_class, bars, QualityGate(ok=True, quality=1))
        regimes[symbol] = RegimeTransition().regimes(ctx).to_numpy()
        for index, (bar, end) in enumerate(zip(bars.itertuples(index=False), ends, strict=True)):
            closes[end].append((symbol, index, bar))
    if active_assets:
        result.asset_classes = tuple(sorted(active_assets))
    result.expected_return_times = tuple(sorted(expected_returns))
    if expected_count:
        result.bar_coverage = observed_count / expected_count
    horizon = as_of if as_of is not None else max(closes, default=None)
    for symbol, s in markets.items():
        if s.asset_class.is_us_session and horizon is not None:
            daily = s.bars if s.timeframe is Timeframe.D1 else s.daily_actions
            if daily is not None:
                daily_ends = bar_end_times(daily, s.asset_class, Timeframe.D1)
                for bar, end in zip(daily.itertuples(index=False), daily_ends, strict=True):
                    if (
                        end <= horizon
                        and pd.notna(bar.dividend)
                        and isfinite(bar.dividend)
                        and bar.dividend > 0
                    ):
                        entitlement_opens[bar.ts].append((symbol, end))
                        payable = getattr(bar, "dividend_pay_at", None)
                        if pd.notna(payable):
                            payable = pd.Timestamp(payable)
                            if payable.utcoffset() is None:
                                raise ValueError("dividend payable timestamp must be timezone-aware")
                            payable = max(end, payable)
                            if payable <= horizon:
                                payments[payable].append((symbol, end))
                        actions[end].append((symbol, float(bar.dividend)))

    cash = peak = capital.starting_capital_usd
    total_costs = total_funding = total_borrow = liquidation_fees = writeoff = 0.0
    realized_price_pnl = 0.0
    receivables = {}
    positions: dict[str, Position] = {}
    entries: dict[str, Entry] = {}
    exits: dict[str, str] = {}
    marks: dict[str, float] = {}
    mark_times: dict[str, datetime] = {}
    entitlements: dict[tuple[str, datetime], Position] = {}
    day_trades: Counter = Counter()

    def reject(symbol, at, reason):
        result.rejections[reason] += 1
        result.audit.append(Audit(at, symbol, "reject", reason))

    def quote(symbol, at, side, shares, raw, reason, *, liquidation_fee=0):
        cost = asset_costs[symbol]
        price = cost.price(raw, 1 if side == "buy" else -1)
        phase = "close" if reason in {"stop", "target", "liquidation"} else "open"
        return Fill(
            symbol, at, side, shares, raw, price, cost.fee(shares * price) + liquidation_fee, reason, phase
        )

    def book(executed):
        nonlocal total_costs
        total_costs += executed.costs
        result.fills.append(executed)
        result.audit.append(
            Audit(executed.at, executed.symbol, "fill", executed.reason, amount=executed.shares)
        )

    def sell(symbol, at, raw, reason):
        nonlocal cash, liquidation_fees, writeoff, realized_price_pnl
        pos = positions.pop(symbol)
        exits.pop(symbol, None)
        entry = pos.entry
        direction = pos.bracket.direction
        liquidating = reason in {"liquidation", "liquidation_gap", "liquidation_funding"}
        penalty = entry.shares * raw * terms.rules.liquidation_fee_bps / 10_000 if liquidating else 0
        executed = quote(
            symbol, at, "sell" if direction > 0 else "buy", entry.shares, raw, reason, liquidation_fee=penalty
        )
        book(executed)
        trading_costs = entry.costs + executed.costs
        gross_price = entry.shares * (raw - entry.raw_price) * direction
        realized_price_pnl += gross_price
        gross = gross_price + pos.dividends
        net = gross - trading_costs - pos.funding - pos.borrow
        shortfall = 0
        if terms and terms.margined:
            proceeds = pos.collateral + gross_price - executed.costs - pos.funding - pos.borrow
            shortfall = max(0, -(proceeds - entry.costs))
            cash += proceeds
            if shortfall:
                result.shortfall_beyond_collateral += shortfall
                result.ruin = result.halted = True
            if liquidating:
                result.liquidation_count += 1
                liquidation_fees += penalty
            if cash < 0:
                writeoff -= cash
                cash = 0.0
        else:
            cash += executed.shares * executed.price - executed.fee
        s = markets[symbol]
        pos.trade_index = len(result.trades)
        gap = (
            max(0, trading_costs + pos.borrow + pos.funding - gross_price - pos.initial_risk)
            if reason in {"stop_gap", "liquidation_gap"}
            else 0
        )
        base = (
            symbol,
            s.asset_class,
            strategy.name,
            s.timeframe,
            pos.bracket.regime,
            entry.at,
            at,
            pos.bars,
            reason,
            gross,
            trading_costs,
            net,
            pos.initial_risk,
            gap,
        )
        trade = (
            LeveragedTrade(*base, pos.collateral, pos.funding, pos.borrow, penalty, shortfall, direction)
            if terms
            else Trade(*base)
        )
        result.trades.append(trade)

    def account():
        owed = sum(receivables.values())
        if terms and terms.margined:
            collateral = sum(p.collateral for p in positions.values())
            pnl = sum(
                p.entry.shares * (marks[symbol] - p.entry.raw_price) * p.bracket.direction
                for symbol, p in positions.items()
            )
            carrying = [p.funding + p.borrow for p in positions.values()]
            liabilities = sum(max(0, charge) for charge in carrying)
            owed += sum(max(0, -charge) for charge in carrying)
            return collateral + pnl - liabilities, owed, collateral, pnl, liabilities
        value = sum(p.entry.shares * marks[symbol] for symbol, p in positions.items())
        collateral = commitment() if terms else 0
        return value, owed, collateral, value - collateral if terms else 0, 0

    def commitment():
        return sum(p.collateral if terms else p.entry.shares * p.entry.price for p in positions.values())

    def finance(at, *, funding_due):
        nonlocal total_funding, total_borrow
        for symbol, pos in positions.items():
            if terms.rules.instrument_type == "margin":
                seconds = (at - pos.financed_at).total_seconds()
                charge = pos.debt * terms.rules.borrow_rate_annual * seconds / (365 * 86400)
                pos.borrow += charge
                total_borrow += charge
                pos.financed_at = at
                if charge:
                    result.audit.append(Audit(at, symbol, "finance", "borrow", amount=charge))
            elif funding_due:
                mark = marks.get(symbol)
                if (
                    mark is None
                    or not isfinite(mark)
                    or (at - mark_times[symbol]).total_seconds() > markets[symbol].timeframe.seconds
                ):
                    raise ValueError("missing effective funding mark")
                charge = pos.bracket.direction * pos.entry.shares * mark * terms.rules.funding_bps / 10_000
                pos.funding += charge
                total_funding += charge
                result.audit.append(Audit(at, symbol, "finance", "hypothetical_funding", amount=charge))

    def liquidation(symbol, mark, *, opening):
        pos = positions[symbol]
        if terms and terms.margined:
            boundary = carrying_liquidation(pos, asset_costs[symbol], terms)
            if pos.bracket.direction * (mark - boundary) <= 0:
                return (mark, "liquidation_gap") if opening else (boundary, "liquidation")
        return None

    def check_halt(equity):
        nonlocal peak
        peak = max(peak, equity)
        if equity <= peak * (1 - capital.drawdown_halt_pct / 100):
            result.halted = True

    def record(at, *, committed=None, risk=False):
        market_value, owed, collateral, pnl, liabilities = account()
        equity = cash + market_value + owed
        check_halt(equity)
        if committed is None:
            committed = commitment()
        if terms and equity <= result.starting_capital * terms.config.ruin_floor:
            result.ruin = True
        gross = equity + total_costs
        if terms:
            gross = result.starting_capital + realized_price_pnl + pnl + result.dividends
        args = (
            at,
            cash,
            market_value,
            equity,
            gross,
            total_costs,
            committed,
            result.halted,
            bool(committed),
            owed,
        )
        if terms:
            row = LeveragedLedger(
                *args,
                collateral,
                sum(p.debt for p in positions.values()),
                pnl,
                liabilities,
                total_funding,
                total_borrow,
                liquidation_fees,
                writeoff,
            )
        else:
            row = Ledger(*args)
        actual_committed = commitment()
        result.risk_marks.append(replace(row, committed=actual_committed, exposed=bool(actual_committed)))
        if not risk:
            result.ledger.append(row)

    def update_gap_stress(symbol):
        pos = positions[symbol]
        mark = marks[symbol]
        cost = asset_costs[symbol]
        for shock in (5, 10, 20):
            stressed = mark * (1 - pos.bracket.direction * shock / 100)
            direction = pos.bracket.direction
            trading_cost = (
                pos.entry.shares
                * pos.entry.raw_price
                * cost.round_trip_fraction(
                    pos.entry.shares * pos.entry.raw_price, direction, stressed / pos.entry.raw_price
                )
            )
            if liquidation(symbol, stressed, opening=True):
                trading_cost += pos.entry.shares * stressed * terms.rules.liquidation_fee_bps / 10_000
            loss = pos.entry.shares * direction * (pos.entry.raw_price - stressed) + trading_cost
            loss += pos.funding + pos.borrow - pos.dividends
            result.gap_stress[shock] = max(result.gap_stress.get(shock, 0), loss)

    funding_times = set()
    if terms and terms.rules.instrument_type == "perp" and opens and horizon is not None:
        interval = f"{terms.rules.funding_interval_hours}h"
        start = max(min(opens), trade_start) if trade_start is not None else min(opens)
        funding_times = set(pd.date_range(start.ceil(interval), horizon, freq=interval))
    for at in sorted(
        opens.keys()
        | closes.keys()
        | actions.keys()
        | entitlement_opens.keys()
        | payments.keys()
        | funding_times
    ):
        closing = closes.get(at, ())
        opening = opens.get(at, ())
        active = trade_start is None or at >= trade_start
        for symbol, dividend in actions.get(at, ()):
            position = entitlements.pop((symbol, at), None)
            if position is None:
                continue
            credit = dividend * position.entry.shares * position.bracket.direction
            receivables[symbol, at] = credit
            result.dividends += credit
            position.dividends += credit
            if position.trade_index is not None:
                trade = result.trades[position.trade_index]
                result.trades[position.trade_index] = replace(
                    trade, gross_pnl=trade.gross_pnl + credit, net_pnl=trade.net_pnl + credit
                )
            result.audit.append(Audit(at, symbol, "dividend_receivable", "ex_date", amount=credit))
        for key in payments.get(at, ()):
            if key in receivables:
                credit = receivables.pop(key)
                cash += credit
                result.audit.append(Audit(at, key[0], "dividend", "payable", amount=credit))
        period_committed = commitment()
        if terms and positions:
            finance(at, funding_due=False)
        liquidated = set()
        forced = {}
        if active and any(symbol in positions for symbol, _, _ in closing):
            for symbol, _, bar in closing:
                if symbol not in positions:
                    continue
                bracket = positions[symbol].bracket
                adverse = bar.low if bracket.direction > 0 else bar.high
                forced[symbol] = liquidation(symbol, adverse, opening=False)
                stop = bracket.stop
                if forced[symbol]:
                    marks[symbol] = forced[symbol][0]
                elif brackets_enabled:
                    marks[symbol] = max(adverse, stop) if bracket.direction > 0 else min(adverse, stop)
                else:
                    marks[symbol] = adverse
                if terms:
                    update_gap_stress(symbol)
            record(at, risk=True)
        for symbol, _, bar in closing:
            marks[symbol] = bar.close
            mark_times[symbol] = at
            if symbol in positions:
                pos = positions[symbol]
                pos.bars += 1
                bracket_exit = forced.get(symbol)
                if bracket_exit:
                    liquidated.add(symbol)
                elif brackets_enabled:
                    bracket_exit = _bracket_exit(bar, pos.bracket, opening=False)
                if bracket_exit:
                    sell(symbol, at, *bracket_exit)
                    if active:
                        record(at, risk=True)
        if at in funding_times and positions:
            # Funding uses the mark before the next-open phase, even when opens share this timestamp.
            finance(at, funding_due=True)
            for symbol in list(positions):
                if forced_exit := liquidation(symbol, marks[symbol], opening=True):
                    forced_price, _ = forced_exit
                    sell(symbol, at, forced_price, "liquidation_funding")
                    liquidated.add(symbol)
                    record(at, risk=True)
        if active and closing:
            record(at, committed=period_committed)
        elif active and (actions.get(at) or payments.get(at) or at in funding_times):
            record(at, risk=True)
        for symbol, i, bar in closing:
            if not active:
                continue
            row = features[symbol].iloc[i]
            if symbol in positions:
                close_exit = (
                    row["exit_long"] if positions[symbol].bracket.direction > 0 else row["exit_short"]
                )
                if close_exit or positions[symbol].bars >= max_holding_bars:
                    reason = "strategy_exit" if close_exit else "time_exit"
                    exits[symbol] = reason
                    result.audit.append(Audit(at, symbol, "order", reason))
            entry_cutoff = entry_cutoffs.get(symbol)
            if i + 1 < strategy.warmup_bars or (entry_cutoff is not None and at >= entry_cutoff):
                continue
            required = ("close", "atr", *strategy.entry_indicators)
            if not all(isfinite(row[name]) for name in required) or row.get("insufficient", False):
                continue
            allow_short = bool(terms and terms.shorts)
            if row["short_entry"] and not allow_short:
                reject(symbol, at, "short_not_supported")
            if (
                symbol in positions
                or symbol in liquidated
                or not (row["long_entry"] or (allow_short and row["short_entry"]))
            ):
                continue
            direction = 1 if row["long_entry"] else -1
            stop = bar.close - direction * row["stop_dist"]
            target = bar.close + direction * row["tp_dist"]
            if not (
                isfinite(stop)
                and isfinite(target)
                and 0 < min(stop, target) < bar.close < max(stop, target)
                and direction * (bar.close - stop) > 0
            ):
                reject(symbol, at, "invalid_bracket")
                continue
            entries[symbol] = Entry(stop, target, bar.close * bar.volume, str(regimes[symbol][i]), direction)
            result.audit.append(Audit(at, symbol, "order", "entry", stop, target))

        for symbol, end in entitlement_opens.get(at, ()):
            if symbol in positions:
                entitlements[symbol, end] = positions[symbol]

        for symbol, _, bar in opening:
            marks[symbol] = bar.open
            mark_times[symbol] = at
        if terms and terms.margined:
            for symbol, _, bar in opening:
                if symbol in positions and (forced_exit := liquidation(symbol, bar.open, opening=True)):
                    update_gap_stress(symbol)
                    sell(symbol, at, *forced_exit)
                    entries.pop(symbol, None)
        if active and opening:
            record(at, risk=True)
        for symbol, _, bar in opening:
            if symbol in positions:
                bracket_exit = (
                    _bracket_exit(bar, positions[symbol].bracket, opening=True) if brackets_enabled else None
                )
                if bracket_exit or symbol in exits:
                    sell(symbol, at, *(bracket_exit or (bar.open, exits[symbol])))
                    record(at, risk=True)
        for symbol, i, bar in opening:
            bracket = entries.pop(symbol, None)
            if bracket is None:
                continue
            day = at.tz_convert(NY).date()
            if not contiguous[symbol][i]:
                reject(symbol, at, "missing_next_bar")
            elif brackets_enabled and not min(bracket.stop, bracket.target) < bar.open < max(
                bracket.stop, bracket.target
            ):
                reject(symbol, at, "gap_invalidated")
            elif result.halted:
                reject(symbol, at, "drawdown_halt")
            elif len(positions) >= capital.max_open_positions:
                reject(symbol, at, "max_open_positions")
            elif day_trades[day] >= capital.max_trades_per_day:
                reject(symbol, at, "max_trades_per_day")
            else:
                cost = asset_costs[symbol]
                encumbered = sum(asset_costs[s].commission_usd for s in positions)
                market_value, owed, *_ = account()
                shares, reason = _size(
                    bar.open,
                    bracket,
                    cash - encumbered,
                    cash + market_value + owed,
                    capital,
                    cost,
                    position_usd,
                    risk_pct,
                    max_cost_to_reward,
                    prod(ratio for split_at, ratio in markets[symbol].splits() if split_at > at)
                    if markets[symbol].price_basis == SPLIT_ADJUSTED
                    else 1,
                    terms,
                )
                if not shares:
                    reject(symbol, at, reason)
                    continue
                side = "buy" if bracket.direction > 0 else "sell"
                pos = Position(
                    quote(symbol, at, side, shares, bar.open, reason),
                    bracket,
                    _stop_loss(bar.open, bracket.stop, shares, cost, bracket.direction),
                    financed_at=at,
                )
                if terms:
                    pos.collateral = shares * bar.open / terms.notional_multiplier
                    if terms.margined:
                        pos.debt = shares * bar.open - pos.collateral
                        boundary = carrying_liquidation(pos, cost, terms)
                        entry_price = pos.entry.price
                        stop_price = cost.price(bracket.stop, -bracket.direction)
                        boundary_price = cost.price(boundary, -bracket.direction)
                        if bracket.direction * (entry_price - stop_price) > (
                            terms.config.stop_to_liquidation_buffer
                            * bracket.direction
                            * (entry_price - boundary_price)
                        ):
                            reject(symbol, at, "stop_beyond_liquidation_buffer")
                            continue
                executed = pos.entry
                book(executed)
                cash -= (
                    pos.collateral + executed.costs
                    if terms and terms.margined
                    else shares * executed.price + executed.fee
                )
                if cash < 0:
                    if cash < -1e-10:
                        raise ArithmeticError("entry exceeded available cash")
                    cash = 0.0
                positions[symbol] = pos
                if terms:
                    update_gap_stress(symbol)
                day_trades[day] += 1
                record(at, risk=True)
    result.pending_orders = tuple(sorted(entries.keys() | exits.keys()))
    return result
