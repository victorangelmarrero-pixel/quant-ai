"""Publish completed Coinbase hourly bars without changing accepted observations."""

import fcntl
import json
import os
from contextlib import closing
from datetime import UTC, datetime

import pandas as pd

from quant_ai.data.models import BAR_COLUMNS, Timeframe
from quant_ai.data.providers.coinbase import CoinbaseProvider
from quant_ai.data.validation import row_integrity_mask, utc_timestamps
from quant_ai.phase7 import engine
from quant_ai.phase7.journal import _read_lines, canonical, sync_directory
from quant_ai.phase7.profiles import CRYPTO
from quant_ai.phase7.revisions import audit_revisions, compare_revisions

MAX_ROWS = 720
BOOTSTRAP_BUFFER = 24
MAX_GAP_HOURS = 3


def _validate(frame, symbol, end, *, allow_gaps=False):
    ts = frame.ts
    if (
        frame.empty
        or not utc_timestamps(ts)
        or not ts.eq(ts.dt.floor("h")).all()
        or not ts.is_monotonic_increasing
        or ts.duplicated().any()
        or (not allow_gaps and not ts.diff().iloc[1:].eq(engine.HOUR).all())
        or ts.iloc[-1] >= end
        or not row_integrity_mask(frame).all()
        or not frame[["dividend", "split_ratio"]].isna().all().all()
    ):
        raise ValueError(f"{symbol} feed has invalid, incomplete or nonconsecutive bars")


def _path(directory, symbol):
    return directory / f"{symbol.replace('/', '-')}.parquet"


def check(directory, now, profile=CRYPTO):
    """Require every file to cover the latest closed hour and the warm-up."""
    end = engine.utc(now).floor("h")
    for symbol in profile.symbols:
        frame = pd.read_parquet(_path(directory, symbol), columns=BAR_COLUMNS)
        _validate(frame, symbol, end)
        if frame.ts.iloc[-1] != end - engine.HOUR:
            raise ValueError(f"stale feed for {symbol}")
        if len(frame) <= engine.warmup_bars():
            raise ValueError(f"missing warm-up history for {symbol}")
    return end


def _publish(path, frame):
    _replace(path, lambda stream: frame.to_parquet(stream, index=False))


def _replace(path, write):
    # The feed lock protects this staging file. Reuse it after an interrupted write.
    temporary = path.with_suffix(path.suffix + ".pending")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def refresh(directory, *, now=None, provider=None, profile=CRYPTO, through=None, warmup_start=None):
    """Validate the whole update before replacing any Parquet file."""
    now = engine.utc(now if now is not None else datetime.now(UTC))
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".feed.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if provider is not None:
            return _refresh(directory, now, provider, profile, through, warmup_start)
        with closing(CoinbaseProvider()) as client:
            return _refresh(directory, now, client, profile, through, warmup_start)


def _load_gaps(path, profile):
    gaps = {symbol: {} for symbol in profile.symbols}
    rows = []
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return gaps, rows
    with os.fdopen(fd, "rb") as stream:
        for _, row in _read_lines(stream, "gaps"):
            symbol = row["symbol"]
            stamp = engine.utc(row["ts"])
            if symbol not in gaps or stamp in gaps[symbol] or stamp != stamp.floor("h"):
                raise ValueError("invalid Coinbase gap record")
            gaps[symbol][stamp] = row
            rows.append(row)
    return gaps, rows


def _fill_gaps(fresh, old, symbol, start, end, fetch_end, gaps, now):
    _validate(fresh, symbol, fetch_end, allow_gaps=True)
    real = fresh.loc[(fresh.ts >= end - engine.HOUR) & ~fresh.ts.isin(gaps)]
    if real.empty:
        raise ValueError(f"{symbol} Coinbase response is missing the latest completed hour")
    accepted = old.set_index("ts") if old is not None else fresh.iloc[:0].set_index("ts")
    refetched = fresh.set_index("ts")
    new_gaps = []
    previous_close, consecutive = None, 0
    for stamp in pd.date_range(start, real.ts.iloc[0], freq="h"):
        if stamp not in gaps and stamp in refetched.index:
            previous_close = (accepted if stamp in accepted.index else refetched).at[stamp, "close"]
            consecutive = 0
            continue
        consecutive += 1
        if previous_close is None or consecutive > MAX_GAP_HOURS:
            raise ValueError(
                f"{symbol} Coinbase gap at {stamp.isoformat()} lacks a prior close or exceeds 3 hours"
            )
        if stamp in gaps:
            if gaps[stamp]["close"] != previous_close:
                raise ValueError(f"{symbol} Coinbase gap at {stamp.isoformat()} differs from recorded close")
        elif stamp < end:
            new_gaps.append(
                {
                    "symbol": symbol,
                    "ts": stamp.isoformat(),
                    "close": float(previous_close),
                    "recorded_at": now.isoformat(),
                }
            )
        refetched.loc[stamp] = [previous_close] * 4 + [0.0, float("nan"), float("nan")]
        if stamp in accepted.index and not refetched.loc[stamp].equals(accepted.loc[stamp]):
            raise ValueError(f"{symbol} accepted Coinbase gap at {stamp.isoformat()} differs from its record")
    return refetched.loc[refetched.index < end].sort_index().reset_index(), new_gaps


