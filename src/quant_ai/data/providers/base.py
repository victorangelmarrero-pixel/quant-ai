"""Provider interface, rate limiting and bounded retries."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import pandas as pd

from quant_ai.data.models import AssetClass, DataClass, Timeframe


class ProviderError(Exception):
    pass


class TransientProviderError(ProviderError):
    """Network/timeouts/rate limits: safe to retry (bounded)."""


class PermanentProviderError(ProviderError):
    """Bad symbol, unsupported request, auth: retrying will not help."""


@dataclass(frozen=True)
class TimeframeLimit:
    max_lookback_days: int | None  # how far back the provider serves this timeframe
    max_window_days: int | None  # largest span per request


@dataclass(frozen=True)
class ProviderCaps:
    asset_classes: frozenset[AssetClass]
    timeframes: dict[Timeframe, TimeframeLimit]
    live_class: DataClass  # label for recent bars (DELAYED or REALTIME)


class Provider(Protocol):
    id: str
    caps: ProviderCaps

    def fetch_ohlcv(self, symbol: str, tf: Timeframe, start: datetime, end: datetime) -> pd.DataFrame:
        """Completed bars with start in [start, end), columns BAR_COLUMNS, UTC `ts`.
        Must raise on failure; must never invent bars."""
        ...


class RateLimiter:
    """Enforces a minimum interval between calls. Clock and sleep are injectable."""

    def __init__(self, min_interval_s: float, clock=time.monotonic, sleep=time.sleep):
        self.min_interval_s, self._clock, self._sleep = min_interval_s, clock, sleep
        self._last: float | None = None

    def wait(self) -> None:
        now = self._clock()
        if self._last is not None:
            gap = self.min_interval_s - (now - self._last)
            if gap > 0:
                self._sleep(gap)
                now = self._clock()
        self._last = now


def call_with_retries[T](fn: Callable[[], T], *, attempts: int, base_delay: float, sleep=time.sleep) -> T:
    """Retry only transient errors, at most `attempts` calls, exponential backoff."""
    for i in range(1, attempts + 1):
        try:
            return fn()
        except TransientProviderError:
            if i == attempts:
                raise
            sleep(base_delay * 2 ** (i - 1))
    raise AssertionError("unreachable")  # pragma: no cover
