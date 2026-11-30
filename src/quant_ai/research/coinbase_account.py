"""Offline $100 Coinbase spot sizing using the registered account-study engine."""

import hashlib
import json
from dataclasses import asdict
from itertools import product
from time import perf_counter

import pandas as pd

from quant_ai.backtest import HISTORICAL, NO_CLAIM
from quant_ai.backtest.validation import _buy_hold, chronological_split
from quant_ai.dashboard.calc import benchmark_curve
from quant_ai.data.calendar import bar_end_times, expected_bar_starts
from quant_ai.data.models import BAR_COLUMNS, AssetClass, Timeframe
from quant_ai.data.store import MarketStore
from quant_ai.research import account, evaluate, phase6d
from quant_ai.research.snapshot import MANIFEST, verify_snapshot


def _spot_grid(quick):
    sizes = account.QUICK_POSITIONS if quick else range(1, 101)
    allocations = account.QUICK_ALLOCATIONS if quick else range(1, 101)
    return [
        account.Configuration(size, allocation, "spot", 1) for size, allocation in product(sizes, allocations)
    ]


def _spot_path(result, clock, initial):
    values = pd.Series(
        [mark.equity for mark in result.ledger],
        index=pd.DatetimeIndex([mark.at for mark in result.ledger]),
        dtype=float,
    )
    return (
        values.reindex(clock, method="ffill").fillna(initial)
        if len(values)
        else pd.Series(initial, index=clock)
    )


def _spy_path(bars, clock):
    if bars.empty:
        return None
    start, end = clock[0], clock[-1]
    ends = pd.DatetimeIndex(bar_end_times(bars, AssetClass.ETF, Timeframe.D1))
    expected_opens = expected_bar_starts(AssetClass.ETF, Timeframe.D1, start - pd.Timedelta(days=10), end)
    expected_ends = pd.DatetimeIndex(
        bar_end_times(pd.DataFrame({"ts": expected_opens}), AssetClass.ETF, Timeframe.D1)
    )
    expected = expected_ends[expected_ends <= end]
    first = expected.searchsorted(start, side="right") - 1
    required = expected[first:]
    if first < 0 or not len(required) or not required.isin(ends).all():
        return None
    anchor = ends.searchsorted(start, side="right") - 1
    stop = ends.searchsorted(end, side="right")
    if anchor < 0 or stop - anchor < 2:
        return None
    prices = bars.iloc[anchor:stop]
    values = benchmark_curve(prices, account.BASE, reinvest_dividends=True)
    if len(values) != len(prices) or values.iloc[0] <= 0:
        return None
    values.index = ends[anchor:stop]
    # Normalize the inception close, including any distributions already paid by that close.
    return (values * (account.BASE / values.iloc[0])).reindex(clock, method="ffill")


def _path_report(path, quick):
    return account.period_distribution(
        path, samples=29 if quick else evaluate.SAMPLES, periods_per_year=365
    ) | {
        "daily_equity": {at.isoformat(): float(value) for at, value in path.items()},
    }


def _benchmarks(sources, spy, start, end, quick, costs):
    clock = pd.date_range(start, end, freq="D")
    paths = {"cash": pd.Series(account.BASE, index=clock)}
    status = {}
    if (spy_path := _spy_path(spy, clock)) is not None:
        paths["SPY_total_return"] = spy_path
    else:
        status["SPY_total_return"] = {"status": "unavailable: local SPY lacks matched completed sessions"}
    names = {
        "BTC_buy_and_hold": ["BTC/USD"],
        "ETH_buy_and_hold": ["ETH/USD"],
        "equal_weight_buy_and_hold": sorted(sources),
    }
    for name, symbols in names.items():
        members = [s for s in symbols if s in sources and sources[s].ends.iloc[0] <= start]
        if not members:
            status[name] = {"status": "unavailable at inception"}
            continue
        sleeve = account.BASE / len(members)
        capital = evaluate.CAPITAL.model_copy(update={"starting_capital_usd": sleeve})
        result = []
        for symbol in members:
            replay = _buy_hold(sources[symbol].market, start, end, capital, costs=costs, label=HISTORICAL)
            result.append(_spot_path(replay, clock, sleeve))
            status.setdefault(name, {"members": members, "fill_status": {}})["fill_status"][symbol] = (
                replay.benchmark_status
            )
        paths[name] = pd.concat(result, axis=1).sum(axis=1)
    reports = {name: _path_report(path, quick) | status.get(name, {}) for name, path in paths.items()}
    return reports | {name: details for name, details in status.items() if name not in paths}, clock


