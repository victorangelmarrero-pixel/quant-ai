import base64
import json
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from quant_ai.phase7 import robinhood
from quant_ai.phase7.quotes import BidAsk, CoinbaseQuotes, collect, event_quotes, summary
from quant_ai.phase7.robinhood import BEST, ESTIMATED, PAIRS, QuoteError, RateLimit, Robinhood

NOW = datetime(2025, 6, 1, tzinfo=UTC)
SYMBOLS = ("BTC/USD", "ETH/USD")


@pytest.fixture
def credentials(monkeypatch):
    pytest.importorskip("cryptography")
    seed = bytes(range(32))
    monkeypatch.setenv("api_key", "sentinel-key-never-emit")
    monkeypatch.setenv("private_key", base64.b64encode(seed).decode())
    return seed, os.environ.__getitem__


def test_keychain_argv_and_redacted_failure(monkeypatch):
    def run(args, **kwargs):
        assert args == [
            "security",
            "find-generic-password",
            "-s",
            "QuantAI-Robinhood",
            "-a",
            "api_key",
            "-w",
        ]
        assert kwargs.get("shell", False) is False
        raise subprocess.CalledProcessError(1, args, stderr="sentinel-private")

    monkeypatch.setattr(robinhood.subprocess, "run", run)
    with pytest.raises(QuoteError, match="Keychain credential unavailable") as failure:
        robinhood._keychain("api_key")
    assert failure.value.__context__ is None


def test_signature_allowlist_and_secret_free_collector(tmp_path, credentials, capsys, caplog):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    seed, credential = credentials
    signatures = []
    targets = []

    def transport(target, headers):
        targets.append(target)
        signature = headers["x-signature"]
        signatures.append(signature)
        assert headers["x-timestamp"] == str(int(NOW.timestamp()))
        assert headers["x-api-key"] == credential("api_key")
        message = headers["x-api-key"] + headers["x-timestamp"] + target + "GET"
        Ed25519PrivateKey.from_private_bytes(seed).public_key().verify(
            base64.b64decode(signature), message.encode()
        )
        if target.startswith(ESTIMATED):
            rows = [{"symbol": "BTC-USD", "price": "100", "quantity": "1"}]
        elif target.startswith(PAIRS):
            rows = [{"symbol": "BTC-USD", "min_order_size": "0.1", "max_order_size": "2"}]
        else:
            rows = [
                {
                    "symbol": symbol.replace("/", "-"),
                    "bid_inclusive_of_sell_spread": "99",
                    "ask_inclusive_of_buy_spread": "101",
                    "unexpected": [credential("api_key"), credential("private_key"), signature],
                }
                for symbol in SYMBOLS
            ]
        return 200, json.dumps({"results": rows}).encode()

    client = Robinhood(credential=credential, transport=transport, clock=NOW.timestamp, rate=RateLimit())
    for method, path in (
        ("POST", BEST),
        ("HEAD", BEST),
        ("get", BEST),
        ("GET", BEST + "../orders/"),
        ("GET", "/api/v1/crypto/trading/accounts/"),
        ("GET", "/api/v1/crypto/trading/holdings/"),
        ("GET", "/api/v1/crypto/trading/orders/"),
        ("GET", "https://elsewhere.test" + BEST),
    ):
        with pytest.raises(QuoteError, match="route refused"):
            client._request(method, path, [], lambda rows: rows)
    assert not targets

    assert client.estimated_price("BTC/USD", "bid", 1)[0]["price"] == 100
    assert client.trading_pairs(("BTC/USD",))[0]["min_order_size"] == 0.1
    rows = collect(
        client,
        SYMBOLS,
        tmp_path,
        lambda symbol: (BidAsk(98.9, 99.1), NOW + timedelta(seconds=2 if symbol == "BTC/USD" else 11)),
        clock=lambda: NOW,
    )
    assert targets[-1] == BEST + "?symbol=BTC-USD&symbol=ETH-USD"
    assert rows[0]["spread_bps"] == pytest.approx(200)
    assert rows[0]["coinbase_quote"]["mid_difference_bps"] == pytest.approx((100 / 99 - 1) * 10_000)
    assert rows[0]["coinbase_quote"]["age_seconds"] == 2
    assert rows[0]["coinbase_quote"]["stale"] is False
    assert rows[1]["coinbase_quote"]["stale"] is True
    assert rows[1]["coinbase_quote"]["mid_difference_bps"] is None
    observed = summary(tmp_path, SYMBOLS, NOW + timedelta(seconds=61))
    assert len(observed) == 2 and observed[0]["stale"] is True
    captured = capsys.readouterr()
    artifacts = [repr(client), repr(rows), caplog.text, captured.out, captured.err]
    artifacts += [path.read_text() for path in tmp_path.iterdir()]
    for secret in (credential("api_key"), credential("private_key"), *signatures):
        assert all(secret not in artifact for artifact in artifacts)


