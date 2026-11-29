import pandas as pd
import pytest
from conftest import utc

from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.data.providers import (
    PermanentProviderError,
    RateLimiter,
    TransientProviderError,
    call_with_retries,
)
from quant_ai.data.providers.ccxt_provider import CcxtProvider
from quant_ai.data.providers.yahoo import YahooProvider, drop_incomplete, normalize_yahoo


def test_retries_bounded_and_backoff():
    calls, sleeps = [], []

    def boom():
        calls.append(1)
        raise TransientProviderError("x")

    with pytest.raises(TransientProviderError):
        call_with_retries(boom, attempts=3, base_delay=1.0, sleep=sleeps.append)
    assert len(calls) == 3 and sleeps == [1.0, 2.0]


def test_permanent_error_not_retried():
    calls = []

    def boom():
        calls.append(1)
        raise PermanentProviderError("bad symbol")

    with pytest.raises(PermanentProviderError):
        call_with_retries(boom, attempts=5, base_delay=0, sleep=lambda s: None)
    assert len(calls) == 1


def test_retry_recovers():
    state = {"n": 0}

    def flaky():
        state["n"] += 1
        if state["n"] < 3:
            raise TransientProviderError("t")
        return "ok"

    assert call_with_retries(flaky, attempts=3, base_delay=0, sleep=lambda s: None) == "ok"


def test_rate_limiter_spaces_calls():
    t, sleeps = [0.0], []

    def sleep(s):
        sleeps.append(s)
        t[0] += s

    rl = RateLimiter(1.0, clock=lambda: t[0], sleep=sleep)
    rl.wait()
    t[0] += 0.25
    rl.wait()
    assert sleeps == [0.75]


def _yf_intraday():
    idx = pd.DatetimeIndex(
        ["2026-11-25 09:30", "2026-11-25 09:35", "2026-11-25 09:40"], tz="America/New_York"
    )
    return pd.DataFrame(
        {
            "Open": [10, 11, 12.0],
            "High": [11, 12, 13.0],
            "Low": [9, 10, 11.0],
            "Close": [10.5, 11.5, 12.5],
            "Adj Close": [10.5, 11.5, 12.5],
            "Volume": [5, 6, 7],
        },
        index=idx,
    )


def test_yahoo_intraday_normalised_to_utc():
    out = normalize_yahoo(_yf_intraday(), Timeframe.M5, AssetClass.ETF)
    assert out["ts"].iloc[0] == pd.Timestamp("2026-11-25 14:30", tz="UTC")
    assert list(out.columns)[:6] == ["ts", "open", "high", "low", "close", "volume"]
    assert "adj close" not in out.columns and out["dividend"].isna().all()


def test_yahoo_daily_anchored_to_session_open_with_actions():
    idx = pd.DatetimeIndex(["2026-11-24", "2026-11-25"], tz="America/New_York")
    raw = pd.DataFrame(
        {
            "Open": [1, 2.0],
            "High": [2, 3.0],
            "Low": [1, 2.0],
            "Close": [1.5, 2.5],
            "Volume": [1, 1],
            "Dividends": [0.0, 0.25],
            "Stock Splits": [0.0, 4.0],
        },
        index=idx,
    )
    out = normalize_yahoo(raw, Timeframe.D1, AssetClass.EQUITY)
    assert out["ts"].iloc[0] == pd.Timestamp("2026-11-24 14:30", tz="UTC")
    assert out["dividend"].isna().iloc[0] and out["dividend"].iloc[1] == 0.25
    assert out["split_ratio"].iloc[1] == 4.0


def test_yahoo_drops_forming_bar_and_empty_ok():
    out = normalize_yahoo(_yf_intraday(), Timeframe.M5, AssetClass.ETF)
    kept = drop_incomplete(out, AssetClass.ETF, Timeframe.M5, utc(2026, 11, 25, 14, 37))
    assert len(kept) == 1  # 14:35 bar ends 14:40 > 14:37, so only the 14:30 bar is complete
    assert normalize_yahoo(pd.DataFrame(), Timeframe.M5, AssetClass.ETF).empty


def test_yahoo_errors_classified():
    class T:
        def history(self, **kw):
            raise RuntimeError("timeout")

    class V:
        def history(self, **kw):
            raise ValueError("no such symbol")

    with pytest.raises(TransientProviderError):
        YahooProvider(lambda s: T()).fetch_ohlcv(
            "SPY", Timeframe.M5, utc(2026, 1, 1), utc(2026, 1, 2)
        )
    with pytest.raises(PermanentProviderError):
        YahooProvider(lambda s: V()).fetch_ohlcv(
            "ZZZ", Timeframe.M5, utc(2026, 1, 1), utc(2026, 1, 2)
        )
    with pytest.raises(PermanentProviderError):
        YahooProvider().fetch_ohlcv("SPY", Timeframe.H4, utc(2026, 1, 1), utc(2026, 1, 2))


class FakeExchange:
    def __init__(self, pages):
        self.pages, self.calls = list(pages), []

    def fetch_ohlcv(self, symbol, tf, since=None, limit=None):
        self.calls.append(since)
        return self.pages.pop(0) if self.pages else []


def test_ccxt_paginates_dedupes_and_drops_forming_bar():
    ms = lambda m: int(utc(2026, 11, 29, 10, m).timestamp() * 1000)  # noqa: E731
    row = lambda m, p: [ms(m), p, p + 1, p - 1, p + 0.5, 3.0]  # noqa: E731
    pages = [[row(0, 10), row(5, 11)], [row(5, 11), row(10, 12), row(55, 13)], []]
    prov = CcxtProvider("kraken", FakeExchange(pages), clock=lambda: utc(2026, 11, 29, 10, 57))
    df = prov.fetch_ohlcv(
        "BTC/USD", Timeframe.M5, utc(2026, 11, 29, 10, 0), utc(2026, 11, 29, 11, 0)
    )
    assert [t.minute for t in df["ts"]] == [0, 5, 10]  # 10:55 bar still forming -> dropped
    assert df["ts"].is_unique and prov.id == "ccxt:kraken"
