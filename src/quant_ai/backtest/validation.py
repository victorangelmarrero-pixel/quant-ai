"""Chronological evaluation, resampling and benchmarks for strategy research."""

from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from math import isfinite

import numpy as np
import pandas as pd

from quant_ai.backtest import HISTORICAL, NO_CLAIM, SURVIVORSHIP, SYNTHETIC
from quant_ai.backtest.engine import MarketSeries, run_backtest, validate_holding_bars
from quant_ai.backtest.metrics import drawdown, equity_returns, return_clock, summarize
from quant_ai.config import CapitalConfig
from quant_ai.data.calendar import bar_end_times, expected_bar_starts
from quant_ai.strategies import MeanReversion, Momentum, TrendFollowing

PRELIMINARY = "PRELIMINARY EVIDENCE (out-of-sample, net of costs)"


@dataclass(frozen=True)
class ClaimVerdict:
    verdict: str = NO_CLAIM
    failed_gates: tuple[str, ...] = ()


def claim_verdict(trades, net_return, expected_value_ci, random_p, period_profits, *, min_trades=30):
    pnl = np.array([t.net_pnl for t in trades], dtype=float)
    reasons = []
    if len(pnl) < min_trades:
        reasons.append(f"fewer than {min_trades} closed OOS trades")
    if not isfinite(net_return) or net_return <= 0:
        reasons.append("OOS net return is not positive")
    if expected_value_ci is None or not isfinite(expected_value_ci[0]) or expected_value_ci[0] <= 0:
        reasons.append("bootstrap CI does not establish positive expected value per trade")
    if random_p is None or not 0 <= random_p <= 0.10:
        reasons.append("random-entry comparison does not meet p <= 0.10")
    for name, profits in (("trade", pnl), ("period", np.asarray(period_profits, dtype=float))):
        total = profits.sum()
        if not len(profits) or not isfinite(total) or total <= 0 or profits.max() > 0.5 * total:
            reasons.append(f"positive profits lack diversification across {name}s")
    return ClaimVerdict(NO_CLAIM if reasons else PRELIMINARY, tuple(reasons))


def moving_blocks(values, *, block_size=5, samples=999, seed=0, circular=False):
    """Sample consecutive non-circular blocks with replacement, then cut to length."""
    values = np.asarray(values, dtype=float)
    if values.ndim != 1 or not np.isfinite(values).all() or not 1 <= block_size <= len(values):
        raise ValueError("require finite data and a block size between one and the sample length")
    if samples < 1:
        raise ValueError("samples must be positive")
    count = (len(values) + block_size - 1) // block_size
    limit = len(values) if circular else len(values) - block_size + 1
    starts = np.random.default_rng(seed).integers(0, limit, size=(samples, count))
    indices = (starts[:, :, None] + np.arange(block_size)).reshape(samples, -1)
    return values[indices[:, : len(values)] % len(values)]


def _interval(values):
    return np.quantile(values, [0.025, 0.975]).tolist()


def bootstrap_report(
    period_returns, trade_pnl, *, trade_counts=None, block_size=5, samples=999, seed=0, ruin_threshold=0.50
):
    """Ruin is first passage below a fraction of initial equity on a resampled path."""
    if not 0 < ruin_threshold < 1 or min(block_size, samples) < 1:
        raise ValueError("invalid bootstrap configuration")
    returns, pnl = np.asarray(period_returns), np.asarray(trade_pnl)
    counts = np.ones(len(pnl)) if trade_counts is None else np.asarray(trade_counts)
    result = {
        "portfolio_trade_clusters": len(pnl),
        "endpoint_sensitive": None,
        "sample_size": len(returns),
        "trade_sample_size": int(counts.sum()),
        "block_size": block_size,
        "samples": samples,
        "seed": seed,
        "ruin_equity_fraction": ruin_threshold,
        "assumption": "locally stationary ordered observations; moving blocks, historical resampling only",
        "return_ci": None,
        "max_drawdown_ci": None,
        "expected_value_usd_ci": None,
        "resampled_ruin_fraction": None,
        "resampled_ruin_ci": None,
    }
    if len(returns) >= 2 * block_size:
        draws = moving_blocks(returns, block_size=block_size, samples=samples, seed=seed)
        path = np.column_stack((np.ones(samples), np.cumprod(1 + draws, axis=1)))
        ruin = (path <= ruin_threshold).any(axis=1)
        # Wilson interval describes simulation uncertainty conditional on the sample/model.
        fraction, z = float(ruin.mean()), 1.95996398454
        center = fraction + z * z / (2 * samples)
        width = z * np.sqrt(fraction * (1 - fraction) / samples + z * z / (4 * samples**2))
        result.update(
            return_ci=_interval(path[:, -1] - 1),
            max_drawdown_ci=_interval(drawdown(path).max(axis=1)),
            resampled_ruin_fraction=fraction,
            resampled_ruin_ci=[
                max(0.0, (center - width) / (1 + z * z / samples)),
                min(1.0, (center + width) / (1 + z * z / samples)),
            ],
        )
    if np.count_nonzero(counts) >= 2 * block_size:

        def expectancy(circular):
            options = dict(block_size=block_size, samples=samples, seed=seed + 1, circular=circular)
            dollars = moving_blocks(pnl, **options).sum(axis=1)
            trades = moving_blocks(counts, **options).sum(axis=1)
            return dollars[trades > 0] / trades[trades > 0]

        draws = expectancy(True)
        interior = expectancy(False)
        if len(draws) and len(interior):
            ci = _interval(draws)
            observed = pnl.sum() / counts.sum()
            endpoint_shift = abs(interior.mean() - observed)
            sensitivity = endpoint_shift > 0.25 * max(abs(observed), 1e-12)
            result["endpoint_sensitive"] = bool(sensitivity or (ci[0] > 0) != (_interval(interior)[0] > 0))
            if not result["endpoint_sensitive"]:
                result["expected_value_usd_ci"] = ci
    return result


