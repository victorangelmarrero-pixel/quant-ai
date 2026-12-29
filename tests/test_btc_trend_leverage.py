import importlib
import math
from pathlib import Path

import pandas as pd
import pytest


@pytest.fixture(scope="module")
def study():
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(scripts))
        yield importlib.import_module("research_btc_trend_leverage")


def utc(value):
    return pd.Timestamp(value, tz="UTC")


def market(hours=49, closes=(106,)):
    decision_at = utc("2024-01-01 23:00")
    times = pd.date_range(decision_at, periods=hours, freq="h")
    decisions = pd.DataFrame({
        "close": list(closes), "sma200": 100.0,
    }, index=pd.date_range(decision_at, periods=len(closes), freq="D"))
    bars = pd.DataFrame({"open": 100.0, "low": 100.0}, index=times)
    return bars, decisions


@pytest.mark.parametrize("leverage", [1, 2, 3])
def test_fixed_notional_scaled_execution_costs_and_hourly_financing(study, leverage):
    bars, days = market()
    bars.loc[bars.index[-1], ["open", "low"]] = [110, 1]
    # Financing continues across a missing bar. The low after the closing fill is irrelevant.
    bars = bars.drop(bars.index[10])
    trades, _ = study.simulate("validation", "trend200", leverage, bars, days)
    trade, = trades
    gross = 1.5 * leverage
    cost = 15 * leverage * 2.1 * 0.003
    interest = (leverage - 1) * 15 * 0.10 * 47 / (365 * 24)
    assert trade["notional_usd"] == 15 * leverage
    assert trade["gross_usd"] == pytest.approx(gross)
    assert trade["fee_slippage_usd"] == pytest.approx(cost)
    assert trade["financing_usd"] == pytest.approx(interest)
    assert trade["net_usd"] == pytest.approx(gross - cost - interest)
    assert trade["exit_reason"] == "forced_window_close"
    assert trade["exited_at"] == bars.index[-1]


def test_hourly_low_liquidates_and_hysteresis_restarts_from_cash(study):
    bars, days = market(80, (106, 100, 106))
    bars.loc[bars.index[8], "low"] = 50.5
    bars.loc[bars.index[9], "low"] = 50.3
    trades, drawdown = study.simulate("validation", "trend200_band5", 2, bars, days)
    first, second = trades
    assert first["exited_at"] == bars.index[9]
    assert first["exit_usd"] == 50.3
    assert first["financing_usd"] == pytest.approx(15 * 0.10 * 8 / (365 * 24))
    # Exit costs push equity below maintenance while equity is still positive.
    no_exit_cost = 15 + first["gross_usd"] - first["financing_usd"]
    marked_notional = 30 * 0.503
    assert 0 < no_exit_cost - marked_notional * 0.003 < marked_notional * 0.005 < no_exit_cost
    assert first["exit_reason"] == "liquidated"
    assert first["net_usd"] == -15
    assert second["signal_at"] == days.index[2]
    assert second["entered_at"] == days.index[2] + pd.Timedelta(hours=1)
    assert drawdown > 15  # There is a fresh round-trip cost after re-entry.


def test_unlevered_position_survives_98_percent_intrabar_drop(study):
    bars, days = market()
    bars.loc[bars.index[1], "low"] = 2
    trades, drawdown = study.simulate("train", "trend200", 1, bars, days)
    trade, = trades
    assert trade["exit_reason"] == "forced_window_close"
    assert drawdown == pytest.approx(15 * 0.98 + 15 * 1.02 * 0.003)


def test_drawdown_uses_net_low_marks_and_actual_exit(study):
    bars, days = market(49, (106, 90))
    bars.loc[bars.index[2], ["open", "low"]] = [130, 120]
    bars.loc[bars.index[3], "low"] = 90
    bars.loc[bars.index[25], ["open", "low"]] = [110, 1]
    trades, drawdown = study.simulate("validation", "trend200", 2, bars, days)
    trade, = trades
    assert trade["exit_reason"] == "at_or_below_sma200"
    assert trade["exited_at"] == bars.index[25]
    assert trade["exit_usd"] == 110
    assert drawdown == pytest.approx(30 * 0.3 * (1 - 0.003) + 15 * 0.10 / (365 * 24))


def test_profit_factor_cost_fragility_and_positive_exit_years(study):
    trades = [
        {
            "exited_at": utc(f"{year}-01-01"),
            "net_usd": net, "gross_usd": net + 0.75,
            "fee_slippage_usd": 0.5, "financing_usd": 0.25, "exit_reason": "below_band",
        }
        for year, net in [(2022, 3), (2023, -2), (2024, 2), (2024, -3)]
    ]
    stats = study.summarize("trend200_band5", 2, "full_history", trades, 4)
    assert stats["profit_factor"] == 1
    assert stats["positive_years"] == 1
    assert stats["years_with_trades"] == 3
    assert stats["avg_gross_per_trade"] == stats["avg_cost_per_trade"] == 0.75
    assert stats["cost_to_gross"] == 1
    assert stats["fragile"] is True
    assert math.isinf(study.summarize("trend200_band5", 2, "train", trades[:1], 0)["profit_factor"])
    assert study.summarize("trend200_band5", 2, "train", [], 0)["profit_factor"] == 0


def test_leverage_gates_require_both_windows_and_allow_equal_ratios(study):
    rows = pd.DataFrame([
        {
            "rule": rule, "leverage": leverage, "period": period, "liquidations": 0,
            "max_drawdown_usd": 15.0, "net_usd": float(leverage), "net_to_drawdown": 0.2,
        }
        for rule in study.RULES for leverage in study.LEVERAGES for period in study.GATE_PERIODS
    ])
    failing = rows.leverage.eq(3) & rows.period.eq("historical_test")
    rows.loc[failing, ["liquidations", "max_drawdown_usd", "net_usd", "net_to_drawdown"]] = [
        1, 15.01, 1, 0.19,
    ]
    gates = study.leverage_gates(rows)
    assert gates.passes.tolist() == [True, False, True, False]
    assert gates.loc[1, "failed_gates"].split(" | ") == [
        "historical_test: liquidations != 0", "historical_test: drawdown > $15",
        "historical_test: net <= 1x", "historical_test: net/drawdown < 1x",
    ]


@pytest.mark.parametrize("at", ["2026-11-29 21:00", "2026-11-30 00:00"])
def test_holdout_guard_runs_before_reading_prices(study, at):
    frame = pd.DataFrame({"ts": [utc("2026-11-29 20:00"), utc(at)]})
    with pytest.raises(ValueError, match="reserved future holdout"):
        study.backtest(frame)
