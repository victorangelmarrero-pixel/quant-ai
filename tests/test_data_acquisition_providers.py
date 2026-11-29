"""Public candles and opt-in IEX tests with injected transport only."""

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from quant_ai.config import DataConfig, load_settings
from quant_ai.data.models import BAR_COLUMNS, AssetClass, DataClass, Timeframe
from quant_ai.data.providers.alpaca import AlpacaProvider
from quant_ai.data.providers.base import PermanentProviderError, TransientProviderError
from quant_ai.data.providers.coinbase import CoinbaseProvider, canonical_symbol, product_id
from quant_ai.data.validation import validate_ohlcv

START = datetime(2024, 1, 2, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


def _candle(i, close=102):
    return [int((START + i * MINUTE).timestamp()), 98, 105, 100, close, 12]


@pytest.fixture
def coinbase_pages():
    return [
        [_candle(299), _candle(2), _candle(0), _candle(-1)],
        [_candle(303), _candle(302), _candle(300), _candle(299, close=104)],
    ]


def test_coinbase_public_mapping_order_windows_dedupe_and_incomplete(coinbase_pages):
    calls = []

    def fake(url, headers):
        calls.append((urlsplit(url), headers))
        return 200, coinbase_pages[len(calls) - 1]

    now = START + 303 * MINUTE + timedelta(seconds=5)
    provider = CoinbaseProvider(transport=fake, workers=1, clock=lambda: now, sleep=lambda _: None)
    data = provider.fetch_ohlcv("BTC/USD", Timeframe.M1, START, START + 304 * MINUTE)
    assert provider.id == "coinbase" and provider.caps.live_class is DataClass.REALTIME
    assert product_id("btc/usd") == "BTC-USD"
    assert canonical_symbol("BTC-USD") == "BTC/USD"
    assert {tf.seconds for tf in provider.caps.timeframes} == {60, 300, 900, 3600, 21600, 86400}
    assert data.columns.tolist() == BAR_COLUMNS
    assert data.ts.tolist() == [START + i * MINUTE for i in (0, 2, 299, 300, 302)]
    assert data[["open", "high", "low", "close", "volume"]].iloc[0].tolist() == [100, 105, 98, 102, 12]
    assert data.loc[2, "close"] == 102
    assert data[["dividend", "split_ratio"]].isna().all().all()
    assert "missing_bars" in validate_ohlcv(data, AssetClass.CRYPTO, Timeframe.M1, now).codes()
    assert len(calls) == 2
    for (url, headers), (left, right) in zip(calls, ((0, 300), (300, 304)), strict=True):
        assert (url.scheme, url.netloc, url.path) == (
            "https",
            "api.exchange.coinbase.com",
            "/products/BTC-USD/candles",
        )
        assert set(headers) == {"User-Agent"} and "historical market data" in headers["User-Agent"]
        parameters = parse_qs(url.query)
        assert parameters["granularity"] == ["60"]
        assert datetime.fromisoformat(parameters["start"][0]) == START + left * MINUTE
        assert datetime.fromisoformat(parameters["end"][0]) == (
            START + right * MINUTE - timedelta(microseconds=1)
        )
    with pytest.raises(PermanentProviderError, match="does not support 4h"):
        provider.fetch_ohlcv("BTC/USD", Timeframe.H4, START, now)
    assert len(calls) == 2


def test_coinbase_rate_limit_retry_backoff_and_exhaustion():
    replies = iter(
        [(429, None), (503, None), (200, [_candle(0)]), (200, []), (500, None), (500, None), (500, None)]
    )
    waits = []
    calls = []
    seconds = [0.0]

    def sleep(delay):
        waits.append(delay)
        seconds[0] += delay

    def fake(url, _headers):
        calls.append(url)
        return next(replies)

    provider = CoinbaseProvider(
        transport=fake,
        clock=lambda: START + 24 * MINUTE,
        requests_per_second=4,
        sleep=sleep,
        monotonic=lambda: seconds[0],
    )
    assert len(provider.fetch_ohlcv("BTC-USD", Timeframe.M1, START, START + MINUTE)) == 1
    empty = provider.fetch_ohlcv("BTC-USD", Timeframe.M1, START + MINUTE, START + 2 * MINUTE)
    assert empty.empty and empty.columns.tolist() == BAR_COLUMNS
    assert waits == [1, 2, 0.25]
    assert calls[0] == calls[1] == calls[2] and calls[3] != calls[2]
    with pytest.raises(TransientProviderError, match="500"):
        provider.fetch_ohlcv("BTC/USD", Timeframe.M1, START + 2 * MINUTE, START + 3 * MINUTE)
    assert calls[4] == calls[5] == calls[6]


@pytest.fixture
def alpaca_credentials(monkeypatch):
    monkeypatch.setenv("ALPACA_DATA_KEY_ID", "fixture-data-key")
    monkeypatch.setenv("ALPACA_DATA_SECRET", "fixture-data-secret")


def test_alpaca_is_disabled_by_default_and_requires_both_flags_and_env(monkeypatch, alpaca_credentials):
    assert not DataConfig().alpaca_data_enabled
    assert not load_settings({}).data.alpaca_data_enabled
    assert load_settings({"QUANT_AI_ALPACA_DATA_ENABLED": "1"}).data.alpaca_data_enabled
    for enabled, allowed in ((False, False), (True, False), (False, True)):
        with pytest.raises(PermanentProviderError, match="--allow-alpaca"):
            AlpacaProvider(enabled=enabled, allowed=allowed)
    monkeypatch.delenv("ALPACA_DATA_SECRET")
    with pytest.raises(PermanentProviderError, match="environment variables") as error:
        AlpacaProvider(enabled=True, allowed=True)
    assert "fixture-data-key" not in str(error.value)


def test_alpaca_iex_market_data_only_and_credentials_stay_in_memory(monkeypatch, alpaca_credentials):
    calls = []
    first = START.replace(hour=14, minute=30)

    def fake(url, headers):
        calls.append((urlsplit(url), headers))
        page = len(calls)
        bars = [
            {"t": (first + (page - 1) * MINUTE).isoformat(), "o": 101, "h": 103, "l": 99, "c": 102, "v": 8},
            {"t": START.isoformat(), "o": 101, "h": 103, "l": 99, "c": 102, "v": 100},
        ]
        return 200, {"bars": bars, "next_page_token": "next-test" if page == 1 else None}

    provider = AlpacaProvider(
        enabled=True,
        allowed=True,
        transport=fake,
        clock=lambda: first + timedelta(hours=2),
        sleep=lambda _: None,
    )
    assert not any("fixture-data-" in str(value) for value in vars(provider).values())
    result = provider.fetch_ohlcv("SPY", Timeframe.M1, START, first + 2 * MINUTE)
    assert result.ts.tolist() == [first, first + MINUTE]
    assert result.volume.tolist() == [8, 8]
    assert result.dividend.isna().all()
    for url, headers in calls:
        assert (url.scheme, url.netloc, url.path) == ("https", "data.alpaca.markets", "/v2/stocks/SPY/bars")
        assert "fixture-data-" not in url.geturl()
        assert headers["APCA-API-KEY-ID"] == "fixture-data-key"
        assert headers["APCA-API-SECRET-KEY"] == "fixture-data-secret"
        query = parse_qs(url.query)
        assert query["feed"] == ["iex"] and query["adjustment"] == ["raw"]
    assert parse_qs(calls[1][0].query)["page_token"] == ["next-test"]
    monkeypatch.delenv("ALPACA_DATA_KEY_ID")
    with pytest.raises(PermanentProviderError, match="environment variables"):
        provider.fetch_ohlcv("SPY", Timeframe.M1, START, first + 2 * MINUTE)
    assert len(calls) == 2


def test_offline_import_boundaries_and_alpaca_endpoint():
    root = Path(__file__).parents[1] / "src" / "quant_ai"
    forbidden = {"broker", "brokers", "trading", "robinhood"}
    for area in ("risk", "portfolio", "backtest", "data"):
        for module in (root / area).rglob("*.py"):
            tree = ast.parse(module.read_text())
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = {alias.name for alias in node.names}
                    if isinstance(node, ast.ImportFrom):
                        names.add(node.module or "")
                    assert not forbidden.intersection(part for name in names for part in name.split(".")), (
                        module
                    )
    alpaca = (root / "data/providers/alpaca.py").read_text().lower()
    for prohibited in ("paper-api.", "api.alpaca.markets", "/orders", "submit_order", "/account"):
        assert prohibited not in alpaca
    assert "https://data.alpaca.markets/v2/stocks" in alpaca


def _page_offset(url):
    start = parse_qs(urlsplit(url).query)["start"][0]
    return int((datetime.fromisoformat(start) - START) / MINUTE)


def test_parallel_coinbase_pages_match_sequential_bytes_in_shuffled_completion_order():
    from threading import Event

    second_done = Event()
    completion = []
    pages = {
        0: [_candle(299), _candle(0)],
        300: [_candle(302), _candle(300), _candle(299, close=104)],
    }

    def shuffled(url, headers):
        offset = _page_offset(url)
        if offset == 0:
            assert second_done.wait(2), "the second page must complete while the first is in flight"
        completion.append(offset)
        if offset == 300:
            second_done.set()
        return 200, pages[offset]

    options = dict(clock=lambda: START + 305 * MINUTE, sleep=lambda _: None)
    parallel = CoinbaseProvider(transport=shuffled, **options)
    sequential = CoinbaseProvider(
        transport=lambda url, _: (200, pages[_page_offset(url)]), workers=1, **options
    )
    try:
        args = ("BTC/USD", Timeframe.M1, START, START + 304 * MINUTE)
        actual, expected = parallel.fetch_ohlcv(*args), sequential.fetch_ohlcv(*args)
        assert completion == [300, 0]
        assert actual.to_csv(index=False).encode() == expected.to_csv(index=False).encode()
        assert actual.dtypes.equals(expected.dtypes)
    finally:
        parallel.close()
        sequential.close()


def test_parallel_coinbase_rate_cap_uses_one_shared_fake_clock():
    from threading import Barrier, get_ident

    slots = [0.0]
    admissions = []
    first_workers = Barrier(4)

    def sleep(seconds):
        slots[0] += seconds

    def meter():
        admissions.append((slots[0], get_ident()))

    def fake(url, headers):
        if _page_offset(url) < 1200:
            first_workers.wait(timeout=2)
        return 200, []

    provider = CoinbaseProvider(
        transport=fake,
        clock=lambda: START + 2400 * MINUTE,
        sleep=sleep,
        monotonic=lambda: slots[0],
        before_request=meter,
    )
    try:
        assert provider.fetch_ohlcv("BTC/USD", Timeframe.M1, START, START + 2400 * MINUTE).empty
    finally:
        provider.close()
    assert len(admissions) == 8 and len({thread for _, thread in admissions[:4]}) == 4
    assert [slot for slot, _ in admissions] == pytest.approx([i * 0.2 for i in range(8)])
    with pytest.raises(ValueError, match="rate"):
        CoinbaseProvider(requests_per_second=8.01)


def test_parallel_coinbase_429_cancels_waiting_pages():
    from quant_ai.data.providers.base import RateLimitError

    calls = []

    def fake(url, headers):
        calls.append(url)
        return 429, None

    provider = CoinbaseProvider(transport=fake, clock=lambda: START + 2400 * MINUTE)
    try:
        with pytest.raises(RateLimitError, match="429"):
            provider.fetch_ohlcv("BTC/USD", Timeframe.M1, START, START + 2400 * MINUTE)
    finally:
        provider.close()
    assert len(calls) == 1


class FakeHTTPS:
    def __init__(self, wire):
        from io import BytesIO

        self.reader = BytesIO(wire)
        self.requests = []
        self.closed = False

    def makefile(self, mode):
        assert mode == "rb"
        return self.reader

    def sendall(self, request):
        self.requests.append(request)

    def close(self):
        self.closed = True


def test_keepalive_reuses_tls_and_reconnects_after_stale_connection():
    from quant_ai.data.providers.http import KeepAliveJSONTransport

    fixed = b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\n[1]"
    chunked = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\n[2]\r\n0\r\nX-Fixture: done\r\n\r\n"
    first, second = FakeHTTPS(fixed + chunked), FakeHTTPS(fixed)
    handshakes = []

    def connect(address, timeout):
        handshakes.append((address, timeout))
        return (first, second)[len(handshakes) - 1]

    transport = KeepAliveJSONTransport("api.exchange.coinbase.com", connect=connect)
    url = "https://api.exchange.coinbase.com/products/BTC-USD/candles"
    assert transport(url, {}) == (200, [1])
    assert transport(url, {}) == (200, [2])
    assert len(handshakes) == 1 and len(first.requests) == 2
    assert b"Connection: keep-alive\r\n" in first.requests[0]
    with pytest.raises(TransientProviderError, match="transport failed"):
        transport(url, {})
    assert first.closed and first.reader.closed
    assert transport(url, {}) == (200, [1])
    assert handshakes == [(("api.exchange.coinbase.com", 443), 20)] * 2
    transport.close()
    assert second.closed


def test_keepalive_refuses_redirects_and_validates_json():
    from quant_ai.data.providers.http import KeepAliveJSONTransport, get_json

    responses = iter(
        [
            FakeHTTPS(b"HTTP/1.1 302 Moved\r\nLocation: https://example.com/\r\n\r\n"),
            FakeHTTPS(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\nnope"),
        ]
    )
    calls = []

    def connect(address, timeout):
        calls.append(address)
        return next(responses)

    transport = KeepAliveJSONTransport("api.exchange.coinbase.com", connect=connect)
    url = "https://api.exchange.coinbase.com/products/BTC-USD/candles"
    with pytest.raises(PermanentProviderError, match="302"):
        get_json(transport, url, {})
    with pytest.raises(PermanentProviderError, match="not valid JSON"):
        get_json(transport, url, {})
    assert calls == [("api.exchange.coinbase.com", 443)] * 2


def test_keepalive_connections_are_per_thread_and_closed_together():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Lock

    from quant_ai.data.providers.http import KeepAliveJSONTransport

    gate = Barrier(2)
    lock = Lock()
    sockets = []
    fixed = b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\n[1]"

    def connect(address, timeout):
        sock = FakeHTTPS(fixed * 2)
        with lock:
            sockets.append(sock)
        return sock

    transport = KeepAliveJSONTransport("api.exchange.coinbase.com", connect=connect)
    url = "https://api.exchange.coinbase.com/products/BTC-USD/candles"

    def fetch_twice():
        first = transport(url, {})
        gate.wait(timeout=2)
        return first, transport(url, {})

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(fetch_twice) for _ in range(2)]
        assert [f.result() for f in futures] == [((200, [1]), (200, [1]))] * 2
    assert [len(sock.requests) for sock in sockets] == [2, 2]
    transport.close()
    assert all(sock.closed and sock.reader.closed for sock in sockets)
