"""The official paper worker is never invoked by these simulated-clock tests."""

import json
from dataclasses import replace

import pandas as pd
import pytest
from conftest import make_bars

from quant_ai.backtest.engine import RAW, MarketSeries
from quant_ai.dashboard import paper
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.phase7 import engine
from quant_ai.phase7.quotes import BidAsk, collect

START = pd.Timestamp("2025-06-01T00:00:00Z")


def markets(at):
    times = pd.date_range(START - 120 * engine.HOUR, at - engine.HOUR, freq="h")
    return [
        MarketSeries(symbol, AssetClass.CRYPTO, Timeframe.H1, make_bars(times), price_basis=RAW)
        for symbol in engine.SYMBOLS
    ]


@pytest.fixture
def policy(monkeypatch):
    selected = tuple(engine.variants())
    assert len(selected) == 13
    monkeypatch.setattr(engine, "variants", lambda: iter(selected[:2]))


def test_simulated_clock_resume_preserves_books_and_compares_capitals(tmp_path, policy):
    first, second = START + engine.HOUR, START + 2 * engine.HOUR
    clear = lambda: "clear"  # noqa: E731
    initial = engine.tick(tmp_path, markets(first), START, first, clear, simulated=True)
    advanced = engine.tick(tmp_path, markets(second), START, second, clear, simulated=True)
    assert len(advanced["portfolios"]) == 2 * len(engine.CAPITALS)
    for old, new in zip(initial["portfolios"], advanced["portfolios"], strict=True):
        assert old["account_id"] == new["account_id"]
        assert new["equity_history"][: len(old["equity_history"])] == old["equity_history"]
        assert paper.total_deposited(new) == new["initial_usd"]
        assert new["contributions"] == []
        assert new["equity_history"][-1]["ts"] == second.isoformat()
        assert paper.mark(new, {})["equity"] == new["initial_usd"]
    assert engine.tick(tmp_path, markets(second), START, second, clear, simulated=True) == advanced
    assert json.loads((tmp_path / "health.json").read_bytes())["status"] == "healthy"


def test_stale_switch_revision_and_risk_fault_leave_committed_state_unchanged(tmp_path, policy, monkeypatch):
    first, second = START + engine.HOUR, START + 2 * engine.HOUR
    clear = lambda: "clear"  # noqa: E731
    engine.tick(tmp_path, markets(first), START, first, clear, simulated=True)
    old = (tmp_path / "state.json").read_bytes()
    with pytest.raises(ValueError, match="kill switch"):
        engine.tick(tmp_path, markets(second), START, second, lambda: "engaged", simulated=True)
    with pytest.raises(ValueError, match="stale data"):
        engine.tick(tmp_path, markets(first), START, second, clear, simulated=True)
    corrected = markets(second)
    bars = corrected[0].bars.copy()
    bars.loc[0, "volume"] += 1
    corrected[0] = replace(corrected[0], bars=bars)
    with pytest.raises(ValueError, match="previously observed input"):
        engine.tick(tmp_path, corrected, START, second, clear, simulated=True)

    def unavailable(*args, **kwargs):
        raise OSError("risk engine unavailable")

    monkeypatch.setattr(engine, "RiskEngine", unavailable)
    with pytest.raises(OSError, match="risk engine unavailable"):
        engine.tick(tmp_path, markets(second), START, second, clear, simulated=True)
    assert (tmp_path / "state.json").read_bytes() == old
    assert json.loads((tmp_path / "health.json").read_bytes())["status"] == "blocked"


@pytest.mark.parametrize("age_seconds", [60, 61])
def test_experimental_next_open_fill_and_trade_reconcile_to_paper_ledger(tmp_path, monkeypatch, age_seconds):
    class Once:
        name = "controlled_fixture"
        warmup_bars = 1
        entry_indicators = ()

        def params_dict(self):
            return {}

        def compute(self, bars):
            return bars.assign(
                atr=1.0,
                long_entry=(bars.ts == START - engine.HOUR) & (bars.attrs["backtest_symbol"] == "BTC/USD"),
                short_entry=False,
                exit_long=False,
                exit_short=False,
                stop_dist=10.0,
                tp_dist=20.0,
            )

    monkeypatch.setattr(
        engine,
        "variants",
        lambda: iter((engine.Variant("validated", None), engine.Variant("fixture", Once()))),
    )
    first, second = START + engine.HOUR, START + 2 * engine.HOUR

    def clear():
        return "clear"

    def prices(at):
        return [
            replace(
                market,
                bars=market.bars.assign(
                    open=100.0,
                    low=100.0,
                    close=100.0,
                    high=lambda bars: bars.ts.eq(first).map({True: 121.0, False: 100.0}),
                    volume=10_000.0,
                ),
            )
            for market in markets(at)
        ]

    cache = tmp_path / "quotes"

    class Fake:
        close = 100.0

        def best_bid_ask(self, _):
            return {"BTC/USD": BidAsk(self.close - 0.01, self.close + 0.01)}

    fake = Fake()
    age = pd.Timedelta(seconds=age_seconds)
    collect(fake, engine.SYMBOLS[:1], cache, lambda *_: None, clock=lambda: START - age)

    opening = engine.tick(tmp_path, prices(first), START, first, clear, simulated=True, quote_dir=cache)
    # Even a newer backfilled observation cannot alter an already committed choice.
    fake.close = 101.0
    collect(fake, engine.SYMBOLS[:1], cache, lambda *_: None, clock=lambda: START)
    fake.close = 119.0
    collect(fake, engine.SYMBOLS[:1], cache, lambda *_: None, clock=lambda: second - age)
    closed = engine.tick(tmp_path, prices(second), START, second, clear, simulated=True, quote_dir=cache)
    initial = next(book for book in opening["portfolios"] if book["account_id"] == "fixture-100")
    final = next(book for book in closed["portfolios"] if book["account_id"] == "fixture-100")
    assert initial["fills"][0]["ts"] == START.isoformat()
    assert initial["fills"][0]["kind"] == "open"
    assert initial["positions"].keys() == {"BTC/USD"}
    assert final["positions"] == {}
    (trade,) = final["closed_trades"]
    assert trade["close_reason"] == "target"
    assert trade["closed_at"] == second.isoformat()
    assert final["cash"] == pytest.approx(100 + trade["net_pnl_usd"])
    assert final["equity_history"][-1]["equity"] == pytest.approx(final["cash"])
    entry, exit_fill = final["fills"]
    assert entry == initial["fills"][0]
    if age_seconds == 60:
        assert trade["entry_quote_source"] == trade["exit_quote_source"] == "ROBINHOOD"
        assert entry["fill_price"] == pytest.approx(100.01 * 1.0015)
        assert exit_fill["fill_price"] == pytest.approx(118.99 * 0.9985)
        assert entry["quote_received_at"] == (START - age).isoformat()
    else:
        assert trade["entry_quote_source"] == trade["exit_quote_source"] == "ASSUMED"
        assert entry["fill_price"] == pytest.approx(100 * 1.011)
        assert exit_fill["fill_price"] == pytest.approx(120 * 0.989)
        assert entry["quote_received_at"] is None
