import numpy as np
import pandas as pd
import pytest
from conftest import synth, utc

from quant_ai.data.calendar import bar_end
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.strategies import (
    Classification,
    MeanReversion,
    MeanReversionParams,
    Momentum,
    MomentumParams,
    TrendFollowing,
)
from quant_ai.strategies.mtf import htf_trend_series, trend_state

TF = Timeframe.M5


def known(df):
    return bar_end(AssetClass.CRYPTO, TF, df["ts"].iloc[-1].to_pydatetime())


def evaluate(strat, df, htf=None):
    return strat.evaluate(df, "BTC/USD", TF, known(df), htf)


def uptrend(n=200, drift=0.003, vol=0.002, seed=2):
    return synth(n, seed=seed, drift=drift, vol=vol)


# ------------------------------------------------------------------------------ trend
def test_trend_long_rules_and_levels():
    df = uptrend()
    s = evaluate(TrendFollowing(), df)
    assert s.classification is Classification.LONG_CANDIDATE and not s.research_only
    assert s.stop_price < s.reference_price < s.take_profit
    risk, reward = s.reference_price - s.stop_price, s.take_profit - s.reference_price
    assert reward == pytest.approx(2.0 * risk)  # tp_r = 2
    assert s.invalidation and s.exit_rule and s.evidence and s.required_data == ("ohlcv",)
    assert s.known_at == known(df) and s.bar_ts == df["ts"].iloc[-1].to_pydatetime()


def test_trend_short_is_research_only():
    s = evaluate(TrendFollowing(), uptrend(drift=-0.003))
    assert s.classification is Classification.SHORT_CANDIDATE and s.research_only
    assert s.stop_price > s.reference_price > s.take_profit


def ranging(n=200, seed=5, amp=0.01):
    """Mean-reverting prices: sine around 100 plus small noise (low ADX by construction)."""
    df = synth(n, seed=seed, vol=0.0005)
    px = 100 * (1 + amp * np.sin(np.arange(n) * 0.45)) * (1 + (df["close"] / 100 - 1) * 0.2)
    df["close"] = px
    df["open"] = px.shift(1).fillna(100.0)
    df["high"] = np.maximum(df["open"], df["close"]) * 1.0003
    df["low"] = np.minimum(df["open"], df["close"]) * 0.9997
    return df


def test_trend_wait_and_avoid_in_chop():
    assert evaluate(TrendFollowing(), ranging()).classification in (
        Classification.WAIT,
        Classification.AVOID,
    )
    strict = TrendFollowing()
    strict.p = strict.p.model_copy(update={"adx_min": 101.0})  # trend can never be "confirmed"
    assert evaluate(strict, uptrend()).classification is Classification.AVOID


def test_htf_conflict_is_reported():
    s = evaluate(TrendFollowing(), uptrend(), htf=-1)
    assert s.classification is Classification.LONG_CANDIDATE
    assert any("higher-timeframe" in c for c in s.conflicts)
    assert not evaluate(TrendFollowing(), uptrend(), htf=1).conflicts


# ---------------------------------------------------------------------- mean reversion
def stretched_down(n=160, seed=11):
    """Range-bound prices followed by a sharp 4-bar drop through the lower band."""
    df = ranging(n, seed=seed)
    for i in range(n - 4, n):
        prev = df.loc[i - 1, "close"]
        df.loc[i, "open"] = prev
        df.loc[i, "close"] = prev * 0.99
        df.loc[i, "high"], df.loc[i, "low"] = prev * 1.0002, prev * 0.99 * 0.999
    return df


def test_mean_reversion_long_with_midpoint_target():
    df = stretched_down()
    s = evaluate(MeanReversion(), df)
    assert s.classification is Classification.LONG_CANDIDATE, s.evidence
    assert s.stop_price < s.reference_price < s.take_profit
    assert s.take_profit == pytest.approx(sum(df["close"].iloc[-20:]) / 20, rel=1e-13)


def test_mean_reversion_avoids_extremes_inside_trends():
    df = stretched_down()
    p = MeanReversionParams(adx_max=1.0)  # any measurable trend counts as "trending"
    s = evaluate(MeanReversion(p), df)
    assert s.classification is Classification.AVOID
    assert s.stop_price is None and s.take_profit is None


def test_mean_reversion_wait_when_not_extreme():
    assert evaluate(MeanReversion(), ranging(200, seed=3)).classification in (
        Classification.WAIT,
        Classification.AVOID,
    )


# ------------------------------------------------------------------------------ momentum
def test_momentum_long_short_and_threshold():
    up = evaluate(Momentum(), uptrend(drift=0.002, vol=0.0015))
    assert up.classification is Classification.LONG_CANDIDATE
    assert any("relative volume" in e for e in up.evidence)
    dn = evaluate(Momentum(), uptrend(drift=-0.002, vol=0.0015))
    assert dn.classification is Classification.SHORT_CANDIDATE and dn.research_only
    hard = evaluate(Momentum(MomentumParams(mom_z=50.0)), uptrend(drift=0.002, vol=0.0015))
    assert hard.classification is Classification.WAIT


