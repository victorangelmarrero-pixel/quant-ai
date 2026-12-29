"""Offline feed and clock coverage for the second Phase 7 paper experiment."""

import json
import logging
from argparse import Namespace
from threading import Event

import pandas as pd
import pytest
from test_phase7_journal import ControlledStrategy

from quant_ai.api import phase7 as api
from quant_ai.phase7 import engine, feed, operations
from quant_ai.phase7.__main__ import main
from quant_ai.phase7.journal import Journal
from quant_ai.phase7.profiles import (
    CRYPTO_MULTI,
    EQUITY_ROOT,
    MULTI_FEED,
    MULTI_ROOT,
    PROJECT_DATA,
    multi_paths,
)
from quant_ai.phase7.quotes import quote_file
from quant_ai.phase7.reconcile import reconcile

MULTI = CRYPTO_MULTI
START = engine.utc("2025-06-01T00:00:00Z")
FIRST = START + engine.HOUR
LAST = START + 4 * engine.HOUR


class Candles:
    def __init__(self):
        self.missing = set()
        self.revised = {}

    def fetch_ohlcv(self, symbol, timeframe, start, end):
        rows = []
        for stamp in pd.date_range(start, end, freq="h", inclusive="left"):
            if (symbol, stamp) in self.missing:
                continue
            # A later SOL candle closes the scripted trade at its target.
            values = (100.0, 121.0, 100.0, 115.0) if symbol == "SOL/USD" and stamp == FIRST else (100.0,) * 4
            values = dict(zip(("open", "high", "low", "close"), values, strict=True))
            rows.append(
                {
                    "ts": stamp,
                    **values,
                    "volume": 10_000.0,
                    "dividend": float("nan"),
                    "split_ratio": float("nan"),
                    **self.revised.get((symbol, stamp), {}),
                }
            )
        return pd.DataFrame(rows, columns=engine.BAR_COLUMNS)


def test_legacy_configuration_digest_matches_prechange():
    # Captured with the unmodified engine and full policies before editing.
    start = engine.utc("2026-01-01T00:00:00Z")
    policies = tuple(engine.variants())
    old = "62c0fe16c5a0ae4c6a2ac79fdb735257776a9ccec847e9d74bcb8f78dfadd474"
    assert engine._configuration(start, policies, False) == old
    assert engine._configuration(start, policies, False, MULTI) != old


@pytest.fixture
def worker(tmp_path, monkeypatch):
    class SolStrategy(ControlledStrategy):
        def compute(self, bars):
            return (
                super()
                .compute(bars)
                .assign(
                    long_entry=(bars.ts == START - engine.HOUR)
                    & (bars.attrs["backtest_symbol"] == "SOL/USD"),
                )
            )

    monkeypatch.setattr(engine, "CAPITALS", (100,))
    monkeypatch.setattr(engine, "variants", lambda: iter((engine.Variant("fixture", SolStrategy()),)))
    provider = Candles()
    refresh = feed.refresh
    monkeypatch.setattr(feed, "refresh", lambda path, **kwargs: refresh(path, provider=provider, **kwargs))
    monkeypatch.setattr(operations, "_risk_status", lambda: (True, True))

    def make(name, clock, stop=None):
        root = tmp_path / name
        args = Namespace(
            root=root, feed=tmp_path / "feed", journal_dir=None, anchors_dir=root / "anchors", quote_dir=None
        )
        engine.write_json(root / "kill_switch.json", {"state": "clear"})
        journal = Journal(root, anchors=args.anchors_dir)
        return operations.Runner(
            args,
            START,
            journal,
            root / "quotes",
            logging.getLogger(__name__),
            clock=clock,
            profile=MULTI,
            stop=stop,
        )

    return make


def _read(path):
    return json.loads(path.read_bytes())


def _audit(runner, monkeypatch, capsys):
    root, journal = runner.args.root, runner.journal
    assert reconcile(root, journal) == (1, [])
    for cmd in (["journal", "verify"], ["reconcile"]):
        monkeypatch.setattr("sys.argv", ["phase7", *cmd, "--market", MULTI.name, "--root", str(root)])
        main()
    assert "Reconciled 1 portfolios." in capsys.readouterr().out
    with journal.locked() as (_, records):
        assert journal.check_anchors(records) == 4
        return records


