"""Train-only search and frozen, paired holdout evaluation for leverage research."""

from collections import Counter
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from itertools import product
from math import isfinite

import numpy as np

from quant_ai.backtest import HYPOTHETICAL, NO_CLAIM, SURVIVORSHIP, SYNTHETIC
from quant_ai.backtest.anomaly_validation import validate_anomalies
from quant_ai.backtest.engine import validate_holding_bars
from quant_ai.backtest.leverage import (
    DERIVED,
    FUNDING_SCENARIOS,
    HISTORICAL_PATH,
    leverage_metrics,
    ruin_bootstrap,
    run_leveraged,
    supports_instrument,
)
from quant_ai.backtest.metrics import equity_returns, return_clock
from quant_ai.backtest.validation import chronological_split, moving_blocks, walk_forward_windows
from quant_ai.config import INSTRUMENT_RULES, UNVERIFIED_LEVERAGE, CapitalConfig
from quant_ai.data.calendar import bar_end_times

POSITIONS = (5, 10, 15, 20, 25, 50, 75, 100)
MULTIPLIERS = (1, 2, 3, 4, 5, 6, 8, 10)
PROFILES = ("conservative", "balanced", "aggressive")
INSTRUMENTS = ("margin", "perp", "leveraged_etf")
REJECT_LEVERAGE = "REJECTED: leverage adds risk without sufficient out-of-sample risk-adjusted evidence"


@dataclass(frozen=True)
class ResearchChoice:
    position_usd: float
    multiplier: int


def configuration_grid(positions, profile, rules, config, starting_capital):
    return [
        ResearchChoice(amount, multiple)
        for amount, multiple in product(positions, MULTIPLIERS)
        if amount <= starting_capital * profile.allocation_pct / 100 + 1e-12
        and multiple <= min(profile.max_leverage, rules.max_leverage, config.max_simulated_leverage)
    ]


def leverage_gate(choice, leveraged, baseline, paired_ci, *, min_trades=30):
    if choice.multiplier == 1:
        return {"verdict": "1x REFERENCE", "failed_gates": []}
    reasons = []
    if any(row["trade_count"] < min_trades or row["insufficient_sample"] for row in (leveraged, baseline)):
        reasons.append("insufficient matched holdout sample")
    for key in ("calmar", "sortino", "resampled_ruin_fraction"):
        a, b = leveraged.get(key), baseline.get(key)
        if a is None or b is None or not isfinite(a) or not isfinite(b):
            reasons.append(f"{key} unavailable")
        elif a > b if key == "resampled_ruin_fraction" else a < b:
            reasons.append(f"{key} worsened")
    if leveraged.get("observed_ruin") and not baseline.get("observed_ruin"):
        reasons.append("observed ruin worsened")
    if paired_ci is None or not isfinite(paired_ci[0]) or paired_ci[0] <= 0:
        reasons.append("paired holdout difference is inconclusive")
    return {
        "verdict": REJECT_LEVERAGE if reasons else "MEETS LEVERAGE RESEARCH GATE",
        "failed_gates": reasons,
    }


def _paired_ci(leveraged, baseline, *, block, seed, comparisons):
    first, _, coverage = return_clock(leveraged)
    second, _, comparison_coverage = return_clock(baseline)
    if (
        not first.index.equals(second.index)
        or len(first) < 2 * block
        or min(coverage["coverage"], comparison_coverage["coverage"]) < 1
    ):
        return None
    _, x, _ = equity_returns(leveraged)
    _, y, _ = equity_returns(baseline)
    options = dict(block_size=block, samples=1999, seed=seed, circular=True)
    draws_x, draws_y = moving_blocks(x, **options), moving_blocks(y, **options)
    terminal = np.prod(1 + draws_x, axis=1) - np.prod(1 + draws_y, axis=1)
    tail = 0.025 / comparisons
    return np.quantile(terminal, [tail, 1 - tail]).tolist()


def _profile_capital(capital, profile):
    return CapitalConfig.model_validate(
        capital.model_dump()
        | {
            "min_cash_reserve_pct": profile.reserve_pct,
            "max_position_pct_of_equity": profile.allocation_pct,
            "drawdown_halt_pct": 100 * profile.max_drawdown,
        }
    )


def _floor_breached(row, floor):
    return bool(row and any(mark.equity <= row.starting_capital * floor for mark in row.risk_marks))