@pytest.mark.parametrize("status", [200, 401, 403, 429, 302, 503, None])
def test_errors_are_bounded_and_transport_failures_redacted(credentials, status, caplog):
    _, credential = credentials
    captured = []

    def transport(_, headers):
        captured.append(headers["x-signature"])
        message = " ".join([credential("private_key"), *headers.values()])
        if status is None:
            raise OSError(message)
        return status, message.encode()

    client = Robinhood(
        credential=credential,
        transport=transport,
        clock=NOW.timestamp,
        rate=RateLimit(),
        sleep=lambda _: None,
    )
    with pytest.raises(QuoteError) as failure:
        client.best_bid_ask(SYMBOLS)
    attempts = 2 if status in {401, 503, None} else 1
    assert len(captured) == attempts
    if status == 403:
        with pytest.raises(QuoteError, match="access stopped"):
            client.best_bid_ask(SYMBOLS)
    elif status in {401, 429}:
        with pytest.raises(QuoteError, match="cooldown active"):
            client.best_bid_ask(SYMBOLS)
    assert len(captured) == attempts
    assert failure.value.__context__ is None
    traceback = failure.value.__traceback__
    frames = []
    while traceback:
        if traceback.tb_frame.f_globals.get("__name__") == robinhood.__name__:
            frames.append(repr(traceback.tb_frame.f_locals))
        traceback = traceback.tb_next
    for secret in (credential("api_key"), credential("private_key"), *captured):
        assert all(
            secret not in text for text in (str(failure.value), repr(failure.value), caplog.text, *frames)
        )


def test_maximum_30_attempts_in_a_rolling_minute():
    elapsed = 0.0

    def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds

    limiter = RateLimit(clock=lambda: elapsed, sleep=sleep)
    for _ in range(30):
        limiter.acquire()
    assert elapsed == 0
    limiter.acquire()
    assert elapsed == 60


def test_selection_uses_receipt_time_and_inclusive_age_across_midnight(tmp_path):
    class Fake:
        def best_bid_ask(self, _):
            return {"BTC/USD": BidAsk(99.9, 100.1)}

    older = NOW - timedelta(seconds=60)
    for stamp in (older, NOW + timedelta(microseconds=1)):
        collect(Fake(), SYMBOLS[:1], tmp_path, lambda *_: None, clock=lambda stamp=stamp: stamp)
    stale, exact, future = NOW - timedelta(seconds=61), NOW, NOW + timedelta(microseconds=1)
    rows = event_quotes(tmp_path, SYMBOLS, (stale, exact, future))
    assert rows[stale.isoformat()] == {}
    assert rows[exact.isoformat()]["BTC/USD"]["received_at"] == older.isoformat()
    assert rows[future.isoformat()]["BTC/USD"]["received_at"] == future.isoformat()
    assert event_quotes(tmp_path, SYMBOLS, (NOW + timedelta(seconds=61),)) == {
        (NOW + timedelta(seconds=61)).isoformat(): {}
    }


def test_coinbase_comparison_uses_public_ticker_and_local_receipt(tmp_path):
    def transport(url, headers):
        assert url == "https://api.exchange.coinbase.com/products/BTC-USD/ticker"
        assert set(headers) == {"User-Agent"}
        return 200, {"bid": "99", "ask": "101", "time": "2021-01-01T00:00:00Z"}

    assert CoinbaseQuotes(transport=transport, clock=lambda: NOW)("BTC/USD") == (BidAsk(99, 101), NOW)

    class Fake:
        def best_bid_ask(self, _):
            return {"BTC/USD": BidAsk(99, 101)}

    unavailable = CoinbaseQuotes(transport=lambda *_: (503, None))
    (row,) = collect(Fake(), ("BTC/USD",), tmp_path, unavailable, clock=lambda: NOW)
    assert row["coinbase_quote"] is None
    assert len(summary(tmp_path, SYMBOLS, NOW)) == 1


