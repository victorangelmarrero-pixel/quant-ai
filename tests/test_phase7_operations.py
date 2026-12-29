"""Phase 7 operations tests using temporary state and in-process network doubles."""

import json
import logging
from argparse import Namespace
from contextlib import closing
from threading import Event, current_thread
from urllib.parse import parse_qs, urlparse

import pandas as pd
import pytest

from quant_ai.data.providers.base import TransientProviderError
from quant_ai.data.providers.coinbase import CoinbaseProvider
from quant_ai.phase7 import engine, feed, operations
from quant_ai.phase7.__main__ import main
from quant_ai.phase7.journal import Journal
from quant_ai.phase7.quotes import BidAsk, CoinbaseQuotes, collect
from quant_ai.phase7.reconcile import reconcile
from quant_ai.phase7.robinhood import QuoteError
from quant_ai.risk.storage import RiskJournal, switch_event

START = engine.utc("2025-06-01T00:00:00Z")
FIRST = START + engine.HOUR


class CandleEndpoint:
    def __init__(self):
        self.revision = None
        self.revised_close = 101.5
        self.unavailable = False
        self.gap = None
        self.attempts = []

    def __call__(self, url, headers):
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        assert parsed.netloc == "api.exchange.coinbase.com"
        assert parsed.path in ("/products/BTC-USD/candles", "/products/ETH-USD/candles")
        assert query["granularity"] == ["3600"]
        assert set(headers) == {"User-Agent"}
        self.attempts.append(parsed.path)
        if self.unavailable and "ETH" in parsed.path:
            return 503, None
        start, end = map(engine.utc, (query["start"][0], query["end"][0]))
        timestamps = pd.date_range(start, end.ceil("h"), freq="h")
        return 200, [
            [
                int(stamp.timestamp()),
                98,
                102,
                99,
                self.revised_close if stamp == self.revision and "ETH" in parsed.path else 101,
                12 if stamp == self.revision and "ETH" in parsed.path else 11,
            ]
            for stamp in reversed(timestamps)
            if stamp != self.gap
        ]


class QuoteEndpoint:
    def best_bid_ask(self, symbols):
        return {symbol: BidAsk(99, 101) for symbol in symbols}


def refresh(directory, endpoint, now, *, sleep=lambda _: None):
    with closing(CoinbaseProvider(transport=endpoint, clock=lambda: now, workers=1, sleep=sleep)) as client:
        return feed.refresh(directory, now=now, provider=client)


def test_feed_cli_writes_complete_warmup_and_appends_idempotently(tmp_path, monkeypatch, capsys):
    endpoint = CandleEndpoint()
    # Forming bars must be excluded even if returned by Coinbase.
    with closing(CoinbaseProvider(transport=endpoint, clock=lambda: FIRST, workers=1)) as client:
        real_refresh = feed.refresh
        monkeypatch.setattr(feed, "refresh", lambda path: real_refresh(path, now=FIRST, provider=client))
        monkeypatch.setattr("sys.argv", ["phase7", "feed", "--feed", str(tmp_path)])
        main()
    payload = json.loads(capsys.readouterr().out)
    assert payload["closed_through"] == FIRST.isoformat()
    assert min(payload["rows"].values()) > engine.warmup_bars()
    monkeypatch.setattr(feed, "refresh", real_refresh)
    paths = sorted(tmp_path.glob("*.parquet"))
    old = [pd.read_parquet(path) for path in paths]
    assert len(old) == 2
    for frame in old:
        assert list(frame.columns) == engine.BAR_COLUMNS
        assert frame.ts.iloc[-1] == START
        assert str(frame.ts.dt.tz) == "UTC"

    next_hour = FIRST + engine.HOUR
    refresh(tmp_path, endpoint, next_hour)
    appended = [path.read_bytes() for path in paths]
    for path, prior in zip(paths, old, strict=True):
        frame = pd.read_parquet(path)
        pd.testing.assert_frame_equal(frame.iloc[:-1], prior)
        assert frame.ts.iloc[-1] == FIRST
    refresh(tmp_path, endpoint, next_hour)
    assert [path.read_bytes() for path in paths] == appended


