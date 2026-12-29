import importlib
import math
from pathlib import Path

import pandas as pd
import pytest


@pytest.fixture(scope="module")
def ar3():
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(scripts))
        yield importlib.import_module("research_btc_ar3")


def utc(value):
    return pd.Timestamp(value, tz="UTC")


def hourly_returns(returns, start="2024-01-01"):
    rows = []
    for index, log_return in enumerate(returns):
        opened_at = utc(start) + pd.Timedelta(hours=12 * index)
        # Vary the opens so a close-to-close implementation gives different returns.
        entry = 100.0 + index * 10
        for hour in range(12):
            rows.append((
                opened_at + pd.Timedelta(hours=hour),
                entry if hour == 0 else entry + 1,
                entry * math.exp(log_return) if hour == 11 else entry + 2,
            ))
    return pd.DataFrame(rows, columns=["ts", "open", "close"])


def fixed_model(intercept=0.0, coefficients=(1.0, 2.0, 3.0)):
    return {"intercept": intercept, "coefficients": dict(zip(("r1", "r2", "r3"), coefficients, strict=True))}


def window(ar3, hourly, model, start="2024-01-01", end="2024-01-07", name="validation"):
    return ar3.evaluate_window(name, utc(start), utc(end), ar3.build_bars(hourly), model)


def test_utc_bar_anchors_and_missing_hour(ar3):
    hourly = hourly_returns([0.1, 0.2, 0.3, 0.4]).drop(index=[0, 16])
    hourly["ts"] = hourly.ts.dt.tz_convert("Asia/Kolkata")
    bars = ar3.build_bars(hourly)
    assert list(bars.index) == list(pd.date_range(utc("2024-01-01"), periods=4, freq="12h"))
    assert bars.log_return.isna().tolist() == [True, True, False, False]
    assert bars.loc[utc("2024-01-02"), ["open", "close", "log_return"]].to_list() == pytest.approx([
        120, 120 * math.exp(0.3), 0.3,
    ])


def test_lags_cross_windows_but_never_use_the_current_or_later_bar(ar3):
    hourly = hourly_returns([0.01, 0.02, -0.03, 0.04, -0.05, 0.06])
    model = fixed_model(intercept=-0.1)
    start = "2024-01-02 08:00"
    _, decisions, trades = window(ar3, hourly, model, start=start)
    changed = hourly_returns([0.01, 0.02, -0.03, -0.6, 0.5, 0.4])
    _, changed_decisions, _ = window(ar3, changed, model, start=start)
    first = decisions[0]
    assert first == changed_decisions[0]
    assert first["bar_open"] == utc("2024-01-02 12:00")
    assert [first[key] for key in ("r1", "r2", "r3")] == pytest.approx([-0.03, 0.02, 0.01])
    assert first["forecast"] == pytest.approx(-0.06)
    assert first[f"action_{ar3.PRIMARY}"] == "SHORT"
    for strategy in ("ar3_long_only_futures", "ar3_long_only_robinhood"):
        assert first[f"action_{strategy}"] == "CASH"
        assert first[f"reason_{strategy}"] == "cash_long_only"
    short = next(trade for trade in trades if trade["strategy"] == ar3.PRIMARY)
    assert short["signal_at"] == short["entered_at"] == first["bar_open"]
    assert short["exited_at"] == utc("2024-01-03")
    assert short["forecast_bps"] == pytest.approx(-600)
    assert short["gross_usd"] < 0


def test_invalid_bar_and_three_following_lag_gaps_are_logged(ar3):
    hourly = hourly_returns([0.1] * 10).drop(index=12 * 4 + 6)
    _, decisions, _ = window(ar3, hourly, fixed_model())
    assert [decision["reason"] for decision in decisions[3:9]] == [
        "long", "missing_bar", "missing_lag", "missing_lag", "missing_lag", "long",
    ]
    assert math.isfinite(decisions[4]["forecast"])
    assert math.isnan(decisions[5]["forecast"])