def chronological_split(n: int, gap: int, fractions=(0.60, 0.20, 0.20)) -> tuple[range, range, range]:
    if n < 1 or gap < 1 or len(fractions) != 3 or min(fractions) <= 0 or not np.isclose(sum(fractions), 1):
        raise ValueError("invalid chronological split")
    train_end = int(n * fractions[0])
    validation_end = int(n * (fractions[0] + fractions[1]))
    return range(train_end), range(train_end + gap, validation_end), range(validation_end + gap, n)


def walk_forward_windows(n, train_bars, test_bars, gap, *, anchored=True):
    if min(n, train_bars, test_bars, gap) < 1:
        raise ValueError("walk-forward sizes must be positive")
    for end_train in range(train_bars, n - gap - test_bars + 1, test_bars):
        start_train = 0 if anchored else end_train - train_bars
        yield range(start_train, end_train), range(end_train + gap, end_train + gap + test_bars)


def parameter_grid(strategy):
    # Default and ±10% on one existing parameter, declared before measuring any returns.
    field = {TrendFollowing: "stop_atr", MeanReversion: "stop_atr", Momentum: "stop_atr"}.get(type(strategy))
    if field is None:
        return [strategy]
    default = getattr(strategy.p, field)
    params = strategy.params_dict()
    return [
        strategy,
        *[
            type(strategy)(type(strategy.p)(**(params | {field: default * multiplier})))
            for multiplier in (0.90, 1.10)
        ],
    ]


class _Baseline:
    warmup_bars = 1
    entry_indicators = ()

    def __init__(self, name):
        self.name = name

    def compute(self, df):
        close = df["close"]
        if self.name == "sma_20_50":
            up = close.rolling(20).mean() > close.rolling(50).mean()
            entry, exit_ = up & ~up.shift(fill_value=False), ~up
        else:
            entry, exit_ = df["benchmark_entry"], df["benchmark_exit"]
        return df.assign(
            atr=1.0,
            long_entry=entry,
            short_entry=False,
            exit_long=exit_,
            stop_dist=close * 0.999,
            tp_dist=close,
        )


def _with_schedule(market, entries, exits):
    bars = market.bars.assign(benchmark_entry=False, benchmark_exit=False)
    bars.loc[list(entries), "benchmark_entry"] = True
    bars.loc[list(exits), "benchmark_exit"] = True
    return replace(market, bars=bars)


def _buy_hold(market, start, end, capital, **options):
    ends = bar_end_times(market.bars, market.asset_class, market.timeframe)
    opens = market.execution_opens(end)
    next_open = {at: i for i, at in enumerate(opens.ts)}
    open_slots = ()
    if len(opens):
        expected = expected_bar_starts(
            market.asset_class, market.timeframe, opens.ts.iloc[0], opens.ts.iloc[-1]
        )
        open_slots = expected.get_indexer(opens.ts)
    slots = {at: i for i, at in enumerate(ends)}
    candidates = [
        (signal, i + 1)
        for close, signal in slots.items()
        if close >= start
        and (i := next_open.get(market.bars.ts.iloc[signal], -1)) >= 0
        and i + 1 < len(opens)
        and open_slots[i + 1] - open_slots[i] == 1
    ]
    entries, exits = ([], [])
    if len(candidates) >= 2 and candidates[0][1] < candidates[-1][1]:
        entries, exits = [candidates[0][0]], [candidates[-1][0]]
    benchmark_capital = capital.model_copy(
        update={"max_position_pct_of_equity": 100, "min_cash_reserve_pct": 0}
    )
    result = run_backtest(
        [_with_schedule(market, entries, exits)],
        _Baseline("buy_and_hold"),
        capital=benchmark_capital,
        trade_start=start,
        as_of=end,
        position_usd=capital.starting_capital_usd,
        max_holding_bars=len(ends) + 1,
        brackets_enabled=False,
        max_cost_to_reward=None,
        **options,
    )

    result.benchmark_status = "completed" if result.trades else "no aligned round trip"
    return result


