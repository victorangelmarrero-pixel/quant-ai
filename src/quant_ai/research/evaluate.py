"""Pre-registered, offline Yahoo equity and ETF evaluation."""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from functools import cached_property
from math import ceil
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from quant_ai.anomaly.base import QualityGate, SeriesContext, bar_context
from quant_ai.anomaly.detectors import RegimeTransition
from quant_ai.backtest import HISTORICAL, NO_CLAIM
from quant_ai.backtest.anomaly_validation import validate_anomalies
from quant_ai.backtest.costs import DEFAULT_COST_TO_REWARD, AssetCosts, CostModel
from quant_ai.backtest.engine import SPLIT_ADJUSTED, MarketSeries, run_backtest
from quant_ai.backtest.metrics import drawdown, return_clock, summarize, trade_metrics
from quant_ai.backtest.validation import (
    _buy_hold,
    _random_benchmark,
    bootstrap_report,
    chronological_split,
    claim_verdict,
    parameter_grid,
    walk_forward_windows,
)
from quant_ai.config import CapitalConfig
from quant_ai.data.calendar import NY, bar_end_times
from quant_ai.data.models import BAR_COLUMNS, AssetClass, Timeframe, load_watchlist
from quant_ai.data.store import MarketStore
from quant_ai.research.snapshot import MANIFEST, verify_snapshot
from quant_ai.research.validation import CALENDAR, ETF, PRICE_BASIS, SURVIVORSHIP, _series_metrics
from quant_ai.scanner.config import ScannerConfig
from quant_ai.strategies import default_strategies

REPO = Path(__file__).resolve().parents[3]
PRIMARY = (Timeframe.D1, Timeframe.H1)
SHORT_HISTORY = (Timeframe.M5, Timeframe.M1)
STYLES = (
    ("day", Timeframe.H1, (7,), True),
    ("swing", Timeframe.D1, (2, 10), False),
    ("longer_term", Timeframe.D1, (20, 120), False),
)
FRACTIONS = (0.60, 0.20, 0.20)
SCALES = (0.5, 1.0, 2.0, 4.0)
ACCEPTED_GRADES = ("research-ready", "usable with caveats")
SEED = 20261129
MIN_INDEPENDENT = 30
BLOCK = 5
SAMPLES = 499
RANDOM_DESCRIPTIVE_TRIALS = 5
ALPHA = 0.10
ANOMALY_DELAYS = (1, 2)
ANOMALY_HOLD = 1
ANOMALY_PERMUTATIONS = 1999
POSITION = 15.0
CAPITAL = CapitalConfig(starting_capital_usd=100, fractional_assumed=True)
COSTS = CostModel()
SCANNER = ScannerConfig()
CANDIDATES = tuple(tuple(parameter_grid(strategy)[:2]) for strategy in default_strategies())
LIMITATIONS = (
    SURVIVORSHIP,
    PRICE_BASIS,
    CALENDAR,
    "Costs, liquidity participation, and fractional execution are assumptions. The snapshot has no quotes.",
    "The 5m and 1m histories span about 38 and 16 sessions. Portfolio-time inference uses NYSE sessions.",
    "Regime dependence and differences in listing dates limit comparisons. Historical development segments "
    "are descriptive and can include in-sample results.",
    ETF,
)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def protocol():
    return json.loads(PROTOCOL_JSON)


PROTOCOL_JSON = _canonical(
    {
        "version": 1,
        "universe": {
            "source": "verified Yahoo snapshot, exchange calendar from 2000, through snapshot end",
            "grades": ACCEPTED_GRADES,
            "cohorts": ("ordinary", "leveraged_inverse"),
            "metadata": "repository config/universe.toml, Yahoo instruments only",
            "missing_metadata": "equity with caveat",
        },
        "timeframes": {"primary": PRIMARY, "insufficient_sample_screen": SHORT_HISTORY},
        "style_matrix": [
            {"style": name, "timeframe": tf, "hold_bars_grid": holds, "flat_by_session_close": flat}
            for name, tf, holds, flat in STYLES
        ],
        "strategy_grids": {
            group[0].name: [candidate.params_dict() for candidate in group] for group in CANDIDATES
        },
        "capital": CAPITAL.model_dump(mode="json"),
        "position_usd": POSITION,
        "execution": {
            "cost_model": COSTS.model_dump(mode="json"),
            "max_cost_to_reward": DEFAULT_COST_TO_REWARD,
            "stresses": [(scale, 0) for scale in SCALES] + [(1.0, 1)],
            "delay": "defer strategy entry and strategy exit signals by one contiguous bar; "
            "keep brackets, time limits and forced session exits active",
            "day_session_exit": "forced exits fill at the NYSE session close, including early closes, "
            "using the last completed same-session close and standard costs",
        },
        "chronology": {
            "fractions": FRACTIONS,
            "purge": "largest holding cap plus one stress-delay bar",
            "selection": "highest validation net return, then training net return, then grid order",
            "final": "one pooled base replay after selection and development folds",
            "diagnostics": "frozen final stresses, standalone $100 books and pooled trade attribution",
            "walk_forward": "anchored within the first 80%, initial train 40%, test fold size 15%",
        },
        "inference": {
            "min_independent_trades": MIN_INDEPENDENT,
            "cluster": "NYSE exit sessions, with distinct sessions and nonoverlapping holds for counts",
            "bootstrap": "existing moving blocks on the portfolio session clock",
            "block_sessions": BLOCK,
            "samples": SAMPLES,
            "ruin_equity_fraction": 0.5,
            "random_trials": {
                "descriptive": RANDOM_DESCRIPTIVE_TRIALS,
                "gate_eligible": "ceil(family size / alpha) - 1, stop when the fixed-run best case fails",
            },
            "strategy_family": "Bonferroni across every completed grid trial, including fold selection",
            "alpha": ALPHA,
            "seed": SEED,
            "default_verdict": NO_CLAIM,
        },
        "benchmarks": ["cash", "SPY buy and hold", "equal-weight buy and hold", "matched random entries"],
        "regimes": ["2000–02", "2008", "2020", "2022", "all other calendar years individually"],
        "anomalies": {
            "timeframes": PRIMARY,
            "entry_delays_bars": ANOMALY_DELAYS,
            "hold_bars": ANOMALY_HOLD,
            "discovery_fraction": 0.5,
            "min_independent_events_per_half": MIN_INDEPENDENT,
            "permutations": ANOMALY_PERMUTATIONS,
            "q": ALPHA,
            "scanner": SCANNER.model_dump(mode="json"),
            "cross_asset_dislocation": ["correlation_breakdown", "relative_strength"],
            "multiple_testing": "matched-null BY discovery, BH diagnostic and Bonferroni frozen holdout",
        },
        "quick": "SPY or first eligible symbol per timeframe, one available style and strategy, "
        "two grid configurations, reduced bootstrap and null counts, no profitability claim",
    }
)
PROTOCOL_HASH = hashlib.sha256(PROTOCOL_JSON.encode()).hexdigest()


