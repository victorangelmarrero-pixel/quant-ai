"""Coinbase Exchange public spot OHLCV. Missing candles are left missing."""

import re
import time
from concurrent.futures import FIRST_EXCEPTION, CancelledError, ThreadPoolExecutor, wait
from contextlib import closing
from datetime import UTC, datetime, timedelta
from itertools import batched
from math import isfinite
from threading import Event, Lock
from urllib.parse import urlencode

import pandas as pd

from quant_ai.data.models import BAR_COLUMNS, AssetClass, DataClass, Timeframe
from quant_ai.data.providers.base import (
    PermanentProviderError,
    ProviderCaps,
    RateLimiter,
    RateLimitError,
    TimeframeLimit,
    call_with_retries,
)
from quant_ai.data.providers.http import KeepAliveJSONTransport, get_json

HOST = "api.exchange.coinbase.com"
ENDPOINT = f"https://{HOST}/products"
DEFAULT_RATE = 5
MAX_RATE = 8
DEFAULT_WORKERS = 4
MAX_CANDLES = 300
CAPS = ProviderCaps(
    frozenset({AssetClass.CRYPTO}),
    {
        tf: TimeframeLimit(None, None, MAX_CANDLES)
        for tf in (Timeframe.M1, Timeframe.M5, Timeframe.M15, Timeframe.H1, Timeframe.H6, Timeframe.D1)
    },
    DataClass.REALTIME,
)
_SYMBOL = re.compile(r"([A-Z0-9]+)(?:/|-)([A-Z0-9]+)")


def product_id(symbol):
    match = _SYMBOL.fullmatch(symbol.upper())
    if match is None:
        raise PermanentProviderError("Coinbase requires a base/quote spot pair")
    return "-".join(match.groups())


def canonical_symbol(product):
    return product_id(product).replace("-", "/")