class _RandomEntry:
    def __init__(self, strategy, rng, start, end, deadlines, markets):
        self.name = strategy.name
        self.entry_indicators = strategy.entry_indicators
        self.warmup_bars = strategy.warmup_bars
        self.strategy = strategy
        self.rng = rng
        self.start = start
        self.end = end
        self.deadlines = deadlines
        self.markets = markets

    def compute(self, bars):
        symbol = bars.attrs["backtest_symbol"]
        market = self.markets[symbol]
        feature = self.strategy.compute(bars)
        ends = bar_end_times(bars, market.asset_class, market.timeframe)
        close = bars["close"]
        required = ["close", "atr", *self.entry_indicators, "stop_dist", "tp_dist"]
        eligible = np.isfinite(feature[required]).all(axis=1) & (feature.stop_dist > 0)
        eligible &= (feature.stop_dist < close) & (feature.tp_dist > 0)
        eligible &= ~feature.get("insufficient", np.zeros(len(bars), dtype=bool))
        eligible &= (ends >= self.start) & (ends < self.deadlines.get(symbol, self.end))
        eligible.iloc[: self.warmup_bars - 1] = False
        count = int((feature.long_entry & eligible).sum())
        entries = np.zeros(len(bars), dtype=bool)
        entries[self.rng.choice(np.flatnonzero(eligible), size=count, replace=False)] = True
        return feature.assign(long_entry=entries)


def _random_benchmark(
    markets,
    strategy,
    actual,
    start,
    end,
    *,
    seed,
    trials,
    capital,
    deadlines,
    engine_options,
    stop_if_p_exceeds=None,
    minimum_trials=1,
):
    """Shuffle entry timing. An optional futility stop uses the fixed-trial p-value lower bound."""
    net_returns, counts, commitments = [], [], []
    observed_metrics = summarize(actual)
    metadata = {
        "requested_trials": trials,
        "seed": seed,
        "assumption": "uniform eligible timing with fixed symbol signal counts and the same execution policy",
        "minimum_achievable_p_value": 1 / (trials + 1),
        "observed_closed_trades": len(actual.trades),
        "observed_average_commitment_usd": observed_metrics["average_capital_committed"],
        "net_returns": net_returns,
        "closed_trade_counts": counts,
        "average_commitment_usd": commitments,
    }
    if not actual.trades:
        return metadata | {
            "p_value": None,
            "rank": None,
            "matched_trials": 0,
            "executed_trials": 0,
            "stopped_for_futility": False,
        }
    rng = np.random.default_rng(seed)
    sources = {market.symbol: market for market in markets}
    observed = observed_metrics["net_return"]
    rank = 1
    for _ in range(trials):
        result = run_backtest(
            markets,
            _RandomEntry(strategy, rng, start, end, deadlines, sources),
            capital=capital,
            trade_start=start,
            as_of=end,
            entry_cutoffs=deadlines,
            **engine_options,
        )
        metrics = summarize(result)
        net_returns.append(metrics["net_return"])
        counts.append(len(result.trades))
        commitments.append(metrics["average_capital_committed"])
        rank += net_returns[-1] >= observed - 1e-12
        if stop_if_p_exceeds is not None and minimum_trials <= len(net_returns) < trials:
            lower_bound = rank / (trials + 1)
            if lower_bound > stop_if_p_exceeds:
                return metadata | {
                    "p_value": None,
                    "p_value_lower_bound": lower_bound,
                    "rank": None,
                    "exceedances_so_far": rank - 1,
                    "matched_trials": len(net_returns),
                    "executed_trials": len(net_returns),
                    "stopped_for_futility": True,
                }
    return metadata | {
        "p_value": rank / (len(net_returns) + 1),
        "rank": rank,
        "matched_trials": len(net_returns),
        "executed_trials": len(net_returns),
        "stopped_for_futility": False,
    }


