"""Chronological evaluation, resampling and benchmarks for strategy research."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from math import isfinite

import numpy as np

from quant_ai.backtest import HISTORICAL, NO_CLAIM, SURVIVORSHIP, SYNTHETIC
from quant_ai.backtest.engine import MarketSeries, run_backtest
from quant_ai.backtest.metrics import drawdown, equity_returns, summarize
from quant_ai.config import CapitalConfig
from quant_ai.data.calendar import bar_end_times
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


def moving_blocks(values, *, block_size=5, samples=999, seed=0):
    """Sample consecutive non-circular blocks with replacement, then cut to length."""
    values = np.asarray(values, dtype=float)
    if values.ndim != 1 or not np.isfinite(values).all() or not 1 <= block_size <= len(values):
        raise ValueError("require finite data and a block size between one and the sample length")
    if samples < 1:
        raise ValueError("samples must be positive")
    count = (len(values) + block_size - 1) // block_size
    starts = np.random.default_rng(seed).integers(0, len(values) - block_size + 1, size=(samples, count))
    indices = (starts[:, :, None] + np.arange(block_size)).reshape(samples, -1)
    return values[indices[:, : len(values)]]


def _interval(values):
    return np.quantile(values, [0.025, 0.975]).tolist()


def bootstrap_report(period_returns, trade_pnl, *, block_size=5, samples=999, seed=0, ruin_threshold=0.50):
    """Ruin is first passage below a fraction of initial equity on a resampled path."""
    if not 0 < ruin_threshold < 1 or min(block_size, samples) < 1:
        raise ValueError("invalid bootstrap configuration")
    returns, pnl = np.asarray(period_returns), np.asarray(trade_pnl)
    result = {
        "sample_size": len(returns),
        "trade_sample_size": len(pnl),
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
    if len(pnl) >= 2 * block_size:
        draws = moving_blocks(pnl, block_size=block_size, samples=samples, seed=seed + 1)
        result["expected_value_usd_ci"] = _interval(draws.mean(axis=1))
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
    first, last_open = ends.searchsorted(start), market.bars["ts"].searchsorted(end, side="left") - 1
    # Predetermined last observed open liquidation puts both sides' costs in the benchmark.
    entries, exits = ([first], [last_open - 1]) if first + 1 < last_open else ([], [])
    benchmark_capital = capital.model_copy(
        update={"max_position_pct_of_equity": 100, "min_cash_reserve_pct": 0}
    )
    return run_backtest(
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


def _random_benchmark(markets, actual, start, end, *, seed, trials, capital, engine_options):
    """Draw feasible exact symbol/holding-bar matches. Compare full marked portfolio returns."""
    durations = defaultdict(list)
    for t in actual.trades:
        durations[t.symbol].append(t.holding_bars)
    metadata = {
        "requested_trials": trials,
        "seed": seed,
        "assumption": "random feasible long entries matched to closed-trade symbol and holding-bar counts",
    }
    if not durations:
        return metadata | {"p_value": None, "rank": None, "matched_trials": 0, "net_returns": []}
    rng = np.random.default_rng(seed)
    candidates = {}
    for market in markets:
        ends = bar_end_times(market.bars, market.asset_class, market.timeframe)
        first = int(ends.searchsorted(start))
        last = int(ends.searchsorted(end, side="right")) - 1
        candidates[market.symbol] = (first + 1, last)
    observed = summarize(actual)["net_return"]
    net_returns = []
    for _ in range(trials * 2):
        sampled = []
        feasible = True
        for market in markets:
            first, last = candidates[market.symbol]
            occupied = set()
            entries, exits = [], []
            for duration in rng.permutation(durations.get(market.symbol, [])):
                # Occupied bars include the exit open. One strategy position per symbol.
                allowed = [
                    i
                    for i in range(first, last - duration + 1)
                    if occupied.isdisjoint(range(i, i + duration + 1))
                ]
                if not allowed:
                    feasible = False
                    break
                i = int(rng.choice(allowed))
                occupied.update(range(i, i + duration + 1))
                entries.append(i - 1)
                exits.append(i + duration - 1)
            if not feasible:
                break
            sampled.append(_with_schedule(market, entries, exits))
        if not feasible:
            continue
        result = run_backtest(
            sampled,
            _Baseline("random_entry"),
            capital=capital,
            trade_start=start,
            as_of=end,
            brackets_enabled=False,
            max_cost_to_reward=None,
            **engine_options,
        )
        matched = Counter((t.symbol, t.holding_bars) for t in result.trades)
        if matched != Counter((t.symbol, t.holding_bars) for t in actual.trades) or result.pending_orders:
            continue
        net_returns.append(result.ledger[-1].equity / result.starting_capital - 1)
        if len(net_returns) >= trials:
            break
    rank = 1 + sum(r >= observed for r in net_returns) if net_returns else None
    return metadata | {
        "p_value": rank / (len(net_returns) + 1) if rank is not None else None,
        "rank": rank,
        "matched_trials": len(net_returns),
        "net_returns": net_returns,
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
    """Train-only predeclared selection. Validation is diagnostic. Final test gates the claim."""
    capital = capital or CapitalConfig()
    if label not in {SYNTHETIC, HISTORICAL}:
        raise ValueError("invalid provenance label")
    if min(max_holding_bars, min_trades, block_size, samples, random_trials) < 1:
        raise ValueError("validation sample and window sizes must be positive")
    if as_of is not None and as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    markets = [market.snapshot(as_of) for market in series]
    if not markets or len({market.symbol for market in markets}) != len(markets):
        raise ValueError("strategy validation requires unique symbols")
    if len({market.timeframe for market in markets}) != 1:
        raise ValueError("strategy validation requires one timeframe")
    if spy is None:
        spy = next((market for market in markets if market.symbol == "SPY"), None)
    else:
        if spy.timeframe != markets[0].timeframe:
            raise ValueError("SPY benchmark must use the evaluation timeframe")
        spy = spy.snapshot(as_of)
    if grid is None:
        grid = parameter_grid(strategy)
    if not 1 <= len(grid) <= 9 or any(candidate.name != strategy.name for candidate in grid):
        raise ValueError("declare 1–9 parameterizations of the same strategy")
    market_ends = {
        market.symbol: bar_end_times(market.bars, market.asset_class, market.timeframe) for market in markets
    }
    times = sorted({at for ends in market_ends.values() for at in ends})
    options = dict(engine_options, label=label, max_holding_bars=max_holding_bars)

    def run(candidate, window, *, amount=capital.starting_capital_usd):
        if not window:
            return None
        start, end = times[window.start], times[window.stop - 1]
        deadlines = {}
        for symbol, ends in market_ends.items():
            # Fit the entry, max hold, and next-open exit within each series's window.
            final = int(ends.searchsorted(end, side="right"))
            deadlines[symbol] = ends.iloc[final - max_holding_bars - 1] if final > max_holding_bars else start
        return run_backtest(
            markets,
            candidate,
            capital=capital.model_copy(update={"starting_capital_usd": amount}),
            trade_start=start,
            as_of=end,
            entry_cutoffs=deadlines,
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
                "bars": len(m.bars),
                "start": m.bars["ts"].iloc[0] if len(m.bars) else None,
                "end": bar_end_times(m.bars, m.asset_class, m.timeframe).iloc[-1] if len(m.bars) else None,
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
                "params_selected_on_train": candidate.params_dict(),
            }
        )
        if amount <= 0:
            break
    if walk_results:
        first = walk_results[0]
        stitched_ledger = []
        cumulative_costs = 0.0
        for part in walk_results:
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
    random_options = dict(sma_opts, max_holding_bars=max_holding_bars)
    random = _random_benchmark(
        markets,
        test_run,
        start,
        end,
        seed=seed,
        trials=random_trials,
        capital=capital,
        engine_options=random_options,
    )
    path, returns, _ = equity_returns(test_run)
    bootstrap = bootstrap_report(
        returns,
        [t.net_pnl for t in test_run.trades],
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