def _market_data(root, manifest):
    metadata = {
        row.symbol: row for row in load_watchlist(REPO / "config/universe.toml") if row.provider == "yahoo"
    }
    store = MarketStore(root, read_only=True, initialize_catalog=False)
    markets, grades, minute_times = {}, [], {}
    for entry in sorted(manifest["files"], key=lambda entry: entry["path"]):
        relative = Path(entry["path"])
        if len(relative.parts) != 4:
            raise ValueError(f"unexpected Yahoo series path: {relative}")
        symbol = bytes.fromhex(relative.parent.name.removeprefix("id-")).decode()
        tf = Timeframe(relative.stem)
        if store.path("yahoo", symbol, tf).relative_to(root) != relative:
            raise ValueError(f"unexpected Yahoo series path: {relative}")
        item = metadata.get(symbol)
        asset = item.asset_class if item else AssetClass.EQUITY
        if not asset.is_us_session or tf not in (*PRIMARY, *SHORT_HISTORY):
            continue
        bars = store.read("yahoo", symbol, tf, columns=BAR_COLUMNS, relabel=False)
        metrics = _series_metrics(bars, asset, tf)
        leveraged = item and ({"leveraged", "inverse"}.intersection(item.tags) or item.leverage_multiple)
        grade = metrics["grade"]
        if item is None and grade in ACCEPTED_GRADES:
            grade = "usable with caveats"
            metrics["reasons"].append("Series is absent from the Yahoo universe configuration.")
        grades.append(
            {
                "symbol": symbol,
                "timeframe": tf,
                "asset_class": asset,
                "cohort": "leveraged_inverse" if leveraged else "ordinary",
                "grade": grade,
                "reasons": metrics["reasons"],
                "bars": len(bars),
                "sessions": metrics["observed_sessions"],
                "start": metrics["first_ts"],
                "end": metrics["last_ts"],
            }
        )
        if tf in PRIMARY:
            markets[symbol, tf] = MarketSeries(symbol, asset, tf, bars, price_basis=SPLIT_ADJUSTED)
        else:
            times = pd.DatetimeIndex(bars.ts.dropna().unique())
            minute_times[tf] = minute_times[tf].union(times) if tf in minute_times else times
    for symbol, tf in markets:
        if tf is Timeframe.H1 and (daily := markets.get((symbol, Timeframe.D1))) is not None:
            markets[symbol, tf] = replace(markets[symbol, tf], daily_actions=daily.bars)
    return markets, grades, minute_times


@dataclass
class PreparedSeries:
    market: MarketSeries

    @cached_property
    def ends(self):
        return bar_end_times(self.market.bars, self.market.asset_class, self.market.timeframe)

    @cached_property
    def features(self):
        return {}

    @cached_property
    def prefixes(self):
        return {}

    def through(self, end):
        if end not in self.prefixes:
            market = self.market
            daily = market.daily_actions
            if daily is not None:
                ends = bar_end_times(daily, market.asset_class, Timeframe.D1)
                daily = daily.iloc[: int(ends.searchsorted(end, side="right"))]
            size = int(self.ends.searchsorted(end, side="right"))
            self.prefixes[end] = PreparedSeries(
                replace(market, bars=market.bars.iloc[:size], daily_actions=daily)
            )
        return self.prefixes[end]

    @cached_property
    def regimes(self):
        market = self.market
        ctx = SeriesContext(
            market.symbol, market.timeframe, market.asset_class, market.bars, QualityGate(ok=True, quality=1)
        )
        return RegimeTransition().regimes(ctx).to_numpy()

    @cached_property
    def continuity(self):
        market = self.market
        return bar_context(market.bars, market.asset_class, market.timeframe)["contiguous"]


