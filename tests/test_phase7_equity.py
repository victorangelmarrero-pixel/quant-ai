"""The equity worker uses only the offline Yahoo fixture in these tests."""

import json
import logging
from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest
from conftest import make_bars

from quant_ai.data.calendar import NY, expected_bar_starts
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.data.providers.base import TransientProviderError
from quant_ai.phase7 import engine, equity, equity_feed, equity_operations, operations
from quant_ai.phase7.__main__ import _equity_report
from quant_ai.phase7.profiles import EQUITY_JOURNAL, equity_paths, equity_profile
from quant_ai.phase7.reconcile import reconcile

OPEN = pd.Timestamp("2026-11-27T14:30:00Z")
CLOSE = pd.Timestamp("2026-11-27T18:00:00Z")
MIN = pd.Timedelta(minutes=1)


class Yahoo:
    def __init__(self):
        self.revise = {}
        self.missing = None
        self.fail = False
        self.calls = 0

    def fetch_ohlcv(self, symbol, tf, start, end):
        self.calls += 1
        if self.fail and symbol == "TSLA":
            raise TransientProviderError("fixture unavailable")
        grid = expected_bar_starts(AssetClass.EQUITY, tf, start, end)
        if tf is Timeframe.H1:
            # Deliberately include off-grid/extended bars and a forming bar.
            grid = grid.append(pd.DatetimeIndex([OPEN - MIN, CLOSE + 30 * MIN])).sort_values()
        bars = make_bars(grid).assign(open=100.0, high=100.1, low=99.9, close=100.0, volume=20_000.0)
        if tf is Timeframe.D1:
            bars.loc[bars.ts.eq(OPEN), "dividend"] = 1.0
        for field, value in self.revise.get((symbol, tf), {}).items():
            bars.loc[bars.ts.idxmin(), field] = value
        if self.missing is not None and (symbol, tf) == self.missing[:2]:
            bars = bars.loc[bars.ts.ne(self.missing[2])]
        return bars


@pytest.fixture
def setup(tmp_path, monkeypatch):
    args = SimpleNamespace(
        root=tmp_path / "book",
        feed=tmp_path / "feed",
        journal_dir=None,
        anchors_dir=tmp_path / "anchors-equity",
        whole_shares=False,
        start="2026-11-26",
    )
    equity_paths(args)
    journal = equity_operations.journal_for(args)
    assert journal.directory.name == EQUITY_JOURNAL
    provider = Yahoo()
    now = [OPEN]

    def clock():
        return now[0]

    def refresh(directory, **kw):
        return original(directory, provider=provider, clock=kw.get("clock", clock))

    original = equity_feed.refresh
    monkeypatch.setattr(equity_feed, "refresh", refresh)
    monkeypatch.setattr(operations, "_switch", lambda _: "clear")
    monkeypatch.setattr(equity_operations, "_disk", lambda *_: (True, {}))
    return args, journal, provider, now, clock


def test_yahoo_batch_completed_grid_and_rejects_revision_and_partial_failure(setup):
    args, _, provider, now, _ = setup
    now[0] = OPEN + 71 * MIN
    equity_feed.refresh(args.feed)
    path = args.feed / equity_feed.BATCH
    original = path.read_bytes()
    batch = equity_feed.read(args.feed)
    bars = equity_feed.hourly(batch, now[0], equity_profile())
    assert all(m.bars.ts.iloc[-1] == OPEN and len(m.bars) >= 30 for m in bars)
    assert all(m.bars.fetched_at.eq(now[0]).all() for m in bars)
    assert all(t.tz_convert(NY).minute == 30 for t in bars[0].bars.ts)
    now[0] += 61 * MIN
    provider.revise["AAPL", Timeframe.H1] = {"high": 102.0}
    with pytest.raises(ValueError, match=r"AAPL Yahoo revised .* 1h bars: high at .*limit 1\.00%"):
        equity_feed.refresh(args.feed)
    assert path.read_bytes() == original
    provider.revise.clear()
    provider.fail = True
    with pytest.raises(TransientProviderError):
        equity_feed.refresh(args.feed)
    assert path.read_bytes() == original
    provider.fail = False
    equity_feed.refresh(args.feed)
    refreshed = equity_feed.read(args.feed)
    hourly = refreshed.loc[refreshed.timeframe == "1h"]
    assert hourly.loc[hourly.ts.eq(OPEN), "fetched_at"].eq(OPEN + 71 * MIN).all()
    assert hourly.loc[hourly.ts.eq(OPEN + 60 * MIN), "fetched_at"].eq(now[0]).all()


