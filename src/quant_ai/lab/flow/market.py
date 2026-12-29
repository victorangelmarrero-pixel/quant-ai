"""Several markets seen at the same moment. Only values already published at each decision time are used."""

from __future__ import annotations

import numpy as np
import pandas as pd


def align(decisions, markets: dict[str, pd.DataFrame], stale_seconds=300) -> pd.DataFrame:
    """Latest close per market whose bar had ENDED by each decision time. Older than `stale_seconds` is missing."""
    out = pd.DataFrame({"at": np.asarray(decisions, np.int64)})
    for name, f in markets.items():
        end, close = f["end"].to_numpy(np.int64), f["close"].to_numpy(float)
        if (np.diff(end) <= 0).any():
            raise ValueError(f"{name}: las horas deben ir en orden")
        k = np.searchsorted(end, out["at"], side="right") - 1
        fresh = (k >= 0) & (out["at"].to_numpy() - end[np.maximum(k, 0)] <= stale_seconds * 10**9)
        out[name] = np.where(fresh, close[np.maximum(k, 0)], np.nan)
    return out


def context(
    x: pd.DataFrame, main="NQ", index="ES", bonds="ZN", change=15, window=60, most_lag=5
) -> pd.DataFrame:
    """Agreement, risk mood, relative strength, correlation and lead-lag from aligned closes.

    `change` is the move measured and `window` the history for correlations, both in rows. Correlations change over time,
    so they are always trailing and never assumed.
    """
    r = np.log(x[[main, index, bonds]].astype(float)).diff()
    move = r.rolling(change).sum()
    a, b, z = move[main], move[index], move[bonds]
    ok = a.notna() & b.notna()
    mood = np.select(
        [ok & z.notna() & (b < 0) & (z > 0), ok & z.notna() & (b > 0) & (z < 0)],
        ["aversión al riesgo", "apetito por riesgo"],
        "mixto",
    )
    out = pd.DataFrame({
        "agree": np.where(ok, np.sign(a) == np.sign(b), None), "mood": np.where(ok & z.notna(), mood, None),
        "relative_strength": a - b, "correlation_index": r[main].rolling(window).corr(r[index]),
        "correlation_bonds": r[main].rolling(window).corr(r[bonds]),
        "divergence": np.where(ok, (np.sign(a) != np.sign(b)) & (np.abs(a - b) > 2 * (r[main] - r[index]).rolling(window).std() * np.sqrt(change)), None),
    })  # fmt: skip
    lags = pd.concat(
        [r[main].rolling(window).corr(r[index].shift(k)) for k in range(1, most_lag + 1)], axis=1
    )
    out["index_leads_by"] = np.where(
        lags.notna().all(axis=1), lags.fillna(-9).to_numpy().argmax(1) + 1, np.nan
    )
    out["lead_strength"] = lags.max(axis=1, skipna=False)
    return out
