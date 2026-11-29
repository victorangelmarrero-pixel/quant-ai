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