def test_catchup_matches_on_time_with_assumed_prices(worker, monkeypatch, capsys):
    assert MULTI.symbols == (
        "BTC/USD",
        "ETH/USD",
        "SOL/USD",
        "XRP/USD",
        "DOGE/USD",
        "ADA/USD",
        "LINK/USD",
        "LTC/USD",
    )
    instant = FIRST
    on_time = worker("on-time", lambda: instant)
    for instant in pd.date_range(FIRST, LAST, freq="h"):
        on_time.cycle()
        assert on_time.committed == instant

    instant = LAST + pd.Timedelta(minutes=2)
    late = worker("late", lambda: instant)
    late.quotes.mkdir()
    # An eligible-looking quote would change the first fill if catch-up read it.
    quote_file(late.quotes, START).write_text(
        json.dumps(
            {
                "symbol": "SOL/USD",
                "received_at": START.isoformat(),
                "bid": 98,
                "ask": 99,
            }
        )
        + "\n"
    )
    seen = []
    original_tick = engine.tick

    def trace(root, markets, start, observed, switch, **kwargs):
        slot = kwargs["slot"]
        assert tuple(market.symbol for market in markets) == MULTI.symbols
        assert all((market.bars.ts + engine.HOUR <= slot).all() for market in markets)
        assert all(market.bars.ts.iloc[-1] == slot - engine.HOUR for market in markets)
        seen.append(slot)
        return original_tick(root, markets, start, observed, switch, **kwargs)

    monkeypatch.setattr(engine, "tick", trace)
    late.cycle()
    assert seen == list(pd.date_range(FIRST, LAST, freq="h"))
    a = _read(on_time.args.root / "state.json")
    b = _read(late.args.root / "state.json")
    for field in ("portfolios", "quote_inputs", "input_sha256"):
        assert a[field] == b[field]
    fills = b["portfolios"][0]["fills"]
    assert len(fills) == 2 and all(f["symbol"] == "SOL/USD" and f["price_basis"] == "ASSUMED" for f in fills)
    assert a["late_hours"] == []
    assert b["late_hours"] == [slot.isoformat() for slot in seen[:-1]]
    assert _read(late.args.root / "health.json")["late_hours"] == 3
    records = _audit(late, monkeypatch, capsys)
    close = next(
        r["payload"]
        for r in records
        if r["kind"] == "observation" and r["payload"]["event_at"] == FIRST.isoformat()
    )
    assert close["feed_observed_at"] == instant.isoformat()

    import quant_ai.phase7.__main__ as cli

    monkeypatch.setattr(cli, "verify_snapshot", lambda _: {"venue": "yahoo"})
    monkeypatch.setattr(cli, "MarketStore", lambda *a, **kw: Namespace(read=lambda *a, **kw: None))
    monkeypatch.setattr(cli, "_spy_path", lambda *_: None)
    report = cli._report(late.args.root, late.args.feed, late.args.root, MULTI)
    assert report["late_hours"] == 3 and "LTC/USD_buy_and_hold" in report["benchmarks"]


def test_catchup_recovers_pending_tick_and_honors_stop(worker, monkeypatch, capsys):
    instant = LAST + 15 * pd.Timedelta(minutes=1)
    runner = worker("resumed", lambda: instant)
    finish = engine._finish_checkpoint

    def crash(journal, stream, records, state, path):
        if state["as_of"] == (FIRST + engine.HOUR).isoformat() and state["journal"]["pending"]:
            raise OSError("interrupted pending tick")
        finish(journal, stream, records, state, path)

    monkeypatch.setattr(engine, "_finish_checkpoint", crash)
    runner.cycle()
    assert runner.committed == FIRST
    assert _read(runner.args.root / "state.json")["journal"]["pending"] is True
    monkeypatch.setattr(engine, "_finish_checkpoint", finish)
    stop = Event()
    resumed = worker("resumed", lambda: instant, stop)
    tick = engine.tick

    def stop_after_commit(*args, **kwargs):
        state = tick(*args, **kwargs)
        stop.set()
        return state

    monkeypatch.setattr(engine, "tick", stop_after_commit)
    resumed.cycle()
    assert resumed.committed == LAST - engine.HOUR
    assert _read(resumed.args.root / "health.json")["late_hours"] == 3
    stop.clear()
    resumed.cycle()
    assert resumed.committed == LAST
    assert _read(resumed.args.root / "health.json")["late_hours"] == 4
    _audit(resumed, monkeypatch, capsys)


