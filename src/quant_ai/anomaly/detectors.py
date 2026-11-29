"""Detectors implementable with OHLCV alone. See each class for the exact statistic.

Common caveats (attached to every price event): no news/earnings feed exists yet, so a
move may be fundamentally justified; thresholds are untuned and results are unvalidated.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_ai import indicators as ind
from quant_ai.anomaly.base import (
    AnomalyEvent,
    CrossSeriesDetector,
    Detector,
    SeriesContext,
)
from quant_ai.data.calendar import expected_bar_starts

NO_NEWS = "No news/earnings data yet: the move may be fundamentally justified."


def _sign(x: float) -> int:
    return int(np.sign(x)) if pd.notna(x) else 0


class AbnormalMove(Detector):
    """|robust z| of the 1-bar log return >= move_z (median/MAD of the prior window)."""

    name = "abnormal_move"

    def detect(self, ctx: SeriesContext) -> list[AnomalyEvent]:
        p, z, r = ctx.params, ctx.move_z, ctx.r1
        out = []
        for i in ctx.tail_indices(z.abs() >= p.move_z):
            atr = ctx.atr_prior.iloc[i]
            c0 = ctx.close.iloc[i - 1]
            ev = [f"1-bar return {r.iloc[i]:+.2%}, robust z {z.iloc[i]:+.1f} (threshold {p.move_z:g})"]
            if pd.notna(atr) and atr > 0:
                ev.append(f"move = {abs(ctx.close.iloc[i] - c0) / atr:.1f} x prior ATR")
            out.append(
                ctx.event(
                    self.name,
                    "price",
                    i,
                    z.iloc[i],
                    p.move_z,
                    move_direction=_sign(r.iloc[i]),
                    bias=0,
                    evidence=tuple(ev),
                    caveats=(NO_NEWS,),
                )
            )
        return out


class FlashCrashCandidate(Detector):
    """Two paths, both against robust sigma measured before the move:
    1. Close-based: close-to-close drop over `flash_window` bars beyond flash_z sigmas AND deeper
       than flash_min_drop -> candidate (bias +1 is a rebound hypothesis only).
    2. Wick-only: a single bar whose LOW is that extreme but whose close recovers >= 90% of the
       way to the prior close. That pattern is more often a bad print or a thin-book wick than a
       tradable crash, so it is emitted as a REJECTED event (`possible_bad_print`) for
       transparency and never ranked."""

    name = "flash_crash_candidate"

    def detect(self, ctx: SeriesContext) -> list[AnomalyEvent]:
        p, w = ctx.params, ctx.params.flash_window
        c, low = ctx.close, ctx.df["low"].astype(float)
        clean = (ctx.bars["contiguous"] & ~ctx.bars["session_first"]).astype(float)
        sigma1 = ind.robust_sigma(ctx.r1, p.robust_window, p.mp(p.robust_window))
        R = np.log(c / c.shift(w))
        valid = clean.rolling(w, min_periods=w).min() == 1.0
        zw = R / (sigma1.shift(w - 1) * np.sqrt(w))
        mask = valid & (zw <= -p.flash_z) & (R <= -p.flash_min_drop)
        out = []
        for i in ctx.tail_indices(mask):
            start = c.iloc[i - w]
            lo = low.iloc[i - w + 1 : i + 1].min()
            span = start - lo
            rebound = float((c.iloc[i] - lo) / span) if span > 0 else 0.0
            rv = ctx.rvol.iloc[i]
            ev = [
                f"{w}-bar drop {R.iloc[i]:+.2%} (z {zw.iloc[i]:+.1f}, threshold -{p.flash_z:g}); "
                f"intrabar low {(lo / start - 1):+.2%}",
                f"recovered {rebound:.0%} of the low-to-start range by the close",
            ]
            conf = []
            if pd.notna(rv):
                ev.append(f"relative volume {rv:.2f}")
                if rv < 1.0:
                    conf.append("sharp drop on below-normal volume (possible thin book or bad data)")
            out.append(
                ctx.event(
                    self.name,
                    "price",
                    i,
                    zw.iloc[i],
                    p.flash_z,
                    move_direction=-1,
                    bias=1,
                    evidence=tuple(ev),
                    conflicts=tuple(conf),
                    caveats=(NO_NEWS, "bias +1 is a rebound hypothesis only"),
                )
            )
        prev = c.shift(1)
        wick = np.log(low / prev)
        recovered = (c - low) / (prev - low).where(prev > low)
        wmask = (
            (clean >= 1.0)
            & (wick <= -p.flash_min_drop)
            & (wick / sigma1 <= -p.flash_z)
            & (recovered >= 0.9)
            & ~mask.fillna(False)
        )
        for i in ctx.tail_indices(wmask):
            out.append(
                ctx.event(
                    self.name,
                    "price",
                    i,
                    (wick / sigma1).iloc[i],
                    p.flash_z,
                    move_direction=-1,
                    bias=0,
                    tags=("possible_bad_print",),
                    rejected_reason="possible_bad_print: intrabar spike fully recovered by the close",
                    evidence=(
                        f"intrabar low {wick.iloc[i]:+.2%} below the prior close, "
                        f"{recovered.iloc[i]:.0%} recovered by the close",
                    ),
                )
            )
        return out


class UnusualVolume(Detector):
    """Relative volume >= volume_rvol (same time-of-day median for intraday equities, else the
    prior-20-bar mean) AND robust z of log volume >= volume_z."""

    name = "unusual_volume"

    def detect(self, ctx: SeriesContext) -> list[AnomalyEvent]:
        p, v = ctx.params, ctx.df["volume"].astype(float)
        rv = ctx.rvol
        lz = ind.robust_zscore(np.log(v.where(v > 0)), p.volume_window, p.mp(p.volume_window))
        out = []
        for i in ctx.tail_indices((rv >= p.volume_rvol) & (lz >= p.volume_z)):
            r, mz = ctx.r1.iloc[i], ctx.move_z.iloc[i]
            ev = [
                f"relative volume {rv.iloc[i]:.1f}x (threshold {p.volume_rvol:g}x); "
                f"log-volume z {lz.iloc[i]:.1f}"
            ]
            conf = []
            if pd.isna(mz) or abs(mz) < 1.0:
                conf.append(
                    "volume spike without a matching price move (absorption, rebalance or data issue)"
                )
            out.append(
                ctx.event(
                    self.name,
                    "volume",
                    i,
                    rv.iloc[i],
                    p.volume_rvol,
                    move_direction=_sign(r),
                    bias=0,
                    evidence=tuple(ev),
                    conflicts=tuple(conf),
                )
            )
        return out


class StatisticalDeviation(Detector):
    """|z| of close vs the prior `dev_window` bars' mean/std >= dev_z. Bias is toward the mean
    (a reversion hypothesis); conflicts when a strong trend points the same way."""

    name = "price_deviation"

    def detect(self, ctx: SeriesContext) -> list[AnomalyEvent]:
        p, c = ctx.params, ctx.close
        z = ind.zscore(c, p.dev_window, exclude_current=True, min_periods=p.mp(p.dev_window))
        out = []
        for i in ctx.tail_indices(z.abs() >= p.dev_z):
            s = _sign(z.iloc[i])
            a = ctx.adx.iloc[i]
            conf = []
            if pd.notna(a["adx"]) and a["adx"] >= 25 and _sign(a["plus_di"] - a["minus_di"]) == s:
                conf.append(f"ADX {a['adx']:.0f}: strong trend in the same direction (continuation risk)")
            out.append(
                ctx.event(
                    self.name,
                    "price",
                    i,
                    z.iloc[i],
                    p.dev_z,
                    move_direction=s,
                    bias=-s,
                    evidence=(f"close is {z.iloc[i]:+.1f} sigma from its {p.dev_window}-bar mean",),
                    conflicts=tuple(conf),
                    caveats=(NO_NEWS,),
                )
            )
        return out


class VolatilitySpike(Detector):
    """Short-window realised vol / vol of the preceding long window (no overlap) >= vol_ratio."""

    name = "volatility_spike"

    def detect(self, ctx: SeriesContext) -> list[AnomalyEvent]:
        p = ctx.params
        rs = ind.rolling_volatility(ctx.r1, p.vol_short, min_periods=p.mp(p.vol_short))
        rl = ind.rolling_volatility(ctx.r1, p.vol_long, min_periods=p.mp(p.vol_long)).shift(p.vol_short)
        ratio = rs / rl.where(rl > 0)
        out = []
        for i in ctx.tail_indices(ratio >= p.vol_ratio):
            out.append(
                ctx.event(
                    self.name,
                    "volatility",
                    i,
                    ratio.iloc[i],
                    p.vol_ratio,
                    bias=0,
                    evidence=(
                        f"{p.vol_short}-bar vol is {ratio.iloc[i]:.1f}x the preceding "
                        f"{p.vol_long}-bar vol (threshold {p.vol_ratio:g}x)",
                    ),
                )
            )
        return out


class PotentialOverreaction(Detector):
    """A large 1-bar move (|robust z| >= move_z) within the last `over_horizon` bars that has
    since retraced between over_retrace_min and 100% of its size. Hypothesis: partial reversal
    in progress. Cannot attribute cause (no news data)."""

    name = "potential_overreaction"

    def detect(self, ctx: SeriesContext) -> list[AnomalyEvent]:
        p, z, c = ctx.params, ctx.move_z, ctx.close
        n, out = len(ctx.df), []
        cutoff = max(1, n - p.lookback_bars - 1)
        clean = ctx.bars["contiguous"] & ~ctx.bars["session_first"]
        for s in range(max(1, cutoff - p.over_horizon), n - 1):
            if not abs(z.iloc[s]) >= p.move_z:
                continue
            move = c.iloc[s] - c.iloc[s - 1]
            if move == 0:
                continue
            sgn = np.sign(move)
            for t in range(s + 1, min(n, s + p.over_horizon + 1)):
                if not clean.iloc[t]:
                    break
                retrace = float((c.iloc[s] - c.iloc[t]) * sgn / abs(move))
                if p.over_retrace_min <= retrace <= 1.0:
                    break
            else:
                continue
            if not clean.iloc[t] or t < cutoff:
                continue
            rv = ctx.rvol.iloc[s]
            conf = []
            if pd.notna(rv) and rv < 1.0:
                conf.append("initial move on thin volume (possible bad print rather than overreaction)")
            out.append(
                ctx.event(
                    self.name,
                    "overreaction",
                    t,
                    retrace,
                    p.over_retrace_min,
                    source_bar_ts=ctx.df["ts"].iloc[s].to_pydatetime(),
                    move_direction=int(-sgn),
                    bias=int(-sgn),
                    evidence=(f"move of z={z.iloc[s]:+.1f} {t - s} bar(s) ago, {retrace:.0%} retraced",),
                    conflicts=tuple(conf),
                    caveats=(NO_NEWS, "bias is a reversal hypothesis only"),
                )
            )
        return sorted(out, key=lambda e: e.bar_ts)


class RegimeTransition(Detector):
    """Trend/range regime from ADX (+DI/-DI) with hysteresis: TREND_UP/TREND_DOWN when ADX >=
    regime_adx_trend, RANGE when ADX < regime_adx_range, otherwise unchanged. A change is
    reported only after it persists `regime_confirm` bars (reduces flicker)."""

    name = "regime_transition"

    def regimes(self, ctx: SeriesContext) -> pd.Series:
        p, a = ctx.params, ctx.adx
        raw = pd.Series(None, index=a.index, dtype=object)
        raw[(a["adx"] >= p.regime_adx_trend) & (a["plus_di"] >= a["minus_di"])] = "TREND_UP"
        raw[(a["adx"] >= p.regime_adx_trend) & (a["plus_di"] < a["minus_di"])] = "TREND_DOWN"
        raw[a["adx"] < p.regime_adx_range] = "RANGE"
        out, cur, cand, cnt = [], None, None, 0
        for v, contiguous in zip(raw, ctx.bars["contiguous"], strict=True):
            if not contiguous:
                cand, cnt = None, 0
            if v is not None and v == v:
                if v == cur:
                    cand, cnt = None, 0
                elif v == cand:
                    cnt += 1
                    if cnt >= p.regime_confirm:
                        cur, cand, cnt = v, None, 0
                else:
                    cand, cnt = v, 1
                    if p.regime_confirm <= 1:
                        cur, cand, cnt = v, None, 0
            else:
                cand, cnt = None, 0
            out.append(cur)
        return pd.Series(out, index=raw.index, dtype=object)

    def detect(self, ctx: SeriesContext) -> list[AnomalyEvent]:
        p, reg = ctx.params, self.regimes(ctx)
        out, n = [], len(reg)
        for i in range(max(1, n - p.lookback_bars - 1), n):
            prev, cur = reg.iloc[i - 1], reg.iloc[i]
            if cur is not None and prev is not None and cur != prev:
                adx = ctx.adx["adx"].iloc[i]
                thr = p.regime_adx_range if cur == "RANGE" else p.regime_adx_trend
                val = thr / max(adx, 1e-9) if cur == "RANGE" else adx
                out.append(
                    ctx.event(
                        self.name,
                        "regime",
                        i,
                        val,
                        thr,
                        bias=0,
                        evidence=(
                            f"regime {prev} -> {cur} (ADX {adx:.1f}, confirmed {p.regime_confirm} bars)",
                        ),
                        tags=(cur,),
                    )
                )
        return out


# ------------------------------------------------------------------ cross-series detectors
def _aligned_returns(a: SeriesContext, b: SeriesContext) -> pd.DataFrame:
    start = max(a.df["ts"].iloc[0], b.df["ts"].iloc[0])
    end = min(a.df["ts"].iloc[-1], b.df["ts"].iloc[-1])
    grid = expected_bar_starts(a.asset_class, a.timeframe, start, end)
    if a.asset_class.is_us_session != b.asset_class.is_us_session:
        grid = grid.intersection(expected_bar_starts(b.asset_class, b.timeframe, start, end))
    return pd.DataFrame(
        {
            "ra": pd.Series(a.r1.to_numpy(), index=a.df["ts"]).reindex(grid),
            "rb": pd.Series(b.r1.to_numpy(), index=b.df["ts"]).reindex(grid),
        }
    )


def _cross_starts(mask: pd.Series, lookback: int) -> list[int]:
    starts = mask & ~mask.shift(fill_value=False)
    indices = np.flatnonzero(starts.to_numpy())
    return indices[indices >= len(starts) - 1 - lookback].tolist()


def _cross_event(a, b, m, i, detector, kind, value, threshold, window, **kw) -> AnomalyEvent:
    ts = m.index[i]
    j, k = a.df["ts"].searchsorted(ts), b.df["ts"].searchsorted(ts)
    event = a.event(
        detector,
        kind,
        j,
        value,
        threshold,
        comparison_symbol=b.symbol,
        source_bar_ts=m.index[i - window + 1].to_pydatetime(),
        **kw,
    )
    return event.model_copy(update={"known_at": max(event.known_at, b.known_at(k))})


class CorrelationBreakdown(CrossSeriesDetector):
    """Short-window return correlation falls well below the preceding long-window correlation.
    The scaled Fisher-transform difference is a screening score. Empirical return tests
    and multiple-testing correction are performed separately in offline validation."""

    name = "correlation_breakdown"

    def __init__(self, pairs: list[tuple[str, str]]):
        self.pairs = pairs

    def detect(self, universe: dict[str, SeriesContext]) -> list[AnomalyEvent]:
        out: list[AnomalyEvent] = []
        for a_sym, b_sym in self.pairs:
            a, b = universe.get(a_sym), universe.get(b_sym)
            if a is None or b is None:
                continue
            p = a.params
            m = _aligned_returns(a, b)
            if len(m) < p.corr_long + p.corr_short:
                continue
            paired = m.notna().all(axis=1)
            short_n = paired.rolling(p.corr_short).sum()
            long_n = paired.rolling(p.corr_long).sum().shift(p.corr_short)
            rs = ind.rolling_corr(m["ra"], m["rb"], p.corr_short, p.mp(p.corr_short))
            rl = ind.rolling_corr(m["ra"], m["rb"], p.corr_long, p.mp(p.corr_long)).shift(p.corr_short)
            se = np.sqrt(1.0 / (long_n.where(long_n > 3) - 3) + 1.0 / (short_n.where(short_n > 3) - 3))
            dz = (np.arctanh(rl.clip(-0.999, 0.999)) - np.arctanh(rs.clip(-0.999, 0.999))) / se
            coverage_ok = (long_n >= p.mp(p.corr_long)) & (short_n >= p.mp(p.corr_short))
            mask = (
                paired & coverage_ok & (rl >= p.corr_min_long) & ((rl - rs) >= p.corr_drop) & (dz >= p.corr_z)
            )
            for i in _cross_starts(mask, p.lookback_bars):
                out.append(
                    _cross_event(
                        a,
                        b,
                        m,
                        i,
                        self.name,
                        "correlation",
                        dz.iloc[i],
                        p.corr_z,
                        p.corr_long + p.corr_short,
                        symbol=f"{a_sym}~{b_sym}",
                        evidence=(
                            f"corr {rl.iloc[i]:.2f} fell to {rs.iloc[i]:.2f}; Fisher z {dz.iloc[i]:.1f}",
                            f"aligned coverage: {long_n.iloc[i]:g}/{p.corr_long} prior, "
                            f"{short_n.iloc[i]:g}/{p.corr_short} recent",
                        ),
                        caveats=(
                            "serial dependence and overlapping tests",
                            "multiple_testing: not controlled",
                        ),
                    )
                )
        return out


class RelativeStrengthAnomaly(CrossSeriesDetector):
    """Cumulative paired return difference minus prior median drift, scaled by prior
    robust sigma and the square root of the paired count. Bias follows the residual."""

    name = "relative_strength"

    def __init__(self, benchmarks: dict[str, str]):
        self.benchmarks = benchmarks

    def detect(self, universe: dict[str, SeriesContext]) -> list[AnomalyEvent]:
        out: list[AnomalyEvent] = []
        for sym, bench in self.benchmarks.items():
            a, b = universe.get(sym), universe.get(bench)
            if a is None or b is None or sym == bench:
                continue
            p, w = a.params, a.params.rs_window
            m = _aligned_returns(a, b)
            if len(m) < p.robust_window + w:
                continue
            d = m["ra"] - m["rb"]
            n = d.rolling(w).count()
            ref = d.shift(w).rolling(p.robust_window, min_periods=p.mp(p.robust_window))
            drift = ref.median()
            baseline_n = d.notna().rolling(p.robust_window).sum().shift(w)
            total = d.rolling(w, min_periods=p.mp(w)).sum()
            excess = total - n * drift
            sigma = ind.robust_sigma(d, p.robust_window, p.mp(p.robust_window)).shift(w - 1)
            z = excess / (sigma * np.sqrt(n))
            mask = d.notna() & (n >= p.mp(w)) & (baseline_n >= p.mp(p.robust_window)) & (z.abs() >= p.rs_z)
            for i in _cross_starts(mask, p.lookback_bars):
                out.append(
                    _cross_event(
                        a,
                        b,
                        m,
                        i,
                        self.name,
                        "relative_strength",
                        z.iloc[i],
                        p.rs_z,
                        p.robust_window + w,
                        bias=_sign(excess.iloc[i]),
                        move_direction=_sign(excess.iloc[i]),
                        evidence=(
                            f"{sym} vs {bench}: {total.iloc[i]:+.2%} relative, "
                            f"{excess.iloc[i]:+.2%} above prior median drift (z {z.iloc[i]:+.1f})",
                            f"aligned coverage: {baseline_n.iloc[i]:g}/{p.robust_window} prior, "
                            f"{n.iloc[i]:g}/{w} recent",
                        ),
                        caveats=(
                            f"benchmark choice ({bench}) is a configuration assumption",
                            "multiple_testing: not controlled",
                        ),
                    )
                )
        return out
