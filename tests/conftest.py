from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from quant_ai.data.models import BAR_COLUMNS


def utc(*a) -> datetime:
    return datetime(*a, tzinfo=UTC)


def make_bars(starts, base=100.0, step_s=None) -> pd.DataFrame:
    """Deterministic valid OHLCV for the given bar start datetimes."""
    rows = []
    for i, t in enumerate(starts):
        p = base + (int(pd.Timestamp(t).timestamp()) // 300 % 500) * 0.1  # a function of ts only
        rows.append([t, p, p + 0.5, p - 0.5, p + 0.2, 1000.0 + i, float("nan"), float("nan")])
    df = pd.DataFrame(rows, columns=BAR_COLUMNS)
    df["ts"] = pd.to_datetime(df["ts"], utc=True).dt.as_unit("us")
    return df


def crypto_starts(end: datetime, n: int, tf_s: int = 300):
    return [end - timedelta(seconds=tf_s * (n - i)) for i in range(n)]


@pytest.fixture
def now():
    return utc(2026, 11, 29, 12, 3)  # Sunday


# ---------------------------------------------------------------------------- synthetic data
import numpy as np  # noqa: E402

from quant_ai.anomaly import DetectorParams, QualityGate, SeriesContext  # noqa: E402
from quant_ai.data.models import AssetClass, Timeframe  # noqa: E402

T0 = datetime(2026, 6, 1, tzinfo=UTC)


def synth(n=400, seed=1, vol=0.001, tf_s=300, start=T0, drift=0.0, base=100.0, vol_mean=1000.0):
    """Deterministic random-walk OHLCV on a gap-free UTC grid (crypto-style)."""
    rng = np.random.default_rng(seed)
    r = rng.normal(drift, vol, n)
    close = base * np.exp(np.cumsum(r))
    open_ = np.r_[base, close[:-1]]
    wick = np.abs(rng.normal(0, vol * 0.4, n))
    high = np.maximum(open_, close) * (1 + wick)
    low = np.minimum(open_, close) * (1 - wick)
    volume = rng.lognormal(np.log(vol_mean), 0.25, n)
    ts = pd.to_datetime([start + timedelta(seconds=tf_s * i) for i in range(n)], utc=True).as_unit("us")
    return pd.DataFrame(
        {
            "ts": ts,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "dividend": np.nan,
            "split_ratio": np.nan,
        }
    )


def ok_gate():
    return QualityGate(ok=True, quality=1.0)


def make_ctx(df, symbol="BTC/USD", tf=Timeframe.M5, asset=AssetClass.CRYPTO, actions=None, **p):
    params = DetectorParams(**p) if p else DetectorParams()
    return SeriesContext(symbol, tf, asset, df, ok_gate(), params, actions or {})


def set_bar(df, i, close=None, high=None, low=None, volume=None):
    """Overwrite one bar (and keep the next bar's open consistent with the new close)."""
    if close is not None:
        df.loc[i, "close"] = close
        if i + 1 < len(df):
            df.loc[i + 1, "open"] = close
            df.loc[i + 1, "high"] = max(df.loc[i + 1, "high"], close)  # keep OHLC valid
            df.loc[i + 1, "low"] = min(df.loc[i + 1, "low"], close)
    o = df.loc[i, "open"]
    c = df.loc[i, "close"]
    df.loc[i, "high"] = high if high is not None else max(o, c) * 1.0002
    df.loc[i, "low"] = low if low is not None else min(o, c) * 0.9998
    if volume is not None:
        df.loc[i, "volume"] = volume
    return df