def test_yahoo_audits_small_hourly_and_daily_revisions_and_preserves_history(setup, caplog):
    args, _, provider, now, _ = setup
    now[0] = OPEN + 71 * MIN
    equity_feed.refresh(args.feed)
    old = equity_feed.read(args.feed)
    provider.revise["AAPL", Timeframe.H1] = {"volume": 20_001.0}
    provider.revise["SPY", Timeframe.D1] = {"close": 100.05}
    now[0] = CLOSE + 5 * MIN
    equity_feed.refresh(args.feed)
    indexed = ["symbol", "timeframe", "ts"]
    old = old.set_index(indexed).sort_index()
    new = equity_feed.read(args.feed).set_index(indexed)
    pd.testing.assert_frame_equal(new.loc[old.index], old)
    assert new.at[("SPY", "1d", OPEN), "adjusted_close"] == pytest.approx(101.0)

    rows = [json.loads(line) for line in (args.feed / "revisions.jsonl").read_text().splitlines()]
    assert len(rows) == 2
    for row, symbol, timeframe, field, relative in [
        (rows[0], "AAPL", "1h", "volume", 1 / 20_000),
        (rows[1], "SPY", "1d", "close", 0.05 / 100),
    ]:
        assert (row["ts"], row["source"], row["symbol"], row["timeframe"]) == (
            now[0].isoformat(),
            "Yahoo",
            symbol,
            timeframe,
        )
        assert row["counts"][field] == sum(row["counts"].values()) == 1
        assert row["max_relative_diffs"][field] == pytest.approx(relative)
        assert row["worst_timestamps"] == [old.loc[(symbol, timeframe)].index[0].isoformat()]
    assert [r.levelno for r in caplog.records if "tolerated revisions" in r.message] == [logging.WARNING] * 2


@pytest.mark.parametrize("field", ["dividend", "split_ratio", "ts"])
def test_yahoo_rejects_corporate_action_changes_and_missing_accepted_bars(setup, field):
    args, _, provider, now, _ = setup
    now[0] = OPEN + 71 * MIN
    equity_feed.refresh(args.feed)
    path = args.feed / equity_feed.BATCH
    original = path.read_bytes()
    batch = equity_feed.read(args.feed)
    stamp = batch.loc[(batch.symbol == "SPY") & (batch.timeframe == "1d"), "ts"].iloc[0]
    if field == "ts":
        provider.missing = ("SPY", Timeframe.D1, stamp)
    else:
        provider.revise["SPY", Timeframe.D1] = {field: 2.0}
    now[0] = CLOSE + 5 * MIN
    message = rf"SPY Yahoo revised previously accepted 1d bars: {field} at {stamp:%Y-%m-%dT%H}"
    with pytest.raises(ValueError, match=message):
        equity_feed.refresh(args.feed)
    assert path.read_bytes() == original
    assert not (args.feed / "revisions.jsonl").exists()


def test_failed_readiness_defers_past_restart_to_next_open(setup):
    args, journal, provider, now, clock = setup
    requested = date.fromisoformat(args.start)

    def runner():
        return equity_operations.Runner(
            args, requested, journal, equity_profile(), clock=clock, logger=logging.getLogger(__name__)
        )

    provider.fail = True
    runner().cycle()
    assert not (args.root / "state.json").exists()
    provider.fail = False
    calls = provider.calls
    runner().cycle()
    assert provider.calls == calls and not (args.root / "state.json").exists()

    now[0] += pd.Timedelta(days=3)
    with operations.worker_lock(args.root):
        equity_feed.refresh(args.feed)
        assert equity_operations.readiness(args, now=now[0])["checks"]["worker_lock"]["status"] == "fail"
        assert equity_operations.readiness(args, now=now[0], held=True)["ready"]
        worker = runner()
        worker.cycle()
        assert worker.state["start"] == now[0].isoformat()


