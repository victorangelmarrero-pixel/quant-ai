import numpy as np
import pandas as pd
import pytest
from conftest import synth

from quant_ai import indicators as ind


def S(*v):
    return pd.Series(list(v), dtype="float64")


def test_sma_known_values():
    out = ind.sma(S(1, 2, 3, 4, 5), 3)
    assert out.isna().tolist() == [True, True, False, False, False]
    assert out.dropna().tolist() == [2.0, 3.0, 4.0]


def test_ema_matches_reference_recursion():
    x = synth(60).close
    a = 2 / (10 + 1)
    ref = [x.iloc[0]]
    for v in x.iloc[1:]:
        ref.append((1 - a) * ref[-1] + a * v)
    got = ind.ema(x, 10)
    assert got.iloc[:9].isna().all()
    np.testing.assert_allclose(got.iloc[9:], np.array(ref)[9:], rtol=1e-12)


def test_rsi_limits_and_range():
    up = pd.Series(np.arange(1.0, 60.0))
    assert ind.rsi(up, 14).dropna().eq(100.0).all()  # no losses
    assert ind.rsi(pd.Series(np.full(40, 5.0)), 14).dropna().eq(50.0).all()  # flat
    r = ind.rsi(synth(300).close, 14).dropna()
    assert ((r >= 0) & (r <= 100)).all()
    assert ind.rsi(-up + 100, 14).dropna().eq(0.0).all()  # no gains


def test_rsi_wilder_reference():
    x = synth(120, seed=3).close
    d = x.diff()
    g, lo = d.clip(lower=0), (-d).clip(lower=0)
    ag, al = [g.iloc[1:15].mean()], [lo.iloc[1:15].mean()]
    for i in range(15, len(x)):
        ag.append(ag[-1] * 13 / 14 + g.iloc[i] / 14)
        al.append(al[-1] * 13 / 14 + lo.iloc[i] / 14)
    ref = 100 - 100 / (1 + np.array(ag) / np.array(al))  # aligned to index 14..
    got = ind.rsi(x, 14)
    np.testing.assert_allclose(got.iloc[14:], ref, rtol=1e-9)


def test_macd_identities():
    c = synth(200).close
    m = ind.macd(c)
    pd.testing.assert_series_equal(m["hist"], m["macd"] - m["signal"], check_names=False)
    flat = ind.macd(pd.Series(np.full(100, 7.0)))
    assert flat.dropna().abs().max().max() < 1e-12


def test_atr_constant_range_and_gap():
    n = 60
    h, lo, c = pd.Series(np.full(n, 11.0)), pd.Series(np.full(n, 9.0)), pd.Series(np.full(n, 10.0))
    assert np.allclose(ind.atr(h, lo, c, 14).dropna(), 2.0)
    # true range includes the gap from the previous close
    tr = ind.true_range(S(10, 20), S(9, 19), S(9.5, 19.5))
    assert tr.iloc[1] == pytest.approx(10.5)  # |high - prev close| = 20 - 9.5


def test_bollinger_known_and_flat():
    b = ind.bollinger(S(1, 2, 3), n=3, k=2)
    assert b["mid"].iloc[2] == 2.0
    assert b["upper"].iloc[2] == pytest.approx(2 + 2 * np.sqrt(2 / 3))  # population std
    flat = ind.bollinger(pd.Series(np.full(30, 4.0)), n=20)
    assert flat["pct_b"].isna().all()  # zero-width band: undefined, not inf
    assert not np.isinf(flat.to_numpy(dtype=float)).any()


def test_adx_trend_vs_flat_and_bounds():
    n = 120
    c = pd.Series(100 + np.arange(n) * 1.0)
    a = ind.adx(c + 0.5, c - 0.5, c, 14).dropna()
    assert a["adx"].iloc[-1] > 80 and (a["plus_di"] > a["minus_di"]).iloc[-1]
    r = synth(400, seed=4)
    x = ind.adx(r.high, r.low, r.close, 14).dropna()
    assert ((x["adx"] >= 0) & (x["adx"] <= 100)).all()
    f = pd.Series(np.full(60, 3.0))
    flat = ind.adx(f, f, f, 14)
    assert not np.isinf(flat.to_numpy(dtype=float)).any()
    assert (flat.iloc[-1] == 0).all()


