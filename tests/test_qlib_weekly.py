import pandas as pd
import pytest

from quant_ai.research.qlib_weekly import (
    PRIMARY_COST,
    annual_fit_masks,
    eligible_rows,
    simulate,
    top_three,
    total_return_labels,
    weekly_decisions,
)


def test_holiday_week_and_eligibility():
    sessions = pd.DatetimeIndex(["2026-11-23", "2026-11-25", "2026-11-27", "2026-12-01", "2026-12-03"])
    assert list(weekly_decisions(sessions)) == [sessions[2], sessions[4]]
    opens = pd.DataFrame({"SPY": [10.0] * 252 + [None, 10.0]})
    assert list(eligible_rows(opens)["SPY"].tail(3)) == [False, False, True]


def test_target_excludes_entry_dividend_and_includes_exit_dividend():
    opens = pd.Series([99.0, 100, 101, 101, 101, 101, 102])
    dividends = pd.Series([0.0, 10, 1, 0, 0, 0, 2])
    label = total_return_labels(opens, dividends)
    assert label.iloc[0] == pytest.approx(0.05)
    assert label.iloc[1:].isna().all()


def test_annual_fit_purges_crossing_labels_and_future_early_stop_rows():
    starts = pd.to_datetime(["2018-12-19", "2018-12-27", "2019-01-04", "2020-12-23", "2020-12-31"])
    ends = pd.to_datetime(["2018-12-28", "2019-01-07", "2019-01-11", "2021-01-04", "2021-01-11"])
    train, early = annual_fit_masks(starts, ends, pd.Timestamp("2021-01-08"))
    assert list(train) == [True, False, False, False, False]
    assert list(early) == [False, False, True, True, False]


def test_top_three_uses_cost_hurdle_and_frozen_tie_order():
    assert top_three({"SPY": 2 * PRIMARY_COST}, PRIMARY_COST) == ()
    assert top_three({"DIA": 0.01, "QQQ": 0.01, "SPY": 0.01, "IWM": -0.01}, PRIMARY_COST) == (
        "SPY",
        "QQQ",
        "DIA",
    )
    assert top_three({"SPY": 0.001, "QQQ": -0.1, "IWM": -0.2}, PRIMARY_COST) == ("SPY", "QQQ", "IWM")


def test_rotating_keeps_lot_and_credits_dividends_only_to_prior_holdings():
    dates = pd.date_range("2021-01-04", periods=4)
    opens = pd.DataFrame({"SPY": [10.0, 12, 15, 20], "QQQ": [20.0] * 4, "IWM": [25.0] * 4}, index=dates)
    dividends = opens * 0
    dividends.loc[dates[0:2], "SPY"] = 1.0
    dividends.loc[dates[1], "QQQ"] = 2.0
    targets = {dates[0]: ("SPY", "QQQ"), dates[1]: ("SPY", "IWM"), dates[2]: ("SPY", "IWM")}
    result = simulate(opens, opens, dividends, targets, PRIMARY_COST)
    spy = [trade for trade in result.trades if trade["symbol"] == "SPY"]
    assert len(spy) == 1
    assert spy[0]["entry_date"] == "2021-01-04"
    assert spy[0]["exit_date"] == "2021-01-07"
    assert spy[0]["dividends"] == pytest.approx(spy[0]["units"])
    assert spy[0]["gross_return"] == pytest.approx(1.1)
    qqq = next(trade for trade in result.trades if trade["symbol"] == "QQQ")
    assert qqq["dividends"] == pytest.approx(2 * qqq["units"])
    assert sum(trade["net_pnl"] for trade in result.trades) == pytest.approx(result.equity.iloc[-1] - 100)


def test_equal_weight_rebalances_existing_names_with_cost_and_liquidates():
    dates = pd.date_range("2021-01-04", periods=3)
    opens = pd.DataFrame({"SPY": [10.0, 20, 20], "QQQ": [20.0, 20, 20]}, index=dates)
    targets = dict.fromkeys(dates[:2], ("SPY", "QQQ"))
    result = simulate(opens, opens, opens * 0, targets, PRIMARY_COST, equal_weight=True)
    second = [fill for fill in result.fills if fill["date"] == "2021-01-05"]
    assert [(fill["symbol"], fill["side"]) for fill in second] == [("SPY", "SELL"), ("QQQ", "BUY")]
    assert second[0]["units_after"] * 20 == pytest.approx(second[1]["units_after"] * 20)
    assert all(fill["units_after"] == 0 for fill in result.fills[-2:])
    assert 149 < result.equity.iloc[-1] < 150
