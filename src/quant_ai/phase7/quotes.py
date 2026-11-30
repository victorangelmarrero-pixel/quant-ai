"""Project market-data responses into a local, replayable quote cache."""

import fcntl
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import isfinite
from pathlib import Path

import duckdb

from quant_ai.data.models import Timeframe
from quant_ai.data.store import MarketStore

QUOTE_DIR = Path("data/quotes")
MAX_AGE = timedelta(seconds=60)


@dataclass(frozen=True)
class BidAsk:
    bid: float
    ask: float

    def __post_init__(self):
        if not (isfinite(self.bid) and isfinite(self.ask) and 0 < self.bid <= self.ask):
            raise ValueError("Invalid bid/ask")

    @property
    def mid(self):
        return self.bid + (self.ask - self.bid) / 2

    @property
    def spread_bps(self):
        return (self.ask - self.bid) / self.mid * 10_000


def quote_file(directory, at):
    return directory / f"robinhood-{at:%Y%m%d}.jsonl"


def coinbase_close(root, symbol, at):
    """Prefer the newest completed candle, with the shortest interval breaking ties."""
    best = None
    with duckdb.connect(":memory:") as query:
        query.execute("SET TimeZone='UTC'")
        for tf, minutes in ((Timeframe.M1, 1), (Timeframe.M5, 5), (Timeframe.H1, 60)):
            duration = timedelta(minutes=minutes)
            for directory in (root, root / "snapshots" / "coinbase-phase6d"):
                store = MarketStore(directory, read_only=True, initialize_catalog=False)
                path = store.path("coinbase", symbol, tf)
                if not path.is_file():
                    continue
                try:
                    row = query.execute(
                        "SELECT ts, close FROM read_parquet(?) WHERE ts <= ? ORDER BY ts DESC LIMIT 1",
                        [str(path), at - duration],
                    ).fetchone()
                    if row is None:
                        continue
                    end, price = row[0] + duration, float(row[1])
                except (duckdb.Error, TypeError, ValueError, OverflowError):
                    continue
                if end <= at and isfinite(price) and price > 0 and (best is None or end > best[1]):
                    best = (price, end, tf.value, directory != root)
    return best


class CollectorRate:
    """Space CLI attempts across invocations sharing the local quote directory."""

    def __init__(self, directory):
        self.path = directory / ".robinhood-rate"

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a+") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            stream.seek(0)
            previous = float(stream.read() or 0)
            delay = previous + 2.01 - time.monotonic()
            if 0 < delay <= 2.01:
                time.sleep(delay)
            stream.seek(0)
            stream.truncate()
            stream.write(str(time.monotonic()))
            stream.flush()


def collect(client, symbols, directory, coinbase, *, clock=lambda: datetime.now(UTC)):
    received = client.best_bid_ask(symbols)
    at = clock().astimezone(UTC)
    rows = []
    for symbol in symbols:
        quote = received[symbol]
        reference = coinbase(symbol, at)
        comparison = None
        if reference:
            price, end, timeframe, snapshot = reference
            age = (at - end).total_seconds()
            if age >= 0 and isfinite(price) and price > 0:
                comparison = {
                    "close": price,
                    "as_of": end.isoformat(),
                    "timeframe": timeframe,
                    "snapshot": snapshot,
                    "age_seconds": age,
                    "stale": age > MAX_AGE.total_seconds(),
                    "mid_difference_bps": (quote.mid / price - 1) * 10_000,
                }
        rows.append(
            {
                "symbol": symbol,
                "received_at": at.isoformat(),
                "bid": quote.bid,
                "ask": quote.ask,
                "mid": quote.mid,
                "spread_bps": quote.spread_bps,
                "coinbase": comparison,
            }
        )
    payload = "".join(json.dumps(row, allow_nan=False) + "\n" for row in rows)
    directory.mkdir(parents=True, exist_ok=True)
    with quote_file(directory, at).open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.write(payload)
        stream.flush()
    return rows


def read_rows(path, symbols):
    try:
        stream = path.open()
    except FileNotFoundError:
        return
    with stream:
        fcntl.flock(stream, fcntl.LOCK_SH)
        for line in stream:
            try:
                row = json.loads(line)
                stamp = datetime.fromisoformat(row["received_at"])
                quote = BidAsk(float(row["bid"]), float(row["ask"]))
                if row["symbol"] in symbols and stamp.tzinfo is not None:
                    yield stamp, quote, row
            except (ValueError, KeyError, TypeError, OverflowError):
                continue


def event_quotes(directory, symbols, events):
    """Pick snapshots already received at each event. Freeze choices before replay."""
    selected = {}
    if directory is not None:
        days = {quote_file(directory, stamp - age) for stamp in events for age in (MAX_AGE, timedelta())}
        for path in days:
            for stamp, quote, row in read_rows(path, symbols):
                for event in events:
                    if timedelta() <= event - stamp <= MAX_AGE:
                        key = event.isoformat(), row["symbol"]
                        if key not in selected or stamp > selected[key][0]:
                            selected[key] = stamp, quote
    return {
        event: {
            symbol: {"received_at": stamp.isoformat(), "bid": quote.bid, "ask": quote.ask}
            for (when, symbol), (stamp, quote) in selected.items()
            if when == event
        }
        for event in (stamp.isoformat() for stamp in events)
    }


def summary(directory, symbols, now):
    latest = {}
    for path in sorted(directory.glob("robinhood-????????.jsonl"), reverse=True):
        for stamp, quote, row in read_rows(path, symbols):
            symbol = row["symbol"]
            if stamp <= now and (symbol not in latest or stamp > latest[symbol][0]):
                age = (now - stamp).total_seconds()
                latest[symbol] = (
                    stamp,
                    {
                        "symbol": symbol,
                        "received_at": stamp.isoformat(),
                        "bid": quote.bid,
                        "ask": quote.ask,
                        "mid": quote.mid,
                        "spread_bps": quote.spread_bps,
                        "coinbase": row.get("coinbase"),
                        "age_seconds": age,
                        "stale": age > MAX_AGE.total_seconds(),
                    },
                )
        if len(latest) == len(symbols):
            break
    return [latest[symbol][1] for symbol in symbols if symbol in latest]