def run(root, manifest, spy_root, *, quick, symbol=None, checkpoint=None):
    started = perf_counter()
    registered = phase6d.protocol()
    if registered["upstream_evaluation_sha256"] != evaluate.PROTOCOL_HASH:
        raise ValueError("upstream evaluation protocol changed")
    if spy_root is None or verify_snapshot(spy_root)["venue"] != "yahoo":
        raise ValueError("Coinbase account requires a verified local Yahoo --spy-snapshot")
    spy = MarketStore(spy_root, read_only=True, initialize_catalog=False).read(
        "yahoo", "SPY", Timeframe.D1, columns=BAR_COLUMNS, relabel=False
    )
    # Load the full local daily benchmark universe even when sizing is sharded.
    prepared, _ = evaluate.coinbase_markets(root, False, timeframes=(Timeframe.D1,))
    daily = {ticker: source for (ticker, _), source in prepared.items()}
    costs = evaluate.coinbase_costs(registered)
    configs = _spot_grid(quick)
    selected_symbols = [symbol] if symbol else ["BTC/USD"] if quick else sorted(daily)
    if not set(selected_symbols) <= daily.keys():
        raise ValueError("account symbol is absent or fails snapshot validation")
    strategy_candidates = sum(map(len, evaluate.CANDIDATES))
    # Upper bound includes the full strategy/style/exit search and up to three fold fits per search.
    family = len(daily) * (10_000 + strategy_candidates * (2 + 2 * 5 * 4) + 2)
    snapshot_hash = hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest()
    spy_hash = hashlib.sha256((spy_root / MANIFEST).read_bytes()).hexdigest()
    key = evaluate._checkpoint_key(f"{snapshot_hash}:{spy_hash}:{symbol}", quick)
    progress = {"key": key, "grid": {}, "benchmarks": {}}
    if checkpoint is not None and checkpoint.exists():
        progress = json.loads(checkpoint.read_bytes())
        if progress["key"] != key:
            raise ValueError("Coinbase account checkpoint inputs changed. Use a new output directory.")
    grid, benchmarks = progress["grid"], progress["benchmarks"]
    for ticker in selected_symbols:
        if ticker in grid:
            continue
        cell = evaluate.Cell(
            "swing",
            ticker,
            Timeframe.D1,
            {ticker: daily[ticker]},
            account.ACCOUNT_STYLE[2],
            False,
            quick,
            costs,
        )
        train, validation, final = chronological_split(len(cell.times), cell.purge, evaluate.FRACTIONS)
        if not (train and validation and final):
            grid[ticker] = {"status": "empty purged windows"}
            continue
        (strategy, hold), _, _, selection = account._strategy_fit(cell, train, validation)
        report = account.select_configuration(cell, strategy.strategy, hold, configs)
        prepared_strategy = evaluate.PreparedStrategy(strategy.strategy, cell.series)
        start, end = cell.dates(final)
        comparators, clock = _benchmarks(daily, spy, start, end, quick, costs)
        benchmarks[ticker] = comparators
        scenarios = []
        for row in account._grid_holdout(cell, prepared_strategy, hold, report, family):
            config = account.Configuration(**row["configuration"])
            replay = account._grid_replay(cell, prepared_strategy, hold, start, end, config)
            equity = _spot_path(replay, clock, account.BASE)
            distributions = _path_report(equity, quick)
            spy_return = comparators["SPY_total_return"].get("net_return")
            excess = distributions["net_return"] - spy_return if spy_return is not None else None
            row["distributions"] = distributions
            row["excess_return_vs_SPY_total_return"] = excess
            row["trade_ledger"] = [asdict(trade) for trade in replay.trades]
            row["equity_curve"] = [{"at": mark.at, "equity": mark.equity} for mark in replay.ledger]
            row["spot_liquidation_probability"] = 0.0
            if excess is None or excess <= 0:
                row["claim"]["failed_gates"].append("positive matched-period SPY excess return unavailable")
                row["claim"]["verdict"] = NO_CLAIM
            scenarios.append(row)
        qualified = next((row for row in scenarios if row["claim"]["verdict"] != NO_CLAIM), None)
        decision = {
            "cash_only": qualified is None,
            "net_return": qualified["distributions"]["net_return"] if qualified else 0.0,
            "reason": "No development-selected configuration passed the holdout gates"
            if not qualified
            else None,
        }
        grid[ticker] = report | {
            "decision": decision,
            "symbols": [ticker],
            "strategy": strategy.name,
            "strategy_selection": selection,
            "holdout": scenarios,
            "start": start,
            "end": end,
        }
        if checkpoint is not None:
            evaluate._save_checkpoint(checkpoint, progress)
        print(f"{ticker} sizing complete. {len(configs)} configurations.", flush=True)
    return {
        "schema_version": 1,
        "venue": "coinbase",
        "quick": quick,
        "protocol": registered,
        "protocol_hash": phase6d.PROTOCOL_HASH,
        "snapshot_manifest_hash": snapshot_hash,
        "spy_snapshot_manifest_hash": spy_hash,
        "snapshot_created_at": manifest["created_at"],
        **evaluate._code_provenance(),
        "grid_trial_count": len(configs) * sum("trials" in row for row in grid.values()),
        "family_size": family,
        "claim": next(
            (
                scenario["claim"]["verdict"]
                for cell in grid.values()
                for scenario in cell.get("holdout", ())
                if scenario["claim"]["verdict"] != NO_CLAIM
            ),
            NO_CLAIM,
        ),
        "portfolio_symbols": selected_symbols,
        "profiles": {},
        "grid": grid,
        "benchmarks": benchmarks,
        "assumptions": {
            "profile": "aggressive",
            "capital_usd": account.BASE,
            "max_spot_leverage": 1,
            "capital_policy": "cash when no configuration passes the existing selection and holdout gates",
            "costs": costs.model_dump(mode="json"),
            "financing": "none for spot",
            "spy": "completed NYSE closes and Yahoo dividends reinvested, with UTC as-of bounds",
            "availability": "crypto margin and perpetuals are hypothetical and excluded for unverified terms",
        },
        "timings_seconds": {"total": perf_counter() - started},
    }


def report_markdown(report):
    lines = [
        "# Coinbase $100 spot account study",
        "",
        f"**{report['claim']}**",
        "",
        f"Phase 6D protocol SHA-256 `{report['protocol_hash']}`.",
        f"Evaluated {report['grid_trial_count']} size/allocation configurations.",
        "The study uses 1× spot and zero financing. Cash spot has no exchange liquidation mechanism.",
        "",
        "| Symbol | Final-test scenario | Net return | SPY excess | Drawdown | Trades |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for symbol, cell in report["grid"].items():
        if cell.get("decision", {}).get("cash_only"):
            lines.append(f"| {symbol} | Gated cash | 0 | — | 0 | 0 |")
        for row in cell.get("holdout", ()):
            label = "Development-selected" if row["frozen_selection"] else "Descriptive $100 request"
            lines.append(
                f"| {symbol} | {label} | {evaluate._fmt(row['metrics']['net_return'])} | "
                f"{evaluate._fmt(row['excess_return_vs_SPY_total_return'])} | "
                f"{evaluate._fmt(row['metrics']['max_drawdown'])} | {row['metrics']['trade_count']} |"
            )
    return "\n".join(lines) + "\n"
