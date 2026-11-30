"""Project market-data responses into a local, replayable quote cache."""

import fcntl
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import isfinite

from quant_ai.data.providers.base import ProviderError
from quant_ai.data.providers.coinbase import ENDPOINT, HOST, product_id
from quant_ai.data.providers.http import KeepAliveJSONTransport, get_json
from quant_ai.phase7.journal import PROJECT_DATA

QUOTE_DIR = PROJECT_DATA / "quotes"
MAX_AGE = timedelta(seconds=60)
MAX_COMPARISON_SKEW = timedelta(seconds=10)
QUOTE_RETENTION = timedelta(days=9)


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


class CoinbaseQuotes:
    """Public, indicative best bid/ask, timed by local receipt."""

    def __init__(self, *, transport=None, clock=lambda: datetime.now(UTC)):
        self._owns_transport = transport is None
        self.transport = transport if transport is not None else KeepAliveJSONTransport(HOST, timeout=4)
        self.clock = clock

    def close(self):
        if self._owns_transport:
            self.transport.close()

    def __call__(self, symbol):
        data = get_json(self.transport, f"{ENDPOINT}/{product_id(symbol)}/ticker", {})
        at = self.clock().astimezone(UTC)
        return BidAsk(float(data["bid"]), float(data["ask"])), at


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
        comparison = None
        try:
            reference = coinbase(symbol)
        except (ProviderError, OSError, ValueError, KeyError, TypeError, OverflowError):
            reference = None
        if reference is not None:
            book, stamp = reference
            skew = (stamp - at).total_seconds()
            stale = abs(skew) > MAX_COMPARISON_SKEW.total_seconds()
            comparison = {
                "received_at": stamp.isoformat(),
                "bid": book.bid,
                "ask": book.ask,
                "age_seconds": abs(skew),
                "receipt_offset_seconds": skew,
                "stale": stale,
                "mid_difference_bps": None if stale else (quote.mid / book.mid - 1) * 10_000,
            }
        rows.append(
            {
                "symbol": symbol,
                "received_at": at.isoformat(),
                "bid": quote.bid,
                "ask": quote.ask,
                "mid": quote.mid,
                "spread_bps": quote.spread_bps,
                "coinbase_quote": comparison,
            }
        )
    payload = "".join(json.dumps(row, allow_nan=False) + "\n" for row in rows)
    directory.mkdir(parents=True, exist_ok=True)
    with quote_file(directory, at).open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.write(payload)
        stream.flush()
    cutoff = quote_file(directory, at - QUOTE_RETENTION).name
    for path in directory.glob("robinhood-????????.jsonl"):
        if path.name < cutoff:
            path.unlink(missing_ok=True)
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
                            selected[key] = stamp, quote, row.get("coinbase_quote")
    return {
        event: {
            symbol: {"received_at": stamp.isoformat(), "bid": quote.bid, "ask": quote.ask}
            | ({"coinbase_quote": comparison} if comparison is not None else {})
            for (when, symbol), (stamp, quote, comparison) in selected.items()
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
                        "coinbase_quote": row.get("coinbase_quote"),
                        "age_seconds": age,
                        "stale": age > MAX_AGE.total_seconds(),
                    },
                )
        if len(latest) == len(symbols):
            break
    return [latest[symbol][1] for symbol in symbols if symbol in latest]
