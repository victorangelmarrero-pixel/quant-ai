from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from conftest import T0, make_ctx, ok_gate, set_bar, synth, utc

from quant_ai import indicators as ind
from quant_ai.anomaly import (
    UNAVAILABLE_DETECTORS,
    DetectorParams,
    QualityGate,
    SeriesContext,
    default_detectors,
    run_detectors,
)
from quant_ai.anomaly.detectors import (
    AbnormalMove,
    CorrelationBreakdown,
    FlashCrashCandidate,
    PotentialOverreaction,
    RegimeTransition,
    RelativeStrengthAnomaly,
    StatisticalDeviation,
    UnusualVolume,
    VolatilitySpike,
)
from quant_ai.anomaly.engine import AVAILABLE_DATA
from quant_ai.data.calendar import session_bar_starts
from quant_ai.data.models import AssetClass, Timeframe

N = 400


def base(seed=1, n=N, vol=0.001):
    return synth(n, seed=seed, vol=vol)


def last_two(df):
    return df["close"].iloc[-2], len(df) - 1


def names(events):
    return {(e.detector, e.rejected_reason is None) for e in events}


# ------------------------------------------------------------------------ abnormal move
def test_abnormal_move_detected_with_context():
    df = base()
    prev, i = last_two(df)
    set_bar(df, i, close=prev * 0.95, volume=5000)
    ev = AbnormalMove().detect(make_ctx(df))
    assert len(ev) == 1 and ev[0].move_direction == -1 and ev[0].strength > 4
    assert ev[0].bias == 0 and any("news" in c.lower() for c in ev[0].caveats)
    assert ev[0].known_at > ev[0].bar_ts


def test_quiet_series_has_no_abnormal_move():
    assert AbnormalMove().detect(make_ctx(base(seed=4))) == []


def test_move_after_missing_bar_is_not_flagged():
    df = base()
    prev, i = last_two(df)
    set_bar(df, i, close=prev * 0.95)
    assert AbnormalMove().detect(make_ctx(df))  # contiguous: flagged
    gapped = df.drop(index=i - 1).reset_index(drop=True)  # previous bar missing
    assert AbnormalMove().detect(make_ctx(gapped)) == []  # return spans a gap: not a 1-bar move


# ----------------------------------------------------------------------- flash crash
def test_flash_crash_close_based_candidate():
    df = base(seed=2)
    n = len(df)
    for i in range(n - 3, n):
        set_bar(df, i, close=df["close"].iloc[i - 1] * 0.988, volume=6000)
    ev = FlashCrashCandidate().detect(make_ctx(df))
    crash = [e for e in ev if e.rejected_reason is None]
    assert len(crash) == 1 and crash[0].bias == 1 and crash[0].move_direction == -1
    assert crash[0].value <= -6 and "rebound hypothesis" in " ".join(crash[0].caveats)


def test_wick_only_spike_is_marked_bad_print_and_rejected():
    df = base(seed=3)
    prev, i = last_two(df)
    set_bar(df, i, close=prev * 1.0002, low=prev * 0.94, volume=1000)  # -6% wick, full recovery
    ev = FlashCrashCandidate().detect(make_ctx(df))
    assert len(ev) == 1
    assert "possible_bad_print" in ev[0].tags and ev[0].rejected_reason.startswith("possible_bad_print")
    assert ev[0].bias == 0


# ----------------------------------------------------------------------------- volume
def test_unusual_volume_without_price_move_carries_conflict():
    df = base(seed=5)
    prev, i = last_two(df)
    set_bar(df, i, close=prev, volume=float(df["volume"].median()) * 15)  # zero return
    ev = UnusualVolume().detect(make_ctx(df))
    assert len(ev) == 1 and ev[0].value > 10
    assert any("without a matching price move" in c for c in ev[0].conflicts)


def test_unusual_volume_with_price_move_has_no_such_conflict():
    df = base(seed=5)
    prev, i = last_two(df)
    set_bar(df, i, close=prev * 1.03, volume=float(df["volume"].median()) * 15)
    ev = UnusualVolume().detect(make_ctx(df))
    assert ev and not ev[0].conflicts and ev[0].move_direction == 1


