import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant_ai.backtest import carry
from quant_ai.backtest.engine import RAW, MarketSeries
from quant_ai.data.models import BAR_COLUMNS, AssetClass, Timeframe

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_shorts as rs  # noqa: E402

replay = rs.replay

START = pd.Timestamp("2020-01-06", tz="UTC")


class Down:
    """Signals one short at a chosen bar."""

    name, warmup_bars, entry_indicators = "trend_following", 1, ()

    def __init__(self, stop=4.0, target=8.0):
        self.stop, self.target = stop, target

    def params_dict(self):
        return {}

    def compute(self, frame):
        entry = pd.Series(frame.index == 60, index=frame.index)
        return pd.DataFrame({
            "close": frame.close, "atr": 1.0, "long_entry": False, "short_entry": entry, "exit_long": False,
            "exit_short": False, "stop_dist": self.stop, "tp_dist": self.target,
        })


def market(prices):
    """Flat small noise at 100 until bar 60, then the given opens."""
    close = np.concatenate([100 + 0.05 * (-1.0) ** np.arange(61), prices])
    opens = np.concatenate([[100], close[:-1]])
    opens[61:] = prices
    bars = pd.DataFrame({
        "ts": pd.date_range(START, periods=len(close), freq="h"), "open": opens, "close": close,
        "high": np.maximum(opens, close) + 0.05, "low": np.minimum(opens, close) - 0.05, "volume": 1e7,
    }).reindex(columns=BAR_COLUMNS)
    return MarketSeries("BTC/USD", AssetClass.CRYPTO, Timeframe.H1, bars, price_basis=RAW)


def run(monkeypatch, prices, strategy=None, form="D", missing=()):
    from types import SimpleNamespace

    monkeypatch.setattr(rs.engine, "variants", lambda: [
        SimpleNamespace(name="trend_following-1-fixed", strategy=strategy or Down())])
    series = market(np.asarray(prices, float))
    end = series.bars.ts.iloc[-1] + rs.HOUR
    series.bars = series.bars.drop(index=list(missing)).reset_index(drop=True)
    result = rs.simulate([series], "B1", form, START + 30 * rs.HOUR, end)
    trades = rs.trade_table(result)
    rs.verify(trades, False)
    return result, trades


def test_short_gains_when_price_falls_and_pays_every_cost(monkeypatch):
    _, trades = run(monkeypatch, [100, 99, 98, 97, 96, 95, 95, 95, 95, 95])
    trade = trades.iloc[0]
    assert trade.side == -1 and trade.reason == "time_exit"
    assert trade.coins * trade.entry_price == pytest.approx(1500)
    assert trade.gross == pytest.approx(75)
    # 20 bps a side on $1,500 in and $1,425 out, within the fee-on-fill rounding.
    assert trade.costs == pytest.approx(5.85, abs=0.01)
    assert trade.funding > 0
    assert trade.net == pytest.approx(75 - trade.costs - trade.funding)


def test_short_squeeze_exits_at_the_open_beyond_the_stop(monkeypatch):
    _, trades = run(monkeypatch, [100, 100, 112, 112, 112])
    trade = trades.iloc[0]
    assert trade.reason == "stop_gap" and trade.stop == pytest.approx(104.05)
    assert trade.exit_price == 112 and trade.gross == pytest.approx(-180)


def test_a_violent_squeeze_liquidates(monkeypatch):
    result, trades = run(monkeypatch, [100, 100, 170, 170, 170])
    assert result.liquidation_count == 1 and trades.reason.iloc[0] == "liquidation_gap"
    assert trades.net.iloc[0] < -1050


def test_long_only_forms_never_short(monkeypatch):
    for form in ("A", "B"):
        _, trades = run(monkeypatch, [100, 99, 98, 97], form=form)
        assert trades.empty


def test_funding_is_adverse_to_both_sides_and_restored():
    original = replay.funding_charge, carry.funding_charge
    with rs.adverse_funding():
        assert replay.funding_charge(1500, rs.PERP, -1) == replay.funding_charge(1500, rs.PERP, 1) == 0.15
    assert (replay.funding_charge, carry.funding_charge) == original
    assert carry.funding_charge(1500, rs.PERP, -1) == -0.15


def test_verify_rejects_overlap_and_a_stop_below_a_short():
    hours = pd.date_range(START, periods=4, freq="h")
    base = {"symbol": "BTC/USD", "side": -1, "reason": "stop", "bars": 2, "coins": 1.0, "entry_price": 100.0,
            "exit_price": 99.0, "stop": 104.0, "gross": 1.0, "costs": 0.4, "funding": 0.0, "net": 0.6}
    good = pd.DataFrame([base | {"entry_at": hours[0], "exit_at": hours[1]},
                         base | {"entry_at": hours[1], "exit_at": hours[2]}])
    rs.verify(good, False)
    with pytest.raises(AssertionError, match="overlapping"):
        rs.verify(good.assign(exit_at=[hours[2], hours[3]]), False)
    with pytest.raises(AssertionError, match="wrong side"):
        rs.verify(good.assign(stop=96.0), False)


def test_reserved_period_cannot_be_loaded():
    with pytest.raises(ValueError, match="reserved"):
        rs.load(START, pd.Timestamp("2026-11-29 01:00", tz="UTC"))


def test_yearly_accounts_cover_each_period_once():
    design, test = rs.periods_for("design"), rs.periods_for("test")
    assert design[0][1] == rs.PERIODS["design"][0] and design[-1][2] == test[0][1] == rs.PERIODS["design"][1]
    assert [year for year, *_ in test] == ["2024", "2025", "2026"] and test[-1][2] == rs.PERIODS["test"][1]


def test_every_condition_is_enforced():
    good = {"net": 100, "profit_factor": 1.5, "shorts": 40, "positive_years": 2, "years": {1: 1, 2: 1, 3: -1},
            "avg_loss": -5, "avg_win": 9, "worst_drawdown": 50, "net_to_drawdown": 2, "cost_to_gross": 0.4,
            "liquidations": 0}
    rows = {"A": good | {"net": 10}, "B": good | {"net": 20}, "C": good, "D": good | {"net": 5}}
    assert rs.failures(rows, 0.1) == []
    for name, change in {
        "net": {"net": 15}, "sample": {"shorts": 29}, "consistency": {"positive_years": 1},
        "loss_smaller_than_win": {"avg_loss": -9}, "drawdown": {"worst_drawdown": 60, "net_to_drawdown": 1},
        "cost": {"cost_to_gross": None}, "liquidations": {"liquidations": 1},
    }.items():
        assert rs.failures(rows | {"C": good | change}, 0.1) == [name]
    assert rs.failures(rows | {"D": good | {"net": -1}}, 0.1) == ["shorts_alone"]
    assert rs.failures(rows, 0.5) == ["correlation"]


def test_funding_is_still_charged_through_an_exchange_outage(monkeypatch):
    # Bars 63 to 82 are missing, so the payments of hours 64, 72 and 80 fall in the outage. The last
    # one, at hour 88, is due just before the exit at that open.
    _, trades = run(monkeypatch, [100.0] * 30, missing=range(63, 83))
    assert len(trades) == 1
    assert trades.funding.iloc[0] == pytest.approx(4 * 0.15, abs=0.01)


def test_private_engine_matches_the_shared_one_without_outages(monkeypatch):
    prices = [100, 99, 98, 97, 96, 95, 95, 95, 95, 95]
    _, private = run(monkeypatch, prices)
    monkeypatch.setattr(rs, "replay", rs.shared_engine)
    _, shared = run(monkeypatch, prices)
    pd.testing.assert_frame_equal(private, shared)
