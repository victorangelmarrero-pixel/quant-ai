"""Public crypto OHLCV through CCXT (no API keys, no account, market data only).

Default venue: Kraken spot (USD pairs, reachable without credentials). CCXT exposes
the same interface for other exchanges; availability varies by jurisdiction.
Recent bars are labelled REALTIME (the venue's own public feed). Incomplete bars are dropped.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from quant_ai.data.models import BAR_COLUMNS, AssetClass, DataClass, Timeframe
from quant_ai.data.providers.base import (
    PermanentProviderError,
    ProviderCaps,
    TimeframeLimit,
    TransientProviderError,
)

_LIMIT = TimeframeLimit(max_lookback_days=None, max_window_days=None)
CAPS = ProviderCaps(
    asset_classes=frozenset({AssetClass.CRYPTO}),
    # Kraken returns only its latest 720 candles per timeframe (5m ~ 2.5 days); older history
    # is unavailable, and the service reports the shortfall instead of hiding it.
    timeframes={tf: _LIMIT for tf in Timeframe},
    live_class=DataClass.REALTIME,
)
MAX_PAGES = 50


class CcxtProvider:
    caps = CAPS

    def __init__(self, exchange_id: str = "kraken", exchange=None, clock=lambda: datetime.now(UTC)):
        self.exchange_id, self._exchange, self._clock = exchange_id, exchange, clock
        self.id = f"ccxt:{exchange_id}"

    def _ex(self):
        if self._exchange is None:
            import ccxt

            self._exchange = getattr(ccxt, self.exchange_id)({"enableRateLimit": True})
        return self._exchange

    def fetch_ohlcv(self, symbol: str, tf: Timeframe, start: datetime, end: datetime) -> pd.DataFrame:
        import ccxt

        step_ms = tf.seconds * 1000
        since, end_ms = int(start.timestamp() * 1000), int(end.timestamp() * 1000)
        rows: dict[int, list] = {}
        try:
            for _ in range(MAX_PAGES):
                page = self._ex().fetch_ohlcv(symbol, tf.value, since=since, limit=500)
                new = [r for r in page if r[0] not in rows]
                if not new:
                    break
                rows.update({r[0]: r for r in new})
                since = max(rows) + step_ms
                if since >= end_ms:
                    break
        except (ccxt.NetworkError, ccxt.ExchangeNotAvailable, ccxt.RateLimitExceeded) as exc:
            raise TransientProviderError(f"{self.id}: {exc}") from exc
        except ccxt.BaseError as exc:
            raise PermanentProviderError(f"{self.id}: {exc}") from exc
        return self.normalize(list(rows.values()), tf, start, end)

    def normalize(self, rows: list[list], tf: Timeframe, start: datetime, end: datetime) -> pd.DataFrame:
        if not rows:
            return pd.DataFrame(columns=BAR_COLUMNS).astype({"ts": "datetime64[us, UTC]"})
        df = pd.DataFrame(rows, columns=["ms", "open", "high", "low", "close", "volume"])
        df["ts"] = pd.to_datetime(df["ms"], unit="ms", utc=True).dt.as_unit("us")
        df["dividend"] = float("nan")
        df["split_ratio"] = float("nan")
        df = df.sort_values("ts").drop_duplicates("ts", keep="last")
        now = self._clock()
        keep = (
            (df["ts"] >= pd.Timestamp(start))
            & (df["ts"] < pd.Timestamp(end))
            & (df["ts"] + pd.Timedelta(seconds=tf.seconds) <= pd.Timestamp(now))
        )
        return df[keep][BAR_COLUMNS].reset_index(drop=True)