def validate_strategy(
    series: list[MarketSeries],
    strategy,
    *,
    spy: MarketSeries | None = None,
    capital: CapitalConfig | None = None,
    max_holding_bars: int = 24,
    fractions=(0.60, 0.20, 0.20),
    grid=None,
    train_bars: int | None = None,
    test_bars: int | None = None,
    anchored=True,
    min_trades=30,
    block_size=5,
    samples=999,
    random_trials=39,
    ruin_threshold=0.50,
    seed=0,
    as_of=None,
    label=SYNTHETIC,
    **engine_options,
):
    """Train-only predeclared selection. Final test gates the claim.

    Stitched walk-forward metrics use the minimum bar coverage across test folds.
    """
    capital = capital or CapitalConfig()
    if label not in {SYNTHETIC, HISTORICAL}:
        raise ValueError("invalid provenance label")
    validate_holding_bars(max_holding_bars)
    if min(min_trades, block_size, samples, random_trials) < 1:
        raise ValueError("validation sample and window sizes must be positive")
    if as_of is not None and as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    markets = series
    if not markets or len({market.symbol for market in markets}) != len(markets):
        raise ValueError("strategy validation requires unique symbols")
    if len({market.timeframe for market in markets}) != 1:
        raise ValueError("strategy validation requires one timeframe")
    if spy is None:
        spy = next((market for market in markets if market.symbol == "SPY"), None)
    else:
        if spy.timeframe != markets[0].timeframe:
            raise ValueError("SPY benchmark must use the evaluation timeframe")

    if grid is None:
        grid = parameter_grid(strategy)
    if not 1 <= len(grid) <= 9 or any(candidate.name != strategy.name for candidate in grid):
        raise ValueError("declare 1–9 parameterizations of the same strategy")
    market_ends = {
        market.symbol: bar_end_times(market.snapshot(as_of).bars, market.asset_class, market.timeframe)
        for market in markets
    }
    times = sorted({at for ends in market_ends.values() for at in ends})
    options = dict(engine_options, label=label, max_holding_bars=max_holding_bars)

    def entry_deadlines(start, end):
        deadlines = {}
        for symbol, ends in market_ends.items():
            final = int(ends.searchsorted(end, side="right"))
            deadlines[symbol] = ends.iloc[final - max_holding_bars - 1] if final > max_holding_bars else start
        return deadlines

    def run(candidate, window, *, amount=capital.starting_capital_usd):
        if not window:
            return None
        start, end = times[window.start], times[window.stop - 1]
        return run_backtest(
            markets,
            candidate,
            capital=capital.model_copy(update={"starting_capital_usd": amount}),
            trade_start=start,
            as_of=end,
            entry_cutoffs=entry_deadlines(start, end),
            **options,
        )

    def choose(window):
        results = [run(candidate, window) for candidate in grid]
        scores = [summarize(result, min_trades=min_trades, period_block=block_size) for result in results]
        best = max(range(len(grid)), key=lambda index: scores[index]["net_return"])
        return (
            grid[best],
            [
                {"params": c.params_dict(), "net_return": row["net_return"], "drawdown": row["max_drawdown"]}
                for c, row in zip(grid, scores, strict=True)
            ],
            scores[best],
        )

    def describe(window, result):
        return {
            "start": times[window.start] if window else None,
            "end": times[window.stop - 1] if window else None,
            "bars": len(window),
            "metrics": summarize(result, min_trades=min_trades, period_block=block_size) if result else None,
        }

    unavailable = claim_verdict([], 0, None, None, [], min_trades=min_trades)
    report = {
        "label": label,
        "survivorship_bias": SURVIVORSHIP,
        "purge_and_embargo_bars": max_holding_bars,
        "claim": asdict(
            ClaimVerdict(failed_gates=(*unavailable.failed_gates, "no usable chronological test window"))
        ),
        "data": {
            m.symbol: {
                "bars": len(market_ends[m.symbol]),
                "start": m.bars["ts"].iloc[0] if len(market_ends[m.symbol]) else None,
                "end": market_ends[m.symbol].iloc[-1] if len(market_ends[m.symbol]) else None,
            }
            for m in markets
        },
    }
    if not times:
        return report
    train, validation, test = chronological_split(len(times), max_holding_bars, fractions)
    if not train:
        return report
    selected, sensitivity, train_score = choose(train)
    validation_run, test_run = run(selected, validation), run(selected, test)
    report.update(
        selected_params=selected.params_dict(),
        train=describe(train, None) | {"metrics": train_score},
        validation=describe(validation, validation_run),
        test=describe(test, test_run),
        parameter_sensitivity=sensitivity,
    )

    walk, walk_results = [], []
    initial_train = train_bars if train_bars is not None else max(1, len(times) // 2)
    test_size = test_bars if test_bars is not None else max(1, len(times) // 6)
    amount = capital.starting_capital_usd
    for window_train, window_test in walk_forward_windows(
        len(times), initial_train, test_size, max_holding_bars, anchored=anchored
    ):
        candidate, _, _ = choose(window_train)
        tested = run(candidate, window_test, amount=amount)
        if tested.ledger:
            amount = tested.ledger[-1].equity
        walk_results.append(tested)
        walk.append(
            {
                "train": describe(window_train, None),
                "test": describe(window_test, tested),
                "bar_coverage": tested.bar_coverage,
                "params_selected_on_train": candidate.params_dict(),
            }
        )
        if amount <= 0:
            break
    if walk_results:
        first = walk_results[0]
        stitched_ledger = []
        stitched_marks = []
        cumulative_costs = 0.0
        for part in walk_results:
            stitched_marks.extend(
                replace(
                    row, costs=row.costs + cumulative_costs, gross_equity=row.gross_equity + cumulative_costs
                )
                for row in part.risk_marks
            )
            stitched_ledger.extend(
                replace(
                    row, costs=row.costs + cumulative_costs, gross_equity=row.gross_equity + cumulative_costs
                )
                for row in part.ledger
            )
            cumulative_costs = stitched_ledger[-1].costs
        stitched = replace(
            first,
            ledger=stitched_ledger,
            risk_marks=stitched_marks,
            expected_return_times=tuple(at for part in walk_results for at in part.expected_return_times),
            bar_coverage=min(part.bar_coverage for part in walk_results),
            trades=[t for result in walk_results for t in result.trades],
            asset_classes=tuple(sorted({asset for result in walk_results for asset in result.asset_classes})),
        )
        walk_metrics = summarize(stitched, min_trades=min_trades, period_block=block_size)
    else:
        walk_metrics = None
    report["walk_forward"] = {"anchored": anchored, "windows": walk, "stitched": walk_metrics}
    if test_run is None:
        return report

    start, end = times[test.start], times[test.stop - 1]
    baseline_opts = {key: value for key, value in engine_options.items() if key == "costs"} | {"label": label}
    sma_opts = dict(options)
    sma_opts.pop("max_cost_to_reward", None)
    sma_opts["max_holding_bars"] = len(times) + 1
    sma = run_backtest(
        markets,
        _Baseline("sma_20_50"),
        capital=capital,
        trade_start=start,
        as_of=end,
        brackets_enabled=False,
        max_cost_to_reward=None,
        **sma_opts,
    )
    benchmarks = {
        "cash": {"label": label, "net_return": 0.0, "starting_capital": capital.starting_capital_usd},
        "sma_20_50": summarize(sma, min_trades=min_trades),
        "buy_and_hold": {
            market.symbol: summarize(
                _buy_hold(market, start, end, capital, **baseline_opts), min_trades=min_trades
            )
            for market in markets
        },
        "spy": summarize(_buy_hold(spy, start, end, capital, **baseline_opts), min_trades=min_trades)
        if spy is not None and len(spy.bars)
        else None,
    }
    random = _random_benchmark(
        markets,
        selected,
        test_run,
        start,
        end,
        seed=seed,
        trials=random_trials,
        capital=capital,
        engine_options=options,
        deadlines=entry_deadlines(start, end),
    )
    path, returns, _ = equity_returns(test_run)
    marked, _, coverage = return_clock(test_run)
    clusters = defaultdict(list)
    for trade in test_run.trades:
        index = int(marked.index.searchsorted(pd.Timestamp(trade.exit_at)))
        clusters[index].append(trade.net_pnl)
    groups = [clusters[i] for i in range(len(marked))] if len(marked) not in clusters else []
    bootstrap = bootstrap_report(
        returns if coverage["coverage"] == 1 else [],
        [sum(group) for group in groups],
        trade_counts=[len(group) for group in groups],
        block_size=block_size,
        samples=samples,
        seed=seed,
        ruin_threshold=ruin_threshold,
    )
    verdict = claim_verdict(
        test_run.trades,
        path[-1] / path[0] - 1,
        bootstrap["expected_value_usd_ci"],
        random["p_value"],
        np.diff(path),
        min_trades=min_trades,
    )
    if report["test"]["metrics"]["insufficient_sample"]:
        verdict = ClaimVerdict(
            NO_CLAIM, (*verdict.failed_gates, "insufficient independent OOS periods or trades")
        )
    report.update(
        benchmarks=benchmarks | {"random_entry": random}, bootstrap=bootstrap, claim=asdict(verdict)
    )
    return report
