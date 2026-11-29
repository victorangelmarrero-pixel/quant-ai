"""One-shot market scan over cached data. Deterministic Python only: zero AI/LLM calls.

Pipeline per (symbol, timeframe): load cached bars -> keep completed bars -> validate ->
quality gate -> strategies + per-series detectors (skipped when the series and the
configuration are unchanged since the last scan: results come from the cache) ->
cross-series detectors (always recomputed) -> expire old events -> explainable ranking ->
duplicate/cooldown registry for accepted opportunities.

A future continuous monitor only needs to call `run_scan` on a timer (see
ScannerConfig.interval_seconds); nothing in here depends on a language model.
"""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pandas as pd
from pydantic import BaseModel, ConfigDict

from quant_ai import indicators as ind
from quant_ai.anomaly import UNAVAILABLE_DETECTORS, AnomalyEvent, QualityGate, SeriesContext
from quant_ai.anomaly.base import assess_quality
from quant_ai.anomaly.engine import AVAILABLE_DATA, cross_events, default_detectors, justify
from quant_ai.data.calendar import UnsupportedCalendarDate, age_in_bars, bar_end, completed_bars
from quant_ai.data.models import BAR_COLUMNS, AssetClass, Timeframe, WatchlistItem
from quant_ai.data.store import MarketStore
from quant_ai.data.validation import ValidationReport, grid_mask, row_integrity_mask, validate_ohlcv
from quant_ai.scanner.config import ScannerConfig
from quant_ai.scanner.ranking import Opportunity, build_opportunity
from quant_ai.scanner.state import NEW, SUPPRESSED, ScanState
from quant_ai.strategies import (
    Classification,
    MeanReversion,
    Momentum,
    Signal,
    TrendFollowing,
)
from quant_ai.strategies.mtf import HIGHER_TF, htf_trend_series, trend_state


class SeriesResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: str
    timeframe: Timeframe
    asset_class: AssetClass
    last_bar_ts: datetime | None
    rows: int
    gate: QualityGate
    features: dict[str, float | None] = {}
    signals: list[Signal] = []
    events: list[AnomalyEvent] = []


@dataclass
class ScanResult:
    asof: datetime
    opportunities: list[Opportunity] = field(default_factory=list)
    rejected: list[Opportunity] = field(default_factory=list)
    suppressed: int = 0
    expired: int = 0
    series: list[SeriesResult] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    cached: int = 0
    computed: int = 0
    unavailable: list[tuple[str, tuple[str, ...], str]] = field(default_factory=list)


def _num(x) -> float | None:
    return float(x) if x is not None and math.isfinite(x) else None


def _actions(store: MarketStore, item: WatchlistItem, venue: str, now: datetime) -> dict:
    if not item.asset_class.is_us_session:
        return {}
    d = store.read(venue, item.symbol, Timeframe.D1, now=now, asset_class=item.asset_class)
    if d.empty:
        return {}
    d = d[d["ts"] < now]
    d = d[row_integrity_mask(d) & grid_mask(d["ts"], item.asset_class, Timeframe.D1)]
    d = completed_bars(d, item.asset_class, Timeframe.D1, now)
    dates = d["ts"].dt.tz_convert("America/New_York").dt.date
    out = {}
    for dt, div, spl in zip(dates, d["dividend"], d["split_ratio"], strict=True):
        dividend, split = _num(div), _num(spl)
        if (dividend and dividend > 0) or (split and split > 0):
            out[dt] = (
                dividend if dividend and dividend > 0 else None,
                split if split and split > 0 else None,
            )
    return out


def load_context(
    store: MarketStore, item: WatchlistItem, tf: Timeframe, now: datetime, cfg: ScannerConfig
) -> SeriesContext | None:
    venue = item.provider
    df = store.read(
        venue,
        item.symbol,
        tf,
        end=now,
        relabel=False,
        columns=BAR_COLUMNS,
        limit=cfg.window_bars[tf.value] + 1,
    )
    if df.empty:
        return None
    try:
        if df["ts"].notna().all():
            df = completed_bars(df[df["ts"] < now], item.asset_class, tf, now)
            if df.empty:
                return None
            df = df.tail(cfg.window_bars[tf.value])
        report = validate_ohlcv(df, item.asset_class, tf, now)
        actions = _actions(store, item, venue, now) if report.ok and not report.stale else {}
    except UnsupportedCalendarDate as exc:
        report = ValidationReport(rows=len(df))
        report.add("unsupported_calendar", "error", 1, str(exc))
        actions = {}
    gate = assess_quality(report, cfg.min_rows)
    return SeriesContext(
        symbol=item.symbol,
        timeframe=tf,
        asset_class=item.asset_class,
        df=df[BAR_COLUMNS],
        gate=gate,
        params=cfg.detectors,
        actions=actions,
    )