class PreparedStrategy:
    """Cache the existing strategy's causal feature frame and hand the engine only its visible prefix."""

    def __init__(self, strategy, series, *, delay=0, base=None):
        self.strategy = strategy
        self.series = series
        self.delay = delay
        self.feature_key = (strategy.name, _canonical(strategy.params_dict()), delay)
        self.base = base
        self.name = strategy.name
        self.warmup_bars = strategy.warmup_bars + delay
        self.entry_indicators = strategy.entry_indicators

    def params_dict(self):
        return self.strategy.params_dict()

    def frame(self, symbol):
        series = self.series[symbol]
        if self.feature_key in series.features:
            return series.features[self.feature_key]
        if not self.delay:
            frame = self.strategy.compute(series.market.bars)
        else:
            original = self.base.frame(symbol)
            shifted = original.shift(self.delay)
            close_change = original.close - shifted.close
            frame = shifted.assign(
                close=original.close,
                long_entry=shifted.long_entry.eq(True) & series.continuity,
                short_entry=False,
                exit_long=shifted.exit_long.eq(True) & series.continuity,
                exit_short=False,
                stop_dist=shifted.stop_dist + close_change,
                tp_dist=shifted.tp_dist - close_change,
            )
        series.features[self.feature_key] = frame
        return frame

    def compute(self, bars):
        return self.frame(bars.attrs["backtest_symbol"]).iloc[: len(bars)]

    def cache(self, sources, end):
        cache = {}
        for market in sources:
            series = self.series[market.symbol]
            size = int(series.ends.searchsorted(end, side="right"))
            if size:
                cache[market.symbol, market.timeframe, size, series.ends.iloc[size - 1]] = (
                    self.frame(market.symbol).iloc[:size],
                    series.regimes[:size],
                )
        return cache


def _scaled_costs(scale):
    friction = ("half_spread_bps", "slippage_bps", "fee_bps", "commission_usd")
    return CostModel(
        **{
            asset: AssetCosts.model_validate(
                model.model_dump() | {key: getattr(model, key) * scale for key in friction}
            )
            for asset, model in COSTS
        }
    )


def _entry_notionals(fills):
    return {(fill.symbol, fill.at): fill.shares * fill.raw_price for fill in fills if fill.side == "buy"}


def _trade_summary(trades, entries):
    returns = [trade.net_pnl / entries[trade.symbol, trade.entry_at] for trade in trades]
    return trade_metrics(trades, ratios=True) | {
        "expectancy_bps": float(1e4 * np.mean(returns)) if returns else None,
    }


def _regime(year):
    return "2000–02" if 2000 <= year <= 2002 else str(year)


def _result_metrics(result, entries=None):
    if entries is None:
        entries = _entry_notionals(result.fills)
    return (
        summarize(result, period_block=BLOCK)
        | _trade_summary(result.trades, entries)
        | {
            "turnover": sum(fill.shares * fill.raw_price for fill in result.fills) / result.starting_capital,
            "open_positions": len(entries) - len(result.trades),
        }
    )


def _regime_metrics(result, start, end, entries):
    trades, ledger, risk, turnover = (
        defaultdict(list),
        defaultdict(list),
        defaultdict(list),
        defaultdict(float),
    )
    for trade in result.trades:
        trades[_regime(trade.exit_at.astimezone(NY).year)].append(trade)
    for fill in result.fills:
        turnover[_regime(fill.at.astimezone(NY).year)] += fill.shares * fill.raw_price
    for mark in result.ledger:
        ledger[_regime(mark.at.astimezone(NY).year)].append(mark)
    for mark in result.risk_marks or result.ledger:
        risk[_regime(mark.at.astimezone(NY).year)].append(mark)
    regimes = {}
    opening = result.starting_capital
    for regime in dict.fromkeys(_regime(year) for year in range(start.year, end.year + 1)):
        marks = risk[regime]
        closing = marks[-1].equity if marks else opening
        bar_marks = ledger[regime]
        regimes[regime] = _trade_summary(trades[regime], entries) | {
            "net_return": closing / opening - 1 if marks and opening > 0 else None,
            "max_drawdown": float(drawdown([opening, *(mark.equity for mark in marks)]).max())
            if marks and opening > 0
            else None,
            "exposure": sum(mark.exposed for mark in bar_marks) / len(bar_marks) if bar_marks else None,
            "turnover": turnover[regime] / opening if marks and opening > 0 else None,
            "periods": len(bar_marks),
        }
        opening = closing
    return regimes


def _describe(result, start, end):
    entries = _entry_notionals(result.fills)
    trades, turnover = defaultdict(list), defaultdict(float)
    for fill in result.fills:
        turnover[fill.symbol] += fill.shares * fill.raw_price
    for trade in result.trades:
        trades[trade.symbol].append(trade)
    return {
        "start": start,
        "end": end,
        "metrics": _result_metrics(result, entries),
        "by_symbol": {
            symbol: _trade_summary(trades[symbol], entries)
            | {
                "turnover_contribution": turnover[symbol] / result.starting_capital,
            }
            for symbol in result.span
        },
        "by_regime": _regime_metrics(result, start, end, entries),
    }


