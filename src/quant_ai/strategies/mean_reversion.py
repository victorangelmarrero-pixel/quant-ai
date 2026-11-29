"""Mean reversion: oversold/overbought at Bollinger extremes in a non-trending market.

Entry (long): close < lower band, RSI <= rsi_low, ADX < adx_max. Short is the mirror.
Take-profit: the band midpoint at signal time. Stop: stop_atr * ATR beyond the close.
Exit: close back at/through the midpoint. Invalidation: ADX rising to >= adx_max (a trend
regime makes fades dangerous). AVOID when the extreme occurs while ADX >= adx_max
("falling knife" in a trend).
Regimes: ranges. Fails in persistent trends and on regime shifts.
"""

from __future__ import annotations

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from quant_ai import indicators as ind
from quant_ai.strategies.base import Strategy


class MeanReversionParams(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    bb_n: int = Field(20, ge=5)
    bb_k: float = Field(2.0, gt=0)
    rsi_n: int = Field(14, ge=2)
    rsi_low: float = Field(30.0, gt=0, lt=50)
    rsi_high: float = Field(70.0, gt=50, lt=100)
    adx_n: int = Field(14, ge=2)
    adx_max: float = Field(25.0, gt=0)
    atr_n: int = Field(14, ge=2)
    stop_atr: float = Field(2.0, gt=0)


class MeanReversion(Strategy):
    name = "mean_reversion"
    entry_indicators = ("rsi", "adx", "mid", "upper", "lower")
    suitable_regimes = "range-bound markets (ADX < threshold)"
    known_limitations = "loses in strong trends; stop widths and thresholds untuned"
    exit_text = "close back at or through the Bollinger midpoint"
    invalidation_text = "ADX rises to the trend threshold or more (regime change)"

    def __init__(self, params: MeanReversionParams | None = None):
        self.p = params or MeanReversionParams()

    @property
    def warmup_bars(self) -> int:
        return max(self.p.bb_n, self.p.rsi_n + 1, 3 * self.p.adx_n) + 5

    def compute(self, df: pd.DataFrame) -> pd.DataFrame:
        p, c = self.p, df["close"]
        bb = ind.bollinger(c, p.bb_n, p.bb_k)
        r = ind.rsi(c, p.rsi_n)
        a = ind.adx(df["high"], df["low"], c, p.adx_n)
        at = ind.atr(df["high"], df["low"], c, p.atr_n)
        low_x = (c < bb["lower"]) & (r <= p.rsi_low)
        high_x = (c > bb["upper"]) & (r >= p.rsi_high)
        calm = a["adx"] < p.adx_max
        out = pd.DataFrame({"close": c.astype(float), "atr": at, "rsi": r, "adx": a["adx"], "mid": bb["mid"]})
        out[["upper", "lower"]] = bb[["upper", "lower"]]
        out["long_entry"] = low_x & calm
        out["short_entry"] = high_x & calm
        out["exit_long"] = c >= bb["mid"]
        out["exit_short"] = c <= bb["mid"]
        out["avoid"] = (low_x | high_x) & ~calm & a["adx"].notna()
        out["stop_dist"] = p.stop_atr * at
        out["tp_dist"] = (bb["mid"] - c).abs()  # distance to the midpoint
        return out

    def describe(self, row: pd.Series, side: int) -> list[str]:
        if side == 0:
            tail = " (extreme during a trend: fade is dangerous)" if row["adx"] >= self.p.adx_max else ""
            return [f"RSI {row['rsi']:.1f}, ADX {row['adx']:.1f}: no confirmed reversion entry{tail}"]
        return [
            f"close {'below lower' if side == 1 else 'above upper'} Bollinger band",
            f"RSI {row['rsi']:.1f} ({'<=' if side == 1 else '>='} "
            f"{self.p.rsi_low if side == 1 else self.p.rsi_high:g})",
            f"ADX {row['adx']:.1f} < {self.p.adx_max:g} (non-trending)",
        ]
