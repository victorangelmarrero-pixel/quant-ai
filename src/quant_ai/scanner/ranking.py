"""Explainable research ranking. PRELIMINARY HEURISTICS.

The score (0-100) is a weighted average of transparent components in [0, 1]. It orders
research candidates for human review. It is NOT a probability, win rate or expected return,
and none of the weights has been validated or calibrated (Phase 4 will test them).
Candidates are rejected, not ranked, when evidence is insufficient or contradictory.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from quant_ai.anomaly.base import AnomalyEvent
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.scanner.config import ScannerConfig
from quant_ai.strategies import Signal

SCORE_NOTE = "Heuristic ordering score, not a probability or expected return (unvalidated)."


class Opportunity(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: str
    timeframe: Timeframe
    driver: str  # primary detector
    bias: int  # research-hypothesis direction (+1 long, -1 short [research-only], 0 neutral)
    score: float
    components: dict[str, float]
    bar_ts: datetime
    known_at: datetime
    evaluated_at: datetime
    age_bars: float
    status: str  # NEW | ONGOING
    evidence: tuple[str, ...]
    conflicts: tuple[str, ...]
    caveats: tuple[str, ...]
    strategy_view: dict[str, str]
    rejected: bool = False
    reject_reasons: tuple[str, ...] = ()
    research_only: bool = False
    note: str = SCORE_NOTE


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def components(
    primary: AnomalyEvent,
    feats: dict,
    age_bars: float,
    quality: float,
    n_conflicts: int,
    asset_class: AssetClass,
    cfg: ScannerConfig,
) -> dict[str, float]:
    b = primary.bias

    def aligned(x) -> float:  # map a signed quantity to [0,1] relative to the bias
        return 0.5 if (x is None or b == 0 or x != x) else 0.5 + 0.5 * math.tanh(b * x)

    trend = feats.get("htf_trend")
    trend = feats.get("trend") if trend is None or trend != trend else trend
    trend_c = (
        0.5 if (trend is None or trend != trend or b == 0) else {1: 1.0, 0: 0.5, -1: 0.0}[int(b * trend)]
    )
    rv = feats.get("rvol")
    vr = feats.get("vol_ratio")
    atr, close = feats.get("atr"), feats.get("close")
    if atr and close and atr == atr and close == close and atr > 0:
        cost_atr = cfg.cost_bps_round_trip.get(asset_class.value, 0.0) / 1e4 * close / atr
        cost_c = 1.0 - _clip(cost_atr / 0.5)
    else:
        cost_c = 0.5  # unknown
    return {
        "magnitude": 0.3 + 0.7 * _clip(primary.strength - 1.0),
        "trend_alignment": trend_c,
        "momentum": aligned(feats.get("mom")),
        "volume": 0.0 if (rv is None or rv != rv) else _clip(rv / 3.0),
        "volatility": 0.5 if (vr is None or vr != vr) else 1.0 - _clip((vr - 1.5) / 3.0),
        "data_quality": _clip(quality),
        "freshness": _clip(1.0 - age_bars / cfg.expiry_bars),
        "costs": cost_c,
        "conflicts": _clip(1.0 - 0.25 * n_conflicts),
    }


def weighted_score(comp: dict[str, float], cfg: ScannerConfig) -> float:
    w = cfg.weights.model_dump()
    return 100.0 * sum(w[k] * comp[k] for k in w) / sum(w.values())


def build_opportunity(
    events: list[AnomalyEvent],
    signals: list[Signal],
    feats: dict,
    quality: float,
    asset_class: AssetClass,
    asof: datetime,
    status: str,
    cfg: ScannerConfig,
    age_fn: Callable[[AnomalyEvent], int],
) -> Opportunity:
    """`events`: all events for one (symbol, timeframe) group, rejected ones included."""
    good = [e for e in events if e.rejected_reason is None]
    tf = events[0].timeframe
    if not good:
        e = max(events, key=lambda x: x.strength)
        age = float(age_fn(e))
        return _rejected(e, [e.rejected_reason or "no valid evidence"], age, status, signals, asof)
    primary = max(good, key=lambda e: e.strength)
    b = primary.bias
    age = float(age_fn(primary))
    ev, conf = list(primary.evidence), list(primary.conflicts)
    opposing = set()
    for o in good:
        if o is not primary:
            tag = f"also {o.detector}: " + (o.evidence[0] if o.evidence else "")
            if b and o.bias == -b:
                if o.detector not in opposing:
                    conf.append(tag + " (opposite bias)")
                    opposing.add(o.detector)
            else:
                ev.append(tag)
    view = {s.strategy: s.classification.value for s in signals}
    for s in signals:
        if s.bias != 0 and b != 0:
            (ev if s.bias == b else conf).append(f"{s.strategy}: {s.classification.value}")
        if b and s.bias == b:
            conf.extend(
                "higher-timeframe trend opposes the hypothesis"
                if c == "higher-timeframe trend opposes this direction"
                else f"{s.strategy}: {c}"
                for c in s.conflicts
            )
    if b and feats.get("htf_trend") not in (None,) and feats.get("htf_trend") == feats.get("htf_trend"):
        if int(feats["htf_trend"]) == -b:
            conf.append("higher-timeframe trend opposes the hypothesis")
    conf = list(dict.fromkeys(conf))
    comp = components(primary, feats, age, quality, len(conf), asset_class, cfg)
    score = weighted_score(comp, cfg)
    reasons = []
    if "possible_bad_print" in primary.tags:
        reasons.append("possible bad print")
    if len(conf) >= cfg.max_conflicts:
        reasons.append(f"{len(conf)} conflicting evidence items (max {cfg.max_conflicts - 1})")
    if score < cfg.min_score:
        reasons.append(f"score {score:.0f} below minimum {cfg.min_score:g}")
    return Opportunity(
        symbol=primary.symbol,
        timeframe=tf,
        driver=primary.detector,
        bias=b,
        score=round(score, 1),
        components={k: round(v, 3) for k, v in comp.items()},
        bar_ts=primary.bar_ts,
        known_at=primary.known_at,
        evaluated_at=asof,
        age_bars=round(age, 2),
        status=status,
        evidence=tuple(ev),
        conflicts=tuple(conf),
        caveats=tuple(dict.fromkeys(primary.caveats)),
        strategy_view=view,
        rejected=bool(reasons),
        reject_reasons=tuple(reasons),
        research_only=b == -1,
    )


def _rejected(e: AnomalyEvent, reasons, age, status, signals, asof) -> Opportunity:
    return Opportunity(
        symbol=e.symbol,
        timeframe=e.timeframe,
        driver=e.detector,
        bias=e.bias,
        score=0.0,
        components={},
        bar_ts=e.bar_ts,
        known_at=e.known_at,
        evaluated_at=asof,
        age_bars=round(age, 2),
        status=status,
        evidence=e.evidence,
        conflicts=e.conflicts,
        caveats=e.caveats,
        strategy_view={s.strategy: s.classification.value for s in signals},
        rejected=True,
        reject_reasons=tuple(reasons),
    )