def test_plain_ols_fits_only_complete_train_targets(ar3):
    intercept = 0.007
    coefficients = (0.35, -0.23, 0.54)
    returns = [0.1, -0.04, 0.12]
    for _ in range(12):
        lags = returns[-3:][::-1]
        returns.append(intercept + sum(c * lag for c, lag in zip(coefficients, lags, strict=True)))
    start = utc("2024-01-01")
    end = utc("2024-01-07 12:00")
    hourly = hourly_returns(returns)
    model = ar3.fit_model(ar3.build_bars(hourly), start, end)
    # The target closing exactly at end is excluded, as are all targets after it.
    changed = hourly_returns(returns[:12] + [-0.7, 0.6, 0.9])
    assert ar3.fit_model(ar3.build_bars(changed), start, end) == model
    assert model["train_rows"] == 9
    assert model["intercept"] == pytest.approx(intercept)
    assert list(model["coefficients"].values()) == pytest.approx(coefficients)
    assert model["train_r2"] == pytest.approx(1.0)


def test_window_exit_exclusive_and_zero_forecast_benchmark_eligibility(ar3):
    hourly = hourly_returns([0.05] * 8).drop(index=4 * 12 + 8)
    _, decisions, trades = window(ar3, hourly, fixed_model(coefficients=(0, 0, 0)), end="2024-01-05")
    assert decisions[3]["reason"] == "zero_forecast"
    assert decisions[7]["reason"] == "window_end"
    assert not {trade["strategy"] for trade in trades} - set(ar3.BENCHMARKS)
    benchmark = next(trade for trade in trades if trade["strategy"] == "buy_and_hold_futures")
    assert benchmark["entered_at"] == utc("2024-01-02 12:00")
    assert benchmark["exited_at"] == utc("2024-01-03")
    assert benchmark["entry_usd"] == 130
    assert benchmark["forecast_bps"] is None


def test_benchmark_funding_counts_elapsed_periods_across_missing_bars(ar3):
    hourly = hourly_returns([0.01] * 11).drop(index=4 * 12 + 8)
    _, _, trades = window(ar3, hourly, fixed_model())
    futures, spot = trades[:2]
    assert futures["entered_at"] == spot["entered_at"] == utc("2024-01-02 12:00")
    assert futures["exited_at"] == spot["exited_at"] == utc("2024-01-06 12:00")
    assert futures["funding_usd"] == pytest.approx(8 * 15 * 0.00015)
    assert spot["funding_usd"] == 0


@pytest.mark.parametrize(
    ("scenario", "side", "exit_", "gross", "fee_bps", "slippage_bps", "spread_bps", "funding_bps"),
    [
        ("futures", "SHORT", 80, 3, 5, 5, 0, 1.5),
        ("futures", "SHORT", 120, -3, 5, 5, 0, 1.5),
        ("futures", "LONG", 120, 3, 5, 5, 0, 1.5),
        ("robinhood", "LONG", 120, 3, 0, 15, 95, 0),
    ],
)
def test_short_sign_and_per_side_costs(
    ar3, scenario, side, exit_, gross, fee_bps, slippage_bps, spread_bps, funding_bps,
):
    trade = ar3.closed_trade(
        "validation", ar3.PRIMARY, scenario, utc("2024-01-01"), utc("2024-01-01 12:00"), side, 0.02,
        100, exit_,
    )
    raw_notional = 15 + 15 * exit_ / 100
    assert trade["gross_usd"] == pytest.approx(gross)
    assert trade["fee_usd"] == pytest.approx(raw_notional * fee_bps / 10_000)
    assert trade["slippage_usd"] == pytest.approx(raw_notional * slippage_bps / 10_000)
    assert trade["spread_usd"] == pytest.approx(raw_notional * spread_bps / 10_000)
    assert trade["funding_usd"] == pytest.approx(15 * funding_bps / 10_000)
    assert trade["cost_usd"] == pytest.approx(
        (raw_notional * (fee_bps + slippage_bps + spread_bps) + 15 * funding_bps) / 10_000,
    )
    assert trade["net_usd"] == pytest.approx(gross - trade["cost_usd"])


