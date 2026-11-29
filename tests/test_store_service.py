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
        starts = [t.to_pydatetime() for t in pd.date_range(t0, end, freq="5min", inclusive="left", tz="UTC")]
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
    bad = WatchlistItem(symbol="SPY", asset_class=AssetClass.ETF, provider="fake", timeframes=[Timeframe.M5])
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


def test_empty_restatement_refetch_preserves_snapshot(svc):
    service, store, prov = svc
    service.update(ITEM, Timeframe.M5, lookback_days=1)
    before = store.path("fake", ITEM.symbol, Timeframe.M5).read_bytes()
    orig = prov.fetch_ohlcv
    prov.scale = 0.25
    prov.fetch_ohlcv = lambda *a: orig(*a).iloc[:0] if len(prov.calls) >= 2 else orig(*a)
    NOW[0] = utc(2026, 11, 29, 14, 3)
    result = service.update(ITEM, Timeframe.M5, lookback_days=1)
    assert result.status == "error"
    assert store.path("fake", ITEM.symbol, Timeframe.M5).read_bytes() == before


def test_shorter_lookback_restatement_preserves_first_cached_bar(svc):
    service, store, prov = svc
    service.update(ITEM, Timeframe.M5, lookback_days=2)
    first = store.read("fake", ITEM.symbol, Timeframe.M5)["ts"].iloc[0]
    NOW[0] = utc(2026, 11, 29, 14, 3)
    prov.scale = 0.25
    result = service.update(ITEM, Timeframe.M5, lookback_days=1)
    assert result.status == "ok" and result.restated
    assert store.read("fake", ITEM.symbol, Timeframe.M5)["ts"].iloc[0] == first


def test_new_split_restatement_detected_with_unchanged_post_split_overlap(svc):
    service, store, prov = svc
    orig = prov.fetch_ohlcv
    split = pd.Timestamp("2026-11-29T10:00Z")
    service.update(ITEM, Timeframe.M5, lookback_days=1)

    def split_history(*args):
        bars = orig(*args)
        bars.loc[bars["ts"] < split, ["open", "high", "low", "close"]] *= 0.5
        # The fetch advertises an action not recorded in the cached overlap.
        bars.loc[bars.index[-1], "split_ratio"] = 2.0
        return bars

    prov.fetch_ohlcv = split_history
    result = service.update(ITEM, Timeframe.M5, lookback_days=1, force=True)
    assert result.status == "ok" and result.restated
    assert store.read("fake", ITEM.symbol, Timeframe.M5).iloc[0]["close"] < 75


@pytest.mark.parametrize("operation", ["upsert", "replace"])
def test_overlapping_bar_versions_keep_newest_ingestion(tmp_path, operation):
    store = MarketStore(tmp_path)
    tf = Timeframe.M5
    base = make_bars(crypto_starts(NOW[0], 80)).assign(
        venue="fake",
        symbol=ITEM.symbol,
        timeframe=tf.value,
        data_class="realtime",
        ingested_at=pd.date_range(NOW[0], periods=80, freq="us"),
    )
    revised = base.assign(
        volume=base["volume"] + 10_000, ingested_at=base["ingested_at"] + pd.Timedelta(minutes=5)
    )
    mixed = pd.concat([base, revised], ignore_index=True).sample(frac=1, random_state=4)
    getattr(store, operation)("fake", ITEM.symbol, tf, mixed)
    assert store.read("fake", ITEM.symbol, tf)["volume"].tolist() == revised["volume"].tolist()


def test_service_quarantines_off_grid_rows(svc):
    service, store, prov = svc
    original = prov.fetch_ohlcv

    def off_grid(*args):
        bars = original(*args)
        bars.loc[3, "ts"] += pd.Timedelta(seconds=10)
        return bars

    prov.fetch_ohlcv = off_grid
    result = service.update(ITEM, Timeframe.M5, lookback_days=1)
    assert result.rejected_rows == 1 and result.report.ok
    assert (store.read("fake", ITEM.symbol, Timeframe.M5)["ts"].dt.second == 0).all()