def test_session_eligibility_and_restart_skips_without_replaying(setup):
    args, journal, provider, now, clock = setup
    profile = equity_profile()
    logger = logging.getLogger(__name__)

    def new_runner():
        return equity_operations.Runner(
            args, date.fromisoformat(args.start), journal, profile, clock=clock, logger=logger
        )

    runner = new_runner()
    now[0] = OPEN - pd.Timedelta(days=1)
    runner.cycle()
    assert runner.state is None and provider.calls == 0
    assert equity_operations.readiness(args, now=now[0])["checks"]["calendar"]["status"] == "fail"
    now[0] = OPEN - MIN
    equity_feed.refresh(args.feed)
    assert not equity_operations.readiness(args, now=now[0])["ready"]
    now[0] = OPEN + pd.Timedelta(seconds=5)
    assert equity_operations.readiness(args, now=now[0])["ready"]
    runner.cycle()
    assert runner.state["start"] == now[0].isoformat()
    assert len(runner.state["portfolios"]) == 65
    assert reconcile(args.root, journal) == (65, [])
    opening = runner.state["start"]
    slots = list(equity.session_slots(engine.utc(opening)))
    assert len(slots) == 4 + 4 * 7
    assert equity.window_end(engine.utc(opening)) == engine.utc(opening) + pd.Timedelta(days=7)
    assert slots[:4] == [
        OPEN + 60 * MIN,
        OPEN + 120 * MIN,
        OPEN + 180 * MIN,
        CLOSE,
    ]

    now[0] = OPEN + 92 * MIN  # First slot missed. No replay despite later fetch.
    runner = new_runner()
    runner.cycle()
    assert runner.state["slots"][0]["status"] == "skipped"
    now[0] = OPEN + 125 * MIN
    runner.cycle()
    assert runner.state["slots"][1]["status"] == "accepted"
    assert all(row["ts"] != OPEN.isoformat() for rows in runner.state["inputs"].values() for row in rows)
    raw = journal.path.read_bytes()
    runner = new_runner()
    runner.cycle()
    assert journal.path.read_bytes() == raw
    assert runner.state["start"] == opening
    assert reconcile(args.root, journal) == (65, [])
    validated = [book for book in runner.state["portfolios"] if book["strategy"] == "validated"]
    assert len(validated) == 5
    assert all(book["cash"] == book["initial_usd"] and not book["fills"] for book in validated)

    now[0] = CLOSE + 5 * MIN
    runner.cycle()
    assert runner.state["slots"][-1]["session_close"]
    assert runner.state["slots"][-1]["at"] == CLOSE.isoformat()
    assert all(not book["positions"] for book in runner.state["portfolios"])
    assert reconcile(args.root, journal) == (65, [])
    report = _equity_report(args.root, args.feed)
    assert report["sessions"] == report["sessions_with_observations"] == 1
    assert report["skipped_slots"] == 2
    assert report["benchmarks"]["SPY_total_return"]["net_return"] == pytest.approx(0.01)
    assert "status" in report["benchmarks"]["equal_weight_buy_and_hold"]
    calls = provider.calls
    now[0] = CLOSE + 45 * MIN
    runner.cycle()
    assert calls == provider.calls


