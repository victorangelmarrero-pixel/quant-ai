"""Offline tests for the shared Phase 7 revision policy."""

import pandas as pd
import pytest
from conftest import make_bars

from quant_ai.phase7.revisions import compare_revisions


@pytest.fixture
def accepted():
    stamps = pd.date_range("2026-11-24", periods=3, freq="h", tz="UTC")
    return make_bars(stamps).assign(open=100.0, close=100.0, high=101.0, low=99.0, volume=100.0)


def test_report_aligns_timestamps_and_includes_inclusive_limits(accepted):
    fresh = accepted.copy()
    fresh["open"] = [100.25, 99.90, 100.0]
    fresh["close"] = [99.75, 100.0, 100.0]
    fresh["volume"] = [100.0, 150.0, 99.0]
    extra = fresh.tail(1).assign(ts=accepted.ts.iloc[-1] + pd.Timedelta(hours=1))
    fresh = pd.concat([fresh, extra]).iloc[::-1]
    report = compare_revisions(accepted, fresh, context="fixture")
    unchanged = dict.fromkeys(("high", "low", "dividend", "split_ratio"), 0)
    assert report["counts"] == unchanged | {"open": 2, "close": 1, "volume": 2}
    assert report["max_relative_diffs"] == unchanged | {"open": 0.0025, "close": 0.0025, "volume": 0.5}
    assert report["worst_timestamps"] == [accepted.ts.iloc[i].isoformat() for i in (1, 2, 0)]


@pytest.mark.parametrize(
    ("before", "after", "difference"),
    [
        (0.0, 0.0, None),
        (0.0, 1.0, "undefined relative to zero"),
        (100.0, 0.0, r"100\.0+%"),
        (100.0, 151.0, r"51\.0+%"),
        (100.0, 49.0, r"51\.0+%"),
    ],
)
def test_volume_policy(accepted, before, after, difference):
    accepted.loc[0, "volume"] = before
    fresh = accepted.copy()
    fresh.loc[0, "volume"] = after
    if difference is None:
        assert compare_revisions(accepted, fresh, context="fixture")["counts"]["volume"] == 0
    else:
        with pytest.raises(ValueError, match=rf"fixture: volume at .*{difference}"):
            compare_revisions(accepted, fresh, context="fixture")


@pytest.mark.parametrize(
    ("field", "ratio", "passes"),
    [
        ("high", 1.0099, True),
        ("low", 0.9901, True),
        ("high", 1.0101, False),
        ("low", 0.9899, False),
        ("open", 1.0026, False),
        ("close", 0.9974, False),
    ],
)
def test_price_limits_open_close_25bps_high_low_100bps(accepted, field, ratio, passes):
    fresh = accepted.copy()
    fresh.loc[0, field] = accepted.loc[0, field] * ratio
    if passes:
        assert compare_revisions(accepted, fresh, context="fixture")["counts"][field] == 1
    else:
        with pytest.raises(ValueError, match=rf"fixture: {field} at "):
            compare_revisions(accepted, fresh, context="fixture")