def _clusters(result):
    marked, _, coverage = return_clock(result)
    closes = marked.groupby(marked.index.tz_convert(NY).normalize()).last() if len(marked) else marked
    path = np.r_[result.starting_capital, closes.to_numpy()]
    returns = np.divide(np.diff(path), path[:-1], out=np.zeros(len(closes)), where=path[:-1] > 0)
    dollars = pd.Series(0.0, index=closes.index)
    counts = pd.Series(0, index=closes.index)
    independent, prior_end, used_sessions = 0, None, set()
    for trade in sorted(result.trades, key=lambda trade: (trade.exit_at, trade.entry_at, trade.symbol)):
        session = pd.Timestamp(trade.exit_at).tz_convert(NY).normalize()
        if session in dollars:
            dollars.at[session] += trade.net_pnl
            counts.at[session] += 1
        if session not in used_sessions and (prior_end is None or trade.entry_at >= prior_end):
            independent += 1
            used_sessions.add(session)
            prior_end = trade.exit_at
    return path, returns, coverage, dollars, counts, independent


def _bootstrap(result, quick):
    path, returns, coverage, dollars, counts, independent = _clusters(result)
    report = bootstrap_report(
        returns if coverage["coverage"] == 1 else [],
        dollars.to_numpy(),
        trade_counts=counts.to_numpy(),
        block_size=BLOCK,
        samples=29 if quick else SAMPLES,
        seed=SEED,
    )
    return report | {
        "exit_sessions": int(counts.astype(bool).sum()),
        "independent_trade_episodes": independent,
    }, path


def _standalone_symbols(cell, selected, hold, start, end, actual, pooled_bootstrap):
    if len(cell.series) == 1:
        symbol = next(iter(cell.series))
        return {symbol: {"metrics": _result_metrics(actual), "bootstrap": pooled_bootstrap}}
    reports = {}
    for symbol, source in cell.series.items():
        single = replace(cell, series={symbol: source})
        result, _, _ = _replay(single, selected, hold, start, end)
        reports[symbol] = {"metrics": _result_metrics(result), "bootstrap": _bootstrap(result, cell.quick)[0]}
    return reports


def _replay(cell, strategy, hold, start, end, *, scale=1.0, delay=0, amount=None):
    deadlines = {}
    for symbol, source in cell.series.items():
        closed = int(source.ends.searchsorted(end, side="right"))
        deadlines[symbol] = source.ends.iloc[closed - hold - 1] if closed > hold else start
    selected = (
        PreparedStrategy(strategy.strategy, cell.series, delay=delay, base=strategy) if delay else strategy
    )
    options = {
        "label": HISTORICAL,
        "costs": _scaled_costs(scale),
        "position_usd": POSITION,
        "max_holding_bars": hold,
        "flat_by_session_close": cell.flat,
    }
    capital = CAPITAL if amount is None else CAPITAL.model_copy(update={"starting_capital_usd": amount})
    result = run_backtest(
        cell.markets,
        selected,
        capital=capital,
        trade_start=start,
        as_of=end,
        entry_cutoffs=deadlines,
        _feature_cache=selected.cache(cell.markets, end),
        **options,
    )
    return result, deadlines, options


@dataclass
class Cell:
    style: str
    cohort: str
    timeframe: Timeframe
    series: dict[str, PreparedSeries]
    holds: tuple[int, ...]
    flat: bool
    quick: bool

    @cached_property
    def markets(self):
        return [prepared.market for prepared in self.series.values()]

    @cached_property
    def times(self):
        return pd.DatetimeIndex(sorted({time for source in self.series.values() for time in source.ends}))

    def through(self, end):
        return replace(self, series={symbol: source.through(end) for symbol, source in self.series.items()})

    @property
    def purge(self):
        return max(self.holds) + 1

    def dates(self, window):
        return self.times[window.start], self.times[window.stop - 1]


def _selection(cell, grid, train, validation=None):
    trials = []
    for candidate, hold in grid:
        training, _, _ = _replay(cell, candidate, hold, *cell.dates(train))
        train_metrics = summarize(training)
        check = None
        if validation is not None:
            check, _, _ = _replay(cell, candidate, hold, *cell.dates(validation))
        score = summarize(check)["net_return"] if check else None
        trials.append(
            (
                training,
                check,
                {
                    "params": candidate.params_dict(),
                    "max_holding_bars": hold,
                    "train_net_return": train_metrics["net_return"],
                    "validation_net_return": score,
                },
            )
        )
    best = max(
        range(len(trials)),
        key=lambda i: (
            trials[i][2]["validation_net_return"] if validation is not None else 0.0,
            trials[i][2]["train_net_return"],
        ),
    )
    train_result, validation_result, selected = trials[best]
    return (
        grid[best],
        train_result,
        validation_result,
        {"selected": selected, "trials": [row[2] for row in trials]},
    )


