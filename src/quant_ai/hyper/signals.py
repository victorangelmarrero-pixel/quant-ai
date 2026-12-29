"""Breakouts, Bitcoin direction and confirmations. Every value at bar i uses bars up to i, already closed."""

from __future__ import annotations

from functools import cached_property

import numpy as np
import pandas as pd

from quant_ai import indicators as ind
from quant_ai.hyper.data import BAR, Panel

BTC_MODELS = ("none", "A", "B", "C", "D", "E")
PIVOT = 5


def _roll(x: np.ndarray, n: int, how: str) -> np.ndarray:
    return getattr(pd.DataFrame(x.T).rolling(n, min_periods=n), how)().to_numpy().T


def lag(x: np.ndarray, n=1) -> np.ndarray:
    out = np.full(x.shape, np.nan)
    out[..., n:] = x[..., :-n]
    return out


def pivots(high: np.ndarray, low: np.ndarray, side=PIVOT):
    """Last two confirmed swing highs and lows known at each bar. A swing is confirmed `side` bars after it happened."""
    n = len(high)
    out = np.full((4, n), np.nan)  # last high, previous high, last low, previous low
    state = [np.nan] * 4
    for i in range(n):
        j = i - side
        if j >= side:
            a, b = high[j - side : i + 1], low[j - side : i + 1]
            if high[j] == a.max() and (a[:side] < high[j]).all():
                state[0], state[1] = high[j], state[0]
            if low[j] == b.min() and (b[:side] > low[j]).all():
                state[2], state[3] = low[j], state[2]
        out[:, i] = state
    return out


# ---------------------------------------------------------------- Bitcoin
def btc_direction(p: Panel, model: str) -> np.ndarray:
    """+1 bullish, -1 bearish, 0 neutral or not enough history."""
    i = p.row("BTC")
    c, h, low = p.close[i], p.high[i], p.low[i]
    n = len(c)
    if model == "none":
        return np.zeros(n, np.int8)
    s = pd.Series(c)
    trend = lambda x, a, b, z: np.where((x > ind.ema(x, z)) & (ind.ema(x, a) > ind.ema(x, b)), 1,  # noqa: E731
                                        np.where((x < ind.ema(x, z)) & (ind.ema(x, a) < ind.ema(x, b)), -1, 0))  # fmt: skip
    if model == "A":
        return trend(s, 20, 50, 200).astype(np.int8)
    if model == "B":
        # Direction of the last confirmed structural break. Two lower swings against it (or higher, below) make it neutral.
        h1, h0, l1, l0 = pivots(h, low)
        broken = np.where(c > h1, 1.0, np.where(c < l1, -1.0, np.nan))
        state = pd.Series(broken).ffill().fillna(0).to_numpy()
        against = np.where(state > 0, (h1 < h0) & (l1 < l0) & (c <= h1), (h1 > h0) & (l1 > l0) & (c >= l1))
        return np.where(against, 0, state).astype(np.int8)
    if model == "C":
        r = np.log(s).diff()
        fast, slow = s.pct_change(30, fill_method=None), np.log(s).diff(90)
        strength = slow / (r.rolling(90, min_periods=90).std() * np.sqrt(90))
        share = np.sign(r).rolling(90, min_periods=90).mean()
        up, down = (fast > 0) & (strength > 0.5) & (share > 0), (fast < 0) & (strength < -0.5) & (share < 0)
        return np.where(up, 1, np.where(down, -1, 0)).astype(np.int8)
    day = p.time // 86_400_000
    ends = np.flatnonzero((p.time + BAR) % 86_400_000 == 0)  # bars whose close ends a UTC day
    if model == "D":
        short, daily = trend(s, 20, 50, 200), s.iloc[ends]
        label = trend(daily, 20, 50, 50)
        long = np.zeros(n)
        long[ends] = label
        known = np.searchsorted(ends, np.arange(n), "right") - 1
        long = np.where(known >= 0, long[ends[np.maximum(known, 0)]], 0)
        return np.where(short == long, short, 0).astype(np.int8)
    if model == "E":
        return _existing_engine(p, i, day, ends)
    raise ValueError(model)


def _existing_engine(p: Panel, i: int, day, ends) -> np.ndarray:
    """The lab's regime engine: its "tendencia" label, with thresholds fitted on the first 330 days only."""
    from quant_ai.lab.regimes import Regimes

    first = np.unique(day, return_index=True)[1]
    f = pd.DataFrame({"high": np.maximum.reduceat(p.high[i], first), "low": np.minimum.reduceat(p.low[i], first),
                      "close": p.close[i][np.r_[first[1:] - 1, len(day) - 1]],
                      "volume": np.add.reduceat(p.volume[i], first)})  # fmt: skip
    if len(f) < 330:
        return np.zeros(len(day), np.int8)
    label = Regimes().fit(f, 330).label(f)["tendencia"].map({"alcista": 1, "bajista": -1}).fillna(0).to_numpy(copy=True)
    label[:330] = 0  # the days used to set the thresholds are not traded with them
    return label[np.searchsorted(np.unique(day), day)].astype(np.int8)