def test_repository_has_no_credential_shaped_material():
    repo = Path(__file__).resolve().parents[1]
    patterns = re.compile(
        rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
        rb"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
        rb"|\b(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|rh[-_]api[-_])[a-zA-Z0-9_-]{20,}"
        rb"|(?im:^[ \t]*[\"']?(?:[\w.-]*api[_-]?key|[\w.-]*private[_-]?key|[\w.-]*api[_-]?secret|"
        rb"[\w.-]*access[_-]?token)[\"']?[ \t]*[=:][ \t]*[\"']?[a-zA-Z0-9_+/=-]{24,})"
    )
    key_files = re.compile(rb"(?:^|/)(?:\.env(?:\.(?!example$)[^/]+)?|[^/]+\.(?:pem|p12|pfx|key))$")
    candidates = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=repo
    ).split(b"\0")
    tree = subprocess.check_output(["git", "ls-tree", "-r", "-z", "HEAD"], cwd=repo).split(b"\0")
    index = subprocess.check_output(["git", "ls-files", "-s", "-z"], cwd=repo).split(b"\0")
    blobs = {}
    for entry in filter(None, tree + index):
        meta, name = entry.split(b"\t", 1)
        fields = meta.split()
        if fields[0] not in {b"160000", b"120000"}:
            oid = fields[2] if fields[1] == b"blob" else fields[1]
            blobs[oid] = name
    requested = b"".join(oid + b"\n" for oid in blobs)
    objects = subprocess.run(
        ["git", "cat-file", "--batch"], input=requested, cwd=repo, capture_output=True, check=True
    ).stdout
    cursor = 0
    for oid in blobs:
        newline = objects.index(b"\n", cursor)
        size = int(objects[cursor:newline].split()[-1])
        content = objects[newline + 1 : newline + 1 + size]
        cursor = newline + size + 2
        if key_files.search(blobs[oid]) or patterns.search(content):
            pytest.fail("Credential-shaped material in committed or staged content", pytrace=False)
    for name in set(filter(None, candidates)):
        path = repo / os.fsdecode(name)
        if (
            not path.is_symlink()
            and path.is_file()
            and (key_files.search(name) or patterns.search(path.read_bytes()))
        ):
            pytest.fail("Credential-shaped material in proposed files", pytrace=False)


def test_quotes_once_prints_only_symbol_bid_and_ask(tmp_path, monkeypatch, capsys):
    import sys

    from quant_ai.phase7 import __main__ as cli

    class Fake:
        def best_bid_ask(self, symbols):
            return {symbol: BidAsk(99.0, 101.0) for symbol in symbols}

    monkeypatch.setattr(cli, "Robinhood", lambda **_: Fake())
    monkeypatch.setattr(cli, "QUOTE_DIR", tmp_path)

    class NoComparison:
        def __call__(self, _):
            return None

        def close(self):
            pass

    monkeypatch.setattr(cli, "CoinbaseQuotes", NoComparison)
    monkeypatch.setattr(sys, "argv", ["phase7", "quotes", "--once"])
    cli.main()
    captured = capsys.readouterr()
    assert captured.out.splitlines() == ["BTC/USD 99.0 101.0", "ETH/USD 99.0 101.0"]
    assert captured.err == ""
    assert len(list(tmp_path.glob("robinhood-*.jsonl"))) == 1


def test_401_retries_with_fresh_signature_and_resets_cooldown(credentials):
    _, credential = credentials
    elapsed = 0
    attempts = []
    statuses = iter((401, 401, 429, 429, 429, 429, 401, 200, 429))

    def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds

    def transport(_, headers):
        attempts.append((headers["x-timestamp"], headers["x-signature"]))
        return next(statuses), b'{"results": []}'

    rate = RateLimit(clock=lambda: elapsed, sleep=sleep)
    client = Robinhood(
        credential=credential,
        transport=transport,
        clock=lambda: NOW.timestamp() + elapsed,
        monotonic=lambda: elapsed,
        rate=rate,
        sleep=sleep,
    )

    def request():
        return client._request("GET", BEST, [], list)

    for delay in (60, 300, 900, 3600, 3600):
        with pytest.raises(QuoteError, match=f"cooldown for {delay} seconds"):
            request()
        before = len(attempts)
        sleep(delay - 1)
        with pytest.raises(QuoteError, match="cooldown active"):
            request()
        assert len(attempts) == before
        sleep(1)

    assert request() == []
    with pytest.raises(QuoteError, match="cooldown for 60 seconds"):
        request()
    for first, retry in ((attempts[0], attempts[1]), (attempts[6], attempts[7])):
        assert int(retry[0]) - int(first[0]) == 1
        assert retry[1] != first[1]
    assert len(rate._attempts) == len(attempts) == 9
