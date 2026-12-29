import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import shadow_candidates as sc  # noqa: E402

ROW = {"trades": 40, "net": 100, "max_drawdown_usd": 50, "net_to_drawdown": 2, "avg_loss": -5, "avg_win": 9,
       "cost_to_gross": 0.4}
BEST = {"net": -10, "max_drawdown_usd": 60}


@pytest.mark.parametrize(("change", "failed"), [
    ({}, []), ({"net": -5}, ["net"]), ({"trades": 29}, ["trades"]), ({"cost_to_gross": 0.6}, ["cost"]),
    ({"avg_loss": -9.5}, ["loss_smaller_than_win"]),
    ({"max_drawdown_usd": 90, "net_to_drawdown": 0.9}, ["drawdown"]),
])
def test_conditions(change, failed):
    assert sc.failures(ROW | change, BEST) == failed


def test_modified_exits_keep_the_entry_signal():
    class Base:
        name = "base"

        def compute(self, frame):
            return frame.assign(stop_dist=2.0, tp_dist=4.0, long_entry=True, exit_long=True)

    frame = pd.DataFrame({"close": np.full(5, 100.0)})
    three = sc.Modified(Base(), 1.5, 3, False).compute(frame)
    assert three.stop_dist.eq(3).all() and three.tp_dist.eq(9).all()
    assert three.long_entry.all() and not three.exit_long.any()
    # Without 200 days of history the filter cannot approve a trade.
    assert not sc.Modified(Base(), 1, None, True).compute(frame).long_entry.any()


def test_test_period_needs_a_written_election(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["x", "test", "--elected", "Z9"])
    with pytest.raises(SystemExit):
        sc.main()


@pytest.mark.parametrize("multiplier", [1, 2, 3, 5])
def test_every_leverage_level_really_trades(monkeypatch, multiplier):
    start = pd.Timestamp("2024-01-10", tz="UTC")
    clock = pd.date_range(start - 60 * sc.sl.HOUR, periods=400, freq="h")
    close = 100 + 0.01 * np.arange(400) + np.tile([0, 0.02], 200)
    frame = pd.DataFrame({"ts": clock, "open": close, "high": close + 0.03, "low": close - 0.03,
                          "close": close, "volume": 1e6, "dividend": np.nan, "split_ratio": np.nan})

    class Signal:
        name, warmup_bars, entry_indicators = "fixture", 1, ()

        def compute(self, bars):
            return bars.assign(atr=1.0, stop_dist=4.0, tp_dist=8.0, long_entry=bars.ts.eq(start),
                               short_entry=False, exit_short=False, exit_long=False)

    market = sc.MarketSeries("BTC/USD", sc.AssetClass.CRYPTO, sc.Timeframe.H1, frame, price_basis=sc.RAW)
    monkeypatch.setattr(sc, "markets_for", lambda start, cutoff, filled: [market])
    monkeypatch.setattr(sc.engine, "variants",
                        lambda: [sc.engine.Variant("trend_following-1-fixed", Signal())])
    row, trades = sc.replay("T1", start, clock[-1] + sc.sl.HOUR, multiplier)
    assert row["trades"] == 1 and row["liquidations"] == 0
    assert trades.notional.iloc[0] == pytest.approx(1500 * multiplier, rel=0.01)
    if multiplier > 1:
        assert row["costs"] > 1500 * multiplier * 0.0024  # Financing is charged on top.


def test_missing_hours_are_flat_and_cannot_be_traded():
    clock = pd.date_range("2024-01-01", periods=5, freq="h", tz="UTC")
    frame = pd.DataFrame({"ts": clock, "open": 1.0, "high": 3.0, "low": 0.5,
                          "close": [1.0, 2.0, 9.0, 4.0, 5.0],
                          "volume": 7.0})
    full = sc.fill_missing_hours(frame.drop(index=2).reset_index(drop=True))
    assert full.ts.tolist() == clock.tolist()
    assert full.loc[2, ["open", "high", "low", "close", "volume"]].tolist() == [2.0, 2.0, 2.0, 2.0, 0.0]
    assert full.drop(index=2).equals(frame.drop(index=2))


def test_only_impossible_opens_are_dropped():
    bars = pd.DataFrame({"open": [100, 101, 0.06, 102, 60, 61], "close": [101, 100, 101, 100, 61, 60]})
    assert sc.drop_impossible(bars).open.tolist() == [100, 101, 102, 60, 61]