# --------------------------------------------------------------------------- data limits
def test_insufficient_data_classification():
    for strat in (TrendFollowing(), MeanReversion(), Momentum()):
        s = evaluate(strat, synth(10))
        assert s.classification is Classification.INSUFFICIENT_DATA
        assert s.stop_price is None and "need" in s.evidence[0]


def test_nan_latest_bar_is_insufficient_not_guess():
    df = uptrend()
    df.loc[len(df) - 1, ["high", "low", "close"]] = np.nan
    assert evaluate(TrendFollowing(), df).classification is Classification.INSUFFICIENT_DATA


def test_signal_carries_no_probability_claims():
    s = evaluate(TrendFollowing(), uptrend())
    assert "no calibrated probability" in s.note
    assert not hasattr(s, "probability") and not hasattr(s, "win_rate")


# ---------------------------------------------------------------- causality (no look-ahead)
STRATS = [TrendFollowing, MeanReversion, Momentum]


@pytest.mark.parametrize("cls", STRATS)
def test_strategy_features_have_no_lookahead(cls):
    full = synth(320, seed=9, vol=0.003, drift=0.0004)
    st = cls()
    whole = st.compute(full)
    for k in (120, 200, 280):
        part = st.compute(full.iloc[:k].reset_index(drop=True))
        pd.testing.assert_frame_equal(part, whole.iloc[:k], rtol=1e-9, atol=1e-12, check_dtype=False)
    mutated = full.copy()
    mutated.loc[200:, ["open", "high", "low", "close", "volume"]] *= 0.3
    pd.testing.assert_frame_equal(
        st.compute(mutated).iloc[:200], whole.iloc[:200], rtol=1e-9, atol=1e-12, check_dtype=False
    )


@pytest.mark.parametrize("cls", STRATS)
def test_signal_on_bar_t_ignores_later_bars(cls, monkeypatch):
    full = synth(320, seed=21, vol=0.003, drift=0.0006)
    st = cls()
    for k in (150, 220, 300):
        a = st.evaluate(full.iloc[:k].reset_index(drop=True), "X", TF, known(full.iloc[:k]))
        mut = full.copy()
        mut.loc[k:, ["open", "high", "low", "close"]] *= 3.0
        full_features = st.compute(mut)
        prefix = full.iloc[:k]
        with monkeypatch.context() as patch:
            # Evaluate the same bar using the feature row from a full-history computation.
            patch.setattr(st, "compute", lambda bars, features=full_features: features.loc[bars.index])
            b = st.evaluate(prefix, "X", TF, known(prefix))
        assert a == b


# --------------------------------------------------------------- multi-timeframe alignment
def test_htf_uses_completed_bars_only():
    tf_l, tf_h = Timeframe.M5, Timeframe.H1
    ltf = synth(240, seed=1, tf_s=300, start=utc(2026, 6, 4, 22))  # 20h of 5m around the HTF end
    htf = synth(80, seed=2, tf_s=3600, start=utc(2026, 6, 1), drift=0.004, vol=0.002)
    base = htf_trend_series(ltf, tf_l, htf, tf_h, AssetClass.CRYPTO)
    flipped = htf.copy()
    last = len(flipped) - 1
    flipped.loc[last, "close"] = flipped.loc[last, "close"] * 0.5  # last HTF bar crashes
    alt = htf_trend_series(ltf, tf_l, flipped, tf_h, AssetClass.CRYPTO)
    last_end = bar_end(AssetClass.CRYPTO, tf_h, htf["ts"].iloc[last].to_pydatetime())
    ends = [bar_end(AssetClass.CRYPTO, tf_l, t.to_pydatetime()) for t in ltf["ts"]]
    before = [i for i, e in enumerate(ends) if e < last_end]
    at_or_after = [i for i, e in enumerate(ends) if e >= last_end]
    pd.testing.assert_series_equal(base.iloc[before], alt.iloc[before])  # not yet visible
    if at_or_after:
        assert not base.iloc[at_or_after].equals(alt.iloc[at_or_after])  # visible once closed
    assert trend_state(htf).iloc[-1] == 1.0


@pytest.mark.parametrize("drift", [0.004, -0.004])
def test_unusable_candidate_stop_or_target_fails_closed(drift):
    st = TrendFollowing()
    st.p = st.p.model_copy(update={"stop_atr": 1000.0})
    signal = evaluate(st, uptrend(drift=drift))
    assert signal.classification is Classification.INSUFFICIENT_DATA
    assert "stop and target" in signal.evidence[0]


def test_undefined_entry_indicator_fails_closed():
    df = synth(100)
    df[["open", "close", "high", "low"]] = 100.0
    signal = evaluate(Momentum(), df)
    assert signal.classification is Classification.INSUFFICIENT_DATA
    assert "mom_z" in signal.evidence[0]
