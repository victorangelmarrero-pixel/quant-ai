"""Offline acquisition, manifest and scale regressions using synthetic candles."""

import json
from datetime import UTC, datetime, timedelta
from time import monotonic

import numpy as np
import pandas as pd
import pytest
from conftest import make_bars, utc

import quant_ai.data.acquire as acquisition
from quant_ai.config import DataConfig
from quant_ai.data import __main__ as cli
from quant_ai.data.acquire import RequestMeter, SeriesPlan, acquire, create_plan, read_manifest
from quant_ai.data.calendar import expected_bar_starts
from quant_ai.data.models import AssetClass, Timeframe, WatchlistItem, load_watchlist
from quant_ai.data.providers import coinbase, yahoo
from quant_ai.data.providers.base import PermanentProviderError, TransientProviderError
from quant_ai.data.service import frames_empty
from quant_ai.data.store import MarketStore
from quant_ai.data.validation import validate_ohlcv

NOW = datetime(2024, 1, 8, tzinfo=UTC)
STEP = timedelta(minutes=5)
COIN = WatchlistItem(symbol="BTC/USD", asset_class="crypto", provider="coinbase", timeframes=["5m"])
STOCK = WatchlistItem(symbol="SPY", asset_class="etf", provider="yahoo", timeframes=["1d"])
CONFIG = DataConfig(min_interval_s={"coinbase": 0.25, "yahoo": 1}, backoff_seconds=0)


class FakeProvider:
    def __init__(self, provider, asset, requests, failures=None):
        self.id, self.asset, self.requests = provider.id, asset, requests
        self.caps = provider.caps
        self.failures = failures if failures is not None else {}

    def fetch_ohlcv(self, symbol, tf, lower, cursor):
        call = self.id, symbol, tf, lower, cursor
        self.requests.append(call)
        if call in self.failures:
            raise self.failures.pop(call)
        stamps = expected_bar_starts(self.asset, tf, lower, cursor - timedelta(microseconds=1))
        return make_bars(stamps) if len(stamps) else frames_empty()


def fake_providers(calls, failures=None):
    return {
        "coinbase": FakeProvider(coinbase.CoinbaseProvider, COIN.asset_class, calls, failures),
        "yahoo": FakeProvider(yahoo.YahooProvider, STOCK.asset_class, calls, failures),
    }


def run_fake(root, plan, providers, maximum=None, **kwargs):
    return acquire(
        root,
        plan,
        providers,
        RequestMeter(maximum),
        config=CONFIG,
        clock=lambda: NOW,
        sleep=lambda _: None,
        **kwargs,
    )


def test_each_segment_binds_its_provider_entry_lower_and_cursor(tmp_path, monkeypatch):
    original = acquisition.call_with_retries
    deferred = []

    def capture(request, **options):
        deferred.append(request)
        return original(request, **options)

    monkeypatch.setattr(acquisition, "call_with_retries", capture)
    a = SeriesPlan(COIN, Timeframe.M5, NOW - 4 * STEP, NOW, 2 * STEP)
    b = SeriesPlan(STOCK, Timeframe.D1, utc(2024, 1, 3), utc(2024, 1, 5), timedelta(days=1))
    expected = [
        ("coinbase", "BTC/USD", Timeframe.M5, NOW - 2 * STEP, NOW),
        ("coinbase", "BTC/USD", Timeframe.M5, NOW - 4 * STEP, NOW - 2 * STEP),
        ("yahoo", "SPY", Timeframe.D1, utc(2024, 1, 4), utc(2024, 1, 5)),
        ("yahoo", "SPY", Timeframe.D1, utc(2024, 1, 3), utc(2024, 1, 4)),
    ]
    calls = []
    failures = {expected[1]: TransientProviderError("retry"), expected[2]: KeyboardInterrupt()}
    providers = fake_providers(calls, failures)
    assert run_fake(tmp_path, [a, b], providers)["status"] == "interrupted"
    assert calls == [expected[0], expected[1], expected[1], expected[2]]
    before = read_manifest(tmp_path)["series"]
    assert before[a.key]["status"] == "complete" and before[a.key]["request_count"] == 3
    assert before[b.key]["cursor"] == b.end.isoformat()
    assert run_fake(tmp_path, [a, b], providers, resume=True)["status"] == "complete"
    assert calls == [expected[0], expected[1], expected[1], expected[2], expected[2], expected[3]]
    after = read_manifest(tmp_path)["series"]
    assert after[a.key] == before[a.key]
    assert after[b.key]["request_count"] == 3
    assert after[b.key]["rows"] == 2

    # Reinvoke the captured callables after both loops advanced. A closure
    # capturing the loop cells would now use the final provider and cursor.
    calls.clear()
    for request in deferred:
        request()
    assert calls == [*expected[:3], *expected[2:]]