def test_session_vwap_resets_each_day():
    ts = pd.to_datetime(["2026-06-01 14:00", "2026-06-01 15:00", "2026-06-02 14:00"], utc=True)
    df = pd.DataFrame(
        {
            "ts": ts,
            "high": [11.0, 13.0, 20.0],
            "low": [9.0, 11.0, 18.0],
            "close": [10.0, 12.0, 19.0],
            "volume": [100.0, 300.0, 0.0],
        }
    )
    v = ind.session_vwap(df, "UTC")
    assert v.iloc[0] == pytest.approx(10.0)
    assert v.iloc[1] == pytest.approx((10 * 100 + 12 * 300) / 400)
    assert np.isnan(v.iloc[2])  # new day, zero volume: undefined


def test_relative_volume_excludes_current_and_zero_denominator():
    v = pd.Series([10.0] * 20 + [50.0])
    assert ind.relative_volume(v, 20).iloc[-1] == pytest.approx(5.0)
    assert ind.relative_volume(pd.Series([0.0] * 20 + [5.0]), 20).iloc[-1] != np.inf
    assert np.isnan(ind.relative_volume(pd.Series([0.0] * 20 + [5.0]), 20).iloc[-1])


def test_relative_volume_tod_uses_same_slot():
    rows = []
    for day in range(1, 12):
        for hh, vol in ((14, 1000.0), (15, 100.0)):  # U-shape: open heavy, midday light
            rows.append((pd.Timestamp(f"2026-06-{day:02d} {hh}:00", tz="UTC"), vol))
    rows[-1] = (rows[-1][0], 300.0)  # last midday bar is 3x its slot median
    df = pd.DataFrame(rows, columns=["ts", "volume"])
    rv = ind.relative_volume_tod(df, "UTC", sessions=10)
    assert rv.iloc[-1] == pytest.approx(3.0)
    assert rv.iloc[-2] == pytest.approx(1.0)  # heavy slot is normal for its own slot


def test_zscore_variants():
    x = pd.Series([1.0, 2, 3, 4, 5, 6, 7, 8, 9, 100])
    incl = ind.zscore(x, 10).iloc[-1]
    excl = ind.zscore(x, 9, exclude_current=True).iloc[-1]
    assert excl > incl  # the outlier does not dilute its own score
    assert np.isnan(ind.zscore(pd.Series(np.full(30, 2.0)), 10).iloc[-1])


def test_robust_zscore_flags_outlier_and_dead_series():
    x = synth(200).close.pct_change().fillna(0)
    x.iloc[-1] = 0.2
    assert ind.robust_zscore(x, 100).iloc[-1] > 10
    assert np.isnan(ind.robust_zscore(pd.Series(np.zeros(150)), 100).iloc[-1])


def test_corr_roc_logret_edge_cases():
    a = synth(100, seed=1).close
    assert ind.rolling_corr(a, a, 20).dropna().round(9).eq(1.0).all()
    assert ind.roc(S(100, 110), 1).iloc[1] == pytest.approx(0.10)
    assert np.isnan(ind.roc(S(0, 5), 1).iloc[1])
    assert np.isnan(ind.log_returns(S(1, 0, 2)).iloc[1])  # non-positive price -> NaN


def test_inf_and_nan_inputs_do_not_leak_inf():
    x = synth(80).close.copy()
    x.iloc[10] = np.inf
    x.iloc[20] = np.nan
    for fn in (
        lambda s: ind.sma(s, 5),
        lambda s: ind.ema(s, 5),
        lambda s: ind.rsi(s, 14),
        lambda s: ind.roc(s, 3),
        lambda s: ind.log_returns(s),
    ):
        assert not np.isinf(fn(x).dropna()).any()


def test_insufficient_history_is_nan_not_guess():
    c = synth(10).close
    assert ind.sma(c, 20).isna().all() and ind.rsi(c, 14).isna().all()
    assert ind.robust_zscore(c, 100).isna().all()