def test_normal_volume_no_event():
    assert UnusualVolume().detect(make_ctx(base(seed=6))) == []


# ----------------------------------------------------------- deviation / vol / overreaction
def test_statistical_deviation_bias_toward_mean():
    df = base(seed=7, vol=0.0005)
    n = len(df)
    for i in range(n - 6, n):
        set_bar(df, i, close=df["close"].iloc[i - 1] * 1.004)
    ev = StatisticalDeviation().detect(make_ctx(df))
    assert ev and ev[-1].bias == -1 and ev[-1].move_direction == 1


def test_volatility_spike_detected_and_calm_series_clean():
    df = base(seed=8, vol=0.0005)
    rng = np.random.default_rng(0)
    n = len(df)
    for i in range(n - 12, n):
        set_bar(df, i, close=df["close"].iloc[i - 1] * (1 + rng.normal(0, 0.004)))
    ev = VolatilitySpike().detect(make_ctx(df))
    assert len(ev) == 1 and ev[0].value >= 2.5
    assert VolatilitySpike().detect(make_ctx(base(seed=9))) == []


def test_overreaction_requires_partial_retrace():
    df = base(seed=10)
    n = len(df)
    prev = df["close"].iloc[n - 5]
    set_bar(df, n - 4, close=prev * 1.04, volume=4000)  # spike
    set_bar(df, n - 3, close=prev * 1.035)
    set_bar(df, n - 2, close=prev * 1.025)
    set_bar(df, n - 1, close=prev * 1.018)  # ~55% retraced
    ev = PotentialOverreaction().detect(make_ctx(df))
    assert len(ev) == 1 and ev[0].bias == -1 and 0.4 <= ev[0].value <= 1.0
    # no retrace -> no event
    df2 = base(seed=10)
    set_bar(df2, n - 4, close=prev * 1.04)
    for i in (n - 3, n - 2, n - 1):
        set_bar(df2, i, close=df2["close"].iloc[i - 1] * 1.0005)
    assert PotentialOverreaction().detect(make_ctx(df2)) == []


# --------------------------------------------------------------------------- regimes
def trending_after_range(n_range=200, n_trend=70):
    from test_strategies import ranging

    r = ranging(n_range, seed=5)
    t = synth(
        n_trend,
        seed=3,
        drift=0.003,
        vol=0.0015,
        base=float(r["close"].iloc[-1]),
        start=r["ts"].iloc[-1].to_pydatetime() + timedelta(minutes=5),
    )
    return pd.concat([r, t], ignore_index=True)


def test_regime_transition_confirmed_and_not_flickering():
    ctx = make_ctx(trending_after_range(), lookback_bars=300)
    det = RegimeTransition()
    ev = det.detect(ctx)
    assert any("TREND_UP" in e.tags for e in ev)
    regimes = det.regimes(ctx).dropna()
    changes = (regimes != regimes.shift()).sum() - 1
    assert changes == len(ev) and changes <= 6  # hysteresis + confirmation bound the flicker


# -------------------------------------------------------------------- cross-series pairs
def frame_from_returns(r, base_px=100.0, start=T0):
    close = base_px * np.exp(np.cumsum(r))
    open_ = np.r_[base_px, close[:-1]]
    ts = pd.to_datetime([start + timedelta(minutes=5 * i) for i in range(len(r))], utc=True).as_unit("us")
    return pd.DataFrame(
        {
            "ts": ts,
            "open": open_,
            "high": np.maximum(open_, close) * 1.0003,
            "low": np.minimum(open_, close) * 0.9997,
            "close": close,
            "volume": np.full(len(r), 1000.0),
            "dividend": np.nan,
            "split_ratio": np.nan,
        }
    )


