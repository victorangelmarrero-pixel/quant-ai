"""Time-series momentum: volatility-scaled rate of change plus MACD histogram agreement.

Entry (long): ROC(n) / (sigma * sqrt(n)) >= mom_z, where sigma is the rolling std of log
returns (so thresholds adapt to volatility), AND the MACD line > 0 (EMA12 > EMA26: trend
agreement). Short is the mirror.
(The MACD *histogram* is deliberately not used: in a steady trend it decays toward zero.)
Stop: stop_atr * ATR. Take-profit: tp_r times the stop distance.
Exit: the MACD line changes sign. Invalidation: close beyond the stop.
Relative volume is reported as confirming/conflicting evidence, not as a gate.
Regimes: persistent directional moves. Fails at reversals and in choppy ranges.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from quant_ai import indicators as ind
from quant_ai.strategies.base import Strategy


class MomentumParams(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    roc_n: int = Field(20, ge=2)
    vol_n: int = Field(50, ge=5)
    mom_z: float = Field(1.0, gt=0)
    atr_n: int = Field(14, ge=2)
    stop_atr: float = Field(2.5, gt=0)
    tp_r: float = Field(2.0, gt=0)
    rvol_n: int = Field(20, ge=2)
    rvol_confirm: float = Field(1.2, gt=0)


class Momentum(Strategy):
    name = "momentum"
    entry_indicators = ("mom_z", "macd")
    suitable_regimes = "persistent directional moves"
    known_limitations = "momentum crashes at reversals; threshold and stop multiples untuned"
    exit_text = "MACD line changes sign"
    invalidation_text = "close beyond the stop level"

    def __init__(self, params: MomentumParams | None = None):
        self.p = params or MomentumParams()

    @property
    def warmup_bars(self) -> int:
        return max(self.p.vol_n + 1, 26 + 9, self.p.roc_n + 1, self.p.rvol_n + 1) + 5

    def compute(self, df: pd.DataFrame) -> pd.DataFrame:
        p, c = self.p, df["close"]
        r = ind.log_returns(c)
        sigma = ind.rolling_volatility(r, p.vol_n)
        zmom = np.log(c.astype(float) / c.astype(float).shift(p.roc_n)) / (
            sigma.where(sigma > 0) * np.sqrt(p.roc_n)
        )
        m = ind.macd(c)
        at = ind.atr(df["high"], df["low"], c, p.atr_n)
        out = pd.DataFrame(
            {
                "close": c.astype(float),
                "atr": at,
                "mom_z": zmom,
                "macd": m["macd"],
                "rvol": ind.relative_volume(df["volume"], p.rvol_n),
            }
        )
        out["long_entry"] = (zmom >= p.mom_z) & (m["macd"] > 0)
        out["short_entry"] = (zmom <= -p.mom_z) & (m["macd"] < 0)
        out["exit_long"] = m["macd"] < 0
        out["exit_short"] = m["macd"] > 0
        out["avoid"] = False
        out["stop_dist"] = p.stop_atr * at
        out["tp_dist"] = p.tp_r * p.stop_atr * at
        return out

    def describe(self, row: pd.Series, side: int) -> list[str]:
        if side == 0:
            return [
                f"vol-scaled momentum {row['mom_z']:.2f} (threshold +/-{self.p.mom_z:g}) or MACD disagrees"
            ]
        ev = [
            f"vol-scaled {self.p.roc_n}-bar momentum {row['mom_z']:+.2f} (threshold {self.p.mom_z:g})",
            f"MACD line {'above' if side == 1 else 'below'} zero (EMA12 {'>' if side == 1 else '<'} EMA26)",
        ]
        rv = row["rvol"]
        if pd.notna(rv):
            ev.append(
                f"relative volume {rv:.2f} "
                + ("confirms" if rv >= self.p.rvol_confirm else "does not confirm")
            )
        return ev
