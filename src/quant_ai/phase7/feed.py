"""Publish completed Coinbase hourly bars without changing accepted observations."""

import fcntl
import os
from contextlib import closing
from datetime import UTC, datetime

import pandas as pd

from quant_ai.data.models import BAR_COLUMNS, Timeframe
from quant_ai.data.providers.coinbase import CoinbaseProvider
from quant_ai.data.validation import row_integrity_mask, utc_timestamps
from quant_ai.phase7 import engine
from quant_ai.phase7.journal import sync_directory

MAX_ROWS = 720
BOOTSTRAP_BUFFER = 24


def _validate(frame, symbol, end):
    ts = frame.ts
    if (
        frame.empty
        or not utc_timestamps(ts)
        or not ts.eq(ts.dt.floor("h")).all()
        or not ts.diff().iloc[1:].eq(engine.HOUR).all()
        or ts.iloc[-1] >= end
        or not row_integrity_mask(frame).all()
        or not frame[["dividend", "split_ratio"]].isna().all().all()
    ):
        raise ValueError(f"{symbol} feed has invalid, incomplete or nonconsecutive bars")


def _path(directory, symbol):
    return directory / f"{symbol.replace('/', '-')}.parquet"


def check(directory, now):
    """Require both files to cover the latest closed hour and the warm-up."""
    end = engine.utc(now).floor("h")
    for symbol in engine.SYMBOLS:
        frame = pd.read_parquet(_path(directory, symbol), columns=BAR_COLUMNS)
        _validate(frame, symbol, end)
        if frame.ts.iloc[-1] != end - engine.HOUR:
            raise ValueError(f"stale feed for {symbol}")
        if len(frame) <= engine.warmup_bars():
            raise ValueError(f"missing warm-up history for {symbol}")
    return end


def _publish(path, frame):
    # The feed lock protects this staging file. Reuse it after an interrupted write.
    temporary = path.with_suffix(".parquet.pending")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            frame.to_parquet(stream, index=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def refresh(directory, *, now=None, provider=None):
    """Validate the whole update before replacing either Parquet file."""
    now = engine.utc(now if now is not None else datetime.now(UTC))
    end = now.floor("h")
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".feed.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if provider is not None:
            return _refresh(directory, end, provider)
        with closing(CoinbaseProvider()) as client:
            return _refresh(directory, end, client)


def _refresh(directory, end, provider):
    initial_count = engine.warmup_bars() + BOOTSTRAP_BUFFER
    updates, counts = {}, {}
    for symbol in engine.SYMBOLS:
        path = _path(directory, symbol)
        old = pd.read_parquet(path, columns=BAR_COLUMNS) if path.exists() else None
        if old is not None:
            _validate(old, symbol, end)
        start = old.ts.iloc[0] if old is not None else end - initial_count * engine.HOUR
        count = (end - start) // engine.HOUR
        if count > MAX_ROWS:
            raise ValueError("phase7 feed capacity reached; use a fresh directory for the next window")
        if count <= engine.warmup_bars():
            raise ValueError(f"{symbol} has too little warm-up history; use a fresh feed directory")
        fresh = provider.fetch_ohlcv(symbol, Timeframe.H1, start, end)[BAR_COLUMNS].reset_index(drop=True)
        _validate(fresh, symbol, end)
        if len(fresh) != count or fresh.ts.iloc[0] != start:
            raise ValueError(f"{symbol} Coinbase response lacks full completed hourly coverage")
        if old is not None:
            old = old.reset_index(drop=True)
            head = fresh.iloc[: len(old)]
            matches = old.eq(head) | (old.isna() & head.isna())
            if not matches.fillna(False).all().all():
                raise ValueError(f"{symbol} Coinbase revised previously accepted bars")
            fresh = (
                pd.concat([old, fresh.iloc[len(old) :]], ignore_index=True) if len(fresh) > len(old) else old
            )
        if old is None or len(fresh) != len(old):
            updates[path] = fresh
        counts[symbol] = len(fresh)
    for path, frame in updates.items():
        _publish(path, frame)
    return {"closed_through": end.isoformat(), "rows": counts}
