import importlib
from pathlib import Path

import pandas as pd
import pytest


@pytest.fixture(scope="module")
def trend():
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(scripts))
        yield importlib.import_module("research_btc_trend")


def utc(value):
    return pd.Timestamp(value, tz="UTC")


def frame(rows):
    return pd.DataFrame(
        [(utc(timestamp), open_, close) for timestamp, open_, close in rows],
        columns=["ts", "open", "close"],
    ).sort_values("ts", ignore_index=True)


def signal_history():
    dates = pd.date_range(end=utc("2024-01-01 23:00"), periods=200, freq="D")
    return [
        (date.tz_localize(None), 100, 100 if i < 199 else 120)
        for i, date in enumerate(dates)
    ]


def evaluate(trend, bars, start="2024-01-01", end="2024-01-03", window="train"):
    return trend.evaluate_window(
        window, utc(start), utc(end), trend.daily_closes(bars), bars.set_index("ts").open,
    )


def test_costs_use_both_raw_notionals(trend):
    bars = frame([
        ("2024-01-01 23:00", 100, 100),
        ("2024-01-02 00:00", 100, 100),
        ("2024-01-02 01:00", 100, 100),
        ("2024-01-02 02:00", 150, 150),
    ]).set_index("ts")
    position = tuple(bars.index[:2])
    flat = trend.closed_trade("train", "trend_sma200", position, bars.index[2], bars.open, "test")
    assert flat["modeled_cost_usd"] == pytest.approx(0.33)
    assert flat["net_usd"] == pytest.approx(-0.33)
    gain = trend.closed_trade("train", "trend_sma200", position, bars.index[3], bars.open, "test")
    assert gain["gross_usd"] == pytest.approx(7.5)
    assert gain["slippage_usd"] == pytest.approx(15 * 2.5 * 0.0015)
    assert gain["spread_usd"] == pytest.approx(15 * 2.5 * 0.0095)
    assert gain["net_usd"] == pytest.approx(7.0875)


def test_daily_close_uses_23_and_missing_23_produces_no_decision(trend):
    bars = frame(signal_history() + [
        ("2024-01-01 22:00", 100, 900),
        ("2024-01-02 00:00", 110, 120),
        ("2024-01-02 22:00", 110, 130),
        ("2024-01-03 00:00", 110, 130),
    ])
    _, decisions, _ = evaluate(trend, bars, end="2024-01-03 01:00")
    first, missing = decisions[:2]
    assert first["close"] == 120
    assert first["target"] == "LONG"
    assert pd.isna(missing["close"])
    assert pd.isna(missing["sma200"])
    assert missing["target"] == missing["action"] == ""
    assert missing["state_before"] == "LONG"
    assert "missing_daily_close" in missing["flags"]


def test_sma_requires_200_consecutive_daily_closes(trend):
    bars = frame(signal_history())
    daily = trend.daily_closes(bars)
    assert pd.isna(daily.sma200.iloc[-2])
    assert daily.sma200.iloc[-1] == pytest.approx(100.1)
    gapped = bars.drop(bars.index[5])
    daily = trend.daily_closes(gapped)
    assert len(daily) == 200
    assert daily.sma200.isna().all()
    _, decisions, trades = evaluate(trend, gapped, end="2024-01-02")
    assert decisions[0]["flags"] == "insufficient_history"
    assert decisions[0]["action"] == ""
    assert trades == []


@pytest.mark.parametrize(("delay", "enters"), [(0, True), (6, True), (7, False)])
def test_next_day_open_and_six_hour_skip(trend, delay, enters):
    bars = frame(signal_history() + [
        (f"2024-01-02 {delay:02d}:00", 110, 777),
        ("2024-01-02 12:00", 115, 800),
    ])
    _, decisions, trades = evaluate(trend, bars)
    decision = decisions[0]
    if enters:
        assert decision["action"] == "enter"
        assert decision["flags"] == ""
        assert {trade["strategy"] for trade in trades} == {"buy_and_hold", "trend_sma200"}
        for trade in trades:
            assert trade["signal_at"] == utc("2024-01-01 23:00")
            assert trade["entered_at"] == utc(f"2024-01-02 {delay:02d}:00")
            assert trade["entry_usd"] == 110
    else:
        assert decision["action"] == "stay cash"
        assert decision["flags"] == "execution_bar_missing"
        assert trades == []