def _choose(rows, profile, min_trades, minimum_ruin_resolution):
    failures = Counter()
    feasible = []
    for choice, metrics in rows:
        reasons = []
        if metrics is None:
            failures["unavailable replay"] += 1
            continue
        if metrics["trade_count"] < min_trades:
            reasons.append("insufficient closed trades")
        if metrics["return_clock"]["coverage"] < 1:
            reasons.append("incomplete return clock")
        if metrics["max_drawdown"] > profile.max_drawdown:
            reasons.append("drawdown limit exceeded")
        risk = metrics.get("resampled_ruin_fraction")
        if risk is None:
            reasons.append("insufficient ruin resample")
        elif risk > profile.max_ruin or minimum_ruin_resolution > profile.max_ruin:
            reasons.append("ruin limit or simulation resolution")
        if metrics["observed_ruin"]:
            reasons.append("ruin on replay path")
        expectancy = metrics["net_expectancy_usd"]
        if expectancy is None or expectancy <= 0:
            reasons.append("nonpositive or unavailable net expectancy")
        if reasons:
            failures.update(reasons)
            continue
        downside = max(metrics["max_drawdown"], -(metrics["period_cvar_05"] or 0), 1e-6)
        feasible.append((choice, expectancy / downside))
    best = max(feasible, key=lambda row: (row[1], -row[0].multiplier, -row[0].position_usd), default=None)
    return best, dict(failures)


class _EventStrategy:
    def __init__(self, strategy, times, direction):
        self.strategy = strategy
        self.times = times
        self.direction = direction
        self.name = strategy.name
        self.warmup_bars = strategy.warmup_bars
        self.entry_indicators = strategy.entry_indicators

    def compute(self, bars):
        features = self.strategy.compute(bars)
        flagged = bars.ts.isin(self.times)
        return features.assign(
            long_entry=flagged & (self.direction > 0),
            short_entry=flagged & (self.direction < 0),
            exit_long=False,
            exit_short=False,
        )


def anomaly_profitability(anomaly_report, markets, strategy, *, selected, config, min_trades, **options):
    """Replay frozen candidate holdout triggers through the same cost and bracket ledger."""
    by_market = {(m.symbol, m.timeframe): m for m in markets}
    reports = []
    for row in anomaly_report["hypotheses"]:
        if row["verdict"] != "candidate evidence":
            continue
        symbol = row["symbol"].split("~")[0]
        market = by_market[symbol, row["timeframe"]]
        outcomes = [
            o
            for o in row["independent_outcomes"]
            if o["entry_at"] >= row["holdout_boundary"] and o["event"]["known_at"] >= row["holdout_boundary"]
        ]
        ends = bar_end_times(market.bars, market.asset_class, market.timeframe)
        times = set(market.bars.ts[ends.isin(o["event"]["known_at"] for o in outcomes)])
        direction = -1 if row["short_research_only"] else 1
        viable = [
            (instrument, choice, caps, rules)
            for instrument, choice, caps, rules in selected
            if supports_instrument(market, instrument)
        ]
        for instrument, choice, caps, rules in viable:
            if direction < 0 and (
                choice.multiplier == 1 or not (config.simulate_shorts and rules.shorts_allowed)
            ):
                continue
            result = run_leveraged(
                [market],
                _EventStrategy(strategy, times, direction),
                config=config,
                instrument_type=instrument,
                multiplier=choice.multiplier,
                rules=rules,
                capital=caps,
                position_usd=choice.position_usd,
                max_holding_bars=row["horizon"],
                **options,
            )
            metrics = leverage_metrics(result, min_trades=min_trades)
            reports.append(
                {
                    "detector": row["detector"],
                    "symbol": row["symbol"],
                    "horizon": row["horizon"],
                    "direction": row["direction"],
                    "available_events": len(times),
                    "instrument_type": instrument,
                    "choice": asdict(choice),
                    "metrics": metrics,
                    "status": "insufficient sample"
                    if metrics["trade_count"] < min_trades
                    else "descriptive only",
                }
            )
        if not viable or not any(
            item["detector"] == row["detector"]
            and item["symbol"] == row["symbol"]
            and item["horizon"] == row["horizon"]
            and item["direction"] == row["direction"]
            for item in reports
        ):
            reports.append(
                {
                    "detector": row["detector"],
                    "symbol": row["symbol"],
                    "horizon": row["horizon"],
                    "direction": row["direction"],
                    "available_events": len(times),
                    "status": "insufficient sample: no supported selected instrument and side",
                }
            )
    return {
        "status": "descriptive only"
        if any(row["status"] == "descriptive only" for row in reports)
        else "insufficient sample",
        "policy": "candidate holdout triggers, strategy brackets, timed next-open exit, modelled costs",
        "candidate_count": sum(r["verdict"] == "candidate evidence" for r in anomaly_report["hypotheses"]),
        "results": reports,
    }


