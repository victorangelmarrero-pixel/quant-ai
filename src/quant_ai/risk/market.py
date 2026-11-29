"""Causal OHLCV spread observations shared by planning and replay."""

import numpy as np
import pandas as pd

from quant_ai.indicators import corwin_schultz_spread

SPREAD_WINDOW = 20


def spread_statistics(bars: pd.DataFrame, contiguous=None) -> pd.DataFrame:
    spread = corwin_schultz_spread(bars.high, bars.low) * 10_000
    if contiguous is not None:
        spread = spread.where(contiguous)
    prior = spread.shift().rolling(SPREAD_WINDOW, min_periods=10)
    median = prior.median()
    mad = prior.apply(lambda values: np.nanmedian(np.abs(values - np.nanmedian(values))), raw=True)
    return pd.DataFrame({"proxy": spread, "baseline": median, "mad": mad})
