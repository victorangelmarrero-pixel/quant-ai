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

NO_NEWS = "No news/earnings data yet: the move may be fundamentally justified."


def _sign(x: float) -> int:
    return int(np.sign(x)) if pd.notna(x) else 0


class AbnormalMove(Detector):
    """|robust z| of the 1-bar log return >= move_z (median/MAD of the prior window)."""

    name = "abnormal_move"

    def detect(self, ctx: SeriesContext) -> list[AnomalyEvent]:
        p, z, r = ctx.params, ctx.move_z, ctx.r1
        out = []
        for i in ctx.tail_indices(z.abs() >= p.move_z, z):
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
        for i in ctx.tail_indices(mask, zw):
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
        for i in ctx.tail_indices(wmask, wick / sigma1):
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
        for i in ctx.tail_indices((rv >= p.volume_rvol) & (lz >= p.volume_z), rv):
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
        for i in ctx.tail_indices(z.abs() >= p.dev_z, z):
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
        for i in ctx.tail_indices(ratio >= p.vol_ratio, ratio):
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
        best: dict[int, tuple[float, int, float]] = {}
        for t in range(max(1, n - p.lookback_bars), n):
            cands = [s for s in range(max(1, t - p.over_horizon), t) if abs(z.iloc[s]) >= p.move_z]
            if not cands:
                continue
            s = max(cands, key=lambda k: abs(z.iloc[k]))
            move = c.iloc[s] - c.iloc[s - 1]
            if move == 0:
                continue
            retrace = float((c.iloc[s] - c.iloc[t]) * np.sign(move) / abs(move))
            if p.over_retrace_min <= retrace <= 1.0:
                best[t] = (retrace, s, float(np.sign(move)))
        if not best:
            return out
        by_src: dict[int, int] = {}
        for t, (_, s, _) in best.items():
            by_src[s] = max(by_src.get(s, t), t)
        for s, t in by_src.items():
            retrace, _, sgn = best[t]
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
                    move_direction=int(-sgn),
                    bias=int(-sgn),
                    evidence=(f"move of z={z.iloc[s]:+.1f} {t - s} bar(s) ago, {retrace:.0%} retraced",),
                    conflicts=tuple(conf),
                    caveats=(NO_NEWS, "bias is a reversal hypothesis only"),
                )
            )
        return out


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
        for v in raw:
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
            out.append(cur)
        return pd.Series(out, index=raw.index, dtype=object)

    def detect(self, ctx: SeriesContext) -> list[AnomalyEvent]:
        p, reg = ctx.params, self.regimes(ctx)
        out, n = [], len(reg)
        for i in range(max(1, n - p.lookback_bars), n):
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
    x = pd.DataFrame({"ts": a.df["ts"], "ra": a.r1.to_numpy()})
    y = pd.DataFrame({"ts": b.df["ts"], "rb": b.r1.to_numpy()})
    return x.merge(y, on="ts", how="inner").reset_index(drop=True)


class CorrelationBreakdown(CrossSeriesDetector):
    """Short-window return correlation falls well below the preceding long-window correlation.
    z = Fisher-transform difference. Windows are serially dependent, so z overstates
    significance: treat as a screening statistic only."""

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
            rs = ind.rolling_corr(m["ra"], m["rb"], p.corr_short, p.mp(p.corr_short))
            rl = ind.rolling_corr(m["ra"], m["rb"], p.corr_long, p.mp(p.corr_long)).shift(p.corr_short)
            dz = (np.arctanh(rl.clip(-0.999, 0.999)) - np.arctanh(rs.clip(-0.999, 0.999))) / np.sqrt(
                1.0 / (p.corr_long - 3) + 1.0 / (p.corr_short - 3)
            )
            mask = (rl >= p.corr_min_long) & ((rl - rs) >= p.corr_drop) & (dz >= p.corr_z)
            n = len(m)
            for i in range(max(0, n - p.lookback_bars), n):
                if bool(mask.iloc[i]):
                    ts = m["ts"].iloc[i]
                    j = a.df.index[a.df["ts"] == ts][0]
                    out.append(
                        a.event(
                            self.name,
                            "correlation",
                            j,
                            dz.iloc[i],
                            p.corr_z,
                            symbol=f"{a_sym}~{b_sym}",
                            bias=0,
                            evidence=(
                                f"corr {rl.iloc[i]:.2f} (prior {p.corr_long} bars) fell to "
                                f"{rs.iloc[i]:.2f} (last {p.corr_short}); Fisher z {dz.iloc[i]:.1f}",
                            ),
                            caveats=("overlapping windows: z overstates significance",),
                        )
                    )
        return out


class RelativeStrengthAnomaly(CrossSeriesDetector):
    """Cumulative return difference vs a benchmark over `rs_window` bars, scaled by the robust
    sigma of 1-bar differences measured BEFORE the window; |z| >= rs_z. Bias follows the sign
    (relative-strength persistence hypothesis, unvalidated)."""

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
            S = d.rolling(w, min_periods=p.mp(w)).sum()
            sigma = ind.robust_sigma(d, p.robust_window, p.mp(p.robust_window)).shift(w - 1)
            z = S / (sigma * np.sqrt(w))
            n = len(m)
            for i in range(max(0, n - p.lookback_bars), n):
                if abs(z.iloc[i]) >= p.rs_z:
                    j = a.df.index[a.df["ts"] == m["ts"].iloc[i]][0]
                    out.append(
                        a.event(
                            self.name,
                            "relative_strength",
                            j,
                            z.iloc[i],
                            p.rs_z,
                            move_direction=_sign(S.iloc[i]),
                            bias=_sign(S.iloc[i]),
                            evidence=(
                                f"{sym} vs {bench}: {S.iloc[i]:+.2%} relative over {w} bars "
                                f"(z {z.iloc[i]:+.1f})",
                            ),
                            caveats=(f"benchmark choice ({bench}) is a configuration assumption",),
                        )
                    )
        return out
