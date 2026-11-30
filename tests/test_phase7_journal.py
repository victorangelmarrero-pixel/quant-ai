"""Offline tests of Phase 7 journal integrity and independent accounting."""

import csv
import io
import json
from dataclasses import replace

import pytest
from test_phase7 import START, markets

from quant_ai.phase7 import engine
from quant_ai.phase7 import journal as storage
from quant_ai.phase7.__main__ import main
from quant_ai.phase7.journal import Journal, canonical, digest
from quant_ai.phase7.quotes import BidAsk, collect
from quant_ai.phase7.reconcile import reconcile

FIRST, SECOND = START + engine.HOUR, START + 2 * engine.HOUR


class ControlledStrategy:
    name = "audit_fixture"
    warmup_bars = 1
    entry_indicators = ()

    def params_dict(self):
        return {}

    def compute(self, bars):
        return bars.assign(
            atr=1.0,
            long_entry=(bars.ts == START - engine.HOUR) & (bars.attrs["backtest_symbol"] == "BTC/USD"),
            short_entry=False,
            exit_long=(bars.ts == START) & (bars.close < 100),
            exit_short=False,
            stop_dist=10.0,
            tp_dist=20.0,
        )


def _clear():
    return "clear"


@pytest.fixture
def paper(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "CAPITALS", (100,))
    monkeypatch.setattr(engine, "variants", lambda: iter((engine.Variant("fixture", ControlledStrategy()),)))
    root = tmp_path / "paper"
    journal = Journal(root, tmp_path / "journal", tmp_path / "anchors")

    def step(at, *, outcome="profit", supplied=None, quotes=None):
        prices = {
            "profit": (100, 100, 121, 115),
            "loss": (95, 94, 100, 95),
            "stop": (100, 89, 101, 96),
        }
        prepared = []
        for market in markets(at):
            bars = market.bars.assign(open=100.0, low=100.0, high=100.0, close=100.0, volume=10_000.0)
            if outcome == "loss":
                bars.loc[bars.ts == START, ["low", "close"]] = 99.0
            bars.loc[bars.ts == FIRST, ["open", "low", "high", "close"]] = prices[outcome]
            prepared.append(replace(market, bars=bars))
        return engine.tick(
            root,
            supplied if supplied is not None else prepared,
            START,
            at,
            _clear,
            simulated=True,
            quote_dir=quotes,
            journal_dir=journal.directory,
            anchors_dir=journal.anchor_path.parent,
        )

    return root, journal, step


def _cli(monkeypatch, root, journal, *args):
    monkeypatch.setattr(
        "sys.argv",
        [
            "phase7",
            *args,
            "--root",
            str(root),
            "--journal-dir",
            str(journal.directory),
            "--anchors-dir",
            str(journal.anchor_path.parent),
        ],
    )
    main()


@pytest.mark.parametrize(
    ("outcome", "reason", "raw_exit", "order_type"),
    [
        ("profit", "target", 120, "limit"),
        ("loss", "strategy_exit", 95, "market"),
        ("stop", "stop", 90, "stop"),
    ],
)
def test_trade_economics_and_provenance(paper, outcome, reason, raw_exit, order_type):
    root, journal, step = paper
    step(FIRST, outcome=outcome)
    assert reconcile(root, journal) == (1, [])
    state = step(SECOND, outcome=outcome)
    assert reconcile(root, journal) == (1, [])
    book = state["portfolios"][0]
    with journal.locked() as (_, records):
        assert {row["kind"] for row in records} == storage.KINDS
        fills = [row["payload"] for row in records if row["kind"] == "fill"]
    entry, exit_fill = fills
    assert len({row["fill_id"] for row in fills}) == 2
    assert entry["trade_id"] == exit_fill["trade_id"]
    assert exit_fill["entry_fill_id"] == entry["fill_id"]
    assert entry["signal_ts"] == entry["submit_ts"] == START.isoformat()
    assert exit_fill["reason"] == reason
    assert exit_fill["order_type"] == order_type
    assert exit_fill["stop"] == 90 and exit_fill["take_profit"] == 120
    assert exit_fill["fill_ts"] == (FIRST if outcome == "loss" else SECOND).isoformat()
    assert exit_fill["signal_ts"] == exit_fill["fill_ts"]
    assert exit_fill["holding_seconds"] == (3600 if outcome == "loss" else 7200)
    assert exit_fill["observed_price"] == raw_exit
    assert exit_fill["price_basis"] == "ASSUMED"
    assert exit_fill["original_bid"] is None
    quantity = entry["quantity"]
    entry_price, exit_price = 100 * 1.011, raw_exit * 0.989
    net = quantity * (exit_price - entry_price)
    assert entry["fee_usd"] == exit_fill["fee_usd"] == 0
    assert entry["cost_version"] == exit_fill["cost_version"] == engine.COST_VERSION
    assert entry["flags"] == exit_fill["flags"] == [engine.FEE_FLAG]
    assert entry["spread_usd"] == pytest.approx(quantity * 100 * 0.0095)
    assert entry["slippage_usd"] == pytest.approx(quantity * 100 * 0.0015)
    assert exit_fill["gross_pnl_usd"] == pytest.approx(quantity * (raw_exit - 100))
    assert exit_fill["net_pnl_usd"] == pytest.approx(net)
    assert book["cash"] == pytest.approx(100 + net)
    assert (net > 0) == (outcome == "profit")