def test_request_cap_manifest_and_idempotent_backfill(tmp_path):
    plan = SeriesPlan(COIN, Timeframe.M5, NOW - 6 * STEP, NOW, 2 * STEP)
    calls = []
    providers = fake_providers(calls)
    stopped = run_fake(tmp_path, [plan], providers, maximum=1)
    assert stopped["status"] == "request_stop" and len(calls) == stopped["requests"] == 1
    progress = read_manifest(tmp_path)["series"][plan.key]
    assert progress["cursor"] == (NOW - 2 * STEP).isoformat()
    assert progress["rows"] == 2 and progress["bytes"] > 0
    assert progress["source"].endswith("/BTC-USD/candles")
    assert progress["gaps"] == {"missing_bars": 0, "empty_segments": 0, "requested_missing_bars": 0}
    assert progress["validation"] == {"errors": {}, "warnings": {}}
    assert progress["first_retrieved_at"] == progress["last_retrieved_at"] == NOW.isoformat()
    assert run_fake(tmp_path, [plan], providers, resume=True)["status"] == "complete"
    finished = read_manifest(tmp_path)["series"][plan.key]
    assert finished["rows"] == 6 and finished["request_count"] == 3
    assert finished["first_timestamp"] == (NOW - 6 * STEP).isoformat()
    assert finished["last_timestamp"] == (NOW - STEP).isoformat()
    assert run_fake(tmp_path, [plan], providers, resume=True)["requests"] == 0
    assert run_fake(tmp_path, [plan], providers, resume=False)["status"] == "complete"
    store = MarketStore(tmp_path, read_only=True)
    assert len(store.read("coinbase", "BTC/USD", Timeframe.M5)) == 6
    assert not list(tmp_path.rglob("*.tmp"))


def test_default_two_gb_budget_stops_at_eighty_percent_before_fetch(tmp_path):
    existing = tmp_path / "existing-cache"
    with existing.open("wb") as output:
        output.truncate(1_600_000_000)
    plan = SeriesPlan(COIN, Timeframe.M5, NOW - STEP, NOW, STEP)
    calls = []
    stopped = run_fake(tmp_path, [plan], fake_providers(calls))
    assert stopped["status"] == "budget_stop"
    assert stopped["bytes_on_disk"] == stopped["hard_stop_bytes"] == 1_600_000_000
    assert not calls


def test_budget_includes_parquet_temp_and_preserves_previous_partition(tmp_path):
    plan = SeriesPlan(COIN, Timeframe.M5, NOW - 4 * STEP, NOW, 2 * STEP)
    providers = fake_providers([])
    assert run_fake(tmp_path, [plan], providers, maximum=1)["status"] == "request_stop"
    store = MarketStore(tmp_path, read_only=True)
    snapshot = store.path("coinbase", "BTC/USD", Timeframe.M5).read_bytes()
    usage = sum(p.stat().st_size for p in tmp_path.rglob("*") if p.is_file())
    # Leave a few bytes for the staged data file after the manifest reserve.
    budget = (usage + 16_384 + (tmp_path / "manifest.json").stat().st_size + 100) / 800_000_000
    stopped = run_fake(tmp_path, [plan], providers, budget_gb=budget, resume=True)
    assert stopped["status"] == "budget_stop"
    assert stopped["bytes_on_disk"] <= stopped["hard_stop_bytes"]
    assert store.path("coinbase", "BTC/USD", Timeframe.M5).read_bytes() == snapshot
    assert not list(tmp_path.rglob("*.tmp"))


def test_coinbase_request_cap_includes_transport_retries(tmp_path):
    calls = []

    def transport(url, headers):
        calls.append(url)
        return 429, None

    meter = RequestMeter(2)
    provider = coinbase.CoinbaseProvider(
        transport=transport,
        clock=lambda: NOW,
        sleep=lambda _: None,
        before_request=meter.take,
    )
    plan = SeriesPlan(COIN, Timeframe.M5, NOW - 2 * STEP, NOW, 2 * STEP)
    stopped = acquire(
        tmp_path,
        [plan],
        {"coinbase": provider},
        meter,
        config=CONFIG,
        clock=lambda: NOW,
        sleep=lambda _: None,
    )
    assert stopped["status"] == "request_stop" and len(calls) == stopped["requests"] == 2
    record = read_manifest(tmp_path)["series"][plan.key]
    assert record["request_count"] == 2 and record["cursor"] == NOW.isoformat()
    assert record["errors"][-1]["status"] == "request_stop"