def test_store_paths_are_reversible_distinct_and_contained(tmp_path):
    store = MarketStore(tmp_path)
    tf = Timeframe.M5
    paths = [store.path("fake", symbol, tf) for symbol in ("A/B", "A-B", "ABC", "abc")]
    assert len(set(paths)) == 4
    assert [bytes.fromhex(p.parent.name.removeprefix("id-")).decode() for p in paths] == [
        "A/B",
        "A-B",
        "ABC",
        "abc",
    ]
    for invalid in ("..", "/etc/passwd", "A/../B", "A\\B"):
        with pytest.raises(ValueError, match="invalid storage identifier"):
            store.path("fake", invalid, tf)
    with pytest.raises(ValueError):
        store.path("x/y", "SPY", tf)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    paths[0].parent.parent.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="within its storage directory"):
        store.path("fake", "A/B", tf)


def test_marketstore_sql_disallows_writes(tmp_path):
    store = MarketStore(tmp_path)
    with pytest.raises(ValueError, match="read-only SELECT"):
        store.sql("CREATE TABLE unwanted(x INT)")
    target = tmp_path / "unwanted.csv"
    with pytest.raises(ValueError, match="read-only SELECT"):
        store.sql("COPY (SELECT 1) TO ?", [str(target)])
    assert not target.exists()
    assert set(store.sql("SHOW TABLES")["name"]) == {"fetch_log"}


class EquityProvider:
    id = "yahoo"
    caps = ProviderCaps(
        frozenset({AssetClass.ETF}),
        {tf: TimeframeLimit(None, None) for tf in (Timeframe.M5, Timeframe.D1)},
        DataClass.DELAYED,
    )

    def __init__(self, clock):
        self.clock = clock
        self.calls = []
        self.split = None
        self.report_action = False

    def fetch_ohlcv(self, symbol, tf, start, end):
        from quant_ai.data.calendar import bar_end, expected_bar_starts

        self.calls.append((tf, start))
        asset = AssetClass.ETF
        starts = expected_bar_starts(asset, tf, start, end)
        bars = make_bars(t for t in starts if bar_end(asset, tf, t) <= self.clock())
        if self.split is not None and tf is Timeframe.M5:
            bars.loc[bars["ts"] < self.split, ["open", "high", "low", "close"]] *= 0.5
        if self.report_action and tf is Timeframe.D1:
            bars.loc[bars["ts"] == self.split, "split_ratio"] = 2.0
        return bars


@pytest.fixture
def equity_svc(tmp_path):
    clock = [utc(2026, 11, 30, 21)]
    prov = EquityProvider(lambda: clock[0])
    store = MarketStore(tmp_path)
    service = DataService(store, {prov.id: prov}, clock=lambda: clock[0], sleep=lambda _: None)
    item = WatchlistItem(
        symbol="SPY",
        asset_class=AssetClass.ETF,
        provider=prov.id,
        timeframes=[Timeframe.M5, Timeframe.D1],
    )
    return service, store, prov, item, clock


def test_overlap_counts_completed_bars_across_weekend(equity_svc):
    service, store, prov, item, clock = equity_svc
    clock[0] = utc(2026, 11, 30, 14, 35)
    tf = Timeframe.M5
    assert service.update(item, tf, lookback_days=4).status == "ok"
    clock[0] = utc(2026, 11, 30, 14, 40)
    prov.split = utc(2026, 11, 30, 14, 30)
    prov.calls.clear()
    updated = service.update(item, tf, force=True)
    assert prov.calls[0] == (tf, utc(2026, 11, 27, 17, 55))
    assert updated.status == "ok" and updated.restated
    assert store.read(prov.id, item.symbol, tf).iloc[0]["close"] < 75


def test_intraday_daily_action_feed_reconciles_post_split_overlap_once(equity_svc):
    service, store, prov, item, clock = equity_svc
    tf = Timeframe.M5
    assert service.update(item, tf, lookback_days=4).status == "ok"
    prov.split, prov.report_action = utc(2026, 11, 30, 14, 30), True
    clock[0] = utc(2026, 12, 1, 15)
    r = service.update(item, tf, lookback_days=1, force=True)
    assert r.status == "ok" and r.restated
    assert store.read(prov.id, item.symbol, tf).iloc[0]["close"] < 75
    r2 = service.update(item, tf, lookback_days=1, force=True)
    assert r2.status == "ok" and not r2.restated