def test_correlation_breakdown_detected():
    rng = np.random.default_rng(1)
    n = 300
    f = rng.normal(0, 0.002, n)
    ra = f + rng.normal(0, 0.0004, n)
    rb = f + rng.normal(0, 0.0004, n)
    rb[-20:] = rng.normal(0, 0.002, 20)  # relationship breaks in the last 20 bars
    a, b = make_ctx(frame_from_returns(ra), "A"), make_ctx(frame_from_returns(rb), "B")
    ev = CorrelationBreakdown([("A", "B")]).detect({"A": a, "B": b})
    assert ev and ev[0].symbol == "A~B" and ev[0].value >= 3.0
    intact = make_ctx(frame_from_returns(f + rng.normal(0, 0.0004, n)), "B")
    assert CorrelationBreakdown([("A", "B")]).detect({"A": a, "B": intact}) == []


def test_relative_strength_anomaly_signed():
    rng = np.random.default_rng(2)
    n = 300
    rb = rng.normal(0, 0.002, n)
    ra = rb + rng.normal(0, 0.0005, n)
    ra[-8:] += 0.003  # onset falls inside the default event retention window
    a, b = make_ctx(frame_from_returns(ra), "A"), make_ctx(frame_from_returns(rb), "B")
    ev = RelativeStrengthAnomaly({"A": "B"}).detect({"A": a, "B": b})
    assert ev and ev[0].bias == 1 and ev[0].value >= 3
    assert RelativeStrengthAnomaly({"A": "B"}).detect({"A": b, "B": b}) == []  # no self-benchmark


def test_missing_leg_is_silent_not_guessed():
    a = make_ctx(base(), "A")
    assert CorrelationBreakdown([("A", "B")]).detect({"A": a}) == []
    assert RelativeStrengthAnomaly({"A": "B"}).detect({"A": a}) == []


# --------------------------------------------------- bad data, stale, corporate actions
def test_failed_quality_gate_suppresses_all_detection():
    df = base()
    prev, i = last_two(df)
    set_bar(df, i, close=prev * 0.9, volume=9e4)
    bad = SeriesContext(
        "X", Timeframe.M5, AssetClass.CRYPTO, df, QualityGate(ok=False, quality=0.0, reasons=("stale",))
    )
    dets, cross = default_detectors([], {})
    assert run_detectors({"X": bad}, dets, cross) == []
    good = run_detectors({"X": make_ctx(df, "X")}, dets, cross)
    assert good  # same data passes once the gate is ok


def daily_equity(n=300, seed=1, start=date(2025, 1, 2)):
    days, d = [], start
    while len(days) < n:
        days += session_bar_starts(d, Timeframe.D1)
        d += timedelta(days=1)
    df = synth(n, seed=seed, vol=0.008)
    df["ts"] = pd.to_datetime(days, utc=True).as_unit("us")
    return df


def equity_ctx(df, actions):
    return SeriesContext("AAPL", Timeframe.D1, AssetClass.ETF, df, ok_gate(), actions=actions)


def test_split_day_move_is_rejected_as_corporate_action():
    df = daily_equity()
    i = len(df) - 1
    set_bar(df, i, close=df["close"].iloc[i - 1] * 0.5)  # unadjusted 2:1 split looks like -50%
    d = df["ts"].iloc[i].tz_convert("America/New_York").date()
    dets, cross = default_detectors([], {})
    flagged = run_detectors({"AAPL": equity_ctx(df, {d: (None, 2.0)})}, dets, cross)
    am = [e for e in flagged if e.detector == "abnormal_move"]
    assert am and am[0].rejected_reason.startswith("corporate_action:split")
    plain = run_detectors({"AAPL": equity_ctx(df, {})}, dets, cross)
    assert [e for e in plain if e.detector == "abnormal_move" and e.rejected_reason is None]


def test_ex_dividend_adds_conflict_not_rejection():
    df = daily_equity(seed=2)
    i = len(df) - 1
    set_bar(df, i, close=df["close"].iloc[i - 1] * 0.93)
    d = df["ts"].iloc[i].tz_convert("America/New_York").date()
    dets, cross = default_detectors([], {})
    ev = [
        e
        for e in run_detectors({"AAPL": equity_ctx(df, {d: (3.0, None)})}, dets, cross)
        if e.detector == "abnormal_move"
    ]
    assert ev and ev[0].rejected_reason is None
    assert any("ex-dividend" in c for c in ev[0].conflicts)


