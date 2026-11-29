"""Yahoo Finance (via yfinance) for US equities and ETFs.

Unofficial, free, personal-use data: no SLA, terms restrict redistribution/commercial use.
Price semantics: `open/high/low/close` are as Yahoo reports them with auto_adjust=False:
split-adjusted to the fetch date, NOT dividend-adjusted. Dividends and splits (daily only)
are stored in `dividend` / `split_ratio` so total-return adjustment is computed locally.
Recent intraday bars are labelled DELAYED (Yahoo does not guarantee real-time).
"""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from quant_ai.data.calendar import completed_bars as drop_incomplete
from quant_ai.data.calendar import session_bounds
from quant_ai.data.models import BAR_COLUMNS, AssetClass, DataClass, Timeframe
from quant_ai.data.providers.base import (
    PermanentProviderError,
    ProviderCaps,
    RateLimitError,
    TimeframeLimit,
    TransientProviderError,
)

_INTERVAL = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "1d": "1d"}
# Bulk acquisition leaves headroom inside Yahoo's rolling retention windows.
HOURLY_LOOKBACK_DAYS = 700
FIVE_MINUTE_LOOKBACK_DAYS = 55
ONE_MINUTE_LOOKBACK_DAYS = 25
ONE_MINUTE_REQUEST_DAYS = 7
ACQUISITION_LIMITS = {
    Timeframe.H1: TimeframeLimit(HOURLY_LOOKBACK_DAYS, 365),
    Timeframe.M5: TimeframeLimit(FIVE_MINUTE_LOOKBACK_DAYS, 30),
    Timeframe.M1: TimeframeLimit(ONE_MINUTE_LOOKBACK_DAYS, ONE_MINUTE_REQUEST_DAYS),
}

CAPS = ProviderCaps(
    asset_classes=frozenset({AssetClass.EQUITY, AssetClass.ETF}),
    timeframes={
        Timeframe.M1: TimeframeLimit(max_lookback_days=7, max_window_days=7),
        Timeframe.M5: TimeframeLimit(max_lookback_days=60, max_window_days=30),
        Timeframe.M15: TimeframeLimit(max_lookback_days=60, max_window_days=30),
        Timeframe.H1: TimeframeLimit(max_lookback_days=730, max_window_days=365),
        Timeframe.D1: TimeframeLimit(max_lookback_days=None, max_window_days=None),
    },
    live_class=DataClass.DELAYED,
)


def normalize_yahoo(raw: pd.DataFrame, tf: Timeframe, asset_class: AssetClass) -> pd.DataFrame:
    """Pure transformation of a yfinance frame to BAR_COLUMNS (UTC bar-start `ts`)."""
    if raw is None or raw.empty:
        return pd.DataFrame(columns=BAR_COLUMNS).astype({"ts": "datetime64[us, UTC]"})
    df = raw.rename(columns=str.lower).rename(
        columns={"dividends": "dividend", "stock splits": "split_ratio"}
    )
    idx = pd.DatetimeIndex(df.index)
    if tf is Timeframe.D1:
        # Daily rows are dated in exchange time; anchor to the session open instant.
        stamps = []
        for t in idx:
            d = t.date()
            b = session_bounds(d)
            stamps.append(
                b[0] if b else datetime(d.year, d.month, d.day, tzinfo=UTC)  # flagged later
            )
        ts = pd.DatetimeIndex(stamps)
    else:
        ts = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    out = pd.DataFrame({"ts": ts.as_unit("us")})
    for col in ["open", "high", "low", "close", "volume"]:
        out[col] = pd.to_numeric(df[col].to_numpy(), errors="coerce")
    for col in ["dividend", "split_ratio"]:
        vals = pd.to_numeric(df[col].to_numpy(), errors="coerce") if col in df else float("nan")
        out[col] = pd.Series(vals, index=out.index).where(lambda s: s > 0)  # 0/absent -> none
    out = out.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)
    return out[BAR_COLUMNS]


class YahooProvider:
    id = "yahoo"
    caps = CAPS

    def __init__(self, ticker_factory=None, clock=lambda: datetime.now(UTC)):
        self._factory, self._clock = ticker_factory, clock

    def _ticker(self, symbol: str):
        if self._factory is not None:
            return self._factory(symbol)
        import yfinance as yf

        yf.config.debug.hide_exceptions = False  # surface errors instead of empty frames
        return yf.Ticker(symbol)

    def fetch_ohlcv(self, symbol: str, tf: Timeframe, start: datetime, end: datetime) -> pd.DataFrame:
        if tf not in self.caps.timeframes:
            raise PermanentProviderError(f"yahoo does not support {tf.value}")
        from yfinance.exceptions import YFRateLimitError, YFTickerMissingError

        try:
            raw = self._ticker(symbol).history(
                start=start,
                end=end,
                interval=_INTERVAL[tf.value],
                auto_adjust=False,
                actions=tf is Timeframe.D1,
            )
        except YFRateLimitError as exc:
            raise RateLimitError(f"Yahoo rate limit for {symbol} {tf.value}") from exc
        except (ValueError, KeyError, YFTickerMissingError) as exc:
            raise PermanentProviderError(f"yahoo rejected {symbol} {tf.value}: {exc}") from exc
        except Exception as exc:  # network, JSON, throttling: yfinance has no stable taxonomy
            raise TransientProviderError(f"yahoo error for {symbol}: {exc}") from exc
        asset = AssetClass.EQUITY
        return drop_incomplete(normalize_yahoo(raw, tf, asset), asset, tf, self._clock())