# ---------------------------------------------------------------- altcoins
class Features:
    """Shared, lazily computed inputs for every configuration over one panel."""

    def __init__(self, p: Panel):
        self.p = p
        prev = lag(p.close)
        self.tr = np.fmax(p.high - p.low, np.fmax(np.abs(p.high - prev), np.abs(p.low - prev)))
        self.atr = np.array([ind.wilder(pd.Series(x), 14).to_numpy() for x in self.tr])
        self.atr_before = lag(self.atr)
        self.expansion = self.tr / lag(_roll(self.tr, 20, "mean"))
        self.volume_expansion = p.volume / lag(_roll(p.volume, 20, "mean"))
        self._range, self._btc = {}, {}

    def range(self, n: int):
        if n not in self._range:
            self._range[n] = lag(_roll(self.p.high, n, "max")), lag(_roll(self.p.low, n, "min"))
        return self._range[n]

    def btc(self, model: str) -> np.ndarray:
        if model not in self._btc:
            self._btc[model] = btc_direction(self.p, model)
        return self._btc[model]

    @cached_property
    def dollar_volume(self) -> np.ndarray:
        """Median daily dollars of the last 30 days."""
        return _roll(_roll(self.p.close * self.p.volume, 6, "sum"), 180, "median")

    @cached_property
    def history(self) -> np.ndarray:
        return np.cumsum(np.isfinite(self.p.close), axis=1)

    @cached_property
    def swings(self) -> np.ndarray:
        """(coins × 2 × bars): last confirmed swing high and low."""
        return np.stack([pivots(h, low)[[0, 2]] for h, low in zip(self.p.high, self.p.low, strict=True)])

    @cached_property
    def momentum(self) -> np.ndarray:
        return np.log(self.p.close / lag(self.p.close, 12))

    @cached_property
    def volatility(self) -> np.ndarray:
        return _roll(np.log(self.p.close / lag(self.p.close)), 42, "std")

    @cached_property
    def expansion_rank(self) -> np.ndarray:
        """Bitcoin's 7-day volatility against its own previous year: 0 the calmest, 1 the wildest."""
        v = pd.Series(self.volatility[self.p.row("BTC")])
        return v.rolling(2190, min_periods=180).rank(pct=True).to_numpy()

    @cached_property
    def returns(self) -> np.ndarray:
        return np.log(self.p.close / lag(self.p.close))

    # Confirmations built from candles. They approximate what trade or depth data would show.
    @cached_property
    def flow(self) -> np.ndarray:
        """Taker buys minus taker sells, over volume. Only Binance's candles carry it."""
        return 2 * self.p.taker_buy / self.p.volume - 1

    @cached_property
    def value_area(self):
        """High and low that hold 70% of the volume of the previous 120 bars, each bar's volume put at its typical price."""
        p = self.p
        typical = (p.high + p.low + p.close) / 3
        top, bottom = np.full(p.close.shape, np.nan), np.full(p.close.shape, np.nan)
        for k in range(len(p.coins)):
            for i in range(120, p.close.shape[1]):
                x, v = typical[k, i - 120 : i], p.volume[k, i - 120 : i]
                if not np.isfinite(x).all():
                    continue
                order = np.argsort(x, kind="stable")
                share = np.cumsum(v[order]) / v.sum()
                bottom[k, i], top[k, i] = x[order][np.searchsorted(share, 0.15)], x[order][np.searchsorted(share, 0.85)]
        return top, bottom

    @cached_property
    def swept(self):
        """In the 10 previous bars price went past the prior 20-bar extreme and closed back inside: below, then above."""
        top, bottom = self.range(20)
        p = self.p
        under = ((p.low < bottom) & (p.close > bottom)).astype(float)
        over = ((p.high > top) & (p.close < top)).astype(float)
        return lag(_roll(under, 10, "max")) > 0, lag(_roll(over, 10, "max")) > 0

    @cached_property
    def absorbed(self) -> np.ndarray:
        """In the 10 previous bars one traded over 1.5 times the usual volume inside less than the usual range."""
        quiet = ((self.volume_expansion > 1.5) & (self.expansion < 0.8)).astype(float)
        return lag(_roll(quiet, 10, "max")) > 0


def breakouts(f: Features, lookback: int, buffer: float):
    """Side of the breakout and its strength in ATRs beyond the previous range (current bar excluded)."""
    top, bottom = f.range(lookback)
    c, a = f.p.close, f.atr_before
    up, down = c > top + buffer * a, c < bottom - buffer * a
    side = np.where(up, 1, np.where(down, -1, 0)).astype(np.int8)
    return side, np.where(up, (c - top) / a, np.where(down, (bottom - c) / a, 0.0))
