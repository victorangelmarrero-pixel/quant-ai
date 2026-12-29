"""Publish an atomic, immutable-prefix Yahoo batch for the Phase 7 equity worker."""

import fcntl
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from quant_ai.backtest.engine import SPLIT_ADJUSTED, MarketSeries
from quant_ai.dashboard.calc import benchmark_curve
from quant_ai.data.calendar import (
    NY,
    bar_end_times,
    expected_bar_starts,
    latest_complete_bar_start,
    session_bar_starts,
    session_bounds,
)
from quant_ai.data.models import BAR_COLUMNS, AssetClass, Timeframe
from quant_ai.data.providers.yahoo import YahooProvider
from quant_ai.data.validation import row_integrity_mask, utc_timestamps
from quant_ai.phase7 import engine, feed
from quant_ai.phase7.profiles import EQUITY_DELAY, equity_profile
from quant_ai.phase7.revisions import audit_revisions, compare_revisions

BATCH = "yahoo-equity.parquet"
BOOTSTRAP = pd.Timedelta(days=14)
SERIES_COLUMNS = [*BAR_COLUMNS, "fetched_at", "adjusted_close"]


def _now():
    return datetime.now(UTC)


def _series(batch, symbol, tf):
    return batch.loc[(batch.symbol == symbol) & (batch.timeframe == tf.value), SERIES_COLUMNS].reset_index(
        drop=True
    )


def _grid(frame, tf):
    return expected_bar_starts(AssetClass.EQUITY, tf, frame.ts.min(), frame.ts.max())


def _validate(frame, tf):
    if (
        frame.empty
        or not utc_timestamps(frame.ts)
        or not utc_timestamps(frame.fetched_at)
        or frame[["ts", "fetched_at"]].isna().any().any()
        or frame.ts.duplicated().any()
        or not frame.ts.is_monotonic_increasing
        or not frame.ts.isin(_grid(frame, tf)).all()
        or not row_integrity_mask(frame).all()
        or (frame.fetched_at < bar_end_times(frame, AssetClass.EQUITY, tf)).any()
    ):
        raise ValueError(f"invalid Yahoo {tf.value} equity feed series")


def read(directory):
    return pd.read_parquet(directory / BATCH)


def refresh(directory: Path, *, provider=None, clock=_now):
    """Stage all ten series and publish only after validation and revision checks."""
    profile = equity_profile()
    provider = provider if provider is not None else YahooProvider(clock=clock)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".yahoo-equity.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cutoff = engine.utc(clock())
        previous = read(directory) if (directory / BATCH).exists() else None
        staged = []
        for symbol, tf in [(s, Timeframe.H1) for s in profile.symbols] + [("SPY", Timeframe.D1)]:
            old = _series(previous, symbol, tf) if previous is not None else None
            if old is not None:
                _validate(old, tf)
            start = old.ts.iloc[0] if old is not None else cutoff - BOOTSTRAP
            # An exclusive end at tomorrow's ET date includes the current daily row if closed.
            query_start, query_end = start, cutoff
            if tf is Timeframe.D1:
                query_start = start.tz_convert(NY).normalize()
                query_end = cutoff.tz_convert(NY).normalize() + pd.DateOffset(days=1)
            incoming = provider.fetch_ohlcv(symbol, tf, query_start, query_end)[BAR_COLUMNS].copy()
            if incoming.empty or not utc_timestamps(incoming.ts) or incoming.ts.isna().any():
                raise ValueError(f"{symbol} Yahoo response lacks valid {tf.value} bars")
            incoming = incoming.loc[incoming.ts.isin(_grid(incoming, tf)) & (incoming.ts >= start)]
            ends = bar_end_times(incoming, AssetClass.EQUITY, tf)
            incoming = incoming.loc[ends <= cutoff].reset_index(drop=True)
            incoming["fetched_at"] = cutoff
            incoming["adjusted_close"] = float("nan")
            _validate(incoming, tf)
            if old is not None:
                report = compare_revisions(
                    old, incoming, context=f"{symbol} Yahoo revised previously accepted {tf.value} bars"
                )
                audit_revisions(
                    directory,
                    checked_at=cutoff,
                    source="Yahoo",
                    symbol=symbol,
                    timeframe=tf.value,
                    report=report,
                )
            staged.append((symbol, tf, old, incoming))

        received = engine.utc(clock())
        if received < cutoff:
            raise ValueError("equity feed clock moved backwards during fetch")
        frames = []
        for symbol, tf, old, incoming in staged:
            if old is not None:
                incoming = incoming.loc[~incoming.ts.isin(old.ts)].copy()
            incoming["fetched_at"] = received
            combined = (
                pd.concat([old, incoming], ignore_index=True).sort_values("ts", ignore_index=True)
                if old is not None
                else incoming
            )
            if tf is Timeframe.D1:
                adjusted = benchmark_curve(combined, combined.close.iloc[0], reinvest_dividends=True)
                if old is not None:
                    # Existing adjusted values also stay immutable. Late older daily
                    # observations would change later values, so reject that backfill.
                    if not incoming.empty and incoming.ts.iloc[0] <= old.ts.iloc[-1]:
                        raise ValueError("Yahoo SPY daily backfill changes accepted adjusted closes")
                    combined["adjusted_close"] = list(old.adjusted_close) + list(adjusted.iloc[len(old) :])
                else:
                    combined["adjusted_close"] = adjusted.to_numpy()
            frames.append(combined.assign(symbol=symbol, timeframe=tf.value))
        batch = pd.concat(frames, ignore_index=True)
        if previous is None or len(batch) != len(previous):
            feed._publish(directory / BATCH, batch)
        return {"source": "YAHOO_INDICATIVE", "fetched_at": received.isoformat(), "rows": len(batch)}


