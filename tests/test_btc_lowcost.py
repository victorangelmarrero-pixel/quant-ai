import importlib
import json
import math
from pathlib import Path

import pandas as pd
import pytest


@pytest.fixture(scope="module")
def lowcost():
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(scripts))
        yield importlib.import_module("research_btc_lowcost")


def utc(value):
    return pd.Timestamp(value, tz="UTC")


def test_exchange_cost_uses_both_raw_notionals(lowcost):
    fee, slippage = lowcost.exchange_cost(1.0)
    assert (fee, slippage) == pytest.approx((0.075, 0.015))
    assert fee + slippage == pytest.approx(0.09)
    assert lowcost.exchange_cost(1.5) == pytest.approx((0.09375, 0.01875))


def test_band_hysteresis_with_strict_thresholds(lowcost):
    dates = pd.date_range(utc("2024-01-01"), periods=8, freq="D")
    days = pd.DataFrame({"close": [104, 105, 106, 101, 95, 94, 101, 107], "sma200": 100}, index=dates)
    opens = pd.Series(100.0, index=pd.date_range(dates[0], dates[-1] + pd.Timedelta(days=2), freq="h"))
    trades, decisions = lowcost.trend_trades(
        "validation", "trend200_band5", days, opens, lowcost.exchange_cost,
    )
    assert [row["action"] for row in decisions] == [
        "stay_cash", "stay_cash", "enter", "hold_long", "hold_long", "exit", "stay_cash", "enter",
    ]
    assert [row["reason"] for row in decisions] == [
        "inside_band_hold", "inside_band_hold", "above_band", "inside_band_hold",
        "inside_band_hold", "below_band", "inside_band_hold", "above_band",
    ]
    first, final = trades
    assert first["entered_at"] == dates[3]
    assert first["exited_at"] == dates[6]
    assert first["exit_reason"] == "below_band"
    assert final["exited_at"] == opens.index[-1]
    assert final["exit_reason"] == "forced_window_close"


def test_momentum_strict_hurdle_and_entry_allowed_at_previous_exit(lowcost):
    hour = pd.Timedelta(hours=1)
    times = pd.to_datetime(["2024-01-01 00:00", "2024-01-01 01:00",
                            "2024-01-01 02:00", "2024-01-01 13:00"], utc=True)
    rows = pd.DataFrame({
        "known_at": times, "entry_at": times + hour, "exit_at": times + 13 * hour,
        "entry": 100.0, "exit": 101.0,
    })
    forecasts = [math.log1p(value) for value in (0.006, 0.006001, 0.01, 0.006001)]
    trades, decisions = lowcost.momentum_trades("validation", rows, forecasts, lowcost.exchange_cost)
    assert [row["reason"] for row in decisions] == [
        "below_hurdle", "above_hurdle", "overlapping_position", "above_hurdle",
    ]
    assert json.loads(decisions[0]["inputs"]) == {"forecast_bps": 60.0}
    assert trades[0]["exited_at"] == trades[1]["entered_at"]


def test_ar3_strict_hurdle_and_actual_close_for_final_mark(lowcost):
    times = pd.date_range(utc("2024-01-01"), periods=3, freq="12h")
    bars = pd.DataFrame({"open": 100.0, "close": 101.0}, index=times)
    forecasts = [math.log1p(value) for value in (0.006, 0.006001, 0.01)]
    trades, decisions = lowcost.ar3_trades(
        "validation", times[0], times[-1] + pd.Timedelta(hours=12), bars, forecasts, lowcost.exchange_cost,
    )
    assert [row["reason"] for row in decisions] == ["below_hurdle", "above_hurdle", "window_end"]
    trade, = trades
    assert trade["entered_at"] == times[1]
    assert trade["exited_at"] == times[2]
    assert trade["exit_usd"] == 101.0
    opens = pd.Series([100.0, 120.0, 50.0], index=[times[1], times[1] + pd.Timedelta(hours=1), times[2]])
    assert lowcost.hourly_drawdown(trades, opens, lowcost.exchange_cost) == pytest.approx(
        15 * (1.20 - 1.01) * (1 - 0.003)
    )