def test_quote_backing_and_cli_exports(paper, tmp_path, monkeypatch, capsys):
    root, journal, step = paper
    quotes = tmp_path / "quotes"

    class Fake:
        def best_bid_ask(self, _):
            return {"BTC/USD": BidAsk(99.99, 100.01)}

    collect(
        Fake(),
        ("BTC/USD",),
        quotes,
        lambda _: (BidAsk(99.8, 100.2), START - engine.HOUR / 1800),
        clock=lambda: START,
    )
    step(FIRST, quotes=quotes)
    _cli(monkeypatch, root, journal, "journal", "export", "--format", "json")
    records = json.loads(capsys.readouterr().out)
    fill = next(row["payload"] for row in records if row["kind"] == "fill")
    observation = next(row["payload"] for row in records if row["event_id"] == fill["observation_id"])
    assert fill["price_basis"] == "QUOTE_BACKED"
    assert fill["fee_usd"] == 0
    assert fill["flags"] == [engine.FEE_FLAG]
    assert fill["cost_version"] == engine.COST_VERSION
    assert observation["quote_age_seconds"] == 0
    assert observation["coinbase_quote"]["age_seconds"] == 2
    assert fill["original_bid"] == observation["bid"] == 99.99
    assert fill["original_ask"] == observation["ask"] == 100.01
    assert fill["quote_ts"] == observation["quote_received_at"] == START.isoformat()
    assert fill["spread_usd"] == pytest.approx(fill["quantity"] * 0.01)
    assert fill["slippage_usd"] == pytest.approx(fill["quantity"] * 100.01 * 0.0015)
    assert observation["candle"]["start"] == START.isoformat()
    _cli(monkeypatch, root, journal, "journal", "export", "--format", "csv")
    csv_rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert [row["hash"] for row in csv_rows] == [row["hash"] for row in records]
    assert [json.loads(row["payload"]) for row in csv_rows] == [row["payload"] for row in records]
    _cli(monkeypatch, root, journal, "journal", "anchor")
    anchor = json.loads(capsys.readouterr().out)
    assert anchor["head"] == records[-1]["hash"]
    assert anchor["count"] == len(records)
    assert journal.anchor_path.parent != journal.directory
    _cli(monkeypatch, root, journal, "journal", "verify")
    assert json.loads(capsys.readouterr().out)["anchors_checked"] == 1
    _cli(monkeypatch, root, journal, "reconcile")
    assert "Reconciled 1" in capsys.readouterr().out


@pytest.mark.parametrize("partial", [False, True])
def test_restart_finishes_committed_tick_once(paper, monkeypatch, partial):
    root, journal, step = paper
    step(FIRST)
    original = storage._append

    def crash(stream, rows):
        if partial:
            stop = next(index for index, row in enumerate(rows) if row["kind"] == "fill") + 1
            original(stream, rows[:stop])
        raise OSError("simulated process interruption")

    with monkeypatch.context() as patch:
        patch.setattr(storage, "_append", crash)
        with pytest.raises(OSError, match="interruption"):
            step(SECOND)
    state = json.loads((root / "state.json").read_bytes())
    assert state["journal"]["pending"]
    assert state["as_of"] == SECOND.isoformat()
    assert reconcile(root, journal)[1]
    with monkeypatch.context() as patch:

        def unexpected_replay(*args, **kwargs):
            pytest.fail("same-slot recovery replayed the book")

        patch.setattr(engine, "_portfolio", unexpected_replay)
        recovered = step(SECOND)
        before = journal.path.read_bytes()
        assert step(SECOND) == recovered
        assert journal.path.read_bytes() == before
    with journal.locked() as (_, records):
        assert len([row for row in records if row["kind"] == "fill"]) == 2
        assert len({row["event_id"] for row in records}) == len(records)
    assert reconcile(root, journal) == (1, [])