def test_multi_revision_limits_and_deduplication(tmp_path):
    provider = Candles()
    feed.refresh(tmp_path, provider=provider, now=FIRST, profile=MULTI)
    path = tmp_path / "LTC-USD.parquet"
    old = pd.read_parquet(path)
    target = ("LTC/USD", START)
    provider.revised[target] = {
        "open": 100.263,
        "close": 101.0,
        "high": 103.0,
        "low": 97.0,
        "volume": 15_000.0,
    }
    for at in (FIRST + engine.HOUR, FIRST + 2 * engine.HOUR):
        feed.refresh(tmp_path, provider=provider, now=at, profile=MULTI)
    (report,) = (tmp_path / "revisions.jsonl").read_text().splitlines()
    assert json.loads(report)["counts"]["volume"] == 1
    pd.testing.assert_frame_equal(pd.read_parquet(path).iloc[: len(old)], old)
    for field, value, limit in (
        ("close", 101.01, "1.00%"),
        ("high", 103.01, "3.00%"),
        ("volume", 15_001, "50.00%"),
    ):
        original = provider.revised[target][field]
        provider.revised[target][field] = value
        before = path.read_bytes()
        with pytest.raises(ValueError, match=rf"LTC/USD .*: {field} .* limit {limit}"):
            feed.refresh(tmp_path, provider=provider, now=LAST, profile=MULTI)
        assert path.read_bytes() == before
        provider.revised[target][field] = original


def test_gaps_wait_fill_freeze_and_recover_publication(tmp_path, monkeypatch):
    provider = Candles()
    symbol = "ETH/USD"
    feed.refresh(tmp_path, provider=provider, now=FIRST, profile=MULTI)
    provider.missing.add((symbol, FIRST))
    with pytest.raises(ValueError, match="missing the latest completed hour"):
        feed.refresh(tmp_path, provider=provider, now=FIRST + engine.HOUR, profile=MULTI)
    assert not (tmp_path / "gaps.jsonl").exists()
    path = tmp_path / "ETH-USD.parquet"
    publish = feed._publish

    def fail(path, frame):
        if path.name == "ETH-USD.parquet":
            assert (tmp_path / "gaps.jsonl").exists()
            raise OSError("crashed before ETH publish")
        publish(path, frame)

    monkeypatch.setattr(feed, "_publish", fail)
    with pytest.raises(OSError, match="crashed"):
        feed.refresh(tmp_path, provider=provider, now=FIRST + 2 * engine.HOUR, profile=MULTI)
    assert pd.read_parquet(path).ts.iloc[-1] == START
    assert (tmp_path / ".gap-batch.json").exists()
    provider.missing.clear()
    provider.revised[symbol, FIRST] = {"high": 200.0, "close": 200.0}
    monkeypatch.setattr(feed, "_publish", publish)
    feed.refresh(tmp_path, provider=provider, now=LAST, profile=MULTI)
    (gap,) = (tmp_path / "gaps.jsonl").read_text().splitlines()
    assert json.loads(gap)["ts"] == FIRST.isoformat()
    assert json.loads(gap)["symbol"] == symbol
    assert not (tmp_path / ".gap-batch.json").exists()
    candle = pd.read_parquet(path).set_index("ts").loc[FIRST]
    assert list(candle[["open", "high", "low", "close", "volume"]]) == [100.0, 100.0, 100.0, 100.0, 0.0]
    provider.missing.add((symbol, FIRST))
    feed.refresh(tmp_path, provider=provider, now=LAST + engine.HOUR, profile=MULTI)
    assert (tmp_path / "gaps.jsonl").read_text().splitlines() == [gap]


def test_more_than_three_gap_hours_block(tmp_path):
    provider = Candles()
    provider.missing = {("SOL/USD", START + hour * engine.HOUR) for hour in range(4)}
    with pytest.raises(ValueError, match="exceeds 3 hours"):
        feed.refresh(tmp_path, provider=provider, now=LAST + engine.HOUR, profile=MULTI)
    assert list(tmp_path.glob("*.parquet")) == []
    assert not (tmp_path / "gaps.jsonl").exists()