def test_dry_run_never_constructs_providers_or_writes_files(tmp_path, monkeypatch, capsys):
    root = tmp_path / "cache"
    monkeypatch.setenv("QUANT_AI_DATA_DIR", str(root))

    def unexpected(*args, **kwargs):
        pytest.fail("dry run constructed a provider or mutable store")

    for name in ("CoinbaseProvider", "YahooProvider", "MarketStore"):
        monkeypatch.setattr(cli, name, unexpected)
    assert cli.main(["acquire", "--tier", "all", "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert sum("personal-use" in line for line in lines) == 1
    assert sum("Coinbase Exchange public" in line for line in lines) == 1
    estimates = json.loads(lines[-1])["estimate"]
    assert estimates["totals"]["series"] == 260
    assert estimates["totals"]["rows"] > 1_000_000
    assert not root.exists()
    assert cli.main(["coverage"]) == 0


def test_universe_tags_and_tier_windows():
    items = load_watchlist("config/universe.toml")
    index = {item.symbol: item for item in items}
    assert len(index) == len(items) == 65
    assert index["NVDA"].tags == () and index["NVDA"].leverage_multiple is None
    assert index["SOXS"].tags == ("leveraged", "inverse") and index["SOXS"].leverage_multiple == 3
    assert index["BTC/USD"].provider == "coinbase"
    entries = {(p.item.symbol, p.tf): p for p in create_plan(items, now=NOW, tier="all")}
    for tf, days in ((Timeframe.M1, 25), (Timeframe.M5, 55), (Timeframe.H1, 700)):
        entry = entries["SPY", tf]
        assert entry.end - entry.start == timedelta(days=days)
    for tf in (Timeframe.D1, Timeframe.H1):
        assert entries["BTC/USD", tf].discover_earliest
    assert entries["BTC/USD", Timeframe.M1].end - entries["BTC/USD", Timeframe.M1].start == timedelta(days=90)
    assert entries["BTC/USD", Timeframe.M5].start.year == 2021


def test_store_one_million_rows_projection_range_and_validation(tmp_path):
    count = 1_000_000
    start = utc(2022, 1, 1)
    stamps = pd.date_range(start, periods=count, freq="min")
    vector = np.full(count, 100.0)
    frame = pd.DataFrame(
        {
            "ts": stamps,
            "open": vector,
            "high": vector,
            "low": vector,
            "close": vector,
            "volume": np.ones(count),
            "dividend": np.nan,
            "split_ratio": np.nan,
            "venue": "fixture",
            "symbol": "BTC/USD",
            "timeframe": "1m",
            "data_class": "simulated",
            "ingested_at": pd.Timestamp(NOW),
        }
    )
    store = MarketStore(tmp_path)
    store.replace("fixture", "BTC/USD", Timeframe.M1, frame)
    started = monotonic()
    subset = store.read(
        "fixture",
        "BTC/USD",
        Timeframe.M1,
        start=stamps[-40],
        end=stamps[-10],
        columns=["ts", "close"],
        relabel=False,
    )
    assert subset.columns.tolist() == ["ts", "close"]
    assert subset.ts.tolist() == stamps[-40:-10].tolist()
    columns = ["ts", "open", "high", "low", "close", "volume", "dividend", "split_ratio"]
    full = store.read("fixture", "BTC/USD", Timeframe.M1, columns=columns, relabel=False)
    report = validate_ohlcv(full, AssetClass.CRYPTO, Timeframe.M1, stamps[-1] + timedelta(minutes=1))
    assert report.ok and report.missing_bars == 0 and report.rows == count
    assert monotonic() - started < 30


def test_deep_coinbase_history_stops_after_two_empty_windows(tmp_path, monkeypatch, capsys):
    plan = SeriesPlan(COIN, Timeframe.M5, NOW - 12 * STEP, NOW, 2 * STEP, discover_earliest=True)
    calls = []
    provider = FakeProvider(coinbase.CoinbaseProvider, COIN.asset_class, calls)
    load = provider.fetch_ohlcv

    def sparse_history(symbol, tf, lower, cursor):
        if cursor <= NOW - 2 * STEP:
            calls.append((provider.id, symbol, tf, lower, cursor))
            return frames_empty()
        return load(symbol, tf, lower, cursor)

    monkeypatch.setattr(provider, "fetch_ohlcv", sparse_history)
    assert run_fake(tmp_path, [plan], {"coinbase": provider})["status"] == "complete"
    record = read_manifest(tmp_path)["series"][plan.key]
    assert len(calls) == record["segments"] == 3
    assert record["cursor"] == (NOW - 6 * STEP).isoformat()
    assert record["completion_reason"] == "two empty windows"
    assert record["gaps"]["empty_segments"] == 2
    assert record["gaps"]["requested_missing_bars"] == 4
    monkeypatch.setenv("QUANT_AI_DATA_DIR", str(tmp_path))
    assert cli.main(["coverage"]) == 0
    listing = capsys.readouterr().out
    assert "HISTORICAL" in listing and "BTC/USD" in listing and "complete" in listing


def test_yahoo_intraday_uses_safe_run_clock_windows(tmp_path):
    from datetime import date

    nvda = next(i for i in load_watchlist("config/universe.toml") if i.symbol == "NVDA")
    run_clock = NOW + timedelta(days=40, hours=4)
    full_plan = create_plan([nvda], tier="0", start=date(2000, 1, 1), now=run_clock)
    plan = [entry for entry in full_plan if entry.tf is not Timeframe.D1]
    calls = []

    class WindowLimitedYahoo(FakeProvider):
        def fetch_ohlcv(self, symbol, tf, lower, cursor):
            hard_lookback = {Timeframe.H1: 730, Timeframe.M5: 60, Timeframe.M1: 30}
            provider_clock = run_clock + timedelta(minutes=5)
            if lower < provider_clock - timedelta(days=hard_lookback[tf]):
                raise PermanentProviderError(f"{tf} beyond provider lookback")
            if tf is Timeframe.M1 and cursor - lower > timedelta(days=7):
                raise PermanentProviderError("1m request exceeds seven calendar days")
            return super().fetch_ohlcv(symbol, tf, lower, cursor)

    provider = WindowLimitedYahoo(yahoo.YahooProvider, nvda.asset_class, calls)
    outcome = acquire(
        tmp_path,
        plan,
        {"yahoo": provider},
        RequestMeter(None),
        config=CONFIG,
        clock=lambda: run_clock,
        sleep=lambda _: None,
    )
    assert outcome["status"] == "complete"
    days_by_tf = {Timeframe.H1: 700, Timeframe.M5: 55, Timeframe.M1: 25}
    assert {entry.tf for entry in plan} == days_by_tf.keys()
    for entry in plan:
        days = days_by_tf[entry.tf]
        assert entry.start == run_clock - timedelta(days=days)
        windows = [(lower, upper) for _, _, tf, lower, upper in calls if tf == entry.tf]
        assert min(lower for lower, _ in windows) == entry.start
        assert len(windows) == entry.estimates["requests"]
        assert entry.estimates["rows"] == acquisition.expected_count(nvda, entry.tf, entry.start, run_clock)
    assert next(p for p in plan if p.tf is Timeframe.M1).estimates["requests"] == 4


def test_yahoo_resume_clamps_legacy_manifest_to_fresh_run_clock(tmp_path):
    plan = SeriesPlan(STOCK, Timeframe.H1, NOW - timedelta(days=730), NOW, timedelta(days=365))
    calls = []
    providers = fake_providers(calls)
    assert run_fake(tmp_path, [plan], providers, maximum=1)["status"] == "request_stop"
    manifest = read_manifest(tmp_path)
    manifest["series"][plan.key]["plan_start"] = plan.start.isoformat()
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))

    calls.clear()
    fresh_clock = NOW + timedelta(days=40)
    newer = SeriesPlan(STOCK, Timeframe.H1, fresh_clock - timedelta(days=700), fresh_clock, plan.span)
    result = acquire(
        tmp_path,
        [newer],
        providers,
        RequestMeter(None),
        config=CONFIG,
        resume=True,
        clock=lambda: fresh_clock,
        sleep=lambda _: None,
    )
    assert result["status"] == "complete"
    assert len(calls) == 1
    assert calls[0][-2:] == (fresh_clock - timedelta(days=700), NOW - timedelta(days=365))