def test_feed_audits_small_revisions_without_changing_accepted_bars(tmp_path, caplog):
    endpoint = CandleEndpoint()
    refresh(tmp_path, endpoint, FIRST)
    path = tmp_path / "ETH-USD.parquet"
    old = pd.read_parquet(path)
    endpoint.revision = START - 10 * engine.HOUR
    endpoint.revised_close = 101.01
    now = FIRST + engine.HOUR + pd.Timedelta(minutes=2)
    refresh(tmp_path, endpoint, now)
    new = pd.read_parquet(path)
    pd.testing.assert_frame_equal(new.iloc[:-1], old)
    assert new.ts.iloc[-1] == FIRST

    audit = tmp_path / "revisions.jsonl"
    row = json.loads(audit.read_text())
    assert row["ts"] == now.isoformat()
    assert (row["source"], row["symbol"], row["timeframe"]) == ("Coinbase", "ETH/USD", "1h")
    assert row["counts"] == dict.fromkeys(engine.BAR_COLUMNS[1:], 0) | {"close": 1, "volume": 1}
    assert row["max_relative_diffs"]["close"] == pytest.approx(0.01 / 101)
    assert row["max_relative_diffs"]["volume"] == pytest.approx(1 / 11)
    assert row["worst_timestamps"] == [endpoint.revision.isoformat()]
    assert [r.levelno for r in caplog.records if "tolerated revisions" in r.message] == [logging.WARNING]

    refresh(tmp_path, endpoint, now + pd.Timedelta(minutes=1))
    assert len(audit.read_text().splitlines()) == 2
    pd.testing.assert_frame_equal(pd.read_parquet(path), new)


@pytest.mark.parametrize("failure", ["revision", "gap", "missing_accepted", "network", "capacity"])
def test_feed_rejects_invalid_pair_before_replacing_either_file(tmp_path, monkeypatch, failure):
    endpoint = CandleEndpoint()
    first = refresh(tmp_path, endpoint, FIRST)
    prior = {path: path.read_bytes() for path in tmp_path.glob("*.parquet")}
    next_hour = FIRST + engine.HOUR
    delays = []
    if failure == "revision":
        endpoint.revision = START - 10 * engine.HOUR
        error = ValueError
        message = (
            rf"ETH/USD Coinbase revised previously accepted bars: close at {endpoint.revision:%Y-%m-%dT%H}"
        )
    elif failure == "gap":
        endpoint.gap = FIRST
        error, message = ValueError, "lacks full completed"
    elif failure == "missing_accepted":
        endpoint.gap = START - engine.HOUR
        error, message = ValueError, rf"BTC/USD .*: ts at {endpoint.gap:%Y-%m-%dT%H}.*missing"
    elif failure == "network":
        endpoint.unavailable = True
        error, message = TransientProviderError, "503"
    else:
        monkeypatch.setattr(feed, "MAX_ROWS", first["rows"]["BTC/USD"])
        error, message = ValueError, "capacity reached"
    with pytest.raises(error, match=message):
        refresh(tmp_path, endpoint, next_hour, sleep=delays.append)
    assert all(path.read_bytes() == data for path, data in prior.items())
    if failure == "network":
        assert endpoint.attempts.count("/products/ETH-USD/candles") == 4
        assert 1 in delays and 2 in delays


@pytest.fixture
def setup(tmp_path, monkeypatch):
    args = Namespace(
        root=tmp_path / "paper",
        feed=tmp_path / "feed",
        quote_dir=None,
        journal_dir=None,
        anchors_dir=tmp_path / "anchors",
        start=None,
        authorize_paper=False,
        skip_robinhood_probe=True,
    )
    engine.write_json(args.root / "kill_switch.json", {"state": "clear"})
    monkeypatch.setattr(engine, "variants", lambda: iter((engine.Variant("validated", None),)))
    monkeypatch.setattr(engine, "CAPITALS", (100,))
    monkeypatch.setenv("QUANT_AI_DATA_DIR", str(tmp_path))
    with RiskJournal(tmp_path).transaction():
        pass
    journal = Journal(args.root, args.journal_dir, args.anchors_dir)
    quotes = operations.quote_directory(args)
    return args, journal, quotes


def _write_quotes(directory, at):
    collect(QuoteEndpoint(), engine.SYMBOLS, directory, lambda _: None, clock=lambda: at)


@pytest.fixture
def ready(setup, monkeypatch):
    args, journal, quotes = setup
    refresh(args.feed, CandleEndpoint(), FIRST)
    engine.tick(
        args.root,
        engine.load_markets(args.feed, FIRST),
        START,
        FIRST,
        lambda: "clear",
        anchors_dir=args.anchors_dir,
    )
    journal.anchor()
    now = FIRST + pd.Timedelta(seconds=60)
    _write_quotes(quotes, FIRST)
    monkeypatch.setattr(operations, "_dashboard_reachable", lambda: False)
    monkeypatch.setattr(operations, "_utc_now", lambda: now)
    return args, journal, quotes, now


def _readiness_cli(args, monkeypatch, capsys, *, expected):
    argv = [
        "phase7",
        "readiness",
        "--root",
        str(args.root),
        "--feed",
        str(args.feed),
        "--anchors-dir",
        str(args.anchors_dir),
    ]
    if args.skip_robinhood_probe:
        argv.append("--skip-robinhood-probe")
    monkeypatch.setattr("sys.argv", argv)
    if expected:
        main()
    else:
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code == 1
    result = json.loads(capsys.readouterr().out)
    assert result["ready"] is expected
    return result["checks"]