def test_buy_and_hold_first_open_and_hourly_drawdown(lowcost):
    hours = pd.date_range(utc("2024-01-01 05:00"), periods=4, freq="h")
    opens = pd.Series([100.0, 130.0, 80.0, 110.0], index=hours)
    trades = lowcost.buy_and_hold("validation", opens, lowcost.exchange_cost)
    trade, = trades
    assert trade["entered_at"] == hours[0]
    assert trade["exited_at"] == hours[-1]
    assert trade["net_usd"] == pytest.approx(1.5 - 15 * 2.1 * 0.003)
    stats = lowcost.summarize(
        "validation", "buy_and_hold", trades, opens, hours[0], hours[-1] + pd.Timedelta(hours=1),
        lowcost.exchange_cost,
    )
    assert stats["max_drawdown_usd"] == pytest.approx(15 * (1.30 - 0.80) * (1 - 0.003))
    assert stats["exposure_pct_hours"] == 75


@pytest.mark.parametrize("at", ["2026-11-29 21:00", "2026-11-30 00:00"])
def test_holdout_guard_rejects_boundary_or_later_before_modeling(lowcost, at):
    hourly = pd.DataFrame({"ts": [utc("2026-11-29 20:00"), utc(at)]})
    with pytest.raises(ValueError, match="reserved future holdout"):
        lowcost.backtest(hourly, None, lowcost.exchange_cost)


def test_snapshot_hash_checked_before_loading(lowcost, monkeypatch, tmp_path):
    snapshot = tmp_path / "wrong.parquet"
    snapshot.write_bytes(b"not the frozen snapshot")
    monkeypatch.setattr(lowcost.original, "SNAPSHOT", snapshot)

    def unexpected_load():
        pytest.fail("Parquet loading preceded snapshot hash verification")

    monkeypatch.setattr(lowcost.original, "load_research_rows", unexpected_load)
    with pytest.raises(ValueError, match="Snapshot differs"):
        lowcost.load_snapshot()


@pytest.mark.parametrize(("variant", "minimum"), [
    ("trend200", 3), ("trend200_band5", 3), ("momentum12h_hurdle", 30), ("ar3_hurdle", 30),
])
def test_gates_and_strict_benchmark_comparison(lowcost, variant, minimum):
    benchmark = {"net_usd": 1, "net_to_drawdown": 0.1}
    stats = {"strategy": variant, "trades": minimum, "net_usd": 2, "max_drawdown_usd": 15,
             "net_to_drawdown": 2 / 15}
    assert lowcost.failed_gates(stats, benchmark) == []
    assert lowcost.failed_gates({**stats, "net_to_drawdown": 0.1}, benchmark) == [
        "net/drawdown <= buy-and-hold",
    ]
    assert lowcost.failed_gates({
        **stats, "trades": minimum - 1, "net_usd": 0, "max_drawdown_usd": 16, "net_to_drawdown": 0,
    }, benchmark) == [
        f"trades < {minimum}", "net P&L <= $0", "drawdown > $15", "net/drawdown <= buy-and-hold",
    ]


@pytest.mark.parametrize("benchmark_net", [0, -1])
@pytest.mark.parametrize("variant", ["trend200", "ar3_hurdle"])
def test_nonpositive_benchmark_requires_positive_ratio(lowcost, benchmark_net, variant):
    benchmark = {"net_usd": benchmark_net, "net_to_drawdown": benchmark_net}
    stats = {"strategy": variant, "trades": 30, "net_usd": 1, "max_drawdown_usd": 1, "net_to_drawdown": 1}
    assert lowcost.failed_gates(stats, benchmark) == []
    assert lowcost.failed_gates({**stats, "net_to_drawdown": 0}, benchmark) == ["net/drawdown <= 0"]