def _before_partial_final(latest):
    """Previous hourly bar start when `latest` is a partial final bar (early close), else None."""
    day = latest.astimezone(NY).date()
    starts = session_bar_starts(day, Timeframe.H1)
    bounds = session_bounds(day)
    if len(starts) < 2 or starts[-1] != latest or bounds is None:
        return None
    if bounds[1] - latest >= pd.Timedelta(hours=1):
        return None
    return pd.Timestamp(starts[-2])


def hourly(batch, at, profile, *, slot=None):
    """Require the NYSE grid, expected last bar and timely receipt of live slot data."""
    latest = latest_complete_bar_start(AssetClass.EQUITY, Timeframe.H1, at)
    if latest is None:
        raise ValueError("no completed NYSE hourly bar")
    markets = []
    for symbol, kind in profile.universe:
        frame = _series(batch, symbol, Timeframe.H1)
        _validate(frame, Timeframe.H1)
        frame = frame.loc[(frame.ts <= latest) & (frame.fetched_at <= at)].reset_index(drop=True)
        if slot is None and not frame.empty and frame.ts.iloc[-1] == _before_partial_final(latest):
            pass  # Yahoo omits the final partial half-hour bar of early-close sessions
        elif frame.empty or frame.ts.iloc[-1] != latest:
            raise ValueError(f"{symbol} lacks the latest completed Yahoo bar")
        if slot is None:
            end = bar_end_times(frame.tail(1), kind, Timeframe.H1).iloc[0]
            if end.tz_convert(NY).date() == at.tz_convert(NY).date():
                if frame.fetched_at.iloc[-1] > end + EQUITY_DELAY:
                    raise ValueError(f"{symbol} latest Yahoo bar was received late")
            prefix = frame.tail(engine.warmup_bars())
            if len(prefix) < engine.warmup_bars() or len(_grid(prefix, Timeframe.H1)) != len(prefix):
                raise ValueError(f"{symbol} lacks consecutive equity warm-up bars")
        else:
            end = bar_end_times(frame.tail(1), kind, Timeframe.H1).iloc[0]
            if end != slot or at > slot + EQUITY_DELAY:
                raise ValueError(f"{symbol} Yahoo bar exceeded the 20-minute arrival window")
        markets.append(MarketSeries(symbol, kind, Timeframe.H1, frame, price_basis=SPLIT_ADJUSTED))
    return markets


def spy_total_return(directory, start, end):
    unavailable = {"status": "matched-period completed SPY prices unavailable"}
    try:
        frame = _series(read(directory), "SPY", Timeframe.D1)
        _validate(frame, Timeframe.D1)
    except (OSError, KeyError, ValueError):
        return unavailable
    first = latest_complete_bar_start(AssetClass.ETF, Timeframe.D1, start)
    last = latest_complete_bar_start(AssetClass.ETF, Timeframe.D1, end)
    if first is None or last is None or first == last:
        return unavailable
    expected = expected_bar_starts(AssetClass.ETF, Timeframe.D1, first, last)
    values = frame.set_index("ts").adjusted_close.reindex(expected)
    if values.isna().any() or not values.gt(0).all() or not values.lt(float("inf")).all():
        return unavailable
    return {"net_return": float(values.iloc[-1] / values.iloc[0] - 1)}