# ---- causality: appending future data must never change earlier values --------------------
def _ohlcv(n=260):
    return synth(n, seed=7)


INDICATORS = {
    "sma": lambda d: ind.sma(d.close, 20),
    "ema": lambda d: ind.ema(d.close, 20),
    "rsi": lambda d: ind.rsi(d.close, 14),
    "macd": lambda d: ind.macd(d.close)["hist"],
    "atr": lambda d: ind.atr(d.high, d.low, d.close, 14),
    "bb_pctb": lambda d: ind.bollinger(d.close, 20)["pct_b"],
    "adx": lambda d: ind.adx(d.high, d.low, d.close, 14)["adx"],
    "vwap": lambda d: ind.session_vwap(d, "UTC"),
    "rvol": lambda d: ind.relative_volume(d.volume, 20),
    "rvol_tod": lambda d: ind.relative_volume_tod(d, "UTC", 5),
    "vol": lambda d: ind.rolling_volatility(ind.log_returns(d.close), 20),
    "z": lambda d: ind.zscore(d.close, 20),
    "z_excl": lambda d: ind.zscore(d.close, 20, exclude_current=True),
    "robust_z": lambda d: ind.robust_zscore(ind.log_returns(d.close), 50),
    "robust_sigma": lambda d: ind.robust_sigma(ind.log_returns(d.close), 50),
    "corr": lambda d: ind.rolling_corr(d.close, d.volume, 30),
    "roc": lambda d: ind.roc(d.close, 10),
}


@pytest.mark.parametrize("name", sorted(INDICATORS))
def test_indicator_has_no_lookahead(name):
    full = _ohlcv()
    fn = INDICATORS[name]
    for k in (80, 150, 220):
        trunc = fn(full.iloc[:k].reset_index(drop=True))
        whole = fn(full).iloc[:k]
        pd.testing.assert_series_equal(trunc, whole, check_names=False, rtol=1e-9, atol=1e-12)
    # and rewriting the future leaves the past untouched
    mutated = full.copy()
    mutated.loc[150:, ["open", "high", "low", "close", "volume"]] *= 7.0
    pd.testing.assert_series_equal(
        fn(full).iloc[:150], fn(mutated).iloc[:150], check_names=False, rtol=1e-9, atol=1e-12
    )


def test_wilder_hand_computed_rsi_atr_adx():
    rs = ind.rsi(S(100, 105, 103, 106, 104), 3)
    assert rs.iloc[:3].isna().all()
    assert rs.iloc[3:].tolist() == pytest.approx([80, 800 / 13])

    c = S(10, 12, 11, 14, 13)
    assert np.isnan(ind.atr(c, c, c, 2).iloc[0])
    assert ind.atr(c, c, c, 2).iloc[1:].tolist() == pytest.approx([1.0, 1.0, 2.0, 1.5])
    a = ind.adx(c, c, c, 2)
    assert a["plus_di"].iloc[2:].tolist() == pytest.approx([200 / 3, 800 / 9, 800 / 13])
    assert a["minus_di"].iloc[2:].tolist() == pytest.approx([100 / 3, 100 / 9, 500 / 13])
    assert a["adx"].iloc[:3].isna().all()
    assert a["adx"].iloc[3:].tolist() == pytest.approx([500 / 9, 4600 / 117])


def test_wilder_restarts_after_missing_input():
    got = ind.wilder(S(1, 3, float("nan"), 2, 4, 8), 2)
    assert got.iloc[[0, 2, 3]].isna().all()
    assert got.iloc[[1, 4, 5]].tolist() == [2, 3, 5.5]


@pytest.mark.parametrize("sessions", [5, 10])
def test_early_close_spike_excluded_from_monday_volume_baseline(sessions):
    ts = pd.to_datetime([f"2026-11-{day} 17:55Z" for day in (19, 20, 23, 24, 25, 27, 30)])
    bars = pd.DataFrame({"ts": ts, "volume": [90, 100, 105, 115, 120, 2000, 320]})
    f = lambda df: ind.relative_volume_tod(df, "America/New_York", sessions).iloc[-1]  # noqa: E731
    assert f(bars) == f(bars.drop(index=5)) == pytest.approx(320 / 105)