def test_readiness_dash_is_warn_only_and_skips_get(ready, monkeypatch, capsys):
    args, _, _, _ = ready

    def no_probe(**_):
        pytest.fail("skip flag must avoid Robinhood")

    monkeypatch.setattr(operations, "Robinhood", no_probe)
    checks = _readiness_cli(args, monkeypatch, capsys, expected=True)
    assert checks["dashboard"]["status"] == "warn"
    assert checks["robinhood_get"]["status"] == "skipped"
    assert checks["quote_collector"]["details"]["age_seconds"]["BTC/USD"] == 60


def test_readiness_probes_both_symbols_and_reports_busy_journal(ready, monkeypatch):
    args, journal, _, _ = ready
    args.skip_robinhood_probe = False
    requests = []

    class Probe(QuoteEndpoint):
        def best_bid_ask(self, symbols):
            requests.append(symbols)
            return super().best_bid_ask(symbols)

    monkeypatch.setattr(operations, "Robinhood", lambda **_: Probe())
    with journal.locked(write=True):
        result = operations.readiness(args)
    assert requests == [engine.SYMBOLS]
    assert result["checks"]["robinhood_get"]["status"] == "ok"
    assert result["checks"]["journal"]["status"] == "fail"
    assert result["checks"]["reconcile"]["status"] == "fail"
    assert result["ready"] is False


@pytest.mark.parametrize(
    "failure",
    [
        "feed",
        "quote_collector",
        "robinhood_get",
        "journal",
        "reconcile",
        "kill_switches",
        "risk_db",
        "disk",
        "worker_lock",
    ],
)
def test_readiness_fails_closed(ready, tmp_path, monkeypatch, capsys, failure):
    args, journal, _, now = ready
    if failure == "worker_lock":
        with operations.worker_lock(args.root):
            checks = _readiness_cli(args, monkeypatch, capsys, expected=False)
        assert checks[failure]["status"] == "fail"
        return
    if failure == "feed":
        monkeypatch.setattr(
            operations, "_utc_now", lambda: FIRST + engine.MAX_FEED_DELAY + pd.Timedelta(seconds=1)
        )
    elif failure == "quote_collector":
        monkeypatch.setattr(operations, "_utc_now", lambda: now + pd.Timedelta(seconds=1))
    elif failure == "robinhood_get":
        args.skip_robinhood_probe = False

        class Unavailable:
            def best_bid_ask(self, _):
                raise QuoteError("Robinhood market-data request failed")

        monkeypatch.setattr(operations, "Robinhood", lambda **_: Unavailable())
    elif failure == "journal":
        with journal.path.open("ab") as stream:
            stream.write(b"torn")
    elif failure == "reconcile":
        (args.root / "portfolios/validated-100.json").unlink()
    elif failure == "kill_switches":
        with RiskJournal(tmp_path).transaction() as db:
            switch_event(db, True, "test")
    elif failure == "risk_db":
        with RiskJournal(tmp_path).transaction() as db:
            switch_event(db, False, "test")
            db.execute("UPDATE risk_switch_events SET reason = 'change'")
    elif failure == "disk":
        monkeypatch.setattr(operations, "MIN_DISK_BYTES", 2**100)
    checks = _readiness_cli(args, monkeypatch, capsys, expected=False)
    assert checks[failure]["status"] == "fail"


def test_autonomous_run_restarts_without_new_events_or_anchors(setup, monkeypatch):
    args, journal, quotes = setup
    instant = START - pd.Timedelta(minutes=5)
    monkeypatch.setattr(operations, "_utc_now", lambda: instant)
    real_refresh = feed.refresh
    monkeypatch.setattr(feed, "refresh", lambda path, *, now: real_refresh(path, now=now, provider=client))
    did_collect = Event()

    def fake_collect(directory, stop, logger):
        assert current_thread().name == "phase7-quotes"
        _write_quotes(directory, instant)
        did_collect.set()
        stop.wait()

    monkeypatch.setattr(operations, "_collect", fake_collect)

    class ClockStop:
        done = False

        def is_set(self):
            return self.done

        def wait(self, seconds):
            nonlocal instant
            assert seconds == 25
            assert did_collect.wait(timeout=5)
            if instant < FIRST:
                instant = FIRST + pd.Timedelta(seconds=40)
            else:
                self.done = True

    with closing(CoinbaseProvider(transport=CandleEndpoint(), clock=lambda: instant, workers=1)) as client:
        operations.run(args, stop=ClockStop())
        assert json.loads((args.root / "schedule.json").read_text())["start"] == START.isoformat()
        original = (journal.path.read_bytes(), journal.anchor_path.read_bytes())
        assert len(original[1].splitlines()) == 1
        assert reconcile(args.root, journal) == (1, [])
        assert operations._no_worker(args.root)

        # Simulate a crash between the durable outbox commit and a portfolio mirror write.
        (args.root / "portfolios/validated-100.json").unlink()
        operations.run(args, stop=ClockStop())
        assert (journal.path.read_bytes(), journal.anchor_path.read_bytes()) == original
        assert reconcile(args.root, journal) == (1, [])
        assert quotes.exists()


