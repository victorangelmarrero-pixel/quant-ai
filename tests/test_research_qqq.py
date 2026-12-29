import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import research_qqq as study  # noqa: E402


def daily(prices):
    ts = pd.date_range("2024-01-02 14:30", periods=len(prices), freq="D", tz="UTC")
    p = pd.Series(prices, dtype=float)
    return pd.DataFrame(
        {"ts": ts, "open": p, "high": p, "low": p, "close": p, "end": ts + pd.Timedelta(hours=6.5)}
    )


def calls(prices):
    dates = pd.date_range("2023-12-01", periods=90, freq="D")
    rates = pd.DataFrame({"vxn": 0.2, "irx": 0.05}, index=dates)
    return study.Calls(daily(prices), rates)


def test_call_price_matches_known_value():
    # Hull: S=42, K=40, r=10%, vol=20%, T=0.5, no dividend -> 4.76
    saved, study.DIVIDEND = study.DIVIDEND, 0
    try:
        assert study.call_price(42, 40, 0.5, 0.1, 0.2) == pytest.approx(4.76, abs=0.005)
    finally:
        study.DIVIDEND = saved


def test_expiry_is_third_friday_near_thirty_days():
    assert study.expiry_for(pd.Timestamp("2026-12-22")) == pd.Timestamp("2027-01-15")
    assert study.expiry_for(pd.Timestamp("2024-02-20")) == pd.Timestamp("2024-03-15")


def test_stake_buys_whole_contracts_within_budget():
    c = calls([400.0] * 10)
    strike, mid, contracts = c.open_position(np.array([0]), np.array([400.0]), 0.01)
    assert contracts[0] >= 1 and contracts[0] == int(contracts[0])
    assert contracts[0] * (100 * mid[0] * 1.01 + 0.04) <= study.STAKE
    assert strike[0] >= 400


def test_bracket_takes_loss_on_gap_and_target_at_limit():
    down = calls([400.0, 380, 380, 380]).simulate([0], [3], rule="3to1", daily=True)
    assert down.option_reason[0] == "stop_gap"
    assert down.exit_price[0] < down.entry_price[0] * (1 - study.STOP)
    up = calls([400.0, 430, 430, 430]).simulate([0], [3], rule="3to1", daily=True)
    assert up.option_reason[0] == "target"
    assert up.exit_price[0] == pytest.approx(up.entry_price[0] * (1 + study.TARGET))


def test_flat_price_loses_time_value():
    out = calls([400.0] * 10).simulate([0], [6], daily=True)
    assert out.gross[0] < 0


def test_verify_rejects_overlap():
    t = pd.Timestamp("2024-01-01 15:00", tz="UTC")
    row = {"part": "B", "scenario": "main", "variant": "v", "bars": 2, "gross": 1.0, "costs": 1.0, "net": 0.0}
    day = pd.Timedelta(days=1)
    rows = pd.DataFrame(
        [row | {"entry_at": t, "exit_at": t + 2 * day}, row | {"entry_at": t + day, "exit_at": t + 3 * day}]
    )
    with pytest.raises(ValueError, match="overlapping"):
        study.verify(rows)


def test_real_prices_follow_the_amendment():
    import research_qqq_real_options as real

    index = pd.DatetimeIndex(["2026-03-02 15:00", "2026-03-02 16:00", "2026-03-02 20:00"], tz="UTC")
    bars = pd.DataFrame(
        {"open": [10.0, 12, 9], "high": [11.0, 12, 9], "low": [10.0, 8, 9], "close": [11.0, 9, 7]},
        index=index,
    )
    assert real.price_at(bars, pd.Timestamp("2026-03-02 14:30", tz="UTC")) == 10  # 09:30 New York
    assert real.price_at(bars, pd.Timestamp("2026-03-02 15:30", tz="UTC")) == 10.5
    assert real.price_at(bars, pd.Timestamp("2026-03-02 21:00", tz="UTC")) == 7  # session close
    assert real.price_at(bars, pd.Timestamp("2026-03-02 18:30", tz="UTC")) is None
    price, at = real.exit_3to1(bars, index[0], 10.0, pd.Timestamp("2026-03-02 21:00", tz="UTC"))
    assert price == pytest.approx(10 * (1 - study.STOP)) and at == index[1] + study.pd.Timedelta(hours=1)
