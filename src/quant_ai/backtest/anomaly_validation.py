"""Offline conditional-return tests with a circular block permutation null."""

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite

import numpy as np
import pandas as pd

from quant_ai.anomaly.base import AnomalyEvent, QualityGate, SeriesContext, assess_quality
from quant_ai.anomaly.engine import default_detectors, justify
from quant_ai.backtest import HISTORICAL, NO_CLAIM, SURVIVORSHIP, SYNTHETIC
from quant_ai.backtest.costs import AssetCosts, CostModel
from quant_ai.backtest.engine import MarketSeries
from quant_ai.data.calendar import NY, bar_end_times
from quant_ai.data.models import Timeframe
from quant_ai.data.validation import validate_ohlcv
from quant_ai.scanner.config import ScannerConfig


def benjamini_hochberg(p_values) -> np.ndarray:
    p = np.asarray(p_values, dtype=float)
    if p.ndim != 1 or not np.isfinite(p).all() or np.any((p < 0) | (p > 1)):
        raise ValueError("require a vector of finite p-values in [0, 1]")
    order = np.argsort(p, kind="stable")
    ranked = p[order] * len(p) / np.arange(1, len(p) + 1)
    adjusted = np.empty_like(p)
    adjusted[order] = np.minimum(1, np.minimum.accumulate(ranked[::-1])[::-1])
    return adjusted


def permutation_pvalue(values, indices, *, permutations=1999, seed=0) -> float:
    """Right tail. Rotate the ordered outcome series as a block relative to the event mask.

    Include the unshifted mask in the randomization distribution. Missing windows stay
    at their original offsets; use only rotations with all selected windows observable.
    """
    if permutations < 1:
        raise ValueError("permutations must be positive")
    values = np.asarray(values, dtype=float)
    indices = np.asarray(indices, dtype=int)
    if not len(indices) or len(values) < 2:
        return 1.0
    observed = values[indices].mean()
    if not isfinite(observed):
        raise ValueError("selected outcomes must be finite")
    rotations = np.arange(1, len(values))
    if len(rotations) > permutations:
        rotations = np.random.default_rng(seed).choice(rotations, size=permutations, replace=False)
    sample = values[(indices[None, :] + rotations[:, None]) % len(values)]
    means = sample[np.isfinite(sample).all(axis=1)].mean(axis=1)
    if not len(means):
        return 1.0
    return float((1 + np.count_nonzero(means >= observed - 1e-15)) / (1 + len(means)))


@dataclass(frozen=True)
class Outcome:
    event: AnomalyEvent
    entry_index: int
    entry_at: pd.Timestamp
    exit_at: pd.Timestamp
    gross_return: float
    net_return: float

    def report(self):
        return vars(self) | {"event": self.event.model_dump()}


def _forward(ctx, horizon, direction, cost: AssetCosts, notional):
    # Index each label by its entry bar. Only labels with a preceding signal bar
    # and a continuous path through the last held close enter either distribution.
    n = len(ctx.df)
    gross, net = np.full(n, np.nan), np.full(n, np.nan)
    if n <= horizon:
        return gross, net
    entries = np.arange(1, n - horizon + 1)
    broken = np.r_[0, np.cumsum(~ctx.bars["contiguous"].to_numpy())]
    starts = entries[broken[entries + horizon] == broken[entries]]
    exits = starts + horizon - 1
    ratio = ctx.df["close"].to_numpy()[exits] / ctx.df["open"].to_numpy()[starts]
    gross[starts] = direction * (ratio - 1)
    net[starts] = gross[starts] - cost.round_trip_fraction(notional, direction, ratio)
    return gross, net


def _session_actions(market):
    daily = market.bars if market.timeframe is Timeframe.D1 else market.daily_actions
    if daily is None or not market.asset_class.is_us_session:
        return {}
    ends = bar_end_times(daily, market.asset_class, Timeframe.D1)
    actions = {}
    for bar, end in zip(daily.itertuples(index=False), ends, strict=True):
        dividend, split = (
            float(v) if pd.notna(v) and isfinite(v) and v > 0 else None
            for v in (bar.dividend, bar.split_ratio)
        )
        if dividend or split:
            actions[bar.ts.tz_convert(NY).date()] = (end, (dividend, split))
    return actions


