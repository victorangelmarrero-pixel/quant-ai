from datetime import timedelta

import pandas as pd
from conftest import crypto_starts, make_bars, utc

from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.data.validation import row_integrity_mask, validate_ohlcv

NOW = utc(2026, 11, 29, 12, 3)


def _clean(n=20):
    return make_bars(crypto_starts(utc(2026, 11, 29, 12, 0), n))


def test_clean_series_ok_not_stale():
    r = validate_ohlcv(_clean(), AssetClass.CRYPTO, Timeframe.M5, NOW)
    assert r.ok and r.missing_bars == 0 and not r.stale and not r.issues


def test_missing_bars_detected_not_filled():
    df = _clean().drop(index=[5, 6]).reset_index(drop=True)
    r = validate_ohlcv(df, AssetClass.CRYPTO, Timeframe.M5, NOW)
    assert r.missing_bars == 2 and "missing_bars" in r.codes() and len(df) == 18


def test_stale_detected():
    df = make_bars(crypto_starts(utc(2026, 11, 29, 10, 0), 10))
    r = validate_ohlcv(df, AssetClass.CRYPTO, Timeframe.M5, NOW)
    assert r.stale and "stale" in r.codes()


def test_duplicates_unsorted_future():
    df = _clean()
    dup = pd.concat([df, df.iloc[[3]]], ignore_index=True)
    assert "duplicate_ts" in validate_ohlcv(dup, AssetClass.CRYPTO, Timeframe.M5, NOW).codes()
    assert "not_sorted" in validate_ohlcv(dup, AssetClass.CRYPTO, Timeframe.M5, NOW).codes()
    fut = df.copy()
    fut.loc[len(fut) - 1, "ts"] = pd.Timestamp(NOW + timedelta(hours=1)).as_unit("us")
    assert "future_ts" in validate_ohlcv(fut, AssetClass.CRYPTO, Timeframe.M5, NOW).codes()


def test_row_integrity_rules():
    df = _clean(6)
    df.loc[0, "high"] = df.loc[0, "low"] - 1  # high < low
    df.loc[1, "close"] = -1  # non-positive
    df.loc[2, "open"] = float("nan")
    df.loc[3, "volume"] = -5
    assert list(row_integrity_mask(df)) == [False, False, False, False, True, True]


def test_unexpected_equity_bars_on_closed_day_flagged():
    df = make_bars([utc(2026, 11, 26, 15, 0), utc(2026, 11, 27, 15, 0)])  # Thanksgiving
    r = validate_ohlcv(df, AssetClass.EQUITY, Timeframe.H1, utc(2026, 11, 29, 12, 0))
    assert "unexpected_bars" in r.codes()


def test_empty_and_schema():
    r = validate_ohlcv(_clean().iloc[0:0], AssetClass.CRYPTO, Timeframe.M5, NOW)
    assert not r.ok and r.stale
    assert not validate_ohlcv(_clean()[["ts"]], AssetClass.CRYPTO, Timeframe.M5, NOW).ok


def test_non_finite_high_and_volume_are_errors():
    df = _clean()
    df.loc[0, "high"] = float("inf")
    df.loc[1, "volume"] = float("inf")
    r = validate_ohlcv(df, AssetClass.CRYPTO, Timeframe.M5, NOW)
    assert [(i.code, i.count) for i in r.errors] == [("bad_rows", 2)]


def test_all_nat_returns_report():
    df = _clean()
    df["ts"] = pd.Series(pd.NaT, index=df.index, dtype=df["ts"].dtype)
    assert not validate_ohlcv(df, AssetClass.CRYPTO, Timeframe.M5, NOW).ok


def test_off_grid_crypto_is_an_error():
    df = _clean()
    df.loc[3, "ts"] += timedelta(seconds=10)
    assert not validate_ohlcv(df, AssetClass.CRYPTO, Timeframe.M5, NOW).ok


def test_off_grid_equity_is_an_error():
    start = utc(2026, 11, 27, 14, 30)
    df = make_bars([start, start + timedelta(minutes=5, seconds=10)])
    assert not validate_ohlcv(df, AssetClass.ETF, Timeframe.M5, start + timedelta(minutes=10)).ok


def test_equity_weekend_age_and_trailing_gap_are_independent():
    df = make_bars([utc(2026, 11, 27, 17, 55)])
    monday = utc(2026, 11, 30, 14, 35)
    report = validate_ohlcv(df, AssetClass.EQUITY, Timeframe.M5, monday)
    assert not report.stale and report.missing_bars == 0 and report.trailing_missing_bars == 1
    assert "trailing_missing_bars" in report.codes()
    aged = validate_ohlcv(df, AssetClass.EQUITY, Timeframe.M5, monday + timedelta(minutes=10))
    assert aged.stale and aged.trailing_missing_bars == 3


def test_pre_2000_equity_bars_return_an_error_issue():
    df = make_bars([utc(1999, 6, 18, 13, 30)])
    r = validate_ohlcv(df, AssetClass.ETF, Timeframe.D1, utc(1999, 6, 18, 20))
    assert [issue.code for issue in r.errors] == ["unsupported_calendar"]


def test_timestamp_dtype_must_be_utc_aware():
    df = _clean()
    for zone in (None, "America/New_York"):
        bad = df.assign(ts=df["ts"].dt.tz_convert(zone))
        r = validate_ohlcv(bad, AssetClass.CRYPTO, Timeframe.M5, NOW)
        assert [issue.code for issue in r.errors] == ["invalid_ts"]


def test_forming_bar_cannot_hide_trailing_missing_bars():
    df = make_bars([utc(2026, 11, 29, 11, 40), utc(2026, 11, 29, 12)])
    r = validate_ohlcv(df, AssetClass.CRYPTO, Timeframe.M5, NOW)
    assert not r.ok and "forming_bar" in r.codes()
    assert r.trailing_missing_bars == 3 and r.stale
