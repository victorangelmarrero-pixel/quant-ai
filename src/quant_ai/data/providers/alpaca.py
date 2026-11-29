"""Opt-in IEX historical market data.

IEX volume covers one venue and can bias liquidity and volume comparisons.
Daily prices use the raw basis. Corporate actions are unavailable in this feed.
"""

import os
import re
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import pandas as pd

from quant_ai.data.calendar import NY, completed_bars, session_bounds
from quant_ai.data.models import BAR_COLUMNS, AssetClass, DataClass, Timeframe
from quant_ai.data.providers.base import (
    PermanentProviderError,
    ProviderCaps,
    RateLimiter,
    TimeframeLimit,
    call_with_retries,
)
from quant_ai.data.providers.http import get_json, json_transport

ENDPOINT = "https://data.alpaca.markets/v2/stocks"
_INTERVAL = {Timeframe.M1: "1Min", Timeframe.M5: "5Min", Timeframe.M15: "15Min", Timeframe.D1: "1Day"}
CAPS = ProviderCaps(
    frozenset({AssetClass.EQUITY, AssetClass.ETF}),
    {tf: TimeframeLimit(None, 30) for tf in _INTERVAL},
    DataClass.DELAYED,
)


class AlpacaProvider:
    id = "alpaca"
    caps = CAPS
    manages_requests = True

    def __init__(
        self,
        *,
        enabled=False,
        allowed=False,
        transport=json_transport,
        clock=lambda: datetime.now(UTC),
        monotonic=time.monotonic,
        sleep=time.sleep,
        before_request=None,
    ):
        if enabled is not True or allowed is not True:
            raise PermanentProviderError("Alpaca IEX requires the explicit config and --allow-alpaca")
        self._headers()
        self._transport, self._clock, self._sleep = transport, clock, sleep
        self._limiter = RateLimiter(0.3, clock=monotonic, sleep=sleep)
        self._before_request = before_request

    @staticmethod
    def _headers():
        key = os.environ.get("ALPACA_DATA_KEY_ID")
        secret = os.environ.get("ALPACA_DATA_SECRET")
        if not key or not secret or not key.strip() or not secret.strip():
            raise PermanentProviderError("Alpaca IEX requires both market data environment variables")
        return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}

    def fetch_ohlcv(self, symbol, tf, start, end):
        if tf not in _INTERVAL or re.fullmatch(r"[A-Z][A-Z0-9.]{0,14}", symbol) is None:
            raise PermanentProviderError("unsupported Alpaca symbol or timeframe")
        if start.utcoffset() is None or end.utcoffset() is None or start > end:
            raise ValueError("Alpaca requires timezone-aware bounds with start at or before end")
        now = self._clock()
        end = min(end, now - timedelta(minutes=15))
        query = {
            "timeframe": _INTERVAL[tf],
            "start": start.astimezone(UTC).isoformat(),
            "end": end.astimezone(UTC).isoformat(),
            "feed": "iex",
            "adjustment": "raw",
            "limit": 10_000,
        }
        records, tokens = {}, set()
        while start < end:
            url = f"{ENDPOINT}/{symbol}/bars?{urlencode(query)}"

            def request(url=url):
                headers = self._headers()
                if self._before_request is not None:
                    self._before_request()
                self._limiter.wait()
                return get_json(self._transport, url, headers)

            page = call_with_retries(request, attempts=3, base_delay=1, sleep=self._sleep)
            if not isinstance(page, dict) or not isinstance(page.get("bars", []), list):
                raise PermanentProviderError("invalid Alpaca IEX bars response")
            for bar in page.get("bars", []):
                try:
                    ts = pd.to_datetime(bar["t"], utc=True)
                    bounds = session_bounds(ts.tz_convert(NY).date())
                    if bounds is None:
                        continue
                    if tf is Timeframe.D1:
                        ts = pd.Timestamp(bounds[0])
                    elif not bounds[0] <= ts < bounds[1]:
                        continue  # extended session
                    vals = tuple(float(bar[col]) for col in ("o", "h", "l", "c", "v"))
                except (KeyError, TypeError, ValueError, OverflowError) as exc:
                    raise PermanentProviderError("invalid Alpaca IEX bar") from exc
                if start <= ts < end:
                    records.setdefault(ts, (*vals, float("nan"), float("nan")))
            token = page.get("next_page_token")
            if not token:
                break
            if not isinstance(token, str) or token in tokens or len(tokens) >= 1_000:
                raise PermanentProviderError("invalid Alpaca IEX pagination")
            tokens.add(token)
            query["page_token"] = token
        frame = pd.DataFrame(((ts, *records[ts]) for ts in sorted(records)), columns=BAR_COLUMNS)
        frame["ts"] = pd.to_datetime(frame["ts"], utc=True)
        return completed_bars(frame, AssetClass.EQUITY, tf, now - timedelta(minutes=15))