def test_zero_volume_and_thin_volume_conflicts():
    df = base(seed=12)
    prev, i = last_two(df)
    set_bar(df, i, close=prev * 0.95, volume=0.0)
    dets, cross = default_detectors([], {})
    ev = [e for e in run_detectors({"X": make_ctx(df, "X")}, dets, cross) if e.detector == "abnormal_move"]
    assert ev and any("zero-volume" in c for c in ev[0].conflicts)


def equity_5m(sessions=8, seed=1):
    days, d = [], date(2026, 11, 16)
    while len(days) < sessions * 78:
        days += session_bar_starts(d, Timeframe.M5)
        d += timedelta(days=1)
    days = days[: sessions * 78]
    df = synth(len(days), seed=seed, vol=0.0008)
    df["ts"] = pd.to_datetime(days, utc=True).as_unit("us")
    return df


def test_overnight_gap_on_first_session_bar_is_not_a_one_bar_anomaly():
    df = equity_5m()
    first_of_last_session = len(df) - 78
    set_bar(df, first_of_last_session, close=df["close"].iloc[first_of_last_session - 1] * 1.04)
    ctx = SeriesContext(
        "SPY",
        Timeframe.M5,
        AssetClass.ETF,
        df,
        ok_gate(),
        DetectorParams(lookback_bars=100),
    )
    assert ctx.bars["session_first"].iloc[first_of_last_session]
    assert np.isnan(ctx.r1.iloc[first_of_last_session])
    assert not [e for e in AbnormalMove().detect(ctx) if e.bar_ts == df["ts"].iloc[first_of_last_session]]


# ------------------------------------------------------------------------ unavailable
def test_unavailable_detectors_never_emit_and_report_missing_data():
    assert len(UNAVAILABLE_DETECTORS) == 5
    ctx = make_ctx(base())
    for d in UNAVAILABLE_DETECTORS:
        assert d.detect({"BTC/USD": ctx}) == []
        assert d.missing(AVAILABLE_DATA)  # every one needs data we do not collect
    assert {d.name for d in UNAVAILABLE_DETECTORS} >= {
        "cross_exchange_arbitrage",
        "etf_dislocation",
        "funding_rate_anomaly",
        "order_book_imbalance",
        "lead_lag",
    }


# ------------------------------------------------------------- causality (no look-ahead)
def spiky(seed=21, n=420):
    df = base(seed=seed, n=n)
    for i, k in ((150, 0.93), (230, 1.06), (330, 0.94)):
        set_bar(df, i, close=df["close"].iloc[i - 1] * k, volume=float(df["volume"].median()) * 20)
    return df


@pytest.mark.parametrize("det", [AbnormalMove(), UnusualVolume()])
def test_events_are_stable_when_future_bars_are_appended(det):
    full = spiky()
    whole = det.detect(make_ctx(full, lookback_bars=len(full)))
    assert len(whole) >= 3
    for k in (160, 240, 300, 340, 400):
        part = det.detect(make_ctx(full.iloc[:k].reset_index(drop=True), lookback_bars=k))
        got = {(e.bar_ts, round(e.value, 9)) for e in part}
        want = {(e.bar_ts, round(e.value, 9)) for e in whole if e.bar_ts <= part_last(full, k)}
        assert got == want, (det.name, k)


def part_last(df, k):
    return df["ts"].iloc[k - 1].to_pydatetime()


def test_derived_series_are_causal():
    full = spiky()
    ctx_full = make_ctx(full, lookback_bars=len(full))
    for k in (180, 300):
        c = make_ctx(full.iloc[:k].reset_index(drop=True), lookback_bars=k)
        pd.testing.assert_series_equal(c.move_z, ctx_full.move_z.iloc[:k], check_names=False, rtol=1e-9)
        pd.testing.assert_series_equal(c.rvol, ctx_full.rvol.iloc[:k], check_names=False, rtol=1e-9)
        pd.testing.assert_frame_equal(c.adx, ctx_full.adx.iloc[:k], rtol=1e-9)
        r_part = RegimeTransition().regimes(c)
        r_full = RegimeTransition().regimes(ctx_full).iloc[:k]
        assert r_part.equals(r_full) or (r_part.fillna("-") == r_full.fillna("-")).all()


