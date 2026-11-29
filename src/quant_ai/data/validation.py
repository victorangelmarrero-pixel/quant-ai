"""OHLCV integrity, gap, and staleness checks. Never repairs or fills data."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import pandas as pd

from quant_ai.data.calendar import (
    UnsupportedCalendarDate,
    age_in_bars,
    expected_bar_starts,
    latest_complete_bar_start,
)
from quant_ai.data.models import BAR_COLUMNS, AssetClass, Timeframe

PRICE_COLS = ["open", "high", "low", "close"]


@dataclass(frozen=True)
class Issue:
    code: str
    severity: str  # "error" | "warning"
    count: int
    detail: str = ""


@dataclass
class ValidationReport:
    rows: int = 0
    issues: list[Issue] = field(default_factory=list)
    missing_bars: int = 0
    stale: bool = False
    trailing_missing_bars: int = 0

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def codes(self) -> set[str]:
        return {i.code for i in self.issues}

    def add(self, code: str, severity: str, count: int, detail: str = "") -> None:
        if count:
            self.issues.append(Issue(code, severity, int(count), detail))


def row_integrity_mask(df: pd.DataFrame) -> pd.Series:
    """True for rows that are internally consistent. Bad rows are quarantined, not fixed."""
    numeric = df[[*PRICE_COLS, "volume"]]
    if not all(pd.api.types.is_numeric_dtype(dtype) for dtype in numeric.dtypes):
        return pd.Series(False, index=df.index)
    p, volume = numeric[PRICE_COLS], numeric["volume"]
    ok = np.isfinite(p).all(axis=1) & (p > 0).all(axis=1) & df["ts"].notna()
    ok &= p["high"] >= p[["open", "close", "low"]].max(axis=1)
    ok &= p["low"] <= p[["open", "close", "high"]].min(axis=1)
    ok &= np.isfinite(volume) & (volume >= 0)
    return ok


def validate_ohlcv(
    df: pd.DataFrame,
    asset_class: AssetClass,
    tf: Timeframe,
    now: datetime,
    stale_tolerance_bars: int = 2,
) -> ValidationReport:
    rep = ValidationReport(rows=len(df))
    missing_cols = [c for c in BAR_COLUMNS if c not in df.columns]
    if missing_cols:
        rep.add("schema", "error", len(missing_cols), ",".join(missing_cols))
        return rep
    if df.empty:
        rep.add("empty", "error", 1)
        rep.stale = True
        return rep

    timestamps = df["ts"]
    if not utc_timestamps(timestamps):
        rep.add("invalid_ts", "error", len(df), "require a tz-aware UTC timestamp column")
        return rep
    rep.add("invalid_ts", "error", timestamps.isna().sum(), "NaT timestamp")
    rep.add("duplicate_ts", "error", timestamps.duplicated().sum())
    rep.add("not_sorted", "error", int(not timestamps.is_monotonic_increasing))
    rep.add("future_ts", "error", (timestamps > pd.Timestamp(now)).sum())
    rep.add("bad_rows", "error", (~row_integrity_mask(df)).sum())
    ts = pd.DatetimeIndex(timestamps.dropna().unique()).sort_values()
    if ts.empty:
        return rep

    try:
        expected = expected_bar_starts(asset_class, tf, ts[0], ts[-1])
        latest = latest_complete_bar_start(asset_class, tf, now)
        missing = expected.difference(ts)
        unexpected = ts.difference(expected)
        grid_ts = ts.intersection(expected)
        complete = grid_ts[grid_ts <= latest] if latest is not None else grid_ts[:0]
        forming = grid_ts[grid_ts <= pd.Timestamp(now)].difference(complete)
        rep.add("forming_bar", "error", len(forming))
        if len(complete) and latest is not None:
            rep.trailing_missing_bars = age_in_bars(asset_class, tf, complete[-1], now)
            rep.stale = rep.trailing_missing_bars > stale_tolerance_bars
            rep.add("stale", "warning", int(rep.stale), f"last={complete[-1]} expected={latest}")
    except UnsupportedCalendarDate as exc:
        rep.add("unsupported_calendar", "error", 1, str(exc))
        return rep

    rep.missing_bars = len(missing)
    rep.add("missing_bars", "warning", len(missing), f"first={missing[0]}" if len(missing) else "")
    rep.add("unexpected_bars", "error", len(unexpected), f"first={unexpected[0]}" if len(unexpected) else "")
    if asset_class.is_us_session and len(unexpected):
        rep.add("calendar_session_mismatch", "warning", len(unexpected), f"first={unexpected[0]}")
    rep.add("trailing_missing_bars", "warning", rep.trailing_missing_bars)
    return rep


def utc_timestamps(ts: pd.Series) -> bool:
    return isinstance(ts.dtype, pd.DatetimeTZDtype) and str(ts.dtype.tz) == "UTC"


def grid_mask(ts: pd.Series, asset_class: AssetClass, tf: Timeframe) -> pd.Series:
    valid = ts.dropna()
    if valid.empty:
        return ts.notna()
    return ts.isin(expected_bar_starts(asset_class, tf, valid.min(), valid.max()))