def _evaluate_strategy(cell, candidates):
    n = len(cell.times)
    train, validation, final = chronological_split(n, cell.purge, FRACTIONS)
    if not (train and validation and final):
        return None
    development = cell.through(cell.dates(validation)[1])
    prepared = [PreparedStrategy(strategy, development.series) for strategy in candidates]
    grid = [(candidate, hold) for candidate in prepared for hold in cell.holds]
    if cell.quick:
        grid = grid[:2]
    (selected, hold), trained, validated, selection = _selection(development, grid, train, validation)
    folds = []
    amount = CAPITAL.starting_capital_usd
    for fit, test in walk_forward_windows(
        validation.stop, max(1, n * 4 // 10), max(1, n * 15 // 100), cell.purge, anchored=True
    ):
        (candidate, cap), _, _, walk_selection = _selection(development, grid, fit)
        result, _, _ = _replay(development, candidate, cap, *cell.dates(test), amount=amount)
        metrics = _describe(result, *cell.dates(test))
        folds.append({"train": cell.dates(fit), "selection": walk_selection, "test": metrics})
        if result.risk_marks:
            amount = result.risk_marks[-1].equity
        if amount <= 0:
            break
    start, end = cell.dates(final)
    selected = PreparedStrategy(selected.strategy, cell.series)
    actual, deadlines, options = _replay(cell, selected, hold, start, end)
    final_test = _describe(actual, start, end)
    stresses = []
    for scale, delay in [*((scale, 0) for scale in SCALES), (1.0, 1)]:
        stressed = (
            actual
            if (scale, delay) == (1.0, 0)
            else _replay(cell, selected, hold, start, end, scale=scale, delay=delay)[0]
        )
        stresses.append(
            {
                "cost_scale": scale,
                "extra_delay_bars": delay,
                "metrics": _result_metrics(stressed),
            }
        )
    bootstrap, path = _bootstrap(actual, cell.quick)
    final_test["standalone_symbols"] = _standalone_symbols(
        cell, selected, hold, start, end, actual, bootstrap
    )
    return {
        "style": cell.style,
        "cohort": cell.cohort,
        "timeframe": cell.timeframe,
        "strategy": selected.name,
        "symbols": sorted(cell.series),
        "selection": selection,
        "train": _describe(trained, *cell.dates(train)),
        "validation": _describe(validated, *cell.dates(validation)),
        "final_test": final_test,
        "walk_forward": {"anchored": True, "folds": folds},
        "purge_bars": cell.purge,
        "sensitivity": stresses,
        "bootstrap": bootstrap,
    }, (cell, selected, actual, path, deadlines, options)


def _claim(row, evidence, trial_count, quick):
    cell, selected, actual, path, deadlines, options = evidence
    test = row["final_test"]
    bootstrap = row["bootstrap"]
    other_gates = claim_verdict(
        actual.trades,
        test["metrics"]["net_return"],
        bootstrap["expected_value_usd_ci"],
        0.0,
        np.diff(path),
        min_trades=MIN_INDEPENDENT,
    )
    gate_eligible = (
        not quick
        and not other_gates.failed_gates
        and not test["metrics"]["insufficient_sample"]
        and not test["metrics"]["open_positions"]
        and bootstrap["independent_trade_episodes"] >= MIN_INDEPENDENT
    )
    base_trials = 3 if quick else RANDOM_DESCRIPTIVE_TRIALS
    random = _random_benchmark(
        cell.markets,
        selected,
        actual,
        test["start"],
        test["end"],
        seed=SEED,
        trials=max(base_trials, ceil(trial_count / ALPHA) - 1) if gate_eligible else base_trials,
        capital=CAPITAL,
        deadlines=deadlines,
        engine_options=options,
        stop_if_p_exceeds=ALPHA / trial_count if gate_eligible else None,
        minimum_trials=base_trials,
    )
    raw_p = random["p_value"]
    adjusted_p = min(1.0, raw_p * trial_count) if raw_p is not None else None
    random["adjusted_p_value"] = adjusted_p
    if (lower_bound := random.get("p_value_lower_bound")) is not None:
        random["adjusted_p_value_lower_bound"] = min(1.0, lower_bound * trial_count)
    random["family_size"] = trial_count
    row["random_entry"] = random
    verdict = claim_verdict(
        actual.trades,
        test["metrics"]["net_return"],
        bootstrap["expected_value_usd_ci"],
        adjusted_p,
        np.diff(path),
        min_trades=MIN_INDEPENDENT,
    )
    failed = list(verdict.failed_gates)
    if test["metrics"]["insufficient_sample"] or bootstrap["independent_trade_episodes"] < MIN_INDEPENDENT:
        failed.append("insufficient independent final-test periods or trade episodes")
    if test["metrics"]["open_positions"]:
        failed.append("final test has unclosed positions")
    if quick:
        failed.append("quick run is a mechanics check")
    test["claim"] = asdict(
        replace(verdict, verdict=NO_CLAIM if failed else verdict.verdict, failed_gates=tuple(failed))
    )


def _benchmarks(cell, markets, start, end):
    base = {"label": HISTORICAL, "costs": COSTS}

    def hold(market, amount):
        capital = CAPITAL.model_copy(update={"starting_capital_usd": amount})
        return summarize(_buy_hold(market, start, end, capital, **base))

    spy = markets.get(("SPY", cell.timeframe))
    sleeve = CAPITAL.starting_capital_usd / len(cell.markets)
    constituents = {m.symbol: hold(m, sleeve) for m in cell.markets}
    return {
        "cash": {"net_return": 0, "ending_equity_usd": CAPITAL.starting_capital_usd},
        "spy": hold(spy, CAPITAL.starting_capital_usd) if spy else None,
        "equal_weight_basket": {
            "net_return": float(np.mean([row["net_return"] for row in constituents.values()])),
            "initial_weight": 1 / len(constituents),
            "method": "static equal-dollar sleeves with unaffordable or unavailable positions held in cash",
            "constituents": constituents,
        },
    }


def _anomalies(markets, quick):
    result = validate_anomalies(
        markets,
        scanner=SCANNER,
        costs=COSTS,
        horizons=(ANOMALY_HOLD,),
        entry_delays=ANOMALY_DELAYS,
        q=ALPHA,
        min_events=MIN_INDEPENDENT,
        permutations=19 if quick else ANOMALY_PERMUTATIONS,
        seed=SEED,
        position_usd=POSITION,
        label=HISTORICAL,
    )
    rows = result["hypotheses"]
    return result | {
        "cross_asset_dislocation": "correlation_breakdown and relative_strength on snapshot series",
        "bh_significant": sum(row["bh_significant"] for row in rows),
        "by_significant": sum(row["by_significant"] for row in rows),
        "discovery_survivors": sum(row["discovery_selected"] for row in rows),
        "holdout_survivors": sum(row["verdict"] == "candidate evidence" for row in rows),
    }


def _code_provenance():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=REPO, text=True).strip()

    return {
        "code_git_commit": git("rev-parse", "HEAD"),
        "code_worktree_dirty": bool(
            git("status", "--porcelain", "--", "src/quant_ai", "config/universe.toml")
        ),
    }