class CoinbaseProvider:
    id = "coinbase"
    caps = CAPS
    manages_requests = True

    def __init__(
        self,
        *,
        transport=None,
        requests_per_second=DEFAULT_RATE,
        workers=DEFAULT_WORKERS,
        attempts=3,
        backoff_seconds=1,
        clock=lambda: datetime.now(UTC),
        monotonic=time.monotonic,
        sleep=time.sleep,
        before_request=None,
    ):
        if (
            isinstance(requests_per_second, bool)
            or not isfinite(requests_per_second)
            or not 0 < requests_per_second <= MAX_RATE
            or type(attempts) is not int
            or not 1 <= attempts <= 6
            or not isfinite(backoff_seconds)
            or backoff_seconds < 0
        ):
            raise ValueError("invalid Coinbase rate, retry count or backoff")
        if type(workers) is not int or not 1 <= workers <= 8:
            raise ValueError("Coinbase workers must be an integer between 1 and 8")
        self.workers = workers
        self._owns_transport = transport is None
        self._transport = KeepAliveJSONTransport(HOST) if self._owns_transport else transport
        self._limiter = RateLimiter(1 / requests_per_second, clock=monotonic, sleep=sleep)
        self._attempts, self._backoff = attempts, backoff_seconds
        self._clock, self._sleep = clock, sleep
        self._before_request = before_request
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="coinbase")
        self._fetch_lock = Lock()

    def close(self):
        with self._fetch_lock:
            self._pool.shutdown(cancel_futures=True)
            if self._owns_transport:
                self._transport.close()

    def _page(self, symbol, tf, start, end, before_request, stop=None):
        query = urlencode(
            {
                "granularity": tf.seconds,
                "start": start.isoformat(),
                # Coinbase may include the end bucket. Keep the request within 300 starts.
                "end": (end - timedelta(microseconds=1)).isoformat(),
            }
        )
        url = f"{ENDPOINT}/{product_id(symbol)}/candles?{query}"

        def request():
            self._limiter.wait(before_request=before_request, stop=stop)
            return get_json(self._transport, url, {})

        def backoff(delay):
            if stop is not None and self._sleep is time.sleep:
                if stop.wait(delay):
                    raise CancelledError()
            elif stop is None or not stop.is_set():
                self._sleep(delay)

        try:
            rows = call_with_retries(
                request,
                attempts=self._attempts,
                base_delay=self._backoff,
                sleep=backoff,
                retry_throttles=stop is None,
            )
            if not isinstance(rows, list):
                raise PermanentProviderError("Coinbase candle payload is not an array")
            return rows
        except Exception:
            if stop is not None:
                stop.set()
            raise

    def _download_pages(self, symbol, tf, windows, before_request):
        # Retain the executor across fetches so each worker keeps its TLS connection.
        # Each batch admits at most one task per worker and preserves page precedence.
        multi_page = False
        for batch in batched(windows, self.workers):
            if len(batch) == 1:
                yield self._page(symbol, tf, *batch[0], before_request, Event() if multi_page else None)
                continue

            multi_page = True
            stop = Event()
            futures = []
            try:
                for start, end in batch:
                    futures.append(
                        self._pool.submit(self._page, symbol, tf, start, end, before_request, stop)
                    )
                done, pending = wait(futures, return_when=FIRST_EXCEPTION)
                if any(f.exception() is not None for f in done):
                    stop.set()
                    for future in pending:
                        future.cancel()
                    wait(pending)
                    failures = [
                        error
                        for future in futures
                        if not future.cancelled()
                        and (error := future.exception()) is not None
                        and not isinstance(error, CancelledError)
                    ]
                    if not failures:
                        raise CancelledError()
                    raise next((e for e in failures if isinstance(e, RateLimitError)), failures[0])
                yield from (future.result() for future in futures)
            finally:
                stop.set()
                for future in futures:
                    future.cancel()
                wait(futures)

    def fetch_ohlcv(self, symbol, tf, start, end):
        return self._fetch(symbol, tf, start, end, self._before_request)

    def fetch_metered(self, symbol, tf, start, end, before_request):
        return self._fetch(symbol, tf, start, end, before_request)

    def fetch_segments_metered(self, symbol, tf, windows, before_request):
        """Fetch a bounded batch, retaining each acquisition segment's own bounds."""
        if tf not in self.caps.timeframes:
            raise PermanentProviderError(f"Coinbase does not support {tf.value}")
        windows = tuple(windows)
        span = timedelta(seconds=MAX_CANDLES * tf.seconds)
        if any(
            start.utcoffset() is None or end.utcoffset() is None or not timedelta(0) < end - start <= span
            for start, end in windows
        ):
            raise ValueError("Coinbase segments require timezone-aware windows of at most 300 candles")
        now = self._clock()
        with self._fetch_lock, closing(self._download_pages(symbol, tf, windows, before_request)) as pages:
            return [
                _frame((rows,), tf, start, end, now)
                for (start, end), rows in zip(windows, pages, strict=True)
            ]

    def _fetch(self, symbol, tf, start, end, before_request):
        if tf not in self.caps.timeframes:
            raise PermanentProviderError(f"Coinbase does not support {tf.value}")
        if start.utcoffset() is None or end.utcoffset() is None or start > end:
            raise ValueError("Coinbase requires an ordered timezone-aware interval")
        start, end = start.astimezone(UTC), end.astimezone(UTC)
        span = timedelta(seconds=MAX_CANDLES * tf.seconds)
        now = self._clock()

        def windows():
            left = start
            while left < end:
                right = min(left + span, end)
                yield left, right
                left = right

        with self._fetch_lock, closing(self._download_pages(symbol, tf, windows(), before_request)) as pages:
            return _frame(pages, tf, start, end, now)


def _frame(pages, tf, start, end, now):
    step = timedelta(seconds=tf.seconds)
    records = {}
    for rows in pages:
        for row in rows:
            try:
                stamp, low, high, open_, close, volume = row
                ts = datetime.fromtimestamp(stamp, UTC)
                values = tuple(map(float, (open_, high, low, close, volume)))
            except (TypeError, ValueError, OverflowError, OSError) as exc:
                raise PermanentProviderError("invalid Coinbase candle row") from exc
            if start <= ts < end and ts + step <= now:
                records.setdefault(ts, (*values, float("nan"), float("nan")))
    frame = pd.DataFrame(((ts, *records[ts]) for ts in sorted(records)), columns=BAR_COLUMNS)
    frame["ts"] = pd.to_datetime(frame["ts"], utc=True)
    return frame