def test_forced_close_and_hourly_open_marks(trend):
    bars = frame(signal_history() + [
        ("2024-01-02 00:00", 100, 800),
        ("2024-01-02 01:00", 130, 700),
        ("2024-01-02 02:00", 80, 600),
        ("2024-01-02 03:00", 110, 500),
        ("2024-01-02 04:00", 500, 400),
    ])
    summary, _, trades = evaluate(trend, bars, end="2024-01-02 04:00")
    assert len(trades) == 2
    for trade in trades:
        assert trade["exited_at"] == utc("2024-01-02 03:00")
        assert trade["exit_usd"] == 110
        assert trade["exit_reason"] == "forced_window_close"
    trend_summary = summary[-1]
    assert trend_summary["max_drawdown_usd"] == pytest.approx(15 * (1.3 - 0.8) * (1 - 0.011))
    assert trend_summary["exposure_pct_hours"] == pytest.approx(100 * 3 / 28)


def test_window_starts_flat_with_lookback_but_without_pending_entry(trend):
    bars = frame(signal_history() + [
        ("2024-01-02 00:00", 110, 800),
        ("2024-01-02 23:00", 110, 125),
        ("2024-01-03 00:00", 115, 800),
        ("2024-01-03 01:00", 116, 800),
    ])
    _, prior_decisions, prior_trades = evaluate(trend, bars, end="2024-01-02")
    assert prior_decisions[0]["flags"] == "execution_bar_missing"
    assert prior_trades == []
    _, decisions, trades = evaluate(trend, bars, start="2024-01-02", end="2024-01-03 02:00")
    assert decisions[0]["state_before"] == "CASH"
    assert decisions[0]["action"] == "enter"
    assert all(trade["entered_at"] == utc("2024-01-03") for trade in trades)


def test_cash_target_exits_at_next_day_open(trend):
    bars = frame(signal_history() + [
        ("2024-01-02 00:00", 100, 800),
        ("2024-01-02 23:00", 110, 80),
        ("2024-01-03 00:00", 90, 800),
        ("2024-01-03 01:00", 85, 800),
    ])
    _, decisions, trades = evaluate(trend, bars, end="2024-01-03 02:00")
    assert decisions[1]["state_before"] == "LONG"
    assert decisions[1]["target"] == "CASH"
    assert decisions[1]["action"] == "exit"
    assert trades[-1]["exited_at"] == utc("2024-01-03")
    assert trades[-1]["exit_reason"] == "at_or_below_sma200"


def test_buy_and_hold_starts_after_first_sma_eligible_decision(trend):
    bars = frame(signal_history() + [("2024-01-02 00:00", 110, 110)])
    _, decisions, trades = evaluate(trend, bars, start="2023-12-31", end="2024-01-02 01:00")
    assert decisions[0]["flags"] == "insufficient_history"
    benchmark = next(trade for trade in trades if trade["strategy"] == "buy_and_hold")
    assert benchmark["entered_at"] == utc("2024-01-02 00:00")


@pytest.mark.parametrize("timestamp", ["2026-11-29 21:00", "2026-11-30 00:00"])
def test_holdout_guard_rejects_boundary_and_later_bars(trend, timestamp):
    bars = frame([("2026-11-29 20:00", 100, 100), (timestamp, 100, 100)])
    with pytest.raises(ValueError, match="reserved future holdout"):
        trend.daily_closes(bars)
    with pytest.raises(ValueError, match="reserved future holdout"):
        trend.evaluate_window(
            "historical_test", utc("2026-11-29"), trend.SNAPSHOT_END,
            trend.daily_closes(bars.iloc[:1]), bars.set_index("ts").open,
        )


def test_gates_and_strict_benchmark_comparison(trend):
    benchmark = {"net_usd": 1.0, "net_to_drawdown": 0.1}
    passing = {"trades": 3, "net_usd": 2.0, "max_drawdown_usd": 15, "net_to_drawdown": 2 / 15}
    assert trend.failed_gates(passing, benchmark) == []
    assert trend.failed_gates({**passing, "net_to_drawdown": 0.1}, benchmark) == [
        "net/drawdown <= buy-and-hold",
    ]
    failing = {"trades": 2, "net_usd": 0, "max_drawdown_usd": 16, "net_to_drawdown": 0}
    assert trend.failed_gates(failing, benchmark) == [
        "trades < 3", "net P&L <= $0", "drawdown > $15", "net/drawdown <= buy-and-hold",
    ]


@pytest.mark.parametrize("benchmark_net", [0, -1])
def test_nonpositive_benchmark_requires_positive_trend_ratio(trend, benchmark_net):
    benchmark = {"net_usd": benchmark_net, "net_to_drawdown": benchmark_net}
    stats = {"trades": 3, "net_usd": 1, "max_drawdown_usd": 1, "net_to_drawdown": 1}
    assert trend.failed_gates(stats, benchmark) == []
    assert trend.failed_gates({**stats, "net_to_drawdown": 0}, benchmark) == ["net/drawdown <= 0"]