def test_drawdown_marks_closed_net_from_zero_and_running_peak(ar3):
    assert ar3.trade_drawdown([{"net_usd": -2}, {"net_usd": 1}]) == 2
    assert ar3.trade_drawdown([{"net_usd": net} for net in [-2, 5, -1, -3, 7]]) == 4
    assert ar3.trade_drawdown([]) == 0
    hourly = hourly_returns([0.1] * 10)
    hourly.loc[50, "close"] = 1
    summaries, _, _ = window(ar3, hourly, fixed_model())
    summary = {row["strategy"]: row for row in summaries}
    assert summary[ar3.PRIMARY]["max_drawdown_usd"] == 0
    assert summary[ar3.PRIMARY]["hit_rate"] == 1
    assert summary["buy_and_hold_futures"]["max_drawdown_usd"] == 0
    assert summary["buy_and_hold_futures"]["net_to_drawdown"] == math.inf
    assert "net/drawdown <= buy-and-hold" in summary[ar3.PRIMARY]["failed_gates"]


@pytest.mark.parametrize("timestamp", ["2026-11-29 21:00", "2026-11-30 00:00"])
def test_holdout_guard_rejects_boundary_and_later_bars(ar3, timestamp):
    hourly = hourly_returns([0.01])
    hourly.loc[hourly.index[-1], "ts"] = utc(timestamp)
    with pytest.raises(ValueError, match="reserved future holdout"):
        ar3.build_bars(hourly)
    bars = ar3.build_bars(hourly.iloc[:-1])
    bars.loc[utc(timestamp)] = bars.iloc[-1]
    with pytest.raises(ValueError, match="reserved future holdout"):
        ar3.fit_model(bars, utc("2024-01-01"), utc("2024-01-02"))
    with pytest.raises(ValueError, match="reserved future holdout"):
        ar3.evaluate_window("historical_test", utc("2024-01-01"), ar3.SNAPSHOT_END, bars, fixed_model())


def test_wrong_snapshot_hash_blocks_parquet_loader(ar3, tmp_path, monkeypatch):
    wrong_snapshot = tmp_path / "wrong.parquet"
    wrong_snapshot.write_bytes(b"unregistered snapshot")
    monkeypatch.setattr(ar3.original, "SNAPSHOT", wrong_snapshot)

    def unexpected_read():
        pytest.fail("The parquet loader ran before snapshot authentication")

    monkeypatch.setattr(ar3.original, "load_research_rows", unexpected_read)
    with pytest.raises(ValueError, match="Snapshot differs"):
        ar3.load_snapshot()


@pytest.mark.parametrize("window_name", ["train", "validation", "historical_test"])
def test_only_primary_out_of_sample_is_gated(ar3, window_name):
    summaries, _, _ = window(ar3, hourly_returns([0.1] * 9), fixed_model(), name=window_name)
    assert [row["strategy"] for row in summaries if row["passes"] is not None] == (
        [] if window_name == "train" else [ar3.PRIMARY]
    )


def test_gates_and_strict_benchmark_comparison(ar3):
    benchmark = {"net_usd": 1, "net_to_drawdown": 0.1}
    passing = {"trades": 30, "net_usd": 2, "max_drawdown_usd": 15, "net_to_drawdown": 2 / 15}
    assert ar3.failed_gates(passing, benchmark) == []
    assert ar3.failed_gates({**passing, "net_to_drawdown": 0.1}, benchmark) == [
        "net/drawdown <= buy-and-hold",
    ]
    failing = {"trades": 29, "net_usd": 0, "max_drawdown_usd": 16, "net_to_drawdown": 0}
    assert ar3.failed_gates(failing, benchmark) == [
        "trades < 30", "net P&L <= $0", "drawdown > $15", "net/drawdown <= buy-and-hold",
    ]


@pytest.mark.parametrize("benchmark_net", [0, -1])
def test_nonpositive_benchmark_requires_positive_ratio(ar3, benchmark_net):
    benchmark = {"net_usd": benchmark_net, "net_to_drawdown": benchmark_net}
    stats = {"trades": 30, "net_usd": 1, "max_drawdown_usd": 1, "net_to_drawdown": 1}
    assert ar3.failed_gates(stats, benchmark) == []
    for ratio in [0, -1]:
        assert ar3.failed_gates({**stats, "net_to_drawdown": ratio}, benchmark) == ["net/drawdown <= 0"]