def test_runner_recovers_from_network_but_never_replays_missed_hour(setup, monkeypatch, caplog):
    args, journal, quotes = setup
    endpoint = CandleEndpoint()
    endpoint.unavailable = True
    instant = FIRST
    real_refresh = feed.refresh
    monkeypatch.setattr(feed, "refresh", lambda path, *, now: real_refresh(path, now=now, provider=client))
    runner = operations.Runner(args, START, journal, quotes, logging.getLogger("test"), clock=lambda: instant)

    with closing(
        CoinbaseProvider(transport=endpoint, clock=lambda: instant, workers=1, sleep=lambda _: None)
    ) as client:
        assert not runner.cycle()
        assert json.loads((args.root / "health.json").read_text())["phase"] == "feed"
        assert not journal.path.exists()
        endpoint.unavailable = False
        instant = FIRST + engine.MAX_FEED_DELAY + pd.Timedelta(seconds=1)
        assert not runner.cycle()
        assert "arrival window" in caplog.text
        assert not journal.path.exists()
        instant = FIRST + engine.HOUR
        assert not runner.cycle()
        assert "skipped a tick" in caplog.text
        assert not journal.path.exists()
        assert not (args.root / "state.json").exists()
        assert feed.check(args.feed, instant) == instant


def test_quote_thread_recovers_from_network_error_and_keeps_polling(tmp_path, monkeypatch, caplog):
    class Intermittent(QuoteEndpoint):
        calls = 0

        def best_bid_ask(self, symbols):
            self.calls += 1
            if self.calls == 1:
                raise QuoteError("Robinhood market-data request failed")
            return super().best_bid_ask(symbols)

    class TwoPolls:
        waits = []

        def is_set(self):
            return len(self.waits) == 2

        def wait(self, seconds):
            self.waits.append(seconds)

    quote_endpoint = Intermittent()
    stop = TwoPolls()
    monkeypatch.setattr(operations, "Robinhood", lambda **_: quote_endpoint)
    monkeypatch.setattr(
        operations, "CoinbaseQuotes", lambda: CoinbaseQuotes(transport=lambda *_: (503, None))
    )
    monkeypatch.setattr(operations.time, "monotonic", lambda: 100)
    operations._collect(tmp_path, stop, logging.getLogger("test"))
    assert stop.waits == [25, 25]
    assert "Quote poll failed" in caplog.text
    (path,) = tmp_path.glob("robinhood-*.jsonl")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [row["symbol"] for row in rows] == list(engine.SYMBOLS)
    assert all(row["coinbase_quote"] is None for row in rows)


def test_runner_rotates_operational_logs(setup, monkeypatch):
    args, _, _ = setup
    monkeypatch.setattr(operations, "_utc_now", lambda: START)

    def noisy_collector(directory, stop, logger):
        for _ in range(12):
            logger.warning("%s", "q" * 600_000)
        stop.set()

    monkeypatch.setattr(operations, "_collect", noisy_collector)
    stop = Event()
    stop.set()
    operations.run(args, stop=stop)
    paths = list((args.root / "logs").glob("phase7-worker.log*"))
    assert len(paths) == 4
    assert all(path.stat().st_size < 1_048_576 for path in paths)


def test_official_run_requires_authorization_and_explicit_future_start(setup, monkeypatch):
    args, _, _ = setup
    monkeypatch.setattr(operations, "DEFAULT_ROOT", args.root)
    monkeypatch.setattr(operations, "_utc_now", lambda: START)
    with pytest.raises(ValueError, match="requires --authorize-paper"):
        operations.run(args)
    assert not (args.root / "worker.lock").exists()
    args.authorize_paper = True
    with pytest.raises(ValueError, match="explicit future --start"):
        operations.run(args)
    assert not (args.root / "schedule.json").exists()


def test_official_authorization_cannot_be_bypassed_by_changing_directory(setup, tmp_path, monkeypatch):
    args, _, _ = setup
    args.root = operations.DEFAULT_ROOT.resolve()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="requires --authorize-paper"):
        operations.run(args)
