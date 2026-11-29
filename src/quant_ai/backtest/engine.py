"""Portfolio simulation. Timestamp batches process closes before simultaneous opens."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from math import floor, isfinite

import pandas as pd

from quant_ai.anomaly.base import QualityGate, SeriesContext
from quant_ai.anomaly.detectors import RegimeTransition
from quant_ai.backtest import HISTORICAL, NO_CLAIM, SURVIVORSHIP, SYNTHETIC
from quant_ai.backtest.costs import CostModel
from quant_ai.config import CapitalConfig
from quant_ai.data.calendar import NY, bar_end_times, completed_bars
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.data.validation import utc_timestamps, validate_ohlcv
from quant_ai.strategies import Strategy


@dataclass
class MarketSeries:
    symbol: str
    asset_class: AssetClass
    timeframe: Timeframe
    bars: pd.DataFrame
    daily_actions: pd.DataFrame | None = None

    def snapshot(self, as_of: datetime | None) -> "MarketSeries":
        bars = _visible(self.bars, self.asset_class, self.timeframe, as_of)
        daily = self.daily_actions
        if daily is not None:
            daily = _visible(daily, self.asset_class, Timeframe.D1, as_of)
        return MarketSeries(self.symbol, self.asset_class, self.timeframe, bars, daily)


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


@dataclass(frozen=True)
class Entry:
    stop: float
    target: float
    prior_dollar_volume: float
    regime: str


@dataclass
class Position:
    entry: Fill
    bracket: Entry
    initial_risk: float
    bars: int = 0
    dividends: float = 0


def _bracket_exit(bar, bracket, *, opening):
    if opening:
        if bar.open <= bracket.stop:
            return bar.open, "stop_gap"
        if bar.open >= bracket.target:
            return bracket.target, "target_gap"
    else:
        if bar.low <= bracket.stop:
            return bracket.stop, "stop"
        if bar.high >= bracket.target:
            return bracket.target, "target"
    return None


def _size(raw, bracket, cash, equity, capital, cost, position_usd, risk_pct, max_cost_to_reward):
    if risk_pct is not None and raw <= bracket.stop:
        return 0, "invalid_risk_distance"
    request = position_usd if risk_pct is None else equity * risk_pct / 100 * raw / (raw - bracket.stop)
    cap = equity * capital.max_position_pct_of_equity / 100
    reserve = equity * capital.min_cash_reserve_pct / 100
    cash_cap = max(0, (cash - reserve - 2 * cost.commission_usd) / cost.buy_multiplier)
    liquid_cap = bracket.prior_dollar_volume * cost.participation_cap
    minimum = max(capital.min_order_usd, cost.min_order_usd)
    intended = min(request, cap, cash_cap)
    if intended < minimum:
        return 0, "reserve" if cash_cap < min(request, cap, minimum) else "min_order"
    if liquid_cap < intended and (cost.participation_policy == "reject" or liquid_cap < minimum):
        return 0, "participation"
    notional = min(intended, liquid_cap)
    shares = notional / raw
    if not capital.fractional_assumed:
        shares = floor(shares)
    if shares * raw < minimum - 1e-12:
        return 0, "min_order"
    reward = bracket.target / raw - 1
    risk = 1 - bracket.stop / raw
    round_trip = cost.round_trip_fraction(shares * raw)
    if max_cost_to_reward is not None and (
        round_trip >= max_cost_to_reward * reward
        or reward <= cost.round_trip_fraction(shares * raw, exit_ratio=bracket.target / raw)
        or risk <= cost.round_trip_fraction(shares * raw, exit_ratio=bracket.stop / raw)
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
) -> BacktestResult:
    """Use prior completed dollar volume for entry caps. Risk exits take priority over caps.

    Execution at a missing next expected open cannot be reconstructed: cancel the entry.
    Open positions and unfilled orders are reported at cutoff without artificial liquidation.
    Intrabar fills carry the bar-close timestamp because the precise fill time is unknown.
    """
    capital = capital or CapitalConfig()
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
    if max_holding_bars < 1 or (position_usd is not None and risk_pct is not None):
        raise ValueError("invalid holding period or sizing method")
    if position_usd is None:
        position_usd = capital.position_sizes_usd[2 if len(capital.position_sizes_usd) > 2 else 0]
    for amount in (position_usd, risk_pct, max_cost_to_reward):
        if amount is not None and (not isfinite(amount) or amount <= 0):
            raise ValueError("sizing and cost-to-reward inputs must be finite and positive")
    if risk_pct is not None and risk_pct > 100:
        raise ValueError("risk_pct cannot exceed 100")
    markets = {s.symbol: s.snapshot(as_of) for s in sorted(series, key=lambda s: s.symbol)}
    result = BacktestResult(
        capital.starting_capital_usd,
        series[0].timeframe,
        tuple(sorted({s.asset_class for s in series})),
        label,
        {},
    )
    opens, closes, actions = defaultdict(list), defaultdict(list), defaultdict(list)
    entitlement_opens = defaultdict(list)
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
        if s.asset_class is AssetClass.CRYPTO:
            asset_costs[symbol] = asset_costs[symbol].model_copy(
                update={
                    "min_order_usd": max(asset_costs[symbol].min_order_usd, capital.crypto_min_notional_usd)
                }
            )
        if bars.empty:
            continue
        if trade_start is None or ends.iloc[-1] >= trade_start:
            active_assets.add(s.asset_class)
        features[symbol] = strategy.compute(bars)
        ctx = SeriesContext(symbol, s.timeframe, s.asset_class, bars, QualityGate(ok=True, quality=1))
        contiguous[symbol] = ctx.bars["contiguous"].to_numpy()
        regimes[symbol] = RegimeTransition().regimes(ctx).to_numpy()
        for index, (bar, end) in enumerate(zip(bars.itertuples(index=False), ends, strict=True)):
            opens[bar.ts].append((symbol, index, bar))
            closes[end].append((symbol, index, bar))
    if active_assets:
        result.asset_classes = tuple(sorted(active_assets))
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
                        actions[end].append((symbol, float(bar.dividend)))

    cash = peak = capital.starting_capital_usd
    total_costs = 0.0
    positions: dict[str, Position] = {}
    entries: dict[str, Entry] = {}
    exits: dict[str, str] = {}
    marks: dict[str, float] = {}
    entitlements: dict[tuple[str, datetime], Position] = {}
    day_trades: Counter = Counter()

    def reject(symbol, at, reason):
        result.rejections[reason] += 1
        result.audit.append(Audit(at, symbol, "reject", reason))

    def fill(symbol, at, side, shares, raw, reason):
        nonlocal total_costs
        cost = asset_costs[symbol]
        price = cost.price(raw, 1 if side == "buy" else -1)
        phase = "close" if reason in {"stop", "target"} else "open"
        executed = Fill(symbol, at, side, shares, raw, price, cost.fee(shares * price), reason, phase)
        total_costs += executed.costs
        result.fills.append(executed)
        result.audit.append(Audit(at, symbol, "fill", reason, amount=shares))
        return executed

    def sell(symbol, at, raw, reason):
        nonlocal cash
        pos = positions.pop(symbol)
        exits.pop(symbol, None)
        entry = pos.entry
        executed = fill(symbol, at, "sell", entry.shares, raw, reason)
        cash += executed.shares * executed.price - executed.fee
        trading_costs = entry.costs + executed.costs
        gross = entry.shares * (raw - entry.raw_price) + pos.dividends
        s = markets[symbol]
        result.trades.append(
            Trade(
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
                gross - trading_costs,
                pos.initial_risk,
            )
        )

    def value():
        return sum(p.entry.shares * marks[symbol] for symbol, p in positions.items())

    def check_halt(equity):
        nonlocal peak
        peak = max(peak, equity)
        if equity <= peak * (1 - capital.drawdown_halt_pct / 100):
            result.halted = True

    for at in sorted(opens.keys() | closes.keys() | actions.keys() | entitlement_opens.keys()):
        closing = closes.get(at, ())
        opening = opens.get(at, ())
        paid_dividend = False
        for symbol, dividend in actions.get(at, ()):
            position = entitlements.pop((symbol, at), None)
            if position is None:
                continue
            credit = dividend * position.entry.shares
            cash += credit
            result.dividends += credit
            paid_dividend = True
            position.dividends += credit
            reason = "ex_date" if positions.get(symbol) is position else "ex_date_after_exit"
            result.audit.append(Audit(at, symbol, "dividend", reason, amount=credit))
        period_committed = sum(p.entry.shares * p.entry.price for p in positions.values())
        for symbol, _, bar in closing:
            marks[symbol] = bar.close
            if symbol in positions:
                pos = positions[symbol]
                pos.bars += 1
                bracket_exit = _bracket_exit(bar, pos.bracket, opening=False) if brackets_enabled else None
                if bracket_exit:
                    sell(symbol, at, *bracket_exit)
        active = trade_start is None or at >= trade_start
        if active and (closing or paid_dividend):
            market_value = value()
            equity = cash + market_value
            check_halt(equity)
            result.ledger.append(
                Ledger(
                    at,
                    cash,
                    market_value,
                    equity,
                    equity + total_costs,
                    total_costs,
                    period_committed,
                    result.halted,
                    bool(period_committed),
                )
            )
        for symbol, i, bar in closing:
            if not active:
                continue
            row = features[symbol].iloc[i]
            if symbol in positions:
                if row["exit_long"] or positions[symbol].bars >= max_holding_bars:
                    reason = "strategy_exit" if row["exit_long"] else "time_exit"
                    exits[symbol] = reason
                    result.audit.append(Audit(at, symbol, "order", reason))
            entry_cutoff = entry_cutoffs.get(symbol)
            if i + 1 < strategy.warmup_bars or (entry_cutoff is not None and at >= entry_cutoff):
                continue
            required = ("close", "atr", *strategy.entry_indicators)
            if not all(isfinite(row[name]) for name in required) or row.get("insufficient", False):
                continue
            if row["short_entry"]:
                reject(symbol, at, "short_not_supported")
            if symbol in positions or not row["long_entry"]:
                continue
            stop, target = bar.close - row["stop_dist"], bar.close + row["tp_dist"]
            if not (isfinite(stop) and isfinite(target) and 0 < stop < bar.close < target):
                reject(symbol, at, "invalid_bracket")
                continue
            entries[symbol] = Entry(stop, target, bar.close * bar.volume, str(regimes[symbol][i]))
            result.audit.append(Audit(at, symbol, "order", "entry", stop, target))

        for symbol, end in entitlement_opens.get(at, ()):
            if symbol in positions:
                entitlements[symbol, end] = positions[symbol]

        for symbol, _, bar in opening:
            if symbol in positions:
                bracket_exit = (
                    _bracket_exit(bar, positions[symbol].bracket, opening=True) if brackets_enabled else None
                )
                if bracket_exit:
                    sell(symbol, at, *bracket_exit)
                elif symbol in exits:
                    sell(symbol, at, bar.open, exits[symbol])
            marks[symbol] = bar.open
        # Open marks can halt entries. Running high-water marks use completed closes only.
        if active and opening and cash + value() <= peak * (1 - capital.drawdown_halt_pct / 100):
            result.halted = True
        for symbol, i, bar in opening:
            bracket = entries.pop(symbol, None)
            if bracket is None:
                continue
            day = at.tz_convert(NY).date()
            if not contiguous[symbol][i]:
                reject(symbol, at, "missing_next_bar")
            elif brackets_enabled and not bracket.stop < bar.open < bracket.target:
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
                shares, reason = _size(
                    bar.open,
                    bracket,
                    cash - encumbered,
                    cash + value(),
                    capital,
                    cost,
                    position_usd,
                    risk_pct,
                    max_cost_to_reward,
                )
                if not shares:
                    reject(symbol, at, reason)
                    continue
                executed = fill(symbol, at, "buy", shares, bar.open, reason)
                cash -= shares * executed.price + executed.fee
                if cash < 0:
                    if cash < -1e-10:
                        raise ArithmeticError("entry exceeded available cash")
                    cash = 0.0
                positions[symbol] = Position(executed, bracket, shares * (bar.open - bracket.stop))
                day_trades[day] += 1
    result.pending_orders = tuple(sorted(entries.keys() | exits.keys()))
    return result
