import pandas as pd
import pytest
from conftest import crypto_starts, make_bars, utc

from quant_ai.config import DataConfig
from quant_ai.data.models import AssetClass, DataClass, Timeframe, WatchlistItem, load_watchlist
from quant_ai.data.providers.base import (
    PermanentProviderError,
    ProviderCaps,
    TimeframeLimit,
    TransientProviderError,
)
from quant_ai.data.service import DataService
from quant_ai.data.store import MarketStore

ITEM = WatchlistItem(
    symbol="BTC/USD", asset_class=AssetClass.CRYPTO, provider="fake", timeframes=[Timeframe.M5]
)


class FakeProvider:
    id = "fake"
    caps = ProviderCaps(
        frozenset({AssetClass.CRYPTO}),
        {Timeframe.M5: TimeframeLimit(None, None)},
        DataClass.REALTIME,
    )

    def __init__(self, scale=1.0, fail=None):
        self.calls, self.scale, self.fail = [], scale, fail

    def fetch_ohlcv(self, symbol, tf, start, end):
        self.calls.append((start, end))
        if self.fail:
            raise self.fail
        t0 = pd.Timestamp(start).ceil("5min")
        starts = [
            t.to_pydatetime()
            for t in pd.date_range(t0, end, freq="5min", inclusive="left", tz="UTC")
        ]
        starts = [s for s in starts if s.timestamp() + 300 <= NOW[0].timestamp()]
        df = make_bars(starts)
        df[["open", "high", "low", "close"]] *= self.scale
        return df


NOW = [utc(2026, 11, 29, 12, 3)]


@pytest.fixture
def svc(tmp_path):
    NOW[0] = utc(2026, 11, 29, 12, 3)
    s = MarketStore(tmp_path)
    cfg = DataConfig(backoff_seconds=0)
    p = FakeProvider()
    return DataService(s, {"fake": p}, cfg, clock=lambda: NOW[0], sleep=lambda x: None), s, p


def test_store_roundtrip_upsert_dedupe(tmp_path):
    s = MarketStore(tmp_path)
    df = make_bars(crypto_starts(utc(2026, 11, 29, 12, 0), 5))
    df = df.assign(
        venue="v",
        symbol="X",
        timeframe="5m",
        data_class="realtime",
        ingested_at=pd.Timestamp(utc(2026, 11, 29, 12, 1)),
    )
    assert s.upsert("v", "X", Timeframe.M5, df) == 5
    assert s.upsert("v", "X", Timeframe.M5, df) == 0  # idempotent
    out = s.read("v", "X", Timeframe.M5, now=utc(2026, 11, 29, 12, 5))
    assert len(out) == 5 and out["ts"].is_monotonic_increasing and str(out["ts"].dt.tz) == "UTC"
    assert (out["data_class"] == "realtime").all()
    old = s.read("v", "X", Timeframe.M5, now=utc(2026, 12, 5))
    assert (old["data_class"] == "historical").all()  # aged beyond 24h
    assert len(s.sql("SELECT * FROM read_parquet(?)", [str(s.path("v", "X", Timeframe.M5))])) == 5


def test_first_download_then_incremental(svc):
    service, store, prov = svc
    r1 = service.update(ITEM, Timeframe.M5, lookback_days=1)
    assert r1.status == "ok" and r1.new_rows > 250 and r1.report.ok and not r1.report.stale
    assert r1.report.missing_bars == 0
    NOW[0] = utc(2026, 11, 29, 14, 3)
    r2 = service.update(ITEM, Timeframe.M5, lookback_days=1)
    assert r2.status == "ok" and 20 <= r2.new_rows <= 26  # only ~2h of new bars
    assert prov.calls[-1][0] > utc(2026, 11, 29, 11, 0)  # incremental window, not full history
    assert r2.total_rows == r1.total_rows + r2.new_rows


def test_refresh_interval_skips_calls(svc):
    service, _, prov = svc
    service.update(ITEM, Timeframe.M5, lookback_days=1)
    n = len(prov.calls)
    NOW[0] = utc(2026, 11, 29, 12, 5)
    r = service.update(ITEM, Timeframe.M5, lookback_days=1)
    assert r.status == "skipped_fresh" and len(prov.calls) == n
    assert service.update(ITEM, Timeframe.M5, lookback_days=1, force=True).status == "ok"


def test_provider_failure_is_graceful_and_keeps_cache(svc):
    service, store, prov = svc
    first = service.update(ITEM, Timeframe.M5, lookback_days=1)
    prov.fail = TransientProviderError("down")
    NOW[0] = utc(2026, 11, 29, 14, 3)
    r = service.update(ITEM, Timeframe.M5, lookback_days=1)
    assert r.status == "error" and "down" in r.message
    assert len(store.read("fake", "BTC/USD", Timeframe.M5)) == first.total_rows
    assert len([c for c in prov.calls if c[0] > utc(2026, 11, 29, 11, 0)]) == 3  # bounded retries
    prov.fail = PermanentProviderError("nope")
    assert service.update(ITEM, Timeframe.M5, force=True).status == "error"


def test_restatement_triggers_full_refetch(svc):
    service, store, prov = svc
    service.update(ITEM, Timeframe.M5, lookback_days=1)
    prov.scale = 0.25  # e.g. 4:1 split restates history
    NOW[0] = utc(2026, 11, 29, 14, 3)
    r = service.update(ITEM, Timeframe.M5, lookback_days=1)
    assert r.restated
    out = store.read("fake", "BTC/USD", Timeframe.M5)
    assert out["close"].max() < 40  # no stale pre-split prices left (raw ~100+)


def test_invalid_rows_quarantined_not_stored(svc):
    service, store, prov = svc
    orig = prov.fetch_ohlcv

    def bad(*a):
        df = orig(*a)
        df.loc[3, "high"] = df.loc[3, "low"] - 1
        return df

    prov.fetch_ohlcv = bad
    r = service.update(ITEM, Timeframe.M5, lookback_days=1)
    assert r.rejected_rows == 1 and "missing_bars" in r.report.codes()  # gap left visible
    assert r.total_rows == r.new_rows


def test_unsupported_series(svc):
    service, *_ = svc
    bad = WatchlistItem(
        symbol="SPY", asset_class=AssetClass.ETF, provider="fake", timeframes=[Timeframe.M5]
    )
    assert service.update(bad, Timeframe.M5).status == "unsupported"


def test_watchlist_file_loads():
    items = load_watchlist("config/watchlist.toml")
    assert [i.symbol for i in items] == ["SPY", "QQQ", "NVDA", "AAPL", "BTC/USD", "ETH/USD"]


def test_history_shortfall_reported_not_hidden(svc):
    service, store, prov = svc
    orig = prov.fetch_ohlcv
    prov.fetch_ohlcv = lambda *a: orig(*a).tail(100).reset_index(drop=True)  # provider limit
    r = service.update(ITEM, Timeframe.M5, lookback_days=1)
    assert r.total_rows == 100 and r.shortfall_bars > 150
    assert "history_shortfall" in r.message
