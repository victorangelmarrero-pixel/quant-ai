"""Multi-timeframe alignment using COMPLETED higher-timeframe bars only.

A higher-timeframe bar is usable at time T only if its close time <= T. For a lower-timeframe
bar ending at T we therefore take the latest higher-timeframe bar whose end <= T.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_ai import indicators as ind
from quant_ai.data.calendar import bar_end_times
from quant_ai.data.models import AssetClass, Timeframe

HIGHER_TF = {
    Timeframe.M1: Timeframe.M15,
    Timeframe.M5: Timeframe.H1,
    Timeframe.M15: Timeframe.H1,
    Timeframe.H1: Timeframe.D1,
    Timeframe.H4: Timeframe.D1,
}


def trend_state(df: pd.DataFrame, fast: int = 20, slow: int = 50) -> pd.Series:
    """+1 uptrend, -1 downtrend, 0 mixed, NaN while undefined. Causal."""
    c = df["close"]
    f, s = ind.ema(c, fast), ind.ema(c, slow)
    out = pd.Series(np.nan, index=df.index)
    ok = f.notna() & s.notna()
    out[ok] = 0.0
    out[ok & (f > s) & (c > s)] = 1.0
    out[ok & (f < s) & (c < s)] = -1.0
    return out


def htf_trend_series(
    ltf: pd.DataFrame,
    ltf_tf: Timeframe,
    htf: pd.DataFrame,
    htf_tf: Timeframe,
    asset_class: AssetClass,
) -> pd.Series:
    """For each lower-timeframe bar, the higher-timeframe trend known at that bar's close."""
    if ltf.empty or htf.empty:
        return pd.Series(np.nan, index=ltf.index)
    left = pd.DataFrame({"end": bar_end_times(ltf, asset_class, ltf_tf).to_numpy()})
    left["i"] = np.arange(len(ltf))
    right = pd.DataFrame(
        {
            "end": bar_end_times(htf, asset_class, htf_tf).to_numpy(),
            "trend": trend_state(htf).to_numpy(),
        }
    ).sort_values("end")
    merged = pd.merge_asof(left.sort_values("end"), right, on="end", direction="backward")
    return pd.Series(merged.sort_values("i")["trend"].to_numpy(), index=ltf.index)
