from datetime import date

import pytest
from conftest import utc

from quant_ai.data import calendar as cal
from quant_ai.data.models import AssetClass, Timeframe


def test_2026_holidays():
    h = cal.holidays(2026)
    assert set(h) == {
        date(2026, 1, 1),
        date(2026, 1, 19),
        date(2026, 2, 16),
        date(2026, 4, 3),
        date(2026, 5, 25),
        date(2026, 6, 19),
        date(2026, 7, 3),
        date(2026, 9, 7),
        date(2026, 11, 26),
        date(2026, 12, 25),
    }


def test_observed_rules():
    assert date(2027, 12, 24) in cal.holidays(2027)  # Christmas on Saturday -> Friday
    assert date(2021, 12, 31) not in cal.holidays(2022)  # Saturday New Year: no observance
    assert date(2023, 1, 2) in cal.holidays(2023)  # Sunday New Year -> Monday


def test_dst_open_times():
    assert cal.session_bounds(date(2026, 10, 30))[0] == utc(2026, 10, 30, 13, 30)  # EDT
    assert cal.session_bounds(date(2026, 11, 2))[0] == utc(2026, 11, 2, 14, 30)  # EST
    assert cal.session_bounds(date(2026, 3, 6))[0] == utc(2026, 3, 6, 14, 30)  # EST
    assert cal.session_bounds(date(2026, 3, 9))[0] == utc(2026, 3, 9, 13, 30)  # EDT


def test_early_close_and_closed_days():
    assert cal.is_early_close(date(2026, 11, 27))
    assert cal.session_bounds(date(2026, 11, 27))[1] == utc(2026, 11, 27, 18, 0)
    assert cal.is_early_close(date(2026, 12, 24))
    assert not cal.is_early_close(date(2026, 7, 3))  # market closed that day
    assert cal.session_bounds(date(2026, 11, 26)) is None
    assert cal.session_bounds(date(2026, 11, 28)) is None


def test_bar_counts():
    assert len(cal.session_bar_starts(date(2026, 11, 25), Timeframe.M5)) == 78
    assert len(cal.session_bar_starts(date(2026, 11, 27), Timeframe.M5)) == 42
    assert len(cal.session_bar_starts(date(2026, 11, 25), Timeframe.H1)) == 7
    assert len(cal.session_bar_starts(date(2026, 11, 27), Timeframe.H1)) == 4
    assert len(cal.session_bar_starts(date(2026, 11, 25), Timeframe.D1)) == 1


def test_expected_starts_skip_closed_days():
    idx = cal.expected_bar_starts(
        AssetClass.EQUITY, Timeframe.D1, utc(2026, 11, 23), utc(2026, 11, 30, 23, 59)
    )
    assert [t.day for t in idx] == [23, 24, 25, 27, 30]  # no 26 (Thanksgiving), no weekend


def test_latest_complete_bar_on_weekend_is_early_close_last_bar():
    now = utc(2026, 11, 29, 12, 0)
    got = cal.latest_complete_bar_start(AssetClass.ETF, Timeframe.M5, now)
    assert got == utc(2026, 11, 27, 17, 55)  # 12:55 ET on the early-close Friday


def test_latest_complete_bar_mid_session_excludes_forming_bar():
    now = utc(2026, 11, 25, 15, 3)  # 10:03 ET, bar 10:00 forming
    assert cal.latest_complete_bar_start(AssetClass.EQUITY, Timeframe.M5, now) == utc(2026, 11, 25, 14, 55)


def test_crypto_expected_and_latest():
    idx = cal.expected_bar_starts(
        AssetClass.CRYPTO, Timeframe.M5, utc(2026, 1, 1, 0, 1), utc(2026, 1, 1, 0, 20)
    )
    assert [t.minute for t in idx] == [5, 10, 15, 20]
    assert cal.latest_complete_bar_start(AssetClass.CRYPTO, Timeframe.M5, utc(2026, 1, 1, 0, 12)) == utc(
        2026, 1, 1, 0, 5
    )


def test_pre_2000_nyse_calendar_raises_without_crossing_boundary_for_2000():
    with pytest.raises(cal.UnsupportedCalendarDate, match="2000-01-01"):
        cal.is_session(date(1999, 12, 31))
    with pytest.raises(cal.UnsupportedCalendarDate, match="2000-01-01"):
        cal.expected_bar_starts(AssetClass.ETF, Timeframe.D1, utc(1999, 12, 31, 15), utc(2000, 1, 3, 20))
    assert cal.latest_complete_bar_start(AssetClass.ETF, Timeframe.D1, utc(2000, 1, 1, 18)) is None


@pytest.mark.parametrize(
    "closure",
    [date(2001, 9, d) for d in range(11, 15)]
    + [
        date(2004, 6, 11),
        date(2007, 1, 2),
        date(2012, 10, 29),
        date(2012, 10, 30),
        date(2018, 12, 5),
        date(2025, 1, 9),
    ],
)
def test_documented_ad_hoc_nyse_closures(closure):
    assert cal.session_bounds(closure) is None


def test_historical_holiday_rules_and_early_close():
    assert not cal.is_session(date(2000, 1, 17))  # MLK
    assert cal.is_session(date(2010, 6, 18))  # Juneteenth observation did not apply
    assert cal.is_session(date(2021, 6, 18))
    assert not cal.is_session(date(2022, 6, 20))
    assert cal.is_session(date(2010, 12, 31))  # Jan 1 2011 fell on a Saturday
    assert cal.is_session(date(2021, 12, 31))
    assert not cal.is_session(date(2000, 4, 21))  # Good Friday
    assert cal.session_bounds(date(2008, 11, 28))[1] == utc(2008, 11, 28, 18)


def test_historical_missing_and_unexpected_session_are_visible_as_warnings():
    from conftest import make_bars

    from quant_ai.data.validation import validate_ohlcv

    stamps = [utc(2001, 9, 7, 13, 30), utc(2001, 9, 11, 13, 30), utc(2001, 9, 17, 13, 30)]
    report = validate_ohlcv(make_bars(stamps), AssetClass.ETF, Timeframe.D1, utc(2001, 9, 17, 21))
    warnings = {issue.code for issue in report.issues if issue.severity == "warning"}
    assert {"missing_bars", "calendar_session_mismatch"} <= warnings
    assert report.missing_bars == 1  # September 10 only
