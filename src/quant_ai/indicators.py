"""Vectorized, causal technical indicators (pandas/numpy).

Conventions
- Every value at index t uses only observations at or before t (no look-ahead). Tests verify
  that truncating the input never changes earlier outputs.
- Insufficient history yields NaN (never a guess). Zero denominators yield NaN, except where
  a limit is mathematically defined (documented per function). +/-inf is converted to NaN.
- Inputs are completed bars. Pass `quant_ai.data.calendar.completed_bars` output.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_ai.data.calendar import is_early_close


def _f(s: pd.Series) -> pd.Series:
    return s.astype("float64").replace([np.inf, -np.inf], np.nan)


def _safe_div(a: pd.Series, b: pd.Series) -> pd.Series:
    return a / b.where(b != 0)


def sma(s: pd.Series, n: int) -> pd.Series:
    return _f(s).rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    """Pandas EMA with adjust=False, seeded by the first value; emit after n observations."""
    return _f(s).ewm(span=n, adjust=False, min_periods=n).mean()


def wilder(s: pd.Series, n: int) -> pd.Series:
    """Seed with n consecutive observations' SMA, then use alpha=1/n. Gaps restart warmup."""
    x = _f(s).to_numpy()
    out = np.full(len(x), np.nan)
    count, total, average = 0, 0.0, np.nan
    for i, value in enumerate(x):
        if not np.isfinite(value):
            count, total, average = 0, 0.0, np.nan
            continue
        if count < n:
            count += 1
            total += value
            if count == n:
                average = total / n
        else:
            average += (value - average) / n
        out[i] = average
    return pd.Series(out, index=s.index, name=s.name)


def log_returns(close: pd.Series) -> pd.Series:
    c = _f(close).where(lambda x: x > 0)
    return np.log(c).diff()