def test_series_failures_are_partial_and_resume_only_retries_failed_series(tmp_path, monkeypatch):
    plans = [
        SeriesPlan(
            STOCK.model_copy(update={"symbol": symbol}),
            Timeframe.D1,
            utc(2024, 1, 3),
            utc(2024, 1, 5),
            timedelta(days=1),
        )
        for symbol in ("BAD", "EMPTY", "GOOD")
    ]
    calls = []
    provider = fake_providers(calls)["yahoo"]
    fetch = provider.fetch_ohlcv

    def miss(symbol, tf, lower, cursor):
        if symbol == "BAD" and cursor == utc(2024, 1, 4):
            calls.append(("yahoo", symbol, tf, lower, cursor))
            raise PermanentProviderError("delisted or missing price history")
        if symbol == "EMPTY":
            calls.append(("yahoo", symbol, tf, lower, cursor))
            return frames_empty()
        return fetch(symbol, tf, lower, cursor)

    monkeypatch.setattr(provider, "fetch_ohlcv", miss)
    first = run_fake(tmp_path, plans, {"yahoo": provider})
    assert first["status"] == "partial"
    assert {error["series"] for error in first["errors"]} == {plans[0].key, plans[1].key}
    assert [call[1] for call in calls] == ["BAD", "BAD", "EMPTY", "EMPTY", "GOOD", "GOOD"]
    records = read_manifest(tmp_path)["series"]
    assert records[plans[0].key]["status"] == records[plans[1].key]["status"] == "failed"
    assert records[plans[0].key]["rows"] == 1
    assert records[plans[0].key]["cursor"] == utc(2024, 1, 4).isoformat()
    assert records[plans[2].key]["status"] == "complete"

    calls.clear()
    monkeypatch.setattr(provider, "fetch_ohlcv", fetch)
    second = run_fake(tmp_path, plans, {"yahoo": provider}, resume=True)
    assert second["status"] == "complete" and second["errors"] == []
    assert [call[1] for call in calls] == ["BAD", "EMPTY", "EMPTY"]
    finished = read_manifest(tmp_path)["series"]
    assert finished[plans[2].key] == records[plans[2].key]
    assert all(row["status"] == "complete" and row["rows"] == 2 for row in finished.values())