def _finish_gap_batch(directory, profile):
    pending = directory / ".gap-batch.json"
    if not pending.exists():
        return
    batch = json.loads(pending.read_bytes())
    paths = [_path(directory, symbol) for symbol in batch["symbols"] if symbol in profile.symbols]
    if len(paths) != len(batch["symbols"]):
        raise ValueError("invalid pending Coinbase gap batch")
    # Keep staging files until the outbox is cleared so every replace is retryable.
    _replace(
        directory / "gaps.jsonl",
        lambda stream: stream.writelines(canonical(row).encode("utf-8") + b"\n" for row in batch["gaps"]),
    )
    for path in paths:
        _publish(path, pd.read_parquet(path.with_suffix(".gap-stage")))
    pending.unlink()
    sync_directory(directory)
    for path in paths:
        path.with_suffix(".gap-stage").unlink(missing_ok=True)


def _refresh(directory, now, provider, profile=CRYPTO, through=None, warmup_start=None):
    latest = now.floor("h")
    if through is not None and (not profile.catch_up or through > latest or through != through.floor("h")):
        raise ValueError("invalid Coinbase feed cutoff")
    end = latest if through is None else through
    fetch_end = min(latest, end + MAX_GAP_HOURS * engine.HOUR)
    initial_count = engine.warmup_bars() + BOOTSTRAP_BUFFER
    cap = initial_count + profile.duration // engine.HOUR + BOOTSTRAP_BUFFER if profile.catch_up else MAX_ROWS
    gap_path = directory / "gaps.jsonl"
    if profile.catch_up:
        _finish_gap_batch(directory, profile)
    gaps, gap_rows = _load_gaps(gap_path, profile) if profile.catch_up else ({}, [])
    new_gaps = []
    updates, counts = {}, {}
    for symbol in profile.symbols:
        path = _path(directory, symbol)
        old = pd.read_parquet(path, columns=BAR_COLUMNS) if path.exists() else None
        if old is not None:
            _validate(old, symbol, latest)
        start = old.ts.iloc[0] if old is not None else end - initial_count * engine.HOUR
        if profile.catch_up and warmup_start is not None:
            start = min(start, warmup_start)
        # Keep published rows if another producer already went past the window.
        target = max(end, old.ts.iloc[-1] + engine.HOUR) if old is not None else end
        count = (target - start) // engine.HOUR
        if count > cap:
            raise ValueError("phase7 feed capacity reached; use a fresh directory for the next window")
        if count <= engine.warmup_bars():
            raise ValueError(f"{symbol} has too little warm-up history; use a fresh feed directory")
        request_end = max(fetch_end, target)
        fresh = provider.fetch_ohlcv(symbol, Timeframe.H1, start, request_end)
        fresh = fresh[BAR_COLUMNS].reset_index(drop=True)
        if profile.catch_up and not fresh.empty and fresh.ts.iloc[0] > start:
            if old is None or start < old.ts.iloc[0]:
                history = provider.fetch_ohlcv(
                    symbol, Timeframe.H1, start - MAX_GAP_HOURS * engine.HOUR, start
                )[BAR_COLUMNS]
                if not history.empty:
                    prior_bar = history.tail(1)
                    _validate(prior_bar, symbol, start)
                    start = prior_bar.ts.iloc[0]
                    count = (target - start) // engine.HOUR
                    if count > cap:
                        raise ValueError(
                            "phase7 feed capacity reached; use a fresh directory for the next window"
                        )
                    fresh = pd.concat([prior_bar, fresh], ignore_index=True)
        if old is not None:
            accepted = old.loc[~old.ts.isin(gaps[symbol])] if profile.catch_up else old
            limits = (
                {"price_limit": 0.01, "extreme_limit": 0.03, "identify_changes": True}
                if profile.catch_up
                else {}
            )
            report = compare_revisions(
                accepted, fresh, context=f"{symbol} Coinbase revised previously accepted bars", **limits
            )
        if profile.catch_up:
            fresh, additions = _fill_gaps(fresh, old, symbol, start, target, request_end, gaps[symbol], now)
            new_gaps.extend(additions)
        _validate(fresh, symbol, target)
        if len(fresh) != count or fresh.ts.iloc[0] != start:
            raise ValueError(f"{symbol} Coinbase response lacks full completed hourly coverage")
        if old is not None:
            audit_revisions(
                directory,
                checked_at=now,
                source="Coinbase",
                symbol=symbol,
                timeframe=Timeframe.H1.value,
                report=report,
                deduplicate=profile.catch_up,
            )
            if len(fresh) > len(old):
                if start < old.ts.iloc[0]:
                    additions = fresh.loc[~fresh.ts.isin(old.ts)]
                    fresh = pd.concat([old, additions], ignore_index=True).sort_values(
                        "ts", ignore_index=True
                    )
                else:
                    fresh = pd.concat([old, fresh.iloc[len(old) :]], ignore_index=True)
            else:
                fresh = old
        if old is None or len(fresh) != len(old):
            updates[path] = fresh
        counts[symbol] = len(fresh)
    if new_gaps:
        for path, frame in updates.items():
            _publish(path.with_suffix(".gap-stage"), frame)
        symbols = [symbol for symbol in profile.symbols if _path(directory, symbol) in updates]
        engine.write_json(directory / ".gap-batch.json", {"gaps": gap_rows + new_gaps, "symbols": symbols})
        _finish_gap_batch(directory, profile)
    else:
        for path, frame in updates.items():
            _publish(path, frame)
    return {"closed_through": end.isoformat(), "rows": counts}