def roc(s: pd.Series, n: int) -> pd.Series:
    """Rate of change: s_t / s_{t-n} - 1 (NaN for non-positive base)."""
    s = _f(s)
    base = s.shift(n)
    return s / base.where(base > 0) - 1.0


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder RSI. avg_loss == 0: 100 if avg_gain > 0, 50 if both are 0 (flat)."""
    d = _f(close).diff()
    ag, al = wilder(d.clip(lower=0), n), wilder((-d).clip(lower=0), n)
    out = 100.0 - 100.0 / (1.0 + ag / al.where(al > 0))
    out = out.mask((al == 0) & (ag > 0), 100.0).mask((al == 0) & (ag == 0), 50.0)
    return out.where(ag.notna() & al.notna())


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    h, lo, c = _f(high), _f(low), _f(close)
    pc = c.shift(1)
    tr = pd.concat([h - lo, (h - pc).abs(), (lo - pc).abs()], axis=1).max(axis=1, skipna=True)
    return tr.where(h.notna() & lo.notna() & c.notna())


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    return wilder(true_range(high, low, close), n)


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    """Bands from a rolling mean and POPULATION std (ddof=0). pct_b/bandwidth NaN if flat."""
    c = _f(close)
    mid = c.rolling(n, min_periods=n).mean()
    sd = c.rolling(n, min_periods=n).std(ddof=0)
    up, lo = mid + k * sd, mid - k * sd
    width = up - lo
    return pd.DataFrame(
        {
            "mid": mid,
            "upper": up,
            "lower": lo,
            "pct_b": _safe_div(c - lo, width),
            "bandwidth": _safe_div(width, mid.abs()),
        }
    )


def adx(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.DataFrame:
    """Wilder ADX with +DI/-DI. DI = 0 when ATR is 0; DX = 0 when both DIs are 0."""
    h, lo = _f(high), _f(low)
    up, down = h.diff(), -lo.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0).where(up.notna())
    minus_dm = down.where((down > up) & (down > 0), 0.0).where(down.notna())
    tr = true_range(h, lo, close)
    available = up.notna() & down.notna() & tr.notna() & _f(close).shift(1).notna()
    a = wilder(tr.where(available), n)
    plus, minus = wilder(plus_dm.where(available), n), wilder(minus_dm.where(available), n)
    pdi = (100.0 * _safe_div(plus, a)).mask((a == 0) & plus.notna(), 0.0)
    mdi = (100.0 * _safe_div(minus, a)).mask((a == 0) & minus.notna(), 0.0)
    denom = pdi + mdi
    dx = (100.0 * (pdi - mdi).abs() / denom.where(denom > 0)).where(denom > 0, 0.0)
    dx = dx.where(pdi.notna() & mdi.notna())
    return pd.DataFrame({"adx": wilder(dx, n), "plus_di": pdi, "minus_di": mdi})


def session_vwap(df: pd.DataFrame, tz: str) -> pd.Series:
    """Intraday VWAP, reset each calendar day in `tz` (use America/New_York for US equities,
    UTC for crypto). Typical price (H+L+C)/3 weighted by volume; NaN until volume > 0.
    Meaningful for intraday bars only."""
    day = df["ts"].dt.tz_convert(tz).dt.date
    tp = (_f(df["high"]) + _f(df["low"]) + _f(df["close"])) / 3.0
    pv, vol = (tp * df["volume"]).groupby(day).cumsum(), df["volume"].groupby(day).cumsum()
    return _safe_div(pv, vol.astype("float64"))


def relative_volume(volume: pd.Series, n: int = 20) -> pd.Series:
    """Volume / mean of the PRIOR n bars (current bar excluded)."""
    v = _f(volume)
    return _safe_div(v, v.shift(1).rolling(n, min_periods=n).mean())


def relative_volume_tod(df: pd.DataFrame, tz: str, sessions: int = 20) -> pd.Series:
    """Volume / median volume of the same time-of-day slot over the prior `sessions` days.
    Required for intraday equities, whose volume is strongly U-shaped (open/close heavy)."""
    local = df["ts"].dt.tz_convert(tz)
    slot = local.dt.hour * 60 + local.dt.minute
    v = _f(df["volume"])
    reference = v
    if tz == "America/New_York":
        early = {day: is_early_close(day) for day in local.dt.date.unique()}
        reference = v.mask(local.dt.date.map(early))
    normal = reference.dropna()
    medians = normal.groupby(slot).transform(
        lambda x: x.rolling(sessions, min_periods=max(5, sessions // 2)).median()
    )
    base = medians.reindex(v.index).groupby(slot).transform(lambda x: x.ffill().shift())
    return _safe_div(v, base)


def _mp(n: int, min_periods: int | None) -> int:
    return n if min_periods is None else min_periods


def rolling_volatility(
    returns: pd.Series,
    n: int = 20,
    periods_per_year: float | None = None,
    min_periods: int | None = None,
) -> pd.Series:
    vol = _f(returns).rolling(n, min_periods=_mp(n, min_periods)).std()
    return vol * np.sqrt(periods_per_year) if periods_per_year else vol


def zscore(
    s: pd.Series, n: int = 20, exclude_current: bool = False, min_periods: int | None = None
) -> pd.Series:
    """(x - rolling mean) / rolling std. With exclude_current the statistics come from the
    previous n bars only (so an outlier cannot dilute its own score)."""
    x = _f(s)
    ref = x.shift(1) if exclude_current else x
    mp = _mp(n, min_periods)
    mu, sd = ref.rolling(n, min_periods=mp).mean(), ref.rolling(n, min_periods=mp).std()
    return (x - mu) / sd.where(sd > 0)


def _mad(s: pd.Series, n: int, min_periods: int | None) -> tuple[pd.Series, pd.Series]:
    ref = _f(s).shift(1)  # prior bars only
    mp = _mp(n, min_periods)
    med = ref.rolling(n, min_periods=mp).median()
    mad = ref.rolling(n, min_periods=mp).apply(lambda w: np.nanmedian(np.abs(w - np.nanmedian(w))), raw=True)
    return med, mad


def robust_zscore(s: pd.Series, n: int = 100, min_periods: int | None = None) -> pd.Series:
    """0.6745 * (x - median) / MAD using the PRIOR n bars (NaNs ignored down to min_periods).
    NaN if MAD == 0 (conservative: no detection on dead series)."""
    med, mad = _mad(s, n, min_periods)
    return 0.6745 * (_f(s) - med) / mad.where(mad > 0)


def robust_sigma(s: pd.Series, n: int = 100, min_periods: int | None = None) -> pd.Series:
    """1.4826 * MAD of the prior n bars: outlier-resistant standard-deviation estimate."""
    _, mad = _mad(s, n, min_periods)
    return 1.4826 * mad.where(mad > 0)


def rolling_corr(a: pd.Series, b: pd.Series, n: int = 50, min_periods: int | None = None) -> pd.Series:
    return _f(a).rolling(n, min_periods=_mp(n, min_periods)).corr(_f(b))


def corwin_schultz_spread(high: pd.Series, low: pd.Series) -> pd.Series:
    """Two-bar full-spread proxy. Disjoint price ranges leave the estimate unavailable."""
    valid = (high >= low) & (low > 0) & np.isfinite(high) & np.isfinite(low)
    high, low = high.where(valid), low.where(valid)
    squared_range = np.log(high / low) ** 2
    beta = squared_range + squared_range.shift()
    gamma = np.log(high.rolling(2).max() / low.rolling(2).min()) ** 2
    denominator = 3 - 2 * np.sqrt(2)
    alpha = (np.sqrt(2 * beta) - np.sqrt(beta)) / denominator - np.sqrt(gamma / denominator)
    overlapping = (low <= high.shift()) & (high >= low.shift())
    return (2 * np.tanh(alpha.clip(lower=0) / 2)).where(overlapping)
