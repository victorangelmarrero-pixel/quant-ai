"""Runs detectors and separates candidate opportunities from artefacts and justified moves."""

from __future__ import annotations

from quant_ai.anomaly.base import AnomalyEvent, CrossSeriesDetector, Detector, SeriesContext
from quant_ai.anomaly.detectors import (
    AbnormalMove,
    CorrelationBreakdown,
    FlashCrashCandidate,
    PotentialOverreaction,
    RegimeTransition,
    RelativeStrengthAnomaly,
    StatisticalDeviation,
    UnusualVolume,
    VolatilitySpike,
)
from quant_ai.data.calendar import is_early_close, session_bounds

AVAILABLE_DATA = frozenset({"ohlcv"})


def default_detectors(
    pairs: list[tuple[str, str]], benchmarks: dict[str, str]
) -> tuple[list[Detector], list[CrossSeriesDetector]]:
    return (
        [
            AbnormalMove(),
            FlashCrashCandidate(),
            UnusualVolume(),
            StatisticalDeviation(),
            VolatilitySpike(),
            PotentialOverreaction(),
            RegimeTransition(),
        ],
        [CorrelationBreakdown(pairs), RelativeStrengthAnomaly(benchmarks)],
    )


def justify(ev: AnomalyEvent, ctx: SeriesContext, *, label: str = "") -> AnomalyEvent:
    """Attach artefact/justification findings. Never deletes: rejected events stay visible."""
    i = int(ctx.df.index[ctx.df["ts"] == ev.bar_ts][0])
    reject, conflicts = ev.rejected_reason, list(ev.conflicts)
    if ev.kind in {"price", "overreaction", "volume", "volatility", "relative_strength", "correlation"}:
        start = i
        if ev.source_bar_ts is not None:
            start = int(ctx.df["ts"].searchsorted(ev.source_bar_ts))
        dates = {ctx.session_date(j): j for j in range(i, start - 1, -1)}
        for day, j in sorted(dates.items()):
            act = ctx.actions.get(day)
            if act:
                div, split = act
                if split:
                    reject = reject or f"corporate_action:split({split:g}){label}"
                if div:
                    px = float(ctx.close.iloc[max(0, j - 1)])
                    conflicts.append(f"ex-dividend day: dividend {div:g} = {div / px:.2%} of price{label}")
        vol = float(ctx.df["volume"].iloc[i])
        if vol == 0:
            conflicts.append(f"zero-volume bar: possible stale print{label}")
        elif ev.kind in {"price", "overreaction"}:
            rv = ctx.rvol.iloc[i]
            if rv == rv and rv < 0.3:
                conflicts.append(f"price move on thin volume (relative volume {rv:.2f})")
    if ev.kind == "volume" and ctx.intraday_equity:
        sd = ctx.session_date(i)
        bounds = session_bounds(sd)
        if is_early_close(sd):
            reject = reject or "invalid_baseline: early-close session vs normal-day time-of-day volume"
        elif bounds is not None and ev.known_at == bounds[1]:
            conflicts.append("closing-session bar: volume is structurally elevated (closing auction)")
    return ev.model_copy(update={"rejected_reason": reject, "conflicts": tuple(conflicts)})


def run_detectors(
    contexts: dict[str, SeriesContext],
    detectors: list[Detector],
    cross: list[CrossSeriesDetector],
) -> list[AnomalyEvent]:
    """`contexts`: symbol -> context for ONE timeframe. Series failing the quality gate are
    skipped entirely (bad/stale data must not generate opportunities)."""
    ok = {s: c for s, c in contexts.items() if c.gate.ok}
    events: list[AnomalyEvent] = []
    for ctx in ok.values():
        for d in detectors:
            events += [justify(e, ctx) for e in d.detect(ctx)]
    return events + cross_events(ok, cross)


def cross_events(
    contexts: dict[str, SeriesContext], detectors: list[CrossSeriesDetector]
) -> list[AnomalyEvent]:
    events = []
    for detector in detectors:
        for event in detector.detect(contexts):
            legs = event.symbol.split("~")
            if event.comparison_symbol is not None and event.comparison_symbol not in legs:
                legs.append(event.comparison_symbol)
            for symbol in legs:
                event = justify(event, contexts[symbol], label=f" ({symbol})")
            events.append(event)
    return events