def _minute_history(grades, minute_times):
    output = []
    for tf in SHORT_HISTORY:
        times = minute_times.get(tf)
        final_sessions = (
            times.sort_values()[len(times) * 4 // 5 :].tz_convert(NY).normalize().nunique()
            if times is not None
            else 0
        )
        eligible = [row for row in grades if row["timeframe"] == tf]
        output.append(
            {
                "timeframe": tf,
                "status": "INSUFFICIENT-SAMPLE",
                "series": len(eligible),
                "max_snapshot_sessions": max((row["sessions"] for row in eligible), default=0),
                "max_final_test_independent_sessions": final_sessions,
                "min_independent_test_trades": MIN_INDEPENDENT,
                "reason": (
                    "Even the unpurged final 20% cannot contain 30 independent portfolio sessions."
                    if final_sessions < MIN_INDEPENDENT
                    else "This protocol requires 30 realized independent trades before reporting a result."
                ),
            }
        )
    return output


def run_evaluation(root, *, symbols=None, quick=False, styles=None):
    started = perf_counter()
    root = root.resolve()
    manifest = verify_snapshot(root)
    if manifest["venue"] != "yahoo":
        raise ValueError("evaluation requires a Yahoo snapshot")
    manifest_hash = hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest()
    markets, grades, minute_times = _market_data(root, manifest)
    selected_symbols = set(symbols or ())
    unknown = selected_symbols.difference(row["symbol"] for row in grades)
    if unknown:
        raise ValueError(f"symbols missing from the snapshot: {', '.join(sorted(unknown))}")
    timings = {"snapshot": perf_counter() - started}
    timestamp = perf_counter()
    rows, evidence, benchmarks, skipped = [], [], {}, []
    prepared = {key: PreparedSeries(market) for key, market in markets.items()}
    selected_styles = [style for style in STYLES if styles is None or style[0] in styles]
    for style, tf, holds, flat in selected_styles:
        for cohort in ("ordinary", "leveraged_inverse"):
            sources = {
                row["symbol"]: prepared[row["symbol"], tf]
                for row in grades
                if row["timeframe"] == tf
                and row["cohort"] == cohort
                and row["grade"] in ACCEPTED_GRADES
                and (not selected_symbols or row["symbol"] in selected_symbols)
            }
            if not sources:
                skipped.append({"style": style, "cohort": cohort, "reason": "no eligible series"})
                continue
            if quick:
                symbol = "SPY" if "SPY" in sources else next(iter(sources))
                sources = {symbol: sources[symbol]}
            cell = Cell(style, cohort, tf, sources, holds, flat, quick)
            stage = perf_counter()
            for candidates in CANDIDATES[:1] if quick else CANDIDATES:
                evaluated = _evaluate_strategy(cell, candidates)
                if evaluated is None:
                    skipped.append({"style": style, "cohort": cohort, "reason": "empty purged window"})
                    continue
                row, actual = evaluated
                rows.append(row)
                evidence.append(actual)
            if rows and rows[-1]["style"] == style and rows[-1]["cohort"] == cohort:
                final = rows[-1]["final_test"]
                benchmarks[f"{style}/{cohort}"] = _benchmarks(cell, markets, final["start"], final["end"])
            timings[f"strategy/{style}/{cohort}"] = perf_counter() - stage
            if quick and rows:
                break
        if quick and rows:
            break
    trial_count = sum(len(row["selection"]["trials"]) for row in rows)
    fold_trials = sum(
        len(fold["selection"]["trials"]) for row in rows for fold in row["walk_forward"]["folds"]
    )
    null_started = perf_counter()
    for row, actual in zip(rows, evidence, strict=True):
        _claim(row, actual, trial_count + fold_trials, quick)
    timings["strategy_random_entry"] = perf_counter() - null_started
    timings["strategy_total"] = perf_counter() - timestamp
    timestamp = perf_counter()
    anomaly_markets = list(markets.values())
    if quick:
        anomaly_markets = [
            next(iter(subset))
            for tf in PRIMARY
            if (
                subset := [m for m in anomaly_markets if m.timeframe == tf and m.symbol == "SPY"]
                or [m for m in anomaly_markets if m.timeframe == tf]
            )
        ]
    anomalies = _anomalies(anomaly_markets, quick)
    timings["anomalies"] = perf_counter() - timestamp
    result = {
        "schema_version": 1,
        "protocol": protocol(),
        "protocol_hash": PROTOCOL_HASH,
        "snapshot_manifest_hash": manifest_hash,
        "snapshot_created_at": manifest["created_at"],
        **_code_provenance(),
        "quick": quick,
        "symbol_filter": sorted(selected_symbols),
        "claim": NO_CLAIM
        if all(row["final_test"]["claim"]["verdict"] == NO_CLAIM for row in rows)
        else "One or more strategy cells passed all final-test gates",
        "universe": grades,
        "skipped": skipped,
        "trial_count": trial_count + fold_trials,
        "development_trial_count": trial_count,
        "walk_forward_trial_count": fold_trials,
        "strategy_family_trial_count": trial_count + fold_trials,
        "strategies": rows,
        "benchmarks": benchmarks,
        "insufficient_sample": _minute_history(grades, minute_times),
        "anomalies": anomalies,
        "limitations": LIMITATIONS,
        "timings_seconds": timings,
    }
    timings["total"] = perf_counter() - started
    return result


def output_directory(root, out):
    allowed = Path.cwd() / "data" / "reports"
    destination = out.resolve()
    if (
        allowed.resolve() != allowed
        or not destination.is_relative_to(allowed)
        or destination == allowed
        or destination.is_relative_to(root.resolve())
        or root.resolve().is_relative_to(destination)
    ):
        raise ValueError("evaluation output must be a subdirectory of data/reports outside the snapshot")
    return destination


def protocol_markdown():
    return "\n".join(
        (
            "# Yahoo snapshot strategy evaluation",
            "",
            "## Pre-registered protocol",
            "",
            f"Protocol SHA-256 `{PROTOCOL_HASH}`.",
            "",
            "```json",
            json.dumps(protocol(), indent=2),
            "```",
            "",
        )
    )


def _json_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"cannot serialize evaluation value of type {type(value).__name__}")


