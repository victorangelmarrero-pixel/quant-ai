"""Causal bracket policies and a train-only walk-forward comparison."""

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from quant_ai.backtest import HISTORICAL, NO_CLAIM, SURVIVORSHIP
from quant_ai.backtest.costs import AssetCosts
from quant_ai.data.calendar import bar_end_times


@dataclass(frozen=True)
class Levels:
    stop: float
    target: float


@dataclass(frozen=True)
class ExitBar:
    close: float
    high: float
    low: float
    atr: float


@dataclass(frozen=True)
class ExitPosition:
    direction: int
    raw_entry: float
    shares: float
    bars_held: int
    initial: Levels
    current: Levels
    cost: AssetCosts
    accrued_carry: float = 0


class ExitPolicy(Protocol):
    def initial(self, signal: ExitBar, direction: int, fixed: Levels) -> Levels: ...
    def update(self, bar: ExitBar, position: ExitPosition) -> Levels: ...


@dataclass(frozen=True)
class FixedExit:
    def initial(self, signal, direction, fixed):
        return fixed

    def update(self, bar, position):
        return position.current


@dataclass(frozen=True)
class ATRBracket(FixedExit):
    stop_atr: float = 2.0
    reward_multiple: float = 2.0

    def initial(self, signal, direction, fixed):
        distance = self.stop_atr * signal.atr
        return Levels(
            signal.close - direction * distance,
            signal.close + direction * distance * self.reward_multiple,
        )


def _tighten(position, close, stop):
    direction = position.direction
    if direction * (stop - position.current.stop) > 0 and direction * (close - stop) > 0:
        return Levels(stop, position.current.target)
    return position.current


@dataclass(frozen=True)
class TrailingATR(FixedExit):
    multiple: float = 2.0

    def update(self, bar, position):
        direction = position.direction
        favorable = bar.high if direction > 0 else bar.low
        return _tighten(position, bar.close, favorable - direction * self.multiple * bar.atr)


@dataclass(frozen=True)
class BreakEven(FixedExit):
    trigger_r: float = 1.0

    def update(self, bar, position):
        raw, direction = position.raw_entry, position.direction
        favorable = bar.high if direction > 0 else bar.low
        if direction * (favorable - raw) < self.trigger_r * abs(raw - position.initial.stop):
            return position.current
        # Gross price P&L equals the same two-sided friction the fill model charges.
        cost = position.cost
        fee_rate = cost.fee_bps / 10_000
        entry_rate = cost.crossing + fee_rate * (1 + direction * cost.crossing)
        exit_rate = cost.crossing + fee_rate * (1 - direction * cost.crossing)
        stop = (
            raw * (direction + entry_rate)
            + (2 * cost.commission_usd + position.accrued_carry) / position.shares
        ) / (direction - exit_rate)
        return _tighten(position, bar.close, stop)


@dataclass(frozen=True)
class TimeDecay(FixedExit):
    decay_bars: int = 12

    def update(self, bar, position):
        remaining = max(0.25, 1 - position.bars_held / self.decay_bars)
        raw = position.raw_entry
        stop = raw + remaining * (position.initial.stop - raw)
        target = raw + remaining * (position.initial.target - raw)
        stop = _tighten(position, bar.close, stop).stop
        direction = position.direction
        if direction * (target - bar.close) <= 0 or direction * (position.current.target - target) < 0:
            target = position.current.target
        return Levels(stop, target)


GRID = (
    ("fixed", FixedExit()),
    ("atr_bracket", ATRBracket()),
    ("trailing_atr", TrailingATR()),
    ("break_even", BreakEven()),
    ("time_decay", TimeDecay()),
)


def compare_exits(
    markets,
    strategy,
    *,
    as_of=None,
    label=HISTORICAL,
    train_bars=150,
    test_bars=60,
    max_holding_bars=24,
    min_trades=30,
    **options,
):
    from quant_ai.backtest.engine import run_backtest
    from quant_ai.backtest.metrics import summarize
    from quant_ai.backtest.validation import walk_forward_windows

    root_risk = options.get("risk_engine")
    if root_risk is not None:
        options["risk_engine"] = root_risk.fork_experiment()
    ends = {m.symbol: bar_end_times(m.snapshot(as_of).bars, m.asset_class, m.timeframe) for m in markets}
    times = sorted({time for series in ends.values() for time in series})

    def evaluate(policy, window, feature_cache):
        start, end = times[window.start], times[window.stop - 1]
        deadlines = {}
        for symbol, clock in ends.items():
            index = int(clock.searchsorted(end, side="right")) - max_holding_bars - 1
            deadlines[symbol] = max(start, clock.iloc[index]) if index >= 0 else start
        result = run_backtest(
            markets,
            strategy,
            as_of=end,
            trade_start=start,
            entry_cutoffs=deadlines,
            exit_policy=policy,
            _feature_cache=feature_cache,
            max_holding_bars=max_holding_bars,
            label=label,
            **options,
        )
        summary = summarize(result, min_trades=min_trades)
        return {
            "start": start,
            "end": end,
            **{
                key: summary[key]
                for key in (
                    "trade_count",
                    "insufficient_sample",
                    "net_profit_usd",
                    "net_return",
                    "max_drawdown",
                )
            },
        }

    windows = []
    if times:
        for train, test in walk_forward_windows(len(times), train_bars, test_bars, max_holding_bars):
            train_features, test_features = {}, {}
            scores = {name: evaluate(policy, train, train_features) for name, policy in GRID}
            eligible = [
                name
                for name, score in scores.items()
                if not score["insufficient_sample"] and np.isfinite(score["net_return"])
            ]
            selected = max(
                eligible,
                key=lambda name: scores[name]["net_return"] / max(0.01, scores[name]["max_drawdown"]),
                default="fixed",
            )
            fixed = evaluate(GRID[0][1], test, test_features)
            windows.append(
                {
                    "train": scores,
                    "selected": selected,
                    "selection_underpowered": not eligible,
                    "test_fixed": fixed,
                    "test_selected": fixed
                    if selected == "fixed"
                    else evaluate(dict(GRID)[selected], test, test_features),
                }
            )
    return {
        "label": label,
        "study": "HYPOTHETICAL adaptive exit research",
        "claim": NO_CLAIM,
        "survivorship_bias": SURVIVORSHIP if label == HISTORICAL else "synthetic data",
        "status": "walk-forward comparison" if windows else "insufficient sample",
        "grid": [name for name, _ in GRID],
        "gap_bars": max_holding_bars,
        "min_trades": min_trades,
        "windows": windows,
    } | ({"assumptions": root_risk.assumptions()} if root_risk is not None else {})