def test_equity_service_rejects_unsupported_calendar_before_fetch(equity_svc):
    service, _, prov, item, clock = equity_svc
    clock[0] = utc(2000, 1, 2, 21)
    result = service.update(item, Timeframe.D1, lookback_days=2)
    assert result.status == "error" and "unsupported_calendar" in result.report.codes()
    assert prov.calls == []


def test_early_close_bar_class_ages_from_actual_close_in_service_and_store(equity_svc):
    service, store, prov, item, clock = equity_svc
    tf = Timeframe.D1
    clock[0] = utc(2026, 11, 27, 19)
    assert service.update(item, tf, lookback_days=1).status == "ok"
    assert store.read(prov.id, item.symbol, tf, now=clock[0]).iloc[-1]["data_class"] == "delayed"
    clock[0] = utc(2026, 11, 28, 20)
    assert store.read(prov.id, item.symbol, tf, now=clock[0]).iloc[-1]["data_class"] == "historical"
    assert service.update(item, tf, lookback_days=1, force=True).status == "ok"
    raw = store.sql("SELECT data_class FROM read_parquet(?)", [str(store.path(prov.id, item.symbol, tf))])
    assert raw["data_class"].iloc[-1] == "historical"


@pytest.mark.parametrize("problem", ["missing_cached_bar", "off_grid", "stale_prices", "bad_schema"])
def test_invalid_restatement_replacement_keeps_snapshot(svc, problem):
    service, store, prov = svc
    assert service.update(ITEM, Timeframe.M5, lookback_days=1).status == "ok"
    path = store.path("fake", ITEM.symbol, Timeframe.M5)
    before = path.read_bytes()
    orig = prov.fetch_ohlcv
    prov.scale = 0.5
    NOW[0] = utc(2026, 11, 29, 14, 3)

    def fetch(*args):
        df = orig(*args)
        if len(prov.calls) < 3:
            return df
        if problem == "missing_cached_bar":
            return df.iloc[1:]
        if problem == "off_grid":
            df.loc[3, "ts"] += pd.Timedelta(seconds=10)
        if problem == "stale_prices":
            df[["open", "high", "low", "close"]] *= 2
        if problem == "bad_schema":
            return df.drop(columns="close")
        return df

    prov.fetch_ohlcv = fetch
    r = service.update(ITEM, Timeframe.M5, lookback_days=1)
    assert r.status == "error" and r.restated and r.total_rows > 250
    assert path.read_bytes() == before


def test_upsert_ingest_ties_prefer_incoming_and_older_ingests_lose(tmp_path):
    store = MarketStore(tmp_path)
    tf = Timeframe.M5
    bars = make_bars(crypto_starts(NOW[0], 1)).assign(
        venue="fake",
        symbol=ITEM.symbol,
        timeframe=tf.value,
        data_class="realtime",
        ingested_at=pd.Timestamp(NOW[0]),
    )
    store.upsert("fake", ITEM.symbol, tf, bars)
    store.upsert("fake", ITEM.symbol, tf, bars.assign(volume=2000))
    store.upsert(
        "fake",
        ITEM.symbol,
        tf,
        bars.assign(volume=3000, ingested_at=pd.Timestamp(NOW[0]) - pd.Timedelta(seconds=1)),
    )
    assert store.read("fake", ITEM.symbol, tf)["volume"].tolist() == [2000]


def test_staging_files_are_distinct_and_cleaned_on_failure(svc, monkeypatch):
    service, store, _ = svc
    assert service.update(ITEM, Timeframe.M5, lookback_days=1).status == "ok"
    tf = Timeframe.M5
    path = store.path("fake", ITEM.symbol, tf)
    before, staging = path.read_bytes(), []
    data = store.read("fake", ITEM.symbol, tf)

    def fail(_frame, temp, **_kwargs):
        staging.append(temp)
        assert temp.parent == path.parent and temp.is_file()
        raise OSError("simulated staging write failure")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", fail)
    for _ in range(2):
        with pytest.raises(OSError, match="staging write failure"):
            store.replace("fake", ITEM.symbol, tf, data)
    assert staging[0] != staging[1] and not any(t.exists() for t in staging)
    assert path.read_bytes() == before


