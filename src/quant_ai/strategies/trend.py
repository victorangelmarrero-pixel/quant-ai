"""Trend following: EMA alignment confirmed by ADX/DI.

Entry (long): EMA(fast) > EMA(slow), close > EMA(fast), ADX >= adx_min, +DI > -DI.
Short is the mirror (research-only).
Stop: stop_atr * ATR from the signal close. Take-profit: tp_r times the stop distance.
Exit: close crosses back through EMA(fast). Invalidation: close beyond EMA(slow).
Regimes: trending (ADX high). Weak in ranges (whipsaws). AVOID when ADX < adx_min while the
EMAs are aligned (trend not confirmed).
"""

from __future__ import annotations

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from quant_ai import indicators as ind
from quant_ai.strategies.base import Strategy


class TrendParams(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    fast: int = Field(20, ge=2)
    slow: int = Field(50, ge=3)
    adx_n: int = Field(14, ge=2)
    adx_min: float = Field(25.0, ge=0)
    atr_n: int = Field(14, ge=2)
    stop_atr: float = Field(2.0, gt=0)
    tp_r: float = Field(2.0, gt=0)


class TrendFollowing(Strategy):
    name = "trend_following"
    entry_indicators = ("ema_fast", "ema_slow", "adx", "plus_di", "minus_di")
    suitable_regimes = "trending markets (ADX >= threshold)"
    known_limitations = "whipsaws in ranges; lagging entries; stop/target multiples untuned"
    exit_text = "close crosses back through the fast EMA"
    invalidation_text = "close beyond the slow EMA"

    def __init__(self, params: TrendParams | None = None):
        self.p = params or TrendParams()

    @property
    def warmup_bars(self) -> int:
        return max(self.p.slow, 3 * self.p.adx_n) + 5

    def compute(self, df: pd.DataFrame) -> pd.DataFrame:
        p, c = self.p, df["close"]
        f, s = ind.ema(c, p.fast), ind.ema(c, p.slow)
        a = ind.adx(df["high"], df["low"], c, p.adx_n)
        at = ind.atr(df["high"], df["low"], c, p.atr_n)
        up = (f > s) & (c > f)
        dn = (f < s) & (c < f)
        confirmed = a["adx"] >= p.adx_min
        out = pd.DataFrame(
            {
                "close": c.astype(float),
                "atr": at,
                "ema_fast": f,
                "ema_slow": s,
                "adx": a["adx"],
                "plus_di": a["plus_di"],
                "minus_di": a["minus_di"],
            }
        )
        out["long_entry"] = up & confirmed & (a["plus_di"] > a["minus_di"])
        out["short_entry"] = dn & confirmed & (a["minus_di"] > a["plus_di"])
        out["exit_long"] = c < f
        out["exit_short"] = c > f
        out["avoid"] = (up | dn) & ~confirmed & a["adx"].notna()
        out["stop_dist"] = p.stop_atr * at
        out["tp_dist"] = p.tp_r * p.stop_atr * at
        return out

    def describe(self, row: pd.Series, side: int) -> list[str]:
        if side == 0:
            return [f"ADX {row['adx']:.1f} (trend threshold {self.p.adx_min:g}): no confirmed trend entry"]
        d = "up" if side == 1 else "down"
        return [
            f"EMA{self.p.fast} {'>' if side == 1 else '<'} EMA{self.p.slow} (trend {d})",
            f"close {'above' if side == 1 else 'below'} EMA{self.p.fast}",
            f"ADX {row['adx']:.1f} >= {self.p.adx_min:g}; DI {'+' if side == 1 else '-'} leads",
        ]