def test_rewriting_the_future_does_not_change_past_regimes_or_events():
    df = trending_after_range()
    cut = 250
    mutated = df.copy()
    mutated.loc[cut:, ["open", "high", "low", "close"]] *= 0.2
    a = RegimeTransition().regimes(make_ctx(df, lookback_bars=len(df))).iloc[:cut]
    b = RegimeTransition().regimes(make_ctx(mutated, lookback_bars=len(df))).iloc[:cut]
    assert (a.fillna("-") == b.fillna("-")).all()
    assert (
        ind.robust_zscore(df["close"].pct_change(), 50)
        .iloc[:cut]
        .equals(ind.robust_zscore(mutated["close"].pct_change(), 50).iloc[:cut])
    )
    assert utc(2026, 1, 1)


def test_volume_on_early_close_session_is_flagged_as_structural():
    days, d = [], date(2026, 11, 16)
    while d <= date(2026, 11, 27):
        days += session_bar_starts(d, Timeframe.M5)
        d += timedelta(days=1)
    df = synth(len(days), seed=4, vol=0.0008)
    df["ts"] = pd.to_datetime(days, utc=True).as_unit("us")
    i = len(df) - 1  # last bar of the 2026-11-27 half day
    set_bar(df, i, close=df["close"].iloc[i - 1], volume=float(df["volume"].median()) * 25)
    ctx = SeriesContext("SPY", Timeframe.M5, AssetClass.ETF, df, ok_gate(), DetectorParams(tod_sessions=10))
    dets, cross = default_detectors([], {})
    ev = [e for e in run_detectors({"SPY": ctx}, dets, cross) if e.detector == "unusual_volume"]
    assert ev and ev[0].rejected_reason.startswith("invalid_baseline")


@pytest.mark.parametrize("kind", ["correlation", "relative_strength"])
@pytest.mark.parametrize("split_leg", ["A", "B"])
def test_cross_series_split_day_is_rejected(kind, split_leg):
    rng = np.random.default_rng(4)
    rb = rng.normal(0, 0.002, 300)
    ra = rb + rng.normal(0, 0.0003, 300)
    if kind == "correlation":
        ra[-20:] = -rb[-20:]
        detector = CorrelationBreakdown([("A", "B")])
    else:
        ra[-20:] += 0.003
        detector = RelativeStrengthAnomaly({"A": "B"})
    actions = {T0.date().replace(day=2): (None, 2.0)}
    contexts = {
        sym: make_ctx(
            frame_from_returns(r, start=T0 + timedelta(hours=3)),
            sym,
            actions=actions if sym == split_leg else {},
            lookback_bars=30,
        )
        for sym, r in (("A", ra), ("B", rb))
    }
    events = run_detectors(contexts, [], [detector])
    assert events
    assert all("corporate_action:split" in (e.rejected_reason or "") for e in events)


@pytest.mark.parametrize("detector", [AbnormalMove(), PotentialOverreaction()], ids=lambda d: d.name)
def test_adjacent_episode_boundaries_replay_first_trigger(detector):
    df = base(n=220)
    p = df["close"].iloc[-4]
    if isinstance(detector, AbnormalMove):
        closes = [p * 0.97, p * 0.91, p * 0.91]
    else:
        closes = [p * 1.05, p * 1.029, p * 1.01]
    for i, c in enumerate(closes, len(df) - 3):
        set_bar(df, i, close=c)
    full = detector.detect(make_ctx(df))
    for end in range(len(df) - 2, len(df) + 1):
        prefix = df.iloc[:end]
        cutoff = prefix["ts"].iloc[-1]
        replayed = detector.detect(make_ctx(prefix))
        assert replayed == [e for e in full if e.bar_ts <= cutoff]
    assert len(full) == 1


def test_regime_confirmation_resets_when_dead_band_interrupts():
    ctx = make_ctx(base(n=6), regime_confirm=2)
    ctx._cache["adx"] = pd.DataFrame(
        {"adx": [15.0, 15.0, 30.0, 22.0, 30.0, 30.0], "plus_di": 20.0, "minus_di": 10.0}
    )
    assert RegimeTransition().regimes(ctx).tolist() == [None, "RANGE", "RANGE", "RANGE", "RANGE", "TREND_UP"]