def _directions(event, bar):
    if event.bias:
        return [("bias_long" if event.bias > 0 else "bias_short", event.bias)]
    move = event.move_direction or int(np.sign(bar.close - bar.open))
    if not move:
        return []
    name = "up" if move > 0 else "down"
    return [(f"continuation_{name}", move), (f"reversal_{name}", -move)]


def validate_anomalies(
    series: list[MarketSeries],
    *,
    scanner: ScannerConfig | None = None,
    costs: CostModel | None = None,
    horizons: tuple[int, ...] = (1, 3, 6, 12, 24),
    q: float = 0.10,
    min_events: int = 30,
    permutations: int = 1999,
    seed: int = 0,
    position_usd: float = 15,
    as_of=None,
    label: str = SYNTHETIC,
) -> dict:
    scanner = scanner or ScannerConfig()
    costs = costs or CostModel()
    if (
        not horizons
        or min(horizons) < 1
        or len(set(horizons)) != len(horizons)
        or not 0 < q < 1
        or min_events < 1
        or permutations < 1
        or not isfinite(position_usd)
        or position_usd <= 0
        or label not in {SYNTHETIC, HISTORICAL}
    ):
        raise ValueError("invalid anomaly validation configuration")
    if as_of is not None and as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    markets = {}
    for source in series:
        key = (source.timeframe, source.symbol)
        if key in markets:
            raise ValueError("duplicate symbol/timeframe")
        markets[key] = source.snapshot(as_of)
    detectors, cross = default_detectors(scanner.pairs, scanner.benchmarks)
    by_timeframe = defaultdict(dict)
    data = []
    action_history = {}
    ends_by_key = {}
    for (tf, symbol), market in sorted(markets.items()):
        bars = market.bars
        ends = bar_end_times(bars, market.asset_class, tf)
        # Staleness answers a live-scanner question. Replay validates at the last close.
        gate = (
            assess_quality(validate_ohlcv(bars, market.asset_class, tf, ends.iloc[-1]), scanner.min_rows)
            if len(bars)
            else QualityGate(ok=False, quality=0, reasons=("empty",))
        )
        data.append(
            {
                "symbol": symbol,
                "timeframe": tf,
                "bars": len(bars),
                "start": bars["ts"].iloc[0] if len(bars) else None,
                "end": ends.iloc[-1] if len(bars) else None,
                "quality": gate.model_dump(),
            }
        )
        if gate.ok:
            params = scanner.detectors.model_copy(update={"lookback_bars": len(bars)})
            by_timeframe[tf][symbol] = SeriesContext(symbol, tf, market.asset_class, bars, gate, params)
            action_history[tf, symbol] = _session_actions(market)
            ends_by_key[tf, symbol] = ends

    rows = []
    observed_outcomes = defaultdict(list)
    artefacts = []
    unscored = []
    for tf, contexts in sorted(by_timeframe.items()):
        observed = []
        planned = {}
        for ctx in contexts.values():
            for detector in detectors:
                planned[(detector.name, ctx.symbol)] = ctx.symbol
                observed.extend(detector.detect(ctx))
        for detector in cross:
            observed.extend(detector.detect(contexts))
            for a, b in getattr(detector, "pairs", ()):
                if a in contexts and b in contexts:
                    planned[detector.name, f"{a}~{b}"] = a
            for a, b in getattr(detector, "benchmarks", {}).items():
                if a in contexts and b in contexts and a != b:
                    planned[detector.name, a] = a

        labels = {
            (symbol, h, side): _forward(ctx, h, side, costs.for_asset(ctx.asset_class), position_usd)
            for symbol, ctx in contexts.items()
            for h in horizons
            for side in (-1, 1)
        }

        for event in sorted(observed, key=lambda e: (e.known_at, e.detector, e.symbol)):
            symbol = event.symbol.split("~")[0]
            ctx = contexts[symbol]
            for leg in dict.fromkeys((symbol, event.comparison_symbol)):
                if leg is None:
                    continue
                leg_ctx = contexts[leg]
                leg_ctx.actions = {
                    day: action
                    for day, (known, action) in action_history[tf, leg].items()
                    if known <= event.known_at
                }
                event = justify(event, leg_ctx, label=f" ({leg})" if leg != symbol else "")
            # A cross-series event can be known later than the primary leg's close.
            i = int(ctx.df["ts"].searchsorted(event.known_at, side="left"))
            event_idx = int(ctx.df["ts"].searchsorted(event.bar_ts))
            bar = ctx.df.iloc[event_idx]
            directions = _directions(event, bar)
            destination = []
            if event.rejected_reason:
                artefacts.append({"event": event.model_dump(), "outcomes": destination})
            elif not directions:
                unscored.append({"event": event.model_dump(), "reason": "flat_move"})
            for horizon in horizons:
                for name, direction in directions:
                    gross, net = labels[symbol, horizon, direction]
                    if i >= len(gross) or not np.isfinite(gross[i]):
                        continue
                    outcome = Outcome(
                        event,
                        i,
                        ctx.df["ts"].iloc[i],
                        ends_by_key[tf, symbol].iloc[i + horizon - 1],
                        float(gross[i]),
                        float(net[i]),
                    )
                    if event.rejected_reason:
                        destination.append({"horizon": horizon, "direction": name, **outcome.report()})
                    else:
                        key = (event.detector, event.symbol, tf, horizon, name)
                        observed_outcomes[key].append(outcome)

        for (detector, symbol), primary in sorted(planned.items()):
            names = (
                {"bias_long": 1, "bias_short": -1}
                if detector
                in {
                    "flash_crash_candidate",
                    "price_deviation",
                    "potential_overreaction",
                    "relative_strength",
                }
                else {"continuation_up": 1, "continuation_down": -1, "reversal_up": -1, "reversal_down": 1}
            )
            if detector == "flash_crash_candidate":
                names.pop("bias_short")
            for h in horizons:
                for name, direction in names.items():
                    key = (detector, symbol, tf, h, name)
                    outcomes = observed_outcomes.pop(key, [])
                    independent, prior_index, episodes = [], -h, set()
                    for outcome in outcomes:
                        source = outcome.event.source_bar_ts or outcome.event.bar_ts
                        if outcome.entry_index - prior_index < h or source in episodes:
                            continue
                        independent.append(outcome)
                        prior_index = outcome.entry_index
                        episodes.add(source)
                    baseline, _ = labels[primary, h, direction]
                    indices = [o.entry_index for o in independent]
                    midpoint = len(baseline) // 2
                    oos = [o.net_return for o in independent if o.entry_index >= midpoint]
                    mean_gross = (
                        float(np.mean([o.gross_return for o in independent])) if independent else None
                    )
                    mean_net = float(np.mean([o.net_return for o in independent])) if independent else None
                    viable = baseline[np.isfinite(baseline)]
                    rows.append(
                        {
                            "detector": detector,
                            "symbol": symbol,
                            "timeframe": tf,
                            "horizon": h,
                            "direction": name,
                            "short_research_only": direction < 0,
                            "n_independent": len(independent),
                            "n_eligible": len(outcomes),
                            "n_out_of_sample": len(oos),
                            "n_unconditional_overlapping": len(viable),
                            "mean_gross": mean_gross,
                            "mean_net": mean_net,
                            "unconditional_mean_gross": float(viable.mean()) if len(viable) else None,
                            "out_of_sample_mean_net": float(np.mean(oos)) if oos else None,
                            "p_value": permutation_pvalue(
                                baseline, indices, permutations=permutations, seed=seed
                            )
                            if len(independent) >= min_events
                            else 1.0,
                            "independent_outcomes": [o.report() for o in independent],
                        }
                    )

    adjusted = benjamini_hochberg([row["p_value"] for row in rows])
    for row, adj in zip(rows, adjusted, strict=True):
        reasons = []
        if row["n_independent"] < min_events:
            reasons.append("insufficient independent events")
        if adj > q:
            reasons.append("BH threshold unmet")
        if (row["mean_net"] or 0) <= 0:
            reasons.append("no positive mean net return")
        if (row["out_of_sample_mean_net"] or 0) <= 0:
            reasons.append("no positive net return in chronological second half")
        row.update(
            bh_adjusted=float(adj),
            bh_significant=bool(adj <= q),
            bonferroni=min(1.0, row["p_value"] * len(rows)),
            verdict="rejected: " + "; ".join(reasons) if reasons else "candidate evidence",
        )
    return {
        "label": label,
        "survivorship_bias": SURVIVORSHIP,
        "claim": NO_CLAIM,
        "data": data,
        "family_size": len(rows),
        "q": q,
        "seed": seed,
        "permutations": permutations,
        "min_events": min_events,
        "multiple_testing": "BH across the configured validation family; uncontrolled in the live scanner",
        "null": "stationary circular shifts of unconditional same-series gross returns",
        "hypotheses": rows,
        "artefacts": artefacts,
        "unscored": unscored,
    }