def test_stale_data_leaves_committed_journal_unchanged(paper):
    root, journal, step = paper
    step(FIRST)
    prior = journal.path.read_bytes()
    with pytest.raises(ValueError, match="stale data"):
        step(SECOND, supplied=markets_with_matching_prefix(FIRST))
    assert journal.path.read_bytes() == prior
    assert json.loads((root / "health.json").read_bytes())["status"] == "blocked"
    assert reconcile(root, journal) == (1, [])


def markets_with_matching_prefix(at):
    return [
        replace(
            market,
            bars=market.bars.assign(
                open=100.0,
                low=100.0,
                high=100.0,
                close=100.0,
                volume=10_000.0,
            ),
        )
        for market in markets(at)
    ]


def _encode(rows):
    return "".join(canonical(row) + "\n" for row in rows).encode()


def _rehash(rows):
    previous = storage.GENESIS
    for row in rows:
        row["prev_hash"] = previous
        row.pop("hash", None)
        previous = row["hash"] = digest(row)
    return _encode(rows)


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        ("value", "broken hash chain"),
        ("deleted", "broken hash chain"),
        ("reordered", "broken hash chain"),
        ("truncated", "journal truncated"),
        ("torn", "journal line"),
        ("duplicate", "duplicate event id"),
        ("rewritten", "journal head differs"),
    ],
)
def test_cli_detects_journal_tampering(paper, monkeypatch, capsys, damage, message):
    root, journal, step = paper
    step(FIRST)
    if damage != "duplicate":
        journal.anchor()
    with journal.locked() as (_, rows):
        pass
    if damage == "value":
        rows[0]["payload"]["candle"]["close"] += 1
    elif damage == "deleted":
        del rows[1]
    elif damage == "reordered":
        rows[1], rows[2] = rows[2], rows[1]
    elif damage == "truncated":
        rows.pop()
    elif damage == "duplicate":
        rows.append(rows[-1].copy())
    elif damage == "rewritten":
        rows[0]["payload"]["candle"]["close"] += 1
    payload = _rehash(rows) if damage in {"duplicate", "rewritten"} else _encode(rows)
    journal.path.write_bytes(payload[:-4] if damage == "torn" else payload)
    with pytest.raises(SystemExit, match="1"):
        _cli(monkeypatch, root, journal, "journal", "verify")
    assert message in capsys.readouterr().err


def test_worker_rejects_truncation_of_completed_unanchored_checkpoint(paper):
    _, journal, step = paper
    step(FIRST)
    journal.path.write_bytes(journal.path.read_bytes().rsplit(b"\n", 2)[0] + b"\n")
    with pytest.raises(ValueError, match="truncated after a completed checkpoint"):
        step(FIRST)


def test_reconcile_reports_edits_to_state_and_mirror(paper, monkeypatch, capsys):
    root, journal, step = paper
    step(FIRST)
    state_path = root / "state.json"
    state = json.loads(state_path.read_bytes())
    state["portfolios"][0]["cash"] += 7
    state_path.write_text(json.dumps(state))
    mirror = root / "portfolios" / "fixture-100.json"
    book = json.loads(mirror.read_bytes())
    book["positions"]["BTC/USD"]["qty"] *= 2
    book["equity_history"][-1]["equity"] += 3
    mirror.write_text(json.dumps(book))
    with pytest.raises(SystemExit, match="1"):
        _cli(monkeypatch, root, journal, "reconcile")
    report = capsys.readouterr().err
    assert "state.json:fixture-100.cash" in report
    assert "portfolios/fixture-100.json.positions.BTC/USD.qty" in report
    assert "portfolios/fixture-100.json.equity_history[1].equity" in report