def test_multi_feed_can_bootstrap_the_full_window_after_an_outage(tmp_path):
    provider = Candles()
    end = START + MULTI.duration
    warmup = START - engine.warmup_bars() * engine.HOUR
    provider.missing.add(("LINK/USD", end - engine.HOUR))
    # A real post-window bar confirms the last in-window gap. Publication
    # stops at the experiment end even when the laptop wakes much later.
    result = feed.refresh(
        tmp_path,
        provider=provider,
        now=end + pd.Timedelta(days=7),
        profile=MULTI,
        through=end,
        warmup_start=warmup,
    )
    assert result["closed_through"] == end.isoformat()
    assert set(result["rows"].values()) == {engine.warmup_bars() + 28 * 24}
    link = pd.read_parquet(tmp_path / "LINK-USD.parquet")
    assert link.ts.iloc[0] == warmup
    assert link.ts.iloc[-1] == end - engine.HOUR
    assert link.volume.iloc[-1] == 0


def test_multi_requires_authorization_and_future_start(tmp_path, monkeypatch):
    args = Namespace(
        root=tmp_path / "root", feed=tmp_path / "feed", quote_dir=None, start=None, authorize_paper=False
    )
    monkeypatch.setattr(operations, "_utc_now", lambda: START)
    with pytest.raises(ValueError, match="requires --authorize-paper"):
        operations.run(args, profile=MULTI)
    assert not args.root.exists()
    args.authorize_paper = True
    with pytest.raises(ValueError, match="explicit future --start"):
        operations.run(args, profile=MULTI)
    assert not (args.root / "schedule.json").exists()


def test_multi_waits_for_first_slot_before_bootstrapping(worker):
    instant = START - pd.Timedelta(days=7)
    runner = worker("future", lambda: instant)
    runner.cycle()
    assert _read(runner.args.root / "health.json")["status"] == "waiting"
    assert not runner.args.feed.exists()
    instant = FIRST
    runner.cycle()
    assert runner.committed == FIRST


@pytest.mark.parametrize("gate", ["disk", "switch"])
def test_catchup_rechecks_guards_between_hours(worker, monkeypatch, gate):
    runner = worker("guarded", lambda: LAST)
    if gate == "disk":
        monkeypatch.setattr(operations, "_disk_free", lambda *_: (runner.committed == START, {}))
    else:
        monkeypatch.setattr(
            operations, "_switch", lambda _: "clear" if runner.committed == START else "blocked"
        )
    runner.cycle()
    assert runner.committed == FIRST
    health = _read(runner.args.root / "health.json")
    assert health["status"] == "blocked" and health["late_hours"] == 1
    assert reconcile(runner.args.root, runner.journal) == (1, [])


@pytest.mark.parametrize(
    "path",
    [
        PROJECT_DATA / "paper/phase7",
        PROJECT_DATA / "paper/Phase7-feed/sub",
        EQUITY_ROOT / "nested",
        PROJECT_DATA / "paper/phase7-equity-feed",
        PROJECT_DATA / "paper",
    ],
)
def test_path_overlap_rejected(tmp_path, path):
    with pytest.raises(ValueError, match="must be separate"):
        multi_paths(Namespace(root=tmp_path / "root", journal_dir=None, anchors_dir=None, feed=path))


def test_multi_defaults_and_api_selection(tmp_path, monkeypatch):
    args = Namespace(root=None, feed=None, journal_dir=None, anchors_dir=None)
    multi_paths(args)
    assert (args.root, args.feed) == (MULTI_ROOT, MULTI_FEED)
    assert args.anchors_dir == MULTI_ROOT / "anchors"

    monkeypatch.setattr(api, "data_dir", lambda: tmp_path)
    monkeypatch.delenv("QUANT_AI_PHASE7_ROOT", raising=False)
    legacy = tmp_path / "paper/phase7"
    multi = tmp_path / "paper/phase7-multi"
    monkeypatch.setattr(api, "summary", lambda directory, symbols, now: [(directory, symbols)])
    assert api._root() == legacy
    assert api.quote_comparison()["quotes"] == [(tmp_path / "quotes", engine.SYMBOLS)]
    engine.write_json(multi / "state.json", {"market": MULTI.name})
    assert api._root() == multi
    assert api.quote_comparison()["quotes"] == [(multi / "quotes", MULTI.symbols)]
    monkeypatch.setenv("QUANT_AI_PHASE7_ROOT", str(legacy))
    assert api._root() == legacy
    assert api.quote_comparison()["quotes"] == [(tmp_path / "quotes", engine.SYMBOLS)]
