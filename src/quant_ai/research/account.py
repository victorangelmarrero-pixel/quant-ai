"""Offline $100 account grid and return distributions on a verified Yahoo snapshot."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import asdict, dataclass, replace
from itertools import product
from math import ceil
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from quant_ai.backtest import HISTORICAL, HYPOTHETICAL, NO_CLAIM
from quant_ai.backtest.costs import MIN_ORDER_TOLERANCE_USD
from quant_ai.backtest.engine import run_backtest
from quant_ai.backtest.leverage import (
    expected_shortfall,
    leverage_metrics,
    ruin_bootstrap,
    run_leveraged,
    supports_instrument,
)
from quant_ai.backtest.metrics import _longest, drawdown
from quant_ai.backtest.optimizer import (
    PROFILES,
    REJECT_LEVERAGE,
    ResearchChoice,
    _choose,
    _paired_ci,
    leverage_gate,
)
from quant_ai.backtest.smallaccount import pareto_efficient
from quant_ai.backtest.validation import (
    _buy_hold,
    _random_benchmark,
    chronological_split,
    claim_verdict,
    walk_forward_windows,
)
from quant_ai.config import INSTRUMENT_RULES, LeverageConfig, PortfolioConfig
from quant_ai.data.calendar import NY
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.research import evaluate as protocol
from quant_ai.research.snapshot import MANIFEST, verify_snapshot
from quant_ai.risk import EdgeEvidence, EvidenceStatus, RiskEngine
from quant_ai.risk.assumptions import report_assumptions
from quant_ai.risk.engine import cost_identity

POSITIONS = (1, 2, 5, 10, 15, 20, 25, 50, 75, 100)
ALLOCATIONS = (1, 2, 5, 10, 20, 25, 33, 50, 75, 100)
QUICK_POSITIONS = (1, 20, 100)
QUICK_ALLOCATIONS = (1, 25, 100)
ACTUAL_LEVERAGED_ETFS = frozenset({"TQQQ", "SQQQ", "SOXL", "SOXS", "UPRO", "SPXU"})
RUIN_FLOORS = (20, 5)
RANDOM_TRIAL_BUDGET = 5999
QUICK_DAILY_SESSIONS = 1000
REPLAY_BOOTSTRAP_DRAWS = 49
QUICK_REPLAY_BOOTSTRAP_DRAWS = 9
LEVERAGE = LeverageConfig(leverage_simulation_enabled=True, max_simulated_leverage=10)
BASE = protocol.CAPITAL.starting_capital_usd


@dataclass(frozen=True)
class Configuration:
    position_usd: int
    allocation_pct: int
    instrument: str
    multiplier: int

    @property
    def exposure(self):
        multiplier = self.multiplier if self.instrument in {"margin", "perp"} else 1
        return min(self.position_usd, self.allocation_pct * BASE / 100) * multiplier

    @property
    def minimum_failure(self):
        rules = INSTRUMENT_RULES[self.instrument]
        multiplier = self.multiplier if self.instrument in {"margin", "perp"} else 1
        minimum = max(rules.min_order_usd, rules.min_collateral_usd * multiplier)
        if self.exposure < minimum - MIN_ORDER_TOLERANCE_USD:
            return f"initial request below assumed minimum notional of ${minimum:g}"
        return None


def configurations(market, *, actual_fund=False, hypothetical_margin=False, quick=False):
    actual_fund |= market.symbol in ACTUAL_LEVERAGED_ETFS
    instruments = ["spot"]
    if not actual_fund:
        instruments.extend(
            key
            for key in ("leveraged_etf", "margin", "perp")
            if (key != "margin" or hypothetical_margin) and supports_instrument(market, key)
        )
    positions = QUICK_POSITIONS if quick else POSITIONS
    allocations = QUICK_ALLOCATIONS if quick else ALLOCATIONS
    return [
        Configuration(position, allocation, key, multiple)
        for key in instruments
        for position, allocation, multiple in product(
            positions, allocations, range(1 if key == "spot" else 2, INSTRUMENT_RULES[key].max_leverage + 1)
        )
    ]


def _returns(values, initial):
    equity = np.r_[initial, values]
    return np.divide(np.diff(equity), equity[:-1], out=np.zeros(len(values)), where=equity[:-1] > 0)


def _summary(returns):
    if not len(returns):
        return dict.fromkeys(
            ("mean", "median", "p5", "p25", "p75", "p95", "worst", "best", "hit_rate", "probability_losing")
        ) | {"count": 0}
    return dict(
        zip(
            ("p5", "p25", "median", "p75", "p95"),
            map(float, np.quantile(returns, [0.05, 0.25, 0.50, 0.75, 0.95])),
            strict=True,
        )
    ) | {
        "count": len(returns),
        "mean": float(returns.mean()),
        "worst": float(returns.min()),
        "best": float(returns.max()),
        "hit_rate": float(np.mean(returns > 0)),
        "probability_losing": float(np.mean(returns < 0)),
    }


def _wilson(hits, samples):
    share = hits / samples
    z = 1.95996398454
    denominator = 1 + z**2 / samples
    center = (share + z**2 / (2 * samples)) / denominator
    radius = z * np.sqrt(share * (1 - share) / samples + z**2 / (4 * samples**2)) / denominator
    return {"probability": share, "ci95": [max(0.0, center - radius), min(1.0, center + radius)]}


def _resampled_minima(returns, horizon, samples, *, adverse=None, liquidations=None, circular=True):
    block = protocol.BLOCK
    if len(returns) < 2 * block:
        return None, None
    if circular:
        limit = len(returns)
        eligible = np.arange(limit)
    else:
        # Preserve the sequence inside each supplied contiguous segment.
        eligible = np.asarray(circular, dtype=int)
        if not len(eligible):
            return None, None
    rng = np.random.default_rng(protocol.SEED)
    starts = rng.choice(eligible, size=(samples, (horizon + block - 1) // block))
    indices = ((starts[..., None] + np.arange(block)) % len(returns)).reshape(samples, -1)[:, :horizon]
    closes = np.cumprod(1 + returns[indices], axis=1)
    if adverse is None:
        return closes.min(axis=1), None
    previous = np.column_stack((np.ones(samples), closes[:, :-1]))
    return np.minimum(closes, previous * adverse[indices]).min(axis=1), liquidations[indices].any(axis=1)


def period_distribution(
    path, *, initial=BASE, samples=protocol.SAMPLES, segment_lengths=None, periods_per_year=252
):
    """Summarize completed closes and retain partial ISO weeks and calendar months."""
    index = path.index
    daily = _returns(path.to_numpy(), initial)
    iso = index.isocalendar()
    weekly = path.groupby([iso.year, iso.week]).last().to_numpy()
    monthly = path.groupby([index.year, index.month]).last().to_numpy()
    dd = drawdown(np.r_[initial, path.to_numpy()])
    starts = True
    if segment_lengths is not None:
        ends = np.cumsum([0, *segment_lengths])
        starts = [i for a, b in zip(ends, ends[1:], strict=False) for i in range(a, b - protocol.BLOCK + 1)]
    loss = {}
    for years in (1, 3):
        lows, _ = _resampled_minima(daily, years * periods_per_year, samples, circular=starts)
        loss[str(years)] = {
            str(pct): None
            if lows is None
            else _wilson(int(np.count_nonzero(lows <= (100 - pct) / 100)), samples)
            for pct in (20, 50, 80)
        }
    return {
        "daily": _summary(daily),
        "weekly": _summary(_returns(weekly, initial)),
        "monthly": _summary(_returns(monthly, initial)),
        "max_drawdown": float(dd.max()),
        "longest_drawdown_sessions": _longest(dd > 1e-12),
        "loss_first_passage": loss,
        "net_return": float(path.iloc[-1] / initial - 1) if len(path) else 0.0,
        "ending_equity_usd": float(path.iloc[-1]) if len(path) else initial,
    }


def _session_path(result, clock, initial):
    marks = pd.Series(
        [row.equity for row in result.risk_marks],
        index=pd.DatetimeIndex([row.at for row in result.risk_marks]),
        dtype=float,
    )
    if marks.empty:
        return pd.Series(initial, index=clock)
    marks.index = marks.index.tz_convert(NY).tz_localize(None).normalize()
    return marks.groupby(level=0).last().reindex(clock, method="ffill").fillna(initial)


def _execution_options(cell, strategy, hold, start, end):
    deadlines = {}
    for symbol, source in cell.series.items():
        closed = int(source.ends.searchsorted(end, side="right"))
        deadlines[symbol] = source.ends.iloc[closed - hold - 1] if closed > hold else start
    return {
        "trade_start": start,
        "as_of": end,
        "max_holding_bars": hold,
        "entry_cutoffs": deadlines,
        "flat_by_session_close": cell.flat,
        "costs": cell.costs,
        "label": HISTORICAL,
        "_feature_cache": strategy.cache(cell.markets, end),
    }


def _return_path_risk(result, *, samples):
    if not result.risk_marks:
        return {"samples": 0, "ruin": None, "liquidation_probability": None, "underwater_sessions": 0}
    marks = pd.Series(
        [row.equity for row in result.risk_marks],
        index=pd.DatetimeIndex([row.at for row in result.risk_marks]),
    )
    days = marks.index.tz_convert(NY).normalize()
    daily = marks.groupby(days).last()
    previous = np.r_[result.starting_capital, daily.to_numpy()[:-1]]
    low = marks.groupby(days).min().to_numpy()
    adverse = np.divide(low, previous, out=np.zeros(len(low)), where=previous > 0)
    liquidations = pd.DatetimeIndex(
        [
            pd.Timestamp(t.exit_at).tz_convert(NY).normalize()
            for t in result.trades
            if t.exit_reason.startswith("liquidation")
        ]
    )
    lows, events = _resampled_minima(
        _returns(daily.to_numpy(), result.starting_capital),
        min(252, len(daily)),
        samples,
        adverse=adverse,
        liquidations=daily.index.isin(liquidations),
    )
    return {
        "samples": samples if lows is not None else 0,
        "horizon_sessions": min(252, len(daily)),
        "underwater_sessions": int(np.count_nonzero(drawdown(np.r_[result.starting_capital, daily]) > 1e-12)),
        "ruin": None
        if lows is None
        else {
            str(floor): _wilson(int(np.count_nonzero(lows < floor / BASE)), samples) for floor in RUIN_FLOORS
        },
        "liquidation_probability": None if events is None else _wilson(int(events.sum()), samples),
    }


def _grid_metrics(result, config, quick):
    metrics = leverage_metrics(result, period_block=protocol.BLOCK)
    entries = protocol._entry_notionals(result.fills)
    gross = sum(trade.gross_pnl for trade in result.trades)
    risk = _return_path_risk(result, samples=29 if quick else protocol.SAMPLES)
    trade_bps = [1e4 * trade.net_pnl / entries[trade.symbol, trade.entry_at] for trade in result.trades]
    charges = sum(t.gross_pnl - t.net_pnl for t in result.trades)
    minimum = min((mark.equity for mark in result.risk_marks), default=BASE)
    return {
        **{
            key: metrics[key]
            for key in (
                "net_return",
                "net_expectancy_usd",
                "max_drawdown",
                "max_drawdown_duration",
                "period_cvar_05",
                "liquidation_count",
                "shortfall_beyond_collateral",
                "gap_stress_usd",
                "trade_count",
                "return_clock",
                "insufficient_sample",
                "calmar",
                "sortino",
                "average_capital_committed",
                "capital_efficiency",
                "borrow_drag_usd",
                "funding_drag_usd",
                "rejections",
            )
        },
        "observed_ruin": minimum < 20 or bool(getattr(result, "ruin", False)),
        "resampled_ruin_fraction": risk["ruin"]["20"]["probability"] if risk["ruin"] is not None else None,
        "resampling": risk,
        "underwater_sessions": risk["underwater_sessions"],
        "gap_shortfall_usd": sum(
            getattr(trade, "shortfall_beyond_collateral", 0)
            for trade in result.trades
            if trade.exit_reason in {"liquidation_gap", "stop_gap"}
        ),
        "expectancy_bps": float(np.mean(trade_bps)) if trade_bps else None,
        "trade_cvar_05_usd": expected_shortfall([trade.net_pnl for trade in result.trades]),
        "cost_to_edge": charges / gross if gross > 0 else None,
        "cost_usd_closed": charges,
        "gross_edge_usd_closed": gross,
        "filled_entries": len(entries),
        "open_positions": len(entries) - len(result.trades),
        "median_filled_notional_usd": float(np.median(list(entries.values()))) if entries else None,
        "fills_at_initial_request": sum(
            amount >= config.exposure - MIN_ORDER_TOLERANCE_USD for amount in entries.values()
        ),
        "feasibility": "filled" if entries else "no fills",
        "beats_cash": metrics["net_return"] > 0,
    }


def _grid_capital(config):
    return protocol.CAPITAL.model_copy(
        update={
            "max_position_pct_of_equity": config.allocation_pct,
            "min_cash_reserve_pct": 0,
        }
    )


def _grid_replay(cell, strategy, hold, start, end, config):
    options = _execution_options(cell, strategy, hold, start, end)
    if config.instrument == "leveraged_etf":
        # Cached feature prices belong to the underlying, not the derived ETF.
        options.pop("_feature_cache")
        strategy = strategy.strategy
    return run_leveraged(
        cell.markets,
        strategy,
        config=LEVERAGE,
        instrument_type=config.instrument,
        multiplier=config.multiplier,
        capital=_grid_capital(config),
        position_usd=config.position_usd,
        **options,
    )


def _resimulate_grid_holdout(cell, strategy, hold, start, end, config):
    shortest = min(
        int(source.ends.searchsorted(end, side="right") - source.ends.searchsorted(start, side="right"))
        for source in cell.series.values()
    )
    horizon = max(2, min(120, shortest - strategy.warmup_bars))
    settings = LEVERAGE.model_copy(
        update={
            "bootstrap_block_bars": protocol.BLOCK,
            "bootstrap_samples": QUICK_REPLAY_BOOTSTRAP_DRAWS if cell.quick else REPLAY_BOOTSTRAP_DRAWS,
            "ruin_horizon_bars": horizon,
        }
    )
    result = ruin_bootstrap(
        cell.markets,
        strategy.strategy,
        config=settings,
        seed=protocol.SEED,
        capital=_grid_capital(config),
        costs=cell.costs,
        instrument_type=config.instrument,
        multiplier=config.multiplier,
        position_usd=config.position_usd,
        max_holding_bars=hold,
        trade_start=start,
        as_of=end,
        equity_floors=RUIN_FLOORS,
        _portfolio_statistics=True,
    )
    draws = result["samples"]
    hits = result.get("strict_equity_floor_hits", {})
    result["ruin_usd"] = {str(floor): _wilson(hits[floor], draws) if draws else None for floor in RUIN_FLOORS}
    return result


def _unavailable_yahoo_scenario(error):
    return str(error) in {
        "synthetic daily-reset ETF exhausted its NAV",
        "synthetic daily-reset ETF exhausted its intraday NAV",
    }


def select_configuration(cell, strategy, hold, grid):
    """Optimize joint size/leverage using only completed development prefixes."""
    train, validation, _ = chronological_split(len(cell.times), cell.purge, protocol.FRACTIONS)
    development = cell.through(cell.dates(validation)[1])
    strategy = protocol.PreparedStrategy(strategy, development.series)
    trial_rows, matched = [], {}
    for config in grid:
        row = {
            "configuration": asdict(config),
            "initial_notional_usd": config.exposure,
            "train": None,
            "validation": None,
            "failed_gates": [],
        }
        trial_rows.append(row)
        if config.minimum_failure:
            row["failed_gates"].append(config.minimum_failure)
            continue
        try:
            for key, window in (("train", train), ("validation", validation)):
                result = _grid_replay(development, strategy, hold, *cell.dates(window), config)
                row[key] = _grid_metrics(result, config, cell.quick)
        except ValueError as error:
            if not _unavailable_yahoo_scenario(error):
                raise
            row["failed_gates"].append(str(error))
            continue
        choice = ResearchChoice(config.position_usd, config.multiplier)
        profile = LEVERAGE.aggressive
        outcomes = [
            _choose(
                [(choice, row[key])],
                profile,
                protocol.MIN_INDEPENDENT,
                1 / (29 if cell.quick else protocol.SAMPLES),
            )
            for key in ("train", "validation")
        ]
        for key, (_selected, failures) in zip(("train", "validation"), outcomes, strict=True):
            row["failed_gates"].extend(f"{key}: {reason}" for reason in failures)
            if row[key]["open_positions"]:
                row["failed_gates"].append(f"{key}: unclosed positions")
        if not row["failed_gates"]:
            matched[config] = (outcomes[1][0][1], outcomes[0][0][1])
    winner = max(
        matched,
        key=lambda config: (
            *matched[config],
            -config.multiplier,
            -config.position_usd,
            -config.allocation_pct,
        ),
        default=None,
    )
    for key in ("train", "validation"):
        eligible = [row for row in trial_rows if row[key] is not None]
        for row, pareto in zip(eligible, pareto_efficient([row[key] for row in eligible]), strict=True):
            row[key]["pareto_efficient"] = pareto
    return {"selected": asdict(winner) if winner else None, "trials": trial_rows}


def _strategy_fit(cell, train, validation):
    development = cell.through(cell.dates(validation)[1])
    candidates = protocol.CANDIDATES[:1] if cell.quick else protocol.CANDIDATES
    grid = [
        (protocol.PreparedStrategy(strategy, development.series), hold)
        for family in candidates
        for strategy in family
        for hold in cell.holds
    ]
    selected, trained, validated, selection = protocol._selection(development, grid, train, validation)
    return selected, trained, validated, selection


def _protocol_claim(
    cell, prepared, hold, actual, start, end, family_size, *, capital=None, position=None, options=None
):
    """Evaluate the registered gates under an explicit budget for the matched null."""
    bootstrap, path = protocol._bootstrap(actual, cell.quick)
    metrics = protocol._result_metrics(actual)
    gate_input = (actual.trades, metrics["net_return"], bootstrap["expected_value_usd_ci"])
    other = claim_verdict(*gate_input, 0.0, np.diff(path), min_trades=protocol.MIN_INDEPENDENT)
    failures = list(other.failed_gates)
    if metrics["insufficient_sample"] or bootstrap["independent_trade_episodes"] < protocol.MIN_INDEPENDENT:
        failures.append("insufficient independent holdout periods or trade episodes")
    if metrics["open_positions"]:
        failures.append("holdout has unclosed positions")
    if cell.quick:
        failures.append("quick run is a mechanics check")
    # A lower bound from the first draws can rule out a claim without running an
    # unbounded family-size-dependent null. Unresolved tests fail the gate.
    random = {"family_size": family_size, "adjusted_p_value": None, "matched_trials": 0}
    if not failures:
        options = (
            dict(options) if options is not None else _execution_options(cell, prepared, hold, start, end)
        )
        deadlines = options.pop("entry_cutoffs")
        for key in ("as_of", "trade_start", "_feature_cache"):
            options.pop(key, None)
        options["position_usd"] = position if position is not None else protocol.POSITION
        target = ceil(family_size / protocol.ALPHA) - 1
        budget = (
            target if cell.markets[0].asset_class == AssetClass.CRYPTO else min(target, RANDOM_TRIAL_BUDGET)
        )
        random = _random_benchmark(
            cell.markets,
            prepared,
            actual,
            start,
            end,
            seed=protocol.SEED,
            trials=budget,
            capital=capital,
            deadlines=deadlines,
            engine_options=options,
            minimum_trials=protocol.RANDOM_DESCRIPTIVE_TRIALS,
            stop_if_p_exceeds=protocol.ALPHA / family_size,
        ) | {"family_size": family_size}
        if random["p_value"] is not None:
            random["adjusted_p_value"] = min(1.0, family_size * random["p_value"])
        else:
            random["adjusted_p_value"] = None
        if random.get("p_value_lower_bound") is not None:
            random["adjusted_p_value_lower_bound"] = min(1.0, family_size * random["p_value_lower_bound"])
        if budget < target:
            failures.append("random-entry budget lacks family-adjusted resolution")
    verdict = claim_verdict(
        *gate_input, random["adjusted_p_value"], np.diff(path), min_trades=protocol.MIN_INDEPENDENT
    )
    failures.extend(verdict.failed_gates)
    return {
        "verdict": NO_CLAIM if failures else verdict.verdict,
        "failed_gates": list(dict.fromkeys(failures)),
        "random_entry": random,
    }


def _edge_records(result, strategy_id, end):
    entries = protocol._entry_notionals(result.fills)
    ratios = {}
    for trade in result.trades:
        ratios.setdefault(trade.symbol, []).append(trade.net_pnl / entries[trade.symbol, trade.entry_at])
    return {
        (strategy_id, symbol, result.timeframe): EdgeEvidence(
            train_end=end,
            strategy_id=strategy_id,
            cost_id=cost_identity(
                protocol.COSTS.for_asset(next(t.asset_class for t in result.trades if t.symbol == symbol))
            ),
            net_per_trade=float(np.mean(values)),
            uncertainty=float(np.std(values, ddof=1) / np.sqrt(len(values))),
            n=len(values),
            source="purged development validation replay",
            symbol=symbol,
            timeframe=result.timeframe,
        )
        for symbol, values in ratios.items()
        if len(values) >= protocol.MIN_INDEPENDENT and np.mean(values) > 0
    }


def account_replay(cell, strategy, hold, start, end, profile, evidence, assumptions, *, allocation=None):
    config = PortfolioConfig(profile=profile)
    replay = run_backtest(
        cell.markets,
        strategy,
        risk_engine=RiskEngine(None, config=config, costs=protocol.COSTS),
        risk_edge_evidence=evidence,
        risk_candidate_assumptions=assumptions,
        _position_overrides=(
            None if allocation is None else {symbol: allocation.get(symbol, 0) for symbol in cell.series}
        ),
        position_usd=protocol.POSITION,
        **_execution_options(cell, strategy, hold, start, end),
    )
    return replay, config, allocation


PORTFOLIO_SYMBOLS = ("SPY", "QQQ", "IWM", "DIA", "TLT", "GLD")
ACCOUNT_STYLE = next(style for style in protocol.STYLES if style[0] == "swing")
ACCOUNT_HOLD = ACCOUNT_STYLE[2][0]
FORCED_EDGE_BPS = {"forced_participation_floor": 100, "forced_participation_ceiling": 500}
FORCED_ALLOCATION_LOOKBACK = 10


def _clock(start, end):
    from quant_ai.data.calendar import expected_bar_starts

    opens = expected_bar_starts(AssetClass.ETF, Timeframe.D1, start.normalize(), end)
    return opens.tz_convert(NY).tz_localize(None).normalize()


def _eras(path, initial):
    groups = path.groupby([protocol._regime(year) for year in path.index.year])
    by_era = {}
    previous = pd.Series(np.r_[initial, path.to_numpy()[:-1]][: len(path)], index=path.index)
    for era, values in groups:
        opening = previous.loc[values.index[0]]
        returns = _returns(values.to_numpy(), opening)
        by_era[era] = {
            "sessions": len(values),
            "daily": _summary(returns),
            "net_return": float(np.prod(1 + returns) - 1),
            "max_drawdown": float(drawdown(np.r_[opening, values.to_numpy()]).max()) if opening > 0 else 0,
        }
    return by_era


def _path_report(path, quick, lengths=None):
    return period_distribution(path, samples=29 if quick else protocol.SAMPLES, segment_lengths=lengths) | {
        "era": _eras(path, BASE),
        "daily_equity": {str(at.date()): float(value) for at, value in path.items()},
    }


def _grid_holdout(cell, selected, hold, grid_report, family_size):
    _, _, test = chronological_split(len(cell.times), cell.purge, protocol.FRACTIONS)
    start, end = cell.dates(test)
    selection = grid_report["selected"]
    winner = Configuration(**selection) if selection else None
    configs = [winner] if winner else []
    instruments = sorted(
        {
            (row["configuration"]["instrument"], row["configuration"]["multiplier"])
            for row in grid_report["trials"]
        }
    )
    for kind, multiple in instruments:
        configs.append(Configuration(100, 100, kind, multiple))
        if kind in {"margin", "perp"}:
            configs.append(Configuration(20 if multiple <= 5 else 10, 100, kind, multiple))
    written, results = [], {}
    for candidate in dict.fromkeys(configs):
        match = replace(candidate, instrument="spot", multiplier=1)
        comparisons = [candidate, match]
        financed = candidate.instrument in {"margin", "perp"}
        same_exposure = None
        if financed and candidate.exposure <= BASE:
            same_exposure = Configuration(int(candidate.exposure), 100, "spot", 1)
            comparisons.append(same_exposure)
        for config in dict.fromkeys(comparisons):
            if config in results:
                continue
            if config.minimum_failure:
                results[config] = (None, {"reason": config.minimum_failure, "feasibility": "below minimum"})
                continue
            try:
                actual = _grid_replay(cell, selected, hold, start, end, config)
            except ValueError as error:
                if not _unavailable_yahoo_scenario(error):
                    raise
                results[config] = (None, {"reason": str(error), "feasibility": "unavailable"})
                continue
            metrics = _grid_metrics(actual, config, cell.quick)
            resimulation = _resimulate_grid_holdout(cell, selected, hold, start, end, config)
            metrics["ohlc_resimulation"] = resimulation
            floor = resimulation["ruin_usd"]["20"]
            metrics["resampled_ruin_fraction"] = floor["probability"] if floor else None
            results[config] = (actual, metrics)
        actual, metrics = results[candidate]
        baseline, one = results[match]
        pair = (
            _paired_ci(actual, baseline, block=protocol.BLOCK, seed=protocol.SEED, comparisons=family_size)
            if actual is not None and baseline is not None and candidate.multiplier > 1
            else None
        )
        gate = (
            leverage_gate(
                ResearchChoice(candidate.position_usd, candidate.multiplier),
                metrics,
                one,
                pair,
                min_trades=protocol.MIN_INDEPENDENT,
            )
            if actual is not None and baseline is not None
            else None
        )
        if gate and candidate.multiplier > 1 and 1999 * 0.025 / family_size < 1:
            gate["failed_gates"].append("paired bootstrap lacks family-adjusted tail resolution")
            gate["verdict"] = REJECT_LEVERAGE
        claim = {"verdict": NO_CLAIM, "failed_gates": ["predeclared descriptive comparison"]}
        if candidate == winner and actual is not None:
            claim = _protocol_claim(
                cell,
                selected,
                hold,
                baseline,
                start,
                end,
                family_size,
                capital=_grid_capital(match),
                position=match.position_usd,
            )
            if candidate.multiplier > 1:
                claim["failed_gates"].extend(
                    gate["failed_gates"] if gate else ["missing leverage comparison"]
                )
                if claim["failed_gates"]:
                    claim["verdict"] = NO_CLAIM
        same_metrics = results.get(same_exposure, (None, None))[1]
        written.append(
            {
                "configuration": asdict(candidate),
                "label": HYPOTHETICAL if candidate.multiplier > 1 else HISTORICAL,
                "frozen_selection": candidate == winner,
                "concentrated_downside_scenario": candidate.position_usd == candidate.allocation_pct == 100,
                "start": start,
                "end": end,
                "metrics": metrics,
                "matched_one_x": one,
                "beats_matched_one_x": metrics["net_return"] > one["net_return"]
                if actual is not None and baseline is not None
                else None,
                "paired_ci_family_adjusted": pair,
                "leverage_gate": gate,
                "claim": claim,
                "equal_initial_notional": {
                    "target_notional_usd": candidate.exposure,
                    "unleveraged": same_metrics,
                    "unavailable_reason": "initial exposure exceeds $100 cash"
                    if candidate.exposure > BASE
                    else None,
                    "beats_equal_notional_one_x": metrics["net_return"] > same_metrics["net_return"]
                    if actual is not None and same_metrics is not None and "net_return" in same_metrics
                    else None,
                    "note": (
                        "Initial requested exposure before friction and fill caps. See realized notionals."
                    ),
                }
                if financed
                else None,
            }
        )
    return written


def _allocate_at_fit(cell, prepared, end, profile, evidence, assumed_bps):
    if not assumed_bps:
        return _allocate_at_close(cell, prepared, end, profile, evidence, assumed_bps)
    close_index = cell.times.searchsorted(end, side="right")
    closes = cell.times[max(0, close_index - FORCED_ALLOCATION_LOOKBACK) : close_index]
    current = _allocate_at_close(cell, prepared, end, profile, evidence, assumed_bps)
    if current["weights"]:
        return current
    for close in reversed(closes[:-1]):
        if not any(source.ends.iloc[0] <= close for source in cell.series.values()):
            continue
        prior = _allocate_at_close(cell, prepared, close, profile, evidence, assumed_bps)
        if prior["weights"]:
            return prior | {"fit_close_rejections": current["reasons"]}
    return current


def _allocate_at_close(cell, prepared, end, profile, evidence, assumed_bps):
    from quant_ai.anomaly.base import QualityGate, bar_context
    from quant_ai.portfolio.allocator import Candidate, allocate
    from quant_ai.risk.correlation import completed_returns, correlate
    from quant_ai.risk.market import spread_statistics
    from quant_ai.risk.models import OrderProposal, style_for
    from quant_ai.risk.sizing import shrink_edge, size_opportunity

    config = PortfolioConfig(profile=profile)
    finished = cell.through(end)
    candidates, returns, skipped = [], {}, {}
    for symbol, source in finished.series.items():
        market = source.market
        identity = prepared.name, symbol, market.timeframe
        edge = evidence.get(identity)
        if edge is None and not assumed_bps:
            skipped[symbol] = "unvalidated_edge"
            continue
        bars = market.bars
        if len(bars) < protocol.MIN_INDEPENDENT:
            skipped[symbol] = "insufficient_history"
            continue
        feature = protocol.PreparedStrategy(prepared.strategy, finished.series).frame(symbol).iloc[-1]
        atr = feature.atr
        if not np.isfinite(atr) or atr <= 0:
            skipped[symbol] = "unavailable_atr"
            continue
        context = bar_context(bars, market.asset_class, market.timeframe)
        spread = spread_statistics(bars, context.contiguous & ~context.session_first).iloc[-1]
        returns[symbol] = completed_returns(bars, market.asset_class, market.timeframe, end)
        vol = max(float(returns[symbol].dropna().tail(60).std()), atr / bars.close.iloc[-1])
        last = bars.iloc[-1]
        if not np.isfinite(vol) or last.close <= 2 * atr:
            skipped[symbol] = "unavailable_volatility_or_stop"
            continue
        status = EvidenceStatus.VALIDATED if edge else EvidenceStatus.UNVALIDATED
        order = OrderProposal(
            symbol=symbol,
            asset_class=market.asset_class,
            timeframe=market.timeframe,
            strategy_id=prepared.name,
            style=style_for(prepared.name, market.timeframe),
            side=1,
            collateral_usd=BASE,
            leverage=1,
            entry_ref=last.close,
            stop=last.close - 2 * atr,
            target=last.close + 4 * atr,
            data_as_of=last.ts,
            spread_proxy_bps=spread.proxy if np.isfinite(spread.proxy) else None,
            spread_baseline_bps=spread.baseline if np.isfinite(spread.baseline) else None,
            spread_mad_bps=spread.mad if np.isfinite(spread.mad) else None,
            dollar_volume=last.close * last.volume,
            quality_gate=QualityGate(ok=True, quality=1),
            sample_size=len(bars),
            conflicts=0,
            evidence_status=status,
            evidence_trades=edge.n if edge else 0,
            edge_evidence=edge,
            assumed_edge_bps=assumed_bps,
            idempotency_key=symbol,
            cluster=symbol,
        )
        estimate = shrink_edge(
            edge.n if edge else 0,
            edge.net_per_trade if edge else 0,
            edge.uncertainty**2 * edge.n if edge else 0,
            status,
            prior_strength=config.edge_prior_strength,
        )
        cost = protocol.COSTS.for_asset(market.asset_class)
        size = size_opportunity(
            order,
            estimate,
            equity=BASE,
            atr=atr,
            volatility=vol,
            cost=cost,
            config=config,
            holding_bars=ACCOUNT_HOLD,
        )
        candidates.append(Candidate(order, size, cost))
    correlations = correlate(
        returns,
        end,
        window=config.correlation_window,
        threshold=config.correlation_threshold,
        shrinkage=config.correlation_shrinkage,
    )
    candidates = [
        replace(
            candidate,
            order=candidate.order.model_copy(
                update={"cluster": correlations.clusters[candidate.order.symbol]}
            ),
        )
        for candidate in candidates
    ]
    plan = allocate(candidates, correlations, BASE, config, at=end, costs=protocol.COSTS)
    return asdict(plan) | {"reasons": skipped | plan.reasons, "sizing_as_of": end}


@dataclass(frozen=True)
class Sleeve:
    start: pd.Timestamp
    end: pd.Timestamp
    prepared: protocol.PreparedStrategy
    deadlines: dict
    allocation: dict
    evidence: dict
    assumed_bps: int


class _PortfolioSignals:
    name = "account_daily_swing"
    entry_indicators = ()

    def __init__(self, sleeves):
        self.sleeves = sleeves
        self.warmup_bars = min(sleeve.prepared.warmup_bars for sleeve in sleeves)

    def compute(self, bars):
        symbol = bars.attrs["backtest_symbol"]
        ends = self.sleeves[0].prepared.series[symbol].ends.iloc[: len(bars)]
        fields = (
            "close",
            "atr",
            "long_entry",
            "short_entry",
            "exit_long",
            "exit_short",
            "stop_dist",
            "tp_dist",
        )
        frame = self.sleeves[0].prepared.frame(symbol).iloc[: len(bars)].reindex(columns=fields).copy()
        boolean = ["long_entry", "short_entry", "exit_long", "exit_short"]
        frame[boolean] = False
        frame["conflict_count"] = 0
        for sleeve in self.sleeves:
            selected = sleeve.prepared.frame(symbol).iloc[: len(bars)]
            active = ends.between(sleeve.start, sleeve.end)
            frame.loc[active, list(fields)] = selected.loc[active, list(fields)].to_numpy()
            allowed = ends.lt(sleeve.deadlines[symbol]) & (
                np.arange(len(ends)) >= sleeve.prepared.warmup_bars - 1
            )
            frame.loc[active & ~allowed, ["long_entry", "short_entry"]] = False
            if "conflict_count" in selected:
                frame.loc[active, "conflict_count"] = selected.loc[active, "conflict_count"]
        return frame


class _AllocationRisk:
    """Apply the frozen weight and evidence before the ordinary risk decision."""

    def __init__(self, engine, sleeves):
        self.engine = engine
        self.sleeves = sleeves

    def __getattr__(self, name):
        return getattr(self.engine, name)

    def fork_experiment(self):
        return _AllocationRisk(self.engine.fork_experiment(), self.sleeves)

    def decide(self, proposal, state, *, at, **options):
        if proposal:
            sleeve = next((s for s in self.sleeves if s.start < at <= s.end), None)
            if sleeve is not None:
                symbol = proposal["symbol"]
                edge = sleeve.evidence.get((sleeve.prepared.name, symbol, proposal["timeframe"]))
                weight = sleeve.allocation["weights"].get(symbol, 0)
                proposal = proposal | {
                    "collateral_usd": min(proposal["collateral_usd"], weight * state.equity),
                    "conflicts": int(proposal["conflicts"]),
                    "edge_evidence": edge,
                    "evidence_status": EvidenceStatus.VALIDATED if edge else EvidenceStatus.UNVALIDATED,
                    "assumed_edge_bps": sleeve.assumed_bps,
                }
                if not weight:
                    options["execution_block"] = options.get("execution_block") or "unallocated_capital"
            else:
                options["execution_block"] = options.get("execution_block") or "outside_frozen_window"
        return self.engine.decide(proposal, state, at=at, **options)


def _profile_paths(cell, plans, profile, quick, family_size=1):
    config = PortfolioConfig(profile=profile)
    outputs = {}
    for case, assumed in {"risk_gated": 0, **FORCED_EDGE_BPS}.items():
        sleeves = []
        for plan in plans:
            start, end = plan["window"]
            selection = plan["prepared"]
            original_edge = {} if assumed else plan["evidence"]
            allocation = _allocate_at_fit(cell, selection, plan["fit_end"], profile, original_edge, assumed)
            edge = {
                key: record.model_copy(update={"strategy_id": _PortfolioSignals.name})
                for key, record in original_edge.items()
            }
            deadlines = _execution_options(cell, selection, ACCOUNT_HOLD, start, end)["entry_cutoffs"]
            sleeves.append(Sleeve(start, end, selection, deadlines, allocation, edge, assumed))
        for scope, active in (("final_test", sleeves[-1:]), ("walk_forward_oos", sleeves)):
            strategy = _PortfolioSignals(active)
            clock_segments = [_clock(s.start, s.end) for s in active]
            clock = clock_segments[0].append(clock_segments[1:])
            start, end = active[0].start, active[-1].end
            risk = _AllocationRisk(RiskEngine(None, config=config, costs=protocol.COSTS), active)
            options = {
                "max_holding_bars": ACCOUNT_HOLD,
                "costs": protocol.COSTS,
                "label": HISTORICAL,
                "risk_engine": risk,
            }
            result = run_backtest(
                cell.markets,
                strategy,
                position_usd=BASE,
                trade_start=start,
                as_of=end,
                **options,
            )
            path = _session_path(result, clock, BASE)
            metrics = protocol._result_metrics(result)
            if assumed or scope != "final_test":
                claim = {"verdict": NO_CLAIM, "failed_gates": ["descriptive account scenario"]}
            else:
                claim = _protocol_claim(
                    cell,
                    strategy,
                    ACCOUNT_HOLD,
                    result,
                    start,
                    end,
                    family_size,
                    position=BASE,
                    options=options | {"entry_cutoffs": active[-1].deadlines},
                )
            outputs.setdefault(scope, {})[case] = _path_report(
                path, quick, list(map(len, clock_segments))
            ) | {
                "label": HYPOTHETICAL if assumed else HISTORICAL,
                "allocation_by_window": [s.allocation for s in active],
                "fills": len(result.fills),
                "trades": len(result.trades),
                "rejections": dict(result.rejections),
                "halted": result.halted,
                "open_positions": metrics["open_positions"],
                "risk_mark_max_drawdown": metrics["max_drawdown"],
                "cash_only": not result.fills,
                "gross_assumed_edge_bps": assumed,
                "claim": claim,
            }
    return outputs


def _benchmark_reports(plans, daily_markets, quick):
    reports = {}
    for scope, windows in (("final_test", plans[-1:]), ("walk_forward_oos", plans)):
        segments = [_clock(*plan["window"]) for plan in windows]
        start, end = windows[0]["window"][0], windows[-1]["window"][1]
        clock = segments[0].append(segments[1:])
        continuous = _clock(start, end)
        amounts = list(map(len, segments))
        cash = pd.Series(BASE, index=clock)
        output = {"cash": _path_report(cash, quick, amounts)}
        baskets = {"SPY_buy_and_hold": ["SPY"], "equal_weight_universe_buy_and_hold": sorted(daily_markets)}
        for name, symbols in baskets.items():
            # The initial universe contains only series with an observed completed bar at inception.
            members = [
                symbol
                for symbol in symbols
                if symbol in daily_markets and daily_markets[symbol].ends.iloc[0] <= start
            ]
            if not members:
                output[name] = {"status": "unavailable", "members": []}
                continue
            sleeve_capital = BASE / len(members)
            capital = protocol.CAPITAL.model_copy(update={"starting_capital_usd": sleeve_capital})
            paths, fills = [], {}
            for symbol in members:
                replay = _buy_hold(
                    daily_markets[symbol].market, start, end, capital, costs=protocol.COSTS, label=HISTORICAL
                )
                paths.append(_session_path(replay, continuous, sleeve_capital))
                fills[symbol] = replay.benchmark_status
            total = pd.concat(paths, axis=1).sum(axis=1)
            daily = pd.Series(_returns(total.to_numpy(), BASE), index=continuous).loc[clock]
            stitched = BASE * (1 + daily).cumprod()
            output[name] = _path_report(stitched, quick, amounts) | {
                "members": members,
                "fill_status": fills,
            }
        reports[scope] = output
    return reports


def _portfolio_fits(cell, family_size):
    n = len(cell.times)
    train, validation, final = chronological_split(n, cell.purge, protocol.FRACTIONS)
    if not (train and validation and final):
        return []
    folds = []
    for fit, test in walk_forward_windows(
        validation.stop, max(1, n * 4 // 10), max(1, n * 15 // 100), cell.purge, anchored=True
    ):
        start = fit.stop * 3 // 4 + cell.purge
        if start < fit.stop:
            folds.append((range(fit.stop * 3 // 4), range(start, fit.stop), test))
    plans = []
    for fit, check, holdout in [*folds, (train, validation, final)]:
        (winner, hold), _, validated, selection = _strategy_fit(cell, fit, check)
        start, end = cell.dates(check)
        prepared = protocol.PreparedStrategy(winner.strategy, cell.series)
        validation_cell = cell.through(end)
        gate = _protocol_claim(
            validation_cell,
            protocol.PreparedStrategy(winner.strategy, validation_cell.series),
            hold,
            validated,
            start,
            end,
            family_size,
            capital=protocol.CAPITAL,
        )
        evidence = _edge_records(validated, prepared.name, end) if not gate["failed_gates"] else {}
        plans.append(
            {
                "window": cell.dates(holdout),
                "fit_end": end,
                "prepared": prepared,
                "evidence": evidence,
                "selection": selection,
                "development_admission": gate,
            }
        )
    return plans


def _study_cells(markets, grades, quick):
    daily = {
        row["symbol"]: protocol.PreparedSeries(markets[row["symbol"], Timeframe.D1])
        for row in grades
        if row["timeframe"] is Timeframe.D1 and row["grade"] in protocol.ACCEPTED_GRADES
    }
    actuals = ACTUAL_LEVERAGED_ETFS | {
        row["symbol"] for row in grades if row["cohort"] == "leveraged_inverse"
    }
    bases = [s for s in PORTFOLIO_SYMBOLS if s in daily]
    if not bases:
        bases = [s for s in daily if s not in actuals][:1]
    if not bases:
        raise ValueError("account study requires eligible daily ordinary Yahoo prices")
    if quick:
        bases = bases[:2]
    etfs = {s: daily[s] for s in sorted(actuals & daily.keys())}
    if quick:
        etfs = {s: etfs[s] for s in ("TQQQ",) if s in etfs} or dict(list(etfs.items())[:1])

    if quick:

        def tail(series):
            return protocol.PreparedSeries(
                replace(
                    series.market, bars=series.market.bars.tail(QUICK_DAILY_SESSIONS).reset_index(drop=True)
                )
            )

        daily = {symbol: tail(series) for symbol, series in daily.items()}
        etfs = {symbol: daily[symbol] for symbol in etfs}

    def make(name, sources, holds):
        return protocol.Cell("swing", name, Timeframe.D1, sources, holds, False, quick)

    grid = {"ordinary": make("ordinary", {bases[0]: daily[bases[0]]}, ACCOUNT_STYLE[2])}
    if etfs:
        grid["actual_leveraged_inverse_etfs"] = make("leveraged_inverse", etfs, ACCOUNT_STYLE[2])
    portfolio = make("account_portfolio", {s: daily[s] for s in bases}, (ACCOUNT_HOLD,))
    return grid, portfolio, daily


def run_account(
    root, *, quick=False, hypothetical_margin=False, spy_snapshot=None, symbol=None, checkpoint=None
):
    timers = {}
    started = perf_counter()
    root = root.resolve()
    manifest = verify_snapshot(root)
    if manifest["venue"] == "coinbase":
        from quant_ai.research.coinbase_account import run

        if hypothetical_margin:
            raise ValueError("Coinbase Phase 6D account supports cash spot only")
        return run(root, manifest, spy_snapshot, quick=quick, symbol=symbol, checkpoint=checkpoint)
    if spy_snapshot is not None or symbol is not None or checkpoint is not None:
        raise ValueError("account --spy-snapshot and --symbol are Coinbase options")
    if manifest["venue"] != "yahoo":
        raise ValueError("account study requires a Yahoo snapshot")
    snapshot_hash = hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest()
    markets, grades, _ = protocol._market_data(root, manifest)
    cells, portfolio, daily = _study_cells(markets, grades, quick)
    timers["snapshot"] = perf_counter() - started
    stage = perf_counter()
    sizes = {
        name: configurations(
            cell.markets[0],
            actual_fund=name != "ordinary",
            quick=quick,
            hypothetical_margin=hypothetical_margin,
        )
        for name, cell in cells.items()
    }
    strategy_trials = sum(
        (2 if quick else sum(map(len, protocol.CANDIDATES))) * len(c.holds) for c in cells.values()
    )
    n = len(portfolio.times)
    _, validation, _ = chronological_split(n, portfolio.purge, protocol.FRACTIONS)
    folds = sum(
        1
        for fit, _ in walk_forward_windows(
            validation.stop, max(1, n * 4 // 10), max(1, n * 15 // 100), portfolio.purge, anchored=True
        )
        if fit.stop * 3 // 4 + portfolio.purge < fit.stop
    )
    strategy_trials += (folds + 1) * (2 if quick else sum(map(len, protocol.CANDIDATES)))
    grid_trials = sum(map(len, sizes.values()))
    family_size = grid_trials + strategy_trials + len(PROFILES)
    grid = {}
    for name, cell in cells.items():
        train, validation, final = chronological_split(len(cell.times), cell.purge, protocol.FRACTIONS)
        if not (train and validation and final):
            grid[name] = {"symbols": sorted(cell.series), "status": "empty purged windows"}
            continue
        (prepared, hold), _, _, selection = _strategy_fit(cell, train, validation)
        rows = select_configuration(cell, prepared.strategy, hold, sizes[name])
        chosen = protocol.PreparedStrategy(prepared.strategy, cell.series)
        grid[name] = rows | {
            "symbols": sorted(cell.series),
            "strategy": prepared.name,
            "strategy_selection": selection,
            "holdout": _grid_holdout(cell, chosen, hold, rows, family_size),
            "execution_multiplier": "actual price history at 1x"
            if name != "ordinary"
            else "scenario-specific",
        }
    timers["sizing_grid"] = perf_counter() - stage
    stage = perf_counter()
    plans = _portfolio_fits(portfolio, family_size)
    if not plans:
        raise ValueError("account study requires nonempty purged daily windows")
    profiles = {name: _profile_paths(portfolio, plans, name, quick, family_size) for name in PROFILES}
    timers["portfolio_profiles"] = perf_counter() - stage
    stage = perf_counter()
    benchmark_markets = daily if not quick else {s: daily[s] for s in portfolio.series}
    benchmarks = _benchmark_reports(plans, benchmark_markets, quick)
    timers["benchmarks"] = perf_counter() - stage
    study_protocol = {
        "evaluation_protocol_hash": protocol.PROTOCOL_HASH,
        "quick": quick,
        "size_usd": QUICK_POSITIONS if quick else POSITIONS,
        "allocation_pct": QUICK_ALLOCATIONS if quick else ALLOCATIONS,
        "multipliers": list(range(1, 11)),
        "hypothetical_margin": hypothetical_margin,
        "portfolio_universe": PORTFOLIO_SYMBOLS,
        "portfolio_style": ACCOUNT_STYLE[0],
        "portfolio_holding_bars": ACCOUNT_HOLD,
        "forced_gross_edge_bps": FORCED_EDGE_BPS,
        "forced_allocation_lookback_sessions": FORCED_ALLOCATION_LOOKBACK,
        "bootstrap_block_sessions": protocol.BLOCK,
        "bootstrap_seed": protocol.SEED,
        "bootstrap_samples": 29 if quick else protocol.SAMPLES,
        "grid_ohlc_replay_draws": QUICK_REPLAY_BOOTSTRAP_DRAWS if quick else REPLAY_BOOTSTRAP_DRAWS,
        "thresholds_usd": RUIN_FLOORS,
        "grid_halt_drawdown_pct": protocol.CAPITAL.drawdown_halt_pct,
        "random_trial_budget": RANDOM_TRIAL_BUDGET,
        "quick_daily_sessions": QUICK_DAILY_SESSIONS,
        "family_alpha": protocol.ALPHA,
        "effective_profile_limits": {
            name: PortfolioConfig(profile=name).limits.model_dump() for name in PROFILES
        },
        "instrument_terms": {key: rules.model_dump() for key, rules in INSTRUMENT_RULES.items()},
    }
    profile_verdicts = [row["final_test"]["risk_gated"]["claim"]["verdict"] for row in profiles.values()]
    report = {
        "schema_version": 1,
        "protocol": study_protocol,
        "protocol_hash": hashlib.sha256(protocol._canonical(study_protocol).encode()).hexdigest(),
        "snapshot_manifest_hash": snapshot_hash,
        "snapshot_created_at": manifest["created_at"],
        **protocol._code_provenance(),
        "quick": quick,
        "claim": next((verdict for verdict in profile_verdicts if verdict != NO_CLAIM), NO_CLAIM),
        "grid_trial_count": grid_trials,
        "strategy_trial_count": strategy_trials,
        "profile_trial_count": len(PROFILES),
        "family_size": family_size,
        "assumptions": report_assumptions(PortfolioConfig(), protocol.COSTS, LEVERAGE),
        "unavailable_scenarios": [
            "Perpetuals up to 10x: the Yahoo snapshot has no eligible perpetual-market series.",
            *([] if hypothetical_margin else ["2x margin: requires explicit --hypothetical-margin opt-in."]),
        ],
        "grid": grid,
        "portfolio_symbols": sorted(portfolio.series),
        "portfolio_windows": [
            {key: value for key, value in plan.items() if key not in {"prepared", "evidence"}}
            | {"supported_symbols": sorted(key[1] for key in plan["evidence"])}
            for plan in plans
        ],
        "profiles": profiles,
        "benchmarks": benchmarks,
        "timings_seconds": timers,
    }
    timers["total"] = perf_counter() - started
    return report


def output_directory(root, out, *, resume=False):
    destination = protocol.output_directory(root, out)
    allowed = Path.cwd() / "data" / "reports"
    if destination.relative_to(allowed).parts[0].casefold() == "yahoo-evaluation":
        raise ValueError("the active Yahoo evaluation directory is reserved")
    if destination.exists() and (not resume or (destination / "results.json").exists()):
        raise ValueError("account output must be new or an incomplete Coinbase checkpoint")
    return destination


def _format_pct(value):
    return "—" if value is None else f"{100 * value:.3g}%"


def _format_number(value):
    return "—" if value is None else f"{value:.4g}"


def _grid_table_row(label, metrics):
    replay = metrics.get("ohlc_resimulation", {})
    ruin = replay.get("ruin_usd", {})
    return (
        f"| {label} | {_format_pct(metrics.get('net_return'))} | "
        f"{_format_number(metrics.get('net_expectancy_usd'))} | "
        f"{_format_number(metrics.get('expectancy_bps'))} | "
        f"{_format_pct(metrics.get('max_drawdown'))} | {metrics.get('underwater_sessions', '—')} / "
        f"{metrics.get('max_drawdown_duration', '—')} | "
        f"{_format_number(metrics.get('trade_cvar_05_usd'))} | {metrics.get('liquidation_count', '—')} | "
        f"{_format_number(metrics.get('gap_shortfall_usd'))} | "
        f"{_format_pct(replay.get('resampled_liquidation_fraction'))} | "
        f"{_format_pct((ruin.get('20') or {}).get('probability'))} / "
        f"{_format_pct((ruin.get('5') or {}).get('probability'))} | "
        f"{_format_pct(metrics.get('cost_to_edge'))} | {metrics.get('filled_entries', '—')} | "
        f"{metrics.get('feasibility', '—')} |"
    )


def _configuration_label(config):
    return (
        f"${config['position_usd']} / {config['allocation_pct']}% / "
        f"{config['instrument']} / {config['multiplier']}x"
    )


def report_markdown(report):
    if report.get("venue") == "coinbase":
        from quant_ai.research.coinbase_account import report_markdown as coinbase_markdown

        return coinbase_markdown(report)
    lines = [
        "# $100 account study",
        "",
        "## Assumptions and provenance",
        "",
        "- **BROKER-FACT** — none verified.",
        "- **ASSUMPTION (UNVERIFIED)** — fractional units, order and collateral minimums, fees, spreads, "
        "slippage, financing, maintenance margin and access. Ordinary spot and actual funds trade at 1x.",
        "- **HYPOTHETICAL** — synthetic daily resets, opt-in 2x margin, and gross-edge assumptions used "
        "in forced-participation scenarios. The floor and ceiling are two assumption settings, "
        "with the same risk gates and no guaranteed ordering of realized returns.",
        f"- The hypothetical arms freeze the last funded allocation from up to {FORCED_ALLOCATION_LOOKBACK} "
        "completed development sessions. The risk engine checks current spread, liquidity and limits "
        "at entry. The JSON records the allocation date and any rejection at the fit close.",
        "- The grid uses modeled next-open execution with adverse extreme first. Equal exposure is "
        "an initial target before costs, cash caps and changing equity. Actual fund results are "
        "pooled in a shared account and use the observed fund OHLC history.",
        f"- Grid replay uses a {report['protocol']['grid_halt_drawdown_pct']:g}% drawdown halt. "
        "The portfolio replays use each named profile's configured limits.",
        "- Bootstrap draws assume independent 5-session blocks with exchangeable starts. Portfolio "
        "loss means first passage below the stated starting-capital loss threshold, including equality, "
        "over 252 or 756 sessions. Wilson 95% intervals quantify Monte Carlo uncertainty conditional "
        "on the observed input and model.",
        "- Development sizing screens resample realized daily closes and adverse marks. Final-test "
        "grid ruin and liquidation probabilities rerun the frozen strategy on synchronized OHLC-ratio "
        "blocks. Ruin means equity strictly below $20 or $5. The JSON records horizons, draw counts "
        "and intervals. Resampled paths omit dividends and use the assumed cost model.",
        "- Daily paths use NYSE sessions and the latest close mark. ISO weeks and calendar months "
        "include partial periods. Walk-forward account risk state persists between folds. The benchmark "
        "holds through intervening purges to update basket weights. Stitched distributions compound only "
        "one-session benchmark returns on the common OOS clock.",
        "- An unavailable cost-to-edge ratio means no positive gross trade P&L. Gap shortfall is "
        "the loss beyond collateral at a gap exit. Expectancy bps divides each closed trade by actual "
        "entry notional. Grid time under water shows total sessions and the longest run of drawdown periods.",
        "- The daily account study uses the fixed swing universe and the evaluate strategy selection "
        "candidates at the shortest registered swing holding cap. Admission uses only the completed "
        "development validation window. The JSON includes allocation and gate failures per window.",
        "- Historical snapshot statistics and resamples carry no future performance inference.",
        *[f"- {note}" for note in protocol.LIMITATIONS],
        "",
        f"- Account protocol hash `{report['protocol_hash']}`",
        f"- Evaluate protocol hash `{protocol.PROTOCOL_HASH}`",
        f"- Snapshot manifest SHA-256 `{report['snapshot_manifest_hash']}`",
        f"- Git commit `{report['code_git_commit']}` (worktree dirty: {report['code_worktree_dirty']})",
        f"- Run mode {'quick mechanics check' if report['quick'] else 'full study'}",
        f"- Portfolio universe {', '.join(report['portfolio_symbols'])}",
        "",
        f"**{report['claim']}**",
        "",
        "## Sizing, allocation and leverage",
        "",
        f"Searched {report['grid_trial_count']} grid configurations and counted "
        f"{report['strategy_trial_count']} strategy and {report['profile_trial_count']} profile trials "
        f"in the {report['family_size']}-trial family.",
        "",
        *[f"- {scenario}" for scenario in report["unavailable_scenarios"]],
    ]
    for name, grid in report["grid"].items():
        lines.extend(["", f"### {name.replace('_', ' ')}", ""])
        if "trials" not in grid:
            lines.append(grid["status"])
            continue
        failures = Counter(reason for row in grid["trials"] for reason in row["failed_gates"])
        lines.extend(
            [
                f"Symbols {', '.join(grid['symbols'])}. Frozen choice {grid['selected'] or 'none'}.",
                "",
                "Development gate failures by reason",
                "",
                *[f"- {reason}: {count}" for reason, count in sorted(failures.items())],
                "",
                "| Final-test configuration | Return | Exp. USD | Exp. bps | Max DD | Under water | "
                "5% ES USD | Liquidations | Gap shortfall USD | Resampled liquidation | "
                "Ruin $20 / $5 | Cost/edge | Entries | Feasibility |",
                "| --- |" + " ---: |" * 12 + " --- |",
            ]
        )
        for row in grid["holdout"]:
            config, m = row["configuration"], row["metrics"]
            suffix = " · concentrated downside" if row["concentrated_downside_scenario"] else ""
            label = _configuration_label(config) + suffix
            lines.append(_grid_table_row(label, m))
            if config["multiplier"] > 1:
                lines.append(_grid_table_row(f"Matched 1x for {label}", row["matched_one_x"]))
            if (comparison := row["equal_initial_notional"]) and comparison["unleveraged"] is not None:
                lines.append(
                    _grid_table_row(
                        f"${comparison['target_notional_usd']:g} equal-notional 1x for {label}",
                        comparison["unleveraged"],
                    )
                )
        lines.append("")
        for row in grid["holdout"]:
            label = _configuration_label(row["configuration"])
            comparisons = (
                f"beats matched 1x {row['beats_matched_one_x']}, "
                f"beats cash {row['metrics'].get('beats_cash')}"
            )
            if row["equal_initial_notional"]:
                equal = row["equal_initial_notional"]
                if equal["unavailable_reason"]:
                    comparisons += f", equal-notional 1x unavailable ({equal['unavailable_reason']})"
                else:
                    comparisons += f", beats equal-notional 1x {equal['beats_equal_notional_one_x']}"
            failures = row["claim"]["failed_gates"]
            if row["leverage_gate"]:
                failures = list(dict.fromkeys(row["leverage_gate"]["failed_gates"] + failures))
            lines.append(f"- {label} — {comparisons}. Gates — {', '.join(failures) or 'passed'}.")
    for scope, benchmarks in report["benchmarks"].items():
        lines.extend(
            [
                "",
                f"## {scope.replace('_', ' ').title()}",
                "",
                "| Path | Clock | Periods | Mean | Median | P5 | P25 | P75 | P95 | "
                "Worst | Best | Hit | Loss |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        branches = {
            f"{profile} / {case}": values
            for profile, scopes in report["profiles"].items()
            for case, values in scopes[scope].items()
        } | benchmarks
        for name, branch in branches.items():
            for period in ("daily", "weekly", "monthly"):
                if period not in branch:
                    continue
                stats = branch[period]
                values = " | ".join(
                    _format_pct(stats[k])
                    for k in (
                        "mean",
                        "median",
                        "p5",
                        "p25",
                        "p75",
                        "p95",
                        "worst",
                        "best",
                        "hit_rate",
                        "probability_losing",
                    )
                )
                lines.append(f"| {name} | {period} | {stats['count']} | {values} |")
        lines.extend(
            [
                "",
                "| Path | Ending equity | Max DD | Longest DD (sessions) | "
                "1y loss 20/50/80% | 3y loss 20/50/80% |",
                "| --- | ---: | ---: | ---: | --- | --- |",
            ]
        )
        for name, branch in branches.items():
            if "loss_first_passage" not in branch:
                continue
            cells = []
            for horizon in ("1", "3"):
                values = []
                for threshold in ("20", "50", "80"):
                    risk = branch["loss_first_passage"][horizon][threshold]
                    values.append(
                        "—"
                        if risk is None
                        else (
                            f"{_format_pct(risk['probability'])} "
                            f"[{', '.join(map(_format_pct, risk['ci95']))}]"
                        )
                    )
                cells.append(" / ".join(values))
            lines.append(
                f"| {name} | ${branch['ending_equity_usd']:.2f} | {_format_pct(branch['max_drawdown'])} | "
                f"{branch['longest_drawdown_sessions']} | {' | '.join(cells)} |"
            )
        lines.extend(
            [
                "",
                "| Path | Era | Sessions | Net return | Max DD |",
                "| --- | --- | ---: | ---: | ---: |",
            ]
        )
        for name, branch in branches.items():
            for era, breakdown in branch.get("era", {}).items():
                lines.append(
                    f"| {name} | {era} | {breakdown['sessions']} | "
                    f"{_format_pct(breakdown['net_return'])} | {_format_pct(breakdown['max_drawdown'])} |"
                )
        lines.append("")
        for name, branch in branches.items():
            if "trades" in branch:
                lines.append(
                    f"- {name} — {branch['trades']} closed trades, "
                    f"{'all cash' if branch['cash_only'] else 'risk-gated fills'}, "
                    f"{branch['claim']['verdict']}."
                )
    lines.extend(
        [
            "",
            "## Timings",
            "",
            *[
                f"- {name.replace('_', ' ')} {seconds:.2f}s"
                for name, seconds in report["timings_seconds"].items()
            ],
            "",
            "`results.json` contains every development configuration and rejection, the daily equity "
            "curves, allocation decisions, and the complete gate results.",
            "",
        ]
    )
    return "\n".join(lines)