def optimize_leverage(
    markets,
    strategy,
    *,
    config,
    capital=None,
    profiles=PROFILES,
    instrument_types=INSTRUMENTS,
    positions=POSITIONS,
    funding_bps=None,
    as_of=None,
    label=SYNTHETIC,
    min_trades=30,
    max_holding_bars=24,
    seed=0,
    costs=None,
):
    validate_holding_bars(max_holding_bars)
    if not config.leverage_simulation_enabled or config.live_leverage_allowed:
        raise ValueError("enable research simulation explicitly")
    if (
        not markets
        or len({m.symbol for m in markets}) != len(markets)
        or len({m.timeframe for m in markets}) != 1
    ):
        raise ValueError("require unique markets on one timeframe")
    if not positions or any(not isfinite(x) or x <= 0 for x in positions):
        raise ValueError("require markets and finite positive position sizes")
    if any(name not in PROFILES for name in profiles) or any(
        kind not in INSTRUMENTS for kind in instrument_types
    ):
        raise ValueError("unknown leverage profile or instrument")
    if min_trades < 1:
        raise ValueError("min_trades must be positive")
    capital = capital or CapitalConfig()
    snapshots = {m.symbol: m.snapshot(as_of) for m in markets}
    report = {
        "label": HYPOTHETICAL,
        "path_label": HISTORICAL_PATH if label != SYNTHETIC else SYNTHETIC,
        "survivorship_bias": SURVIVORSHIP,
        "claim": NO_CLAIM,
        "rules_note": UNVERIFIED_LEVERAGE,
        "data": {
            name: {
                "bars": len(m.bars),
                "start": m.bars.ts.iloc[0] if len(m.bars) else None,
                "end": bar_end_times(m.bars, m.asset_class, m.timeframe).iloc[-1] if len(m.bars) else None,
            }
            for name, m in snapshots.items()
        },
        "instruments": {},
        "cash_baseline": {
            "starting_capital": capital.starting_capital_usd,
            "net_return": 0.0,
            "max_drawdown": 0.0,
            "resampled_ruin_fraction": 0.0,
        },
        "search_note": "Train-only grid; only frozen choices receive paired holdout inference.",
        "untested_leverage_verdict": REJECT_LEVERAGE,
        "capital_efficiency_definition": "net profit per average collateral dollar over the matched window",
        "paired_interval_comparisons": len(profiles) * len(instrument_types),
    }
    comparisons = max(1, report["paired_interval_comparisons"])
    selected = []

    def study_instrument(instrument):
        rules = INSTRUMENT_RULES[instrument]
        if funding_bps is not None and instrument == "perp":
            rules = type(rules).model_validate(rules.model_dump() | {"funding_bps": funding_bps})
        sources = [
            market
            for market in markets
            if supports_instrument(market, instrument) and len(snapshots[market.symbol].bars)
        ]
        clocks = {
            m.symbol: bar_end_times(snapshots[m.symbol].bars, m.asset_class, m.timeframe) for m in sources
        }
        times = sorted({t for clock in clocks.values() for t in clock})
        rows = {}
        report["instruments"][instrument] = {
            "rules": rules.model_dump(),
            "assumptions": UNVERIFIED_LEVERAGE,
            "path_transform": DERIVED if instrument == "leveraged_etf" else "cached underlying OHLCV proxy",
            "profiles": rows,
        }
        if not times:
            for name in profiles:
                rows[name] = {
                    "status": "NO CONFIGURATION PASSES",
                    "reason": "no eligible aligned cached path",
                    "configurations_searched": 0,
                    "train_selection": None,
                    "walk_forward": [],
                    "selection_stability": None,
                }
            return
        train, validation, test = chronological_split(len(times), max_holding_bars)

        def window_options(window):
            start, end = times[window.start], times[window.stop - 1]
            deadlines = {}
            for symbol, ends in clocks.items():
                final = ends.searchsorted(end, side="right")
                deadlines[symbol] = (
                    ends.iloc[final - max_holding_bars - 1] if final > max_holding_bars else start
                )
            return dict(
                trade_start=start,
                as_of=end,
                entry_cutoffs=deadlines,
                max_holding_bars=max_holding_bars,
                label=label,
                costs=costs,
            )

        @lru_cache(maxsize=24)
        def evaluate(window, choice, caps, terms, *, resample=True):
            if not window:
                return None, None
            options = window_options(window)
            contract = dict(
                instrument_type=instrument,
                multiplier=choice.multiplier,
                rules=terms,
                capital=caps,
                position_usd=choice.position_usd,
            )
            try:
                result = run_leveraged(sources, strategy, config=config, **contract, **options)
            except ValueError as error:
                if not any(
                    reason in str(error)
                    for reason in ("synthetic daily-reset ETF exhausted", "missing effective funding mark")
                ):
                    raise
                return None, None
            metrics = leverage_metrics(result, min_trades=min_trades)
            metrics["observed_ruin"] = getattr(result, "ruin", False) or _floor_breached(
                result, config.ruin_floor
            )
            if resample and metrics["trade_count"] >= min_trades and metrics["return_clock"]["coverage"] == 1:
                risk = ruin_bootstrap(sources, strategy, config=config, seed=seed, **contract, **options)
            else:
                risk = {
                    "resampled_ruin_fraction": None,
                    "terminal_pnl_cvar_05_usd": None,
                    "status": "insufficient sample or descriptive scenario",
                    "samples": 0,
                    "horizon_bars": config.ruin_horizon_bars,
                }
            return result, metrics | risk

        def compare(window, choice, caps):
            primary, metrics = evaluate(window, choice, caps, rules)
            baseline, one = evaluate(window, replace(choice, multiplier=1), caps, rules)
            if primary is None or baseline is None:
                return {
                    "status": "insufficient matched holdout sample",
                    "selected": metrics,
                    "one_x": one,
                    "leverage_gate": {
                        "verdict": REJECT_LEVERAGE if choice.multiplier > 1 else "1x REFERENCE",
                        "failed_gates": ["no comparable holdout path"],
                    },
                }
            ci = _paired_ci(
                primary, baseline, block=config.bootstrap_block_bars, seed=seed, comparisons=comparisons
            )
            return {
                "start": times[window.start],
                "end": times[window.stop - 1],
                "selected": metrics,
                "one_x": one,
                "paired_terminal_return_difference_ci": ci,
                "leverage_gate": leverage_gate(choice, metrics, one, ci, min_trades=min_trades),
            }

        for name in profiles:
            profile = getattr(config, name)
            caps = _profile_capital(capital, profile)
            grid = configuration_grid(
                tuple(dict.fromkeys(positions)), profile, rules, config, capital.starting_capital_usd
            )

            def search(window, caps=caps, grid=grid, profile=profile):
                results = [(choice, evaluate(window, choice, caps, rules)[1]) for choice in grid]
                best, reasons = _choose(results, profile, min_trades, 1 / config.bootstrap_samples)
                return best, reasons, results

            best, reasons, results = search(train)
            row = {
                "status": "NO CONFIGURATION PASSES" if best is None else "FROZEN TRAIN SELECTION",
                "constraints": profile.model_dump(),
                "configurations_searched": len(results),
                "selection_rejections": reasons,
                "train_grid": [{"choice": asdict(choice), "metrics": metrics} for choice, metrics in results],
                "train_selection": asdict(best[0]) if best else None,
                "train_objective": best[1] if best else None,
                "walk_forward": [],
                "selection_stability": None,
                "reason": "no requested configuration fits instrument and profile limits"
                if not grid
                else None,
            }
            rows[name] = row
            if best:
                choice = best[0]
                selected.append((instrument, choice, caps, rules))
                row["validation"] = compare(validation, choice, caps)
                row["test"] = compare(test, choice, caps)
                folds = []
                initial = max(1, len(train) // 2)
                for earlier, later in walk_forward_windows(
                    len(train), initial, max(1, len(train) // 6), max_holding_bars
                ):
                    frozen, _, _ = search(earlier)
                    folds.append(
                        {
                            "train_end": times[earlier.stop - 1],
                            "holdout_start": times[later.start],
                            "selection": asdict(frozen[0]) if frozen else None,
                            "comparison": compare(later, frozen[0], caps) if frozen else None,
                            "configurations_searched": len(grid),
                        }
                    )
                row["walk_forward"] = folds
                row["selection_stability"] = (
                    sum(fold["selection"] == asdict(choice) for fold in folds) / len(folds) if folds else None
                )
            if instrument == "perp":
                reference = (
                    best[0]
                    if best and best[0].multiplier > 1
                    else ResearchChoice(
                        min(15, capital.starting_capital_usd * profile.allocation_pct / 100),
                        min(2, profile.max_leverage, config.max_simulated_leverage),
                    )
                )
                row["funding_sensitivity"] = [
                    {
                        "funding_bps_per_interval": bps,
                        "scenario": "hypothetical",
                        "window": "train",
                        "choice": asdict(reference),
                        "metrics": evaluate(
                            train,
                            reference,
                            caps,
                            rules.model_copy(update={"funding_bps": bps}),
                            resample=False,
                        )[1],
                    }
                    for bps in FUNDING_SCENARIOS
                ]

    for instrument in instrument_types:
        study_instrument(instrument)

    anomaly = validate_anomalies(markets, as_of=as_of, costs=costs, label=label)
    report["anomaly_profitability"] = anomaly_profitability(
        anomaly,
        markets,
        strategy,
        selected=selected,
        config=config,
        min_trades=min_trades,
        as_of=as_of,
        label=label,
        costs=costs,
    )
    report["anomaly_profitability"].update(
        family_size=anomaly["family_size"], underpowered=anomaly["underpowered"]
    )
    report["configurations_searched"] = sum(
        row["configurations_searched"]
        + sum(f["configurations_searched"] for f in row.get("walk_forward", []))
        for instrument in report["instruments"].values()
        for row in instrument["profiles"].values()
    )
    return report
