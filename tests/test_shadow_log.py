import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant_ai.backtest.costs import AssetCosts
from quant_ai.backtest.engine import RAW, Entry, Fill, MarketSeries
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.phase7.engine import HOLD, Variant, _portfolio

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import shadow_log as shadow  # noqa: E402

START = pd.Timestamp("2024-06-29", tz="UTC")
HOUR = shadow.HOUR


def bars(count):
    return pd.DataFrame({
        "ts": pd.date_range(START - 60 * HOUR, periods=count, freq=HOUR),
        "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 10_000.0,
        "dividend": np.nan, "split_ratio": np.nan,
    })


class Strategy:
    name = "fixture"
    warmup_bars = 1
    entry_indicators = ()
    exit_long = False

    def compute(self, frame):
        return frame.assign(
            atr=1.0, stop_dist=10.0, tp_dist=20.0, long_entry=frame.ts.eq(START - HOUR),
            short_entry=False, exit_short=False, exit_long=self.exit_long & frame.ts.eq(START),
        )


@pytest.mark.parametrize("case", ["stop", "target", "stop_gap", "strategy_exit", "time_exit", "tail"])
def test_engine_parity(case):
    frame = bars(72)
    strategy = Strategy()
    if case == "stop":
        frame.loc[60, ["high", "low"]] = [121.0, 89.0]  # Adverse bracket first.
    elif case == "target":
        frame.loc[60, "high"] = 121.0
    elif case == "stop_gap":
        frame.loc[61, ["open", "low"]] = [88.0, 87.0]
    elif case == "strategy_exit":
        strategy.exit_long = True
        frame = frame.drop(index=61).reset_index(drop=True)  # Wait for the next observed open.
    end = START + (1 if case == "tail" else 10) * HOUR
    market = MarketSeries(
        "BTC/USD", AssetClass.CRYPTO, Timeframe.H1, frame.loc[frame.ts < end], price_basis=RAW,
    )
    results = {}
    book = _portfolio(
        [market], Variant("fixture", strategy), 100, START, end, {}, False, results, shadow.PROFILE
    )
    result = results[book["account_id"]]
    rows, shorts = shadow.collect(result, "fixture", strategy, [market], {market.symbol: frame}, START, end)
    assert not shorts
    row, = rows
    assert row["status"] == "executed"
    assert row["hypothetical_entry_at"] == START
    assert row["exit_reason"] == ("time_exit" if case == "tail" else case)
    if case in {"tail", "time_exit"}:
        assert row["hypothetical_exit_at"] == START + HOLD * HOUR
    assert len(result.trades) == (0 if case == "tail" else 1)


def test_real_trades_take_priority():
    def signal(start, end, status):
        return {
            "family": "fixture", "symbol": "BTC/USD", "status": status,
            "signal_at": START + start * HOUR, "entry_at": START + start * HOUR,
            "hypothetical_entry_at": START + start * HOUR, "hypothetical_exit_at": START + end * HOUR,
        }

    rows = [
        signal(0, 3, "rejected"), signal(2, 4, "executed"), signal(3, 4, "rejected"),
        signal(4, 6, "rejected"), signal(5, 6, "rejected"), signal(6, 8, "rejected"),
    ]
    shadow.select_trades(rows)
    assert [row["counted"] for row in rows] == [False, True, False, True, False, True]
    assert [row["repeated"] for row in rows] == [True, False, True, False, True, False]


def test_through_guard_and_forward_gap(tmp_path):
    through = date(2024, 6, 30)
    cutoff = shadow.cutoff_for(through)
    frame = bars(120).drop(index=62).reset_index(drop=True)
    path = tmp_path / "bars.parquet"
    frame.to_parquet(path)
    loaded = shadow.load_bars(path, cutoff)
    assert loaded.ts.max() == cutoff - HOUR
    ticks = list(loaded.itertuples(index=False))
    returns = shadow.forward_returns(ticks, 60, START)
    assert returns["fwd_1"] == 0
    assert returns["fwd_4"] is None
    assert shadow.forward_returns(ticks, len(ticks) - 1, cutoff - HOUR)["fwd_1"] is None
    with pytest.raises(ValueError, match="--allow-test"):
        shadow.cutoff_for(date(2024, 7, 1))


def test_cost_arithmetic():
    frame = bars(62)
    frame.loc[60, "high"] = 120.0
    cost = AssetCosts(half_spread_bps=90, slippage_bps=10, fee_bps=25, commission_usd=0.10)
    outcome = shadow.simulate(
        list(frame.itertuples(index=False)), np.zeros(len(frame), dtype=bool), 60, START,
        Entry(90, 120, 0, ""), 20.0, cost,
    )
    buy = Fill("X", START, "buy", 0.2, 100, 101, cost.fee(0.2 * 101), "entry", "open")
    sell = Fill("X", START + HOUR, "sell", 0.2, 120, 118.8, cost.fee(0.2 * 118.8), "target", "close")
    costs = (buy.costs + sell.costs) / 20 * 10_000
    assert outcome.cost_bps == pytest.approx(costs)
    assert outcome.gross_bps == pytest.approx(2000)
    assert outcome.net_bps == pytest.approx(2000 - costs)


def test_week_bootstrap_determinism():
    dates = pd.Series([START, START + HOUR, START + pd.Timedelta(days=7)])
    index, weights = shadow.week_weights(dates)
    expected_index, expected_weights = shadow.week_weights(dates)
    assert index.tolist() == expected_index.tolist() == [0, 0, 1]
    np.testing.assert_array_equal(weights, expected_weights)
    ci = shadow.week_interval(np.array([10, 30, 50]), index, weights)
    assert ci == [20, 50]
