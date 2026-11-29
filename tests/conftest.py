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
