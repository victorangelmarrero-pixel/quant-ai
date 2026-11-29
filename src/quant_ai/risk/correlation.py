"""As-of, completed-return correlations and deterministic connected components."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from quant_ai.anomaly.base import bar_context
from quant_ai.data.calendar import completed_bars


@dataclass(frozen=True)
class Correlations:
    symbols: tuple[str, ...]
    matrix: np.ndarray
    clusters: dict[str, str]
    missing_pairs: int
    overlap: np.ndarray | None = None
    observed: np.ndarray | None = None


def completed_returns(bars, asset_class, timeframe, as_of, *, sessions=False):
    visible = completed_bars(bars[bars.ts < as_of], asset_class, timeframe, as_of)
    if visible.empty:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([], tz="UTC"))
    returns = visible.close.pct_change(fill_method=None).where(
        bar_context(visible, asset_class, timeframe).contiguous
    )
    index = visible.ts.dt.normalize() + pd.Timedelta(days=1) if sessions else visible.ts
    return pd.Series(returns.to_numpy(), index=pd.DatetimeIndex(index))


def correlate(returns, as_of, *, window, threshold, min_overlap=20, shrinkage=10, include_at=False):
    symbols = tuple(sorted(returns))
    if not symbols:
        return Correlations((), np.empty((0, 0)), {}, 0)
    tails = {}
    for symbol in symbols:
        values = returns[symbol]
        end = values.index.searchsorted(as_of, side="right" if include_at else "left")
        tails[symbol] = values.iloc[max(0, end - window) : end]
    frame = pd.concat(tails, axis=1).sort_index().tail(window)
    finite = np.isfinite(frame.to_numpy()).astype(np.int64)
    overlap = finite.T @ finite
    raw = frame.corr(min_periods=min_overlap).to_numpy(copy=True)
    raw *= overlap / (overlap + shrinkage) if shrinkage else 1.0
    np.fill_diagonal(raw, 1.0)
    matrix = np.eye(len(symbols))
    components = {s: s for s in symbols}
    missing = 0
    for i, symbol in enumerate(symbols):
        for j, other in enumerate(symbols[:i]):
            value = raw[i, j]
            if not np.isfinite(value):
                value = 1.0  # missing overlap earns no diversification credit
                missing += 1
            matrix[i, j] = matrix[j, i] = value
            if abs(value) >= threshold:
                a, b = sorted((components[symbol], components[other]))
                components = {s: a if label == b else label for s, label in components.items()}
    # Pairwise missingness can produce a non-PSD matrix. Project for variance calculations.
    eigenvalues, eigenvectors = np.linalg.eigh(matrix)
    matrix = (eigenvectors * eigenvalues.clip(min=0)) @ eigenvectors.T
    diagonal = np.sqrt(np.diag(matrix))
    matrix /= np.outer(diagonal, diagonal)
    return Correlations(symbols, matrix, components, missing, overlap, raw)