def test_overreaction_cannot_cross_a_missing_bar():
    df = base(seed=20, n=220)
    p = df["close"].iloc[-3]
    set_bar(df, len(df) - 2, close=p * 1.05)
    set_bar(df, len(df) - 1, close=p * 1.025)
    detector = PotentialOverreaction()
    assert detector.detect(make_ctx(df))[-1].bar_ts == df["ts"].iloc[-1]
    df.loc[len(df) - 1, "ts"] += timedelta(hours=1)
    assert detector.detect(make_ctx(df)) == []


def test_fisher_uses_actual_paired_samples_and_refuses_low_coverage():
    rng = np.random.default_rng(321)
    ra = rng.normal(0, 0.002, 180)
    rb = ra.copy()
    rb[-10:] *= -1
    p = {"lookback_bars": 12, "corr_long": 30, "corr_short": 10}
    a = frame_from_returns(ra).drop(index=153)
    b = frame_from_returns(rb).drop(index=169)
    detector = CorrelationBreakdown([("A", "B")])

    def run(**kw):
        return detector.detect({"A": make_ctx(a, "A", **p, **kw), "B": make_ctx(b, "B", **p, **kw)})

    events = run()
    assert events and not run(min_data_frac=1.0)
    for event in events:
        i = int((event.bar_ts - T0).total_seconds() // 300)
        keep = np.ones(len(ra), dtype=bool)
        keep[[153, 154, 169, 170]] = False
        long = np.arange(i - 39, i - 9)
        short = np.arange(i - 9, i + 1)
        long, short = long[keep[long]], short[keep[short]]
        rl = np.corrcoef(ra[long], rb[long])[0, 1]
        rs = np.corrcoef(ra[short], rb[short])[0, 1]
        fisher = lambda r: np.arctanh(np.clip(r, -0.999, 0.999))  # noqa: E731
        expected = (fisher(rl) - fisher(rs)) / np.sqrt(1 / (len(long) - 3) + 1 / (len(short) - 3))
        assert event.value == pytest.approx(expected)
        assert f"{len(long)}/30 prior, {len(short)}/10 recent" in event.evidence[1]
        assert "multiple_testing: not controlled" in event.caveats


def test_relative_strength_centers_on_prior_drift_and_requires_coverage():
    rng = np.random.default_rng(711)
    rb = rng.normal(0, 0.001, 240)
    ra = rb + 0.003 + np.tile([-0.0002, 0.0002], 120)
    detector = RelativeStrengthAnomaly({"A": "B"})
    b = frame_from_returns(rb)

    def run(a, reference=b):
        return detector.detect({"A": make_ctx(a, "A"), "B": make_ctx(reference, "B")})

    assert run(frame_from_returns(ra)) == []
    ra[-8:] += 0.003
    a = frame_from_returns(ra)
    assert run(a)[0].bias == 1
    assert run(a, b.drop(index=range(180, 240, 3))) == []


@pytest.mark.parametrize("name", ["correlation", "relative_strength"])
def test_cross_series_episodes_replay_at_each_recent_boundary(name):
    rng = np.random.default_rng(436)
    rb = rng.normal(0, 0.001, 260)
    ra = rb + rng.normal(0, 0.0003, 260)
    if name == "correlation":
        ra[-12:] = -rb[-12:]
        detector = CorrelationBreakdown([("A", "B")])
    else:
        ra[-12:] += 0.004
        detector = RelativeStrengthAnomaly({"A": "B"})
    a, b = frame_from_returns(ra), frame_from_returns(rb)

    def detect(n):
        return detector.detect(
            {
                "A": make_ctx(a.iloc[:n], "A", lookback_bars=30),
                "B": make_ctx(b.iloc[:n], "B", lookback_bars=30),
            }
        )

    whole = detect(len(a))
    assert whole
    for n in range(len(a) - 10, len(a) + 1):
        assert detect(n) == [event for event in whole if event.bar_ts <= a["ts"].iloc[n - 1]]