def _features(ctx: SeriesContext, htf: SeriesContext | None) -> dict[str, float | None]:
    d, c = ctx.df, ctx.close
    a = ind.atr(d["high"], d["low"], c, 14)
    p = ctx.params
    r = ctx.r1
    rs = ind.rolling_volatility(r, p.vol_short, min_periods=p.mp(p.vol_short))
    rl = ind.rolling_volatility(r, p.vol_long, min_periods=p.mp(p.vol_long)).shift(p.vol_short)
    macd_line = ind.macd(c)["macd"]
    htf_t = None
    if htf is not None and htf.gate.ok:
        htf_t = htf_trend_series(d.tail(1), ctx.timeframe, htf.df, htf.timeframe, ctx.asset_class).iloc[-1]
    return {
        "close": _num(c.iloc[-1]),
        "atr": _num(a.iloc[-1]),
        "trend": _num(trend_state(d).iloc[-1]),
        "htf_trend": _num(htf_t),
        "mom": _num(macd_line.iloc[-1] / a.iloc[-1]) if a.iloc[-1] and a.iloc[-1] > 0 else None,
        "rvol": _num(ctx.rvol.iloc[-1]),
        "vol_ratio": _num(rs.iloc[-1] / rl.iloc[-1]) if rl.iloc[-1] and rl.iloc[-1] > 0 else None,
    }


def _compute_series(
    ctx: SeriesContext, htf: SeriesContext | None, cfg: ScannerConfig, now: datetime
) -> SeriesResult:
    last = ctx.df["ts"].max()
    last = last.to_pydatetime() if pd.notna(last) else None
    base = dict(
        symbol=ctx.symbol,
        timeframe=ctx.timeframe,
        asset_class=ctx.asset_class,
        last_bar_ts=last,
        rows=len(ctx.df),
        gate=ctx.gate,
    )
    strategies = [TrendFollowing(cfg.trend), MeanReversion(cfg.mean_reversion), Momentum(cfg.momentum)]
    if not ctx.gate.ok:
        known = now
        if last is not None and "unsupported_calendar" not in ctx.gate.reasons:
            known = bar_end(ctx.asset_class, ctx.timeframe, last)
        sigs = [
            Signal(
                strategy=s.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                bar_ts=last or known,
                known_at=known,
                classification=Classification.INSUFFICIENT_DATA,
                evidence=("quality gate failed: " + ", ".join(ctx.gate.reasons),),
            )
            for s in strategies
        ]
        return SeriesResult(**base, signals=sigs)
    feats = _features(ctx, htf)
    known = ctx.known_at(len(ctx.df) - 1)
    htf_t = None if feats["htf_trend"] is None else int(feats["htf_trend"])
    sigs = [s.evaluate(ctx.df, ctx.symbol, ctx.timeframe, known, htf_t) for s in strategies]
    dets, _ = default_detectors(cfg.pairs, cfg.benchmarks)
    events = [justify(e, ctx) for d in dets for e in d.detect(ctx)]
    return SeriesResult(**base, features=feats, signals=sigs, events=events)


def _context_fingerprint(ctx: SeriesContext | None) -> bytes:
    if ctx is None:
        return b"absent"
    rows = pd.util.hash_pandas_object(ctx.df, index=False).to_numpy().tobytes()
    metadata = (ctx.asset_class, ctx.timeframe, ctx.gate, sorted(ctx.actions.items()))
    return hashlib.sha256(rows + repr(metadata).encode()).digest()