def test_repeated_coinbase_429_stops_before_next_series(tmp_path):
    calls = []

    def transport(url, headers):
        calls.append(url)
        return 429, None

    provider = coinbase.CoinbaseProvider(transport=transport, clock=lambda: NOW, sleep=lambda _: None)
    first = SeriesPlan(COIN, Timeframe.M5, NOW - STEP, NOW, STEP)
    other = SeriesPlan(COIN.model_copy(update={"symbol": "ETH/USD"}), Timeframe.M5, NOW - STEP, NOW, STEP)
    outcome = run_fake(tmp_path, [first, other], {"coinbase": provider})
    assert outcome["status"] == "rate_limit_stop"
    assert len(calls) == outcome["requests"] == 3
    assert all("/BTC-USD/" in url for url in calls)
    assert outcome["errors"][0]["series"] == first.key
    current = read_manifest(tmp_path)["series"]
    assert current[first.key]["errors"][-1]["status"] == "rate_limit_stop"
    assert other.key not in current


def test_internal_calendar_failure_is_recorded_and_stops(tmp_path, monkeypatch):
    plan = SeriesPlan(STOCK, Timeframe.D1, utc(2024, 1, 3), utc(2024, 1, 5), timedelta(days=1))
    other = SeriesPlan(
        STOCK.model_copy(update={"symbol": "SECOND"}),
        plan.tf,
        plan.start,
        plan.end,
        plan.span,
    )
    calls = []

    def broken_calendar(*args, **kwargs):
        raise ValueError("broken calendar fixture")

    monkeypatch.setattr(acquisition, "expected_count", broken_calendar)
    result = run_fake(tmp_path, [plan, other], fake_providers(calls))
    assert result["status"] == "error"
    assert result["errors"][0]["series"] == plan.key
    assert "broken calendar" in read_manifest(tmp_path)["series"][plan.key]["errors"][-1]["detail"]
    assert calls and all(call[1] == STOCK.symbol for call in calls)