@pytest.mark.parametrize("miss_close", [False, True])
def test_assumed_fills_costs_and_flat_on_early_close(setup, monkeypatch, miss_close):
    session_open = OPEN + (pd.Timedelta(days=3) if miss_close else pd.Timedelta(0))
    session_close = session_open + (390 if miss_close else 210) * MIN

    class Once:
        name = "controlled_fixture"
        warmup_bars = 1
        entry_indicators = ()

        def __init__(self, target):
            self.target = target

        def params_dict(self):
            return {"target": self.target}

        def compute(self, bars):
            return bars.assign(
                atr=1.0,
                long_entry=bars.ts.eq(session_open + 60 * MIN)
                & (bars.attrs["backtest_symbol"] in {"SPY", "AAPL"}),
                short_entry=False,
                exit_long=False,
                exit_short=False,
                stop_dist=10.0,
                tp_dist=self.target,
            )

    monkeypatch.setattr(
        engine,
        "variants",
        lambda: iter(
            (
                engine.Variant("validated", None),
                engine.Variant("once", Once(20.0)),
                engine.Variant("too-costly", Once(0.1)),
            )
        ),
    )
    args, journal, _, now, clock = setup
    args.whole_shares = miss_close
    profile = equity_profile(not args.whole_shares)
    runner = equity_operations.Runner(
        args,
        date.fromisoformat(args.start),
        journal,
        profile,
        clock=clock,
        logger=logging.getLogger(__name__),
    )
    now[0] = session_open
    runner.cycle()
    minutes = (65, 125, 185, 245, 305, 365, 415) if miss_close else (65, 125, 185, 215)
    for minute in minutes:
        now[0] = session_open + minute * MIN
        runner.cycle()
    state = runner.state
    assert state["as_of"] == session_close.isoformat()
    assert not any(book["positions"] for book in state["portfolios"])
    capital = 5000 if args.whole_shares else 100
    book = next(b for b in state["portfolios"] if b["account_id"] == f"once-{capital}")
    expensive = next(b for b in state["portfolios"] if b["account_id"] == f"too-costly-{capital}")
    assert not expensive["fills"] and expensive["rejections"]["edge_consumed_by_costs"]
    assert {f["symbol"] for f in book["fills"]} == {"SPY", "AAPL"}, book["rejections"]
    for fill in book["fills"]:
        assert (
            fill["ts"] == (session_open + 180 * MIN if fill["kind"] == "open" else session_close).isoformat()
        )
        half_spread = 3 if fill["symbol"] == "SPY" else 8
        assert fill["spread_usd"] == pytest.approx(fill["notional_usd"] * half_spread / 10_000)
        assert fill["slippage_usd"] == pytest.approx(fill["notional_usd"] * 5 / 10_000)
        assert fill["quote_source"] == fill["price_basis"] == "ASSUMED"
        assert fill["fee_usd"] == 0
        assert fill["cost_version"] == "equity-v1"
        assert fill["qty"].is_integer() == args.whole_shares
        assert set(fill["flags"]) >= {
            "WHOLE_SHARES_ASSUMPTION" if args.whole_shares else "FRACTIONAL_SHARES_ASSUMPTION",
            "FRACTIONAL_ACCESS_UNVERIFIED",
            "SEC_TAF_FEES_IGNORED",
        }
    with journal.locked() as (_, records):
        closes = [r["payload"] for r in records if r["kind"] == "fill" and r["payload"]["side"] == "sell"]
        assert closes and all(("STALE_CLOSE_FALLBACK" in row["flags"]) == miss_close for row in closes)
        assert all(r["reason"] == "time_exit_session_forced" for r in closes)
    assert reconcile(args.root, journal) == (15, [])
    if not miss_close:
        report = _equity_report(args.root, args.feed)
        assert report["benchmarks"]["equal_weight_buy_and_hold"]["net_return"] == 0


def test_early_close_partial_final_bar_fallback():
    from datetime import UTC, datetime

    import pandas as pd

    from quant_ai.phase7.equity_feed import _before_partial_final

    # 2026-11-27 is an early-close (13:00 ET); the 12:30 ET bar is a half-hour partial bar.
    partial = pd.Timestamp(datetime(2026, 11, 27, 17, 30, tzinfo=UTC))
    assert _before_partial_final(partial) == pd.Timestamp(datetime(2026, 11, 27, 16, 30, tzinfo=UTC))
    regular = pd.Timestamp(datetime(2026, 11, 25, 20, 30, tzinfo=UTC))  # 15:30 ET full session partial?
    assert _before_partial_final(pd.Timestamp(datetime(2026, 11, 25, 19, 30, tzinfo=UTC))) is None
    assert regular is not None