def results_json(report):
    return json.dumps(report, indent=2, allow_nan=False, default=_json_value) + "\n"


def _fmt(value):
    return "—" if value is None else f"{value:.5g}"


def _metric_row(prefix, metrics):
    fields = (
        "net_return",
        "expectancy_usd",
        "expectancy_bps",
        "trade_count",
        "win_rate",
        "profit_factor",
        "max_drawdown",
        "exposure",
        "turnover",
    )
    return "| " + " | ".join((*prefix, *(_fmt(metrics.get(key)) for key in fields))) + " |"


_METRIC_HEAD = (
    "Net return | $/trade | bps/trade | Trades | Win rate | Profit factor | Max DD | Exposure | Turnover"
)


def report_markdown(report):
    lines = [
        protocol_markdown(),
        "## Strategy results",
        "",
        f"**{report['claim']}**",
        "",
        f"Snapshot SHA-256 `{report['snapshot_manifest_hash']}`. Code commit `{report['code_git_commit']}`.",
        *(
            ("The run used uncommitted source or universe configuration changes.",)
            if report["code_worktree_dirty"]
            else ()
        ),
        "",
        f"Development grid trials {report['development_trial_count']}. "
        f"Fold grid trials {report['walk_forward_trial_count']}. "
        f"Multiplicity family size {report['strategy_family_trial_count']}.",
        "Turnover is raw buy and sell notional divided by opening equity. "
        "Regime trades are assigned by NYSE exit year and regime portfolio returns use marked equity.",
        "",
        f"| Cohort | Style | Strategy | {_METRIC_HEAD} |",
        "| " + " | ".join(["---"] * 12) + " |",
    ]
    for row in report["strategies"]:
        test = row["final_test"]
        lines.append(_metric_row([row["cohort"], row["style"], row["strategy"]], test["metrics"]))
    for row in report["strategies"]:
        test, bs = row["final_test"], row["bootstrap"]
        random = row["random_entry"]
        lines.extend(
            (
                "",
                f"### {row['cohort']} · {row['style']} · {row['strategy']}",
                "",
                f"Final test {test['start']} to {test['end']}. **{test['claim']['verdict']}**.",
                f"Purged {row['purge_bars']} bars between selection and evaluation windows.",
                "",
                *(f"- {gate}" for gate in test["claim"]["failed_gates"]),
                "",
                f"The final test had {bs['independent_trade_episodes']} independent trade episodes. "
                f"Matched random-entry p-value {_fmt(random['p_value'])} and adjusted p-value "
                f"{_fmt(random['adjusted_p_value'])}.",
                *(
                    (f"The fixed-trial adjusted p-value lower bound reached {_fmt(bound)}.",)
                    if (bound := random.get("adjusted_p_value_lower_bound")) is not None
                    else ()
                ),
                "",
                f"Block bootstrap 95% intervals for net expectancy {bs['expected_value_usd_ci']} USD, "
                f"maximum drawdown {bs['max_drawdown_ci']}, "
                f"and modeled ruin fraction {bs['resampled_ruin_ci']}.",
                "",
                "| Max hold | Parameters | Train net return | Validation net return |",
                "| --- | --- | --- | --- |",
                *(
                    f"| {trial['max_holding_bars']} | `{_canonical(trial['params'])}` | "
                    f"{_fmt(trial['train_net_return'])} | {_fmt(trial['validation_net_return'])} |"
                    for trial in row["selection"]["trials"]
                ),
                "",
                f"| Stress or anchored OOS fold | {_METRIC_HEAD} |",
                "| " + " | ".join(["---"] * 10) + " |",
                *(
                    _metric_row(
                        [f"{stress['cost_scale']}× cost, +{stress['extra_delay_bars']} bar"],
                        stress["metrics"],
                    )
                    for stress in row["sensitivity"]
                ),
                *(
                    _metric_row(
                        [f"{fold['test']['start']} to {fold['test']['end']}"], fold["test"]["metrics"]
                    )
                    for fold in row["walk_forward"]["folds"]
                ),
                "",
                f"| Final-test standalone symbol book | {_METRIC_HEAD} |",
                "| " + " | ".join(["---"] * 10) + " |",
                *(
                    _metric_row([symbol], book["metrics"])
                    for symbol, book in test["standalone_symbols"].items()
                ),
                "",
                f"| Segment and exit-year regime | {_METRIC_HEAD} |",
                "| " + " | ".join(["---"] * 10) + " |",
                *(
                    _metric_row([f"{segment}, {regime}"], metrics)
                    for segment in ("train", "validation", "final_test")
                    for regime, metrics in row[segment]["by_regime"].items()
                ),
            )
        )
    lines.extend(
        (
            "",
            "## Benchmarks",
            "",
            "| Style / cohort | Cash | SPY | Equal-weight buy and hold |",
            "| --- | --- | --- | --- |",
            *(
                f"| {name} | {_fmt(row['cash']['net_return'])} | "
                f"{_fmt((row['spy'] or {}).get('net_return'))} | "
                f"{_fmt(row['equal_weight_basket']['net_return'])} |"
                for name, row in report["benchmarks"].items()
            ),
            "",
            "## INSUFFICIENT-SAMPLE",
            "",
            *(
                f"- {row['timeframe']} has at most {row['max_snapshot_sessions']} sessions in any series. "
                f"The unpurged final slice spans {row['max_final_test_independent_sessions']} sessions. "
                f"{row['reason']}"
                for row in report["insufficient_sample"]
            ),
            "",
            "## Anomaly validation",
            "",
        )
    )
    anomaly = report["anomalies"]
    lines.extend(
        (
            "Cross-asset dislocation uses the existing `correlation_breakdown` and "
            "`relative_strength` detectors on the snapshot.",
            "",
            f"The combined family contains {anomaly['family_size']} hypotheses. "
            f"BY discovery selected {anomaly['discovery_survivors']} and the frozen holdout "
            f"retained {anomaly['holdout_survivors']}.",
            f"BH flagged {anomaly['bh_significant']} hypotheses and BY flagged {anomaly['by_significant']} "
            "before the positive net discovery filter.",
            "",
            f"The matched null used {anomaly['permutations']} permutations. The family needs "
            f"{anomaly['resamples_for_isolated_by_hit']} draws to resolve an isolated BY hit.",
            "",
            "| Detector | Symbol | TF | Delay bars | Direction | Discovery N | Holdout N | "
            "Holdout net | Holdout p | Verdict |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            *(
                f"| {row['detector']} | {row['symbol']} | {row['timeframe']} | {row['entry_delay_bars']} | "
                f"{row['direction']} | {row['n_discovery']} | {row['n_out_of_sample']} | "
                f"{_fmt(row['out_of_sample_mean_net'])} | {_fmt(row['holdout_p_value'])} | {row['verdict']} |"
                for row in anomaly["hypotheses"]
                if row["discovery_selected"]
            ),
            "",
            "The JSON records all planned hypotheses, holdout results, and per-fold grid scores.",
            "",
            "## Limitations",
            "",
            *(f"- {limitation}" for limitation in report["limitations"]),
            "",
            "## Stage timings",
            "",
            *(f"- {stage} {_fmt(seconds)} s" for stage, seconds in report["timings_seconds"].items()),
            "",
        )
    )
    return "\n".join(lines)