def test_yfinance_rate_limit_stops_acquisition_after_retries(tmp_path):
    from yfinance.exceptions import YFRateLimitError

    calls = []

    class ThrottledTicker:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, **kwargs):
            calls.append(self.symbol)
            raise YFRateLimitError()

    provider = yahoo.YahooProvider(ticker_factory=ThrottledTicker, clock=lambda: NOW)
    plan = [
        SeriesPlan(
            STOCK.model_copy(update={"symbol": symbol}),
            Timeframe.D1,
            utc(2024, 1, 3),
            utc(2024, 1, 5),
            timedelta(days=2),
        )
        for symbol in ("THROTTLED", "UNATTEMPTED")
    ]
    outcome = run_fake(tmp_path, plan, {"yahoo": provider})
    assert outcome["status"] == "rate_limit_stop"
    assert calls == ["THROTTLED"] * CONFIG.max_attempts
    assert outcome["errors"][0]["series"] == plan[0].key
    assert "Yahoo rate limit" in outcome["reason"]


def test_provider_validation_error_is_series_local(tmp_path, monkeypatch):
    plan = SeriesPlan(STOCK, Timeframe.D1, utc(2024, 1, 3), utc(2024, 1, 5), timedelta(days=2))
    other = SeriesPlan(
        STOCK.model_copy(update={"symbol": "SECOND"}),
        plan.tf,
        plan.start,
        plan.end,
        plan.span,
    )
    calls = []
    provider = fake_providers(calls)["yahoo"]
    fetch = provider.fetch_ohlcv

    def corrupt(symbol, tf, lower, cursor):
        bars = fetch(symbol, tf, lower, cursor)
        if symbol == STOCK.symbol:
            bars.loc[0, "low"] = -1
        return bars

    monkeypatch.setattr(provider, "fetch_ohlcv", corrupt)
    result = run_fake(tmp_path, [plan, other], {"yahoo": provider})
    assert result["status"] == "partial"
    assert [error["series"] for error in result["errors"]] == [plan.key]
    assert "bad_rows" in result["errors"][0]["detail"]
    records = read_manifest(tmp_path)["series"]
    assert records[plan.key]["validation"]["errors"] == {"bad_rows": 1}
    assert records[other.key]["status"] == "complete"


def test_parallel_coinbase_request_cap_does_not_persist_a_failed_window(tmp_path):
    from urllib.parse import parse_qs, urlsplit

    calls = []

    def transport(url, headers):
        calls.append(url)
        left = datetime.fromisoformat(parse_qs(urlsplit(url).query)["start"][0])
        return 200, [[int(left.timestamp()), 99, 101, 100, 100, 1]]

    provider = coinbase.CoinbaseProvider(transport=transport, clock=lambda: NOW, sleep=lambda _: None)
    plan = SeriesPlan(COIN, Timeframe.M5, NOW - 1200 * STEP, NOW, 1200 * STEP)
    try:
        result = run_fake(tmp_path, [plan], {"coinbase": provider}, maximum=2)
    finally:
        provider.close()
    assert result["status"] == "request_stop" and result["requests"] == len(calls) == 2
    record = read_manifest(tmp_path)["series"][plan.key]
    assert record["cursor"] == NOW.isoformat() and record["segments"] == record["rows"] == 0
    assert not MarketStore(tmp_path, read_only=True).path("coinbase", COIN.symbol, Timeframe.M5).exists()


def test_coinbase_acquisition_prefetches_with_original_segment_checkpoint_bounds(tmp_path):
    from threading import Barrier
    from urllib.parse import parse_qs, urlsplit

    admitted = Barrier(4)
    calls = []

    def transport(url, headers):
        left = datetime.fromisoformat(parse_qs(urlsplit(url).query)["start"][0])
        calls.append(left)
        admitted.wait(timeout=2)
        return 200, [[int(left.timestamp()), 99, 101, 100, 100, 1]]

    provider = coinbase.CoinbaseProvider(transport=transport, clock=lambda: NOW, sleep=lambda _: None)
    plan = SeriesPlan(COIN, Timeframe.M5, NOW - 1200 * STEP, NOW, 300 * STEP)
    try:
        result = run_fake(tmp_path, [plan], {"coinbase": provider}, maximum=4)
    finally:
        provider.close()
    assert result["status"] == "complete" and result["requests"] == len(calls) == 4
    record = read_manifest(tmp_path)["series"][plan.key]
    assert record["cursor"] == plan.start.isoformat() and record["segments"] == record["rows"] == 4