def test_persist_yahoo_daily_accepts_actions_outside_cached_span(equity_svc):
    service, store, provider, item, _ = equity_svc
    dates = [utc(2025, 7, day, 13, 30) for day in (15, 16, 17, 18, 21)]
    raw = make_bars(dates)
    raw.loc[0, "dividend"] = 0.25
    raw.loc[1, "split_ratio"] = 4.0
    raw.loc[4, "dividend"] = 0.5
    tf = Timeframe.D1
    previous = raw.iloc[2:4]
    store.upsert(provider.id, item.symbol, tf, service._tag(previous, provider, item, tf, utc(2025, 7, 19)))

    summary, report = service.persist_segment(item, tf, raw, start=dates[0], end=utc(2025, 7, 22))

    assert report.ok and summary[0] == len(raw)
    pd.testing.assert_frame_equal(
        store.read(provider.id, item.symbol, tf, relabel=False)[raw.columns],
        raw,
    )


@pytest.mark.parametrize(
    ("field", "old_value", "new_value"),
    [
        ("split_ratio", 2.0, 4.0),
        ("split_ratio", float("nan"), 2.0),
        ("split_ratio", 2.0, float("nan")),
        ("dividend", 0.5, 0.25),
        ("dividend", float("nan"), 0.5),
        ("dividend", 0.5, float("nan")),
        ("close", 110.2, 110.4),
    ],
)
def test_persist_yahoo_daily_rejects_overlap_restatement(equity_svc, field, old_value, new_value):
    service, store, provider, item, _ = equity_svc
    at = utc(2025, 7, 17, 13, 30)
    previous = make_bars([at])
    if field == "close":
        previous.loc[0, ["open", "high", "low"]] = [110.0, 111.0, 109.0]
    previous.loc[0, field] = old_value
    tf = Timeframe.D1
    store.upsert(provider.id, item.symbol, tf, service._tag(previous, provider, item, tf, utc(2025, 7, 19)))
    path = store.path(provider.id, item.symbol, tf)
    stored_bytes = path.read_bytes()
    raw = previous.copy()
    raw.loc[0, field] = new_value

    summary, report = service.persist_segment(item, tf, raw, start=at, end=utc(2025, 7, 18))

    assert summary is None and report.codes() == {"restatement_requires_reconciliation"}
    assert path.read_bytes() == stored_bytes


@pytest.mark.parametrize("change", [None, "changed_split", "first_session_dividend"])
def test_persist_yahoo_intraday_ignores_only_actions_before_cached_session(equity_svc, change):
    service, store, provider, item, _ = equity_svc
    tf = Timeframe.M5
    older, first, split = (utc(2025, 7, day, 13, 30) for day in (16, 17, 18))
    first_intraday = first.replace(minute=35) if change == "first_session_dividend" else first
    existing = make_bars([first_intraday, split])
    store.upsert(provider.id, item.symbol, tf, service._tag(existing, provider, item, tf, utc(2025, 7, 19)))
    store.remember_series_actions(provider.id, item.symbol, tf, {split.isoformat(): {"split_ratio": 2.0}})
    daily = make_bars([older, first, split])
    daily.loc[0, "dividend"] = 0.25
    daily.loc[2, "split_ratio"] = 4.0 if change == "changed_split" else 2.0
    if change == "first_session_dividend":
        daily.loc[1, "dividend"] = 0.5
    store.upsert(
        provider.id,
        item.symbol,
        Timeframe.D1,
        service._tag(daily, provider, item, Timeframe.D1, utc(2025, 7, 20)),
    )
    incoming = make_bars([older])
    summary, report = service.persist_segment(item, tf, incoming, start=older, end=first)

    if change:
        assert summary is None and "restatement_requires_reconciliation" in report.codes()
        assert store.series_summary(provider.id, item.symbol, tf)[0] == 2
    else:
        assert report.ok and summary[0] == 3
        # After the older session becomes part of the cache, repeating the
        # same acquisition must still accept the now-reconciled action.
        summary, report = service.persist_segment(item, tf, incoming, start=older, end=first)
        assert report.ok and summary[0] == 3