def run_scan(
    store: MarketStore,
    watchlist: list[WatchlistItem],
    cfg: ScannerConfig | None = None,
    now: datetime | None = None,
    timeframes: list[Timeframe] | None = None,
    symbols: set[str] | None = None,
    write_state: bool = True,
    force: bool = False,
) -> ScanResult:
    cfg = cfg or ScannerConfig()
    now = now or datetime.now(UTC)
    tfs = timeframes or cfg.timeframes
    state = ScanState(store) if write_state else None
    res = ScanResult(asof=now)
    ctxs: dict[tuple[str, Timeframe], SeriesContext] = {}
    items = {i.symbol: i for i in watchlist}
    needed = set(tfs) | {HIGHER_TF[t] for t in tfs if t in HIGHER_TF}
    for item in watchlist:
        for tf in item.timeframes:
            if tf in needed:
                ctx = load_context(store, item, tf, now, cfg)
                if ctx is None:
                    if tf in tfs:
                        res.missing.append(f"{item.symbol} {tf.value}: no cached data")
                else:
                    ctxs[(item.symbol, tf)] = ctx

    # ---- per-series results (cached when the series and configuration are unchanged) ----
    results: dict[tuple[str, Timeframe], SeriesResult] = {}
    for (sym, tf), ctx in ctxs.items():
        if tf not in tfs or (symbols and sym not in symbols):
            continue
        htf = ctxs.get((sym, HIGHER_TF[tf])) if tf in HIGHER_TF else None
        key = f"{items[sym].provider}|{sym}|{tf.value}"
        h = hashlib.sha256(
            cfg.fingerprint().encode() + _context_fingerprint(ctx) + _context_fingerprint(htf)
        ).hexdigest()
        last = ctx.df["ts"].iloc[-1].to_pydatetime() if ctx.gate.ok else None
        payload = None if (state is None or force or last is None) else state.get_cached(key, last, h)
        if payload is not None:
            results[(sym, tf)] = SeriesResult.model_validate_json(payload)
            res.cached += 1
        else:
            results[(sym, tf)] = _compute_series(ctx, htf, cfg, now)
            res.computed += 1
            if state is not None and last is not None:
                state.put_cached(key, last, h, results[(sym, tf)].model_dump_json())
    res.series = list(results.values())

    # ---- cross-series detectors (always recomputed) --------------------------------------
    events: list[AnomalyEvent] = [e for r in results.values() for e in r.events]
    _, cross = default_detectors(cfg.pairs, cfg.benchmarks)
    for tf in tfs:
        universe = {s: c for (s, t), c in ctxs.items() if t == tf and c.gate.ok}
        events += [
            e for e in cross_events(universe, cross) if not symbols or e.symbol.split("~")[0] in symbols
        ]

    # ---- expiry, dedupe, ranking ------------------------------------------------------
    live: list[AnomalyEvent] = []
    asset_of = {(r.symbol, r.timeframe): r.asset_class for r in results.values()}

    def age_fn(e: AnomalyEvent) -> int:
        ac = asset_of.get((e.symbol.split("~")[0], e.timeframe), AssetClass.CRYPTO)
        return age_in_bars(ac, e.timeframe, e.bar_ts, now)

    for e in events:
        if age_fn(e) > cfg.expiry_bars:
            res.expired += 1
        else:
            live.append(e)
    groups: dict[tuple[str, Timeframe], list[AnomalyEvent]] = defaultdict(list)
    for e in live:
        groups[(e.symbol, e.timeframe)].append(e)
    for (sym, tf), evs in groups.items():
        lead = sym.split("~")[0]
        r = results.get((lead, tf))
        if r is None:
            continue
        quality = r.gate.quality
        if "~" in sym:
            other = ctxs.get((sym.split("~")[1], tf))
            quality = min(quality, other.gate.quality) if other else 0.0
        opp = build_opportunity(evs, r.signals, r.features, quality, r.asset_class, now, "-", cfg, age_fn)
        if opp.rejected:
            res.rejected.append(opp)
            continue

        status = NEW
        if state is not None:
            primary = max((e for e in evs if e.rejected_reason is None), key=lambda e: e.strength)
            side = primary.bias or primary.move_direction
            status = state.register(
                f"{primary.detector}|{sym}|{tf.value}|{side}", primary, r.asset_class, now, cfg.cooldown_bars
            )
            if status == SUPPRESSED:
                res.suppressed += 1
                continue
        res.opportunities.append(opp.model_copy(update={"status": status}))
    res.opportunities.sort(key=lambda o: o.score, reverse=True)
    res.unavailable = [
        (d.name, tuple(sorted(d.missing(AVAILABLE_DATA))), d.description) for d in UNAVAILABLE_DETECTORS
    ]
    return res
