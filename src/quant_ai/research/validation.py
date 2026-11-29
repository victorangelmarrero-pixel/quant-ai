"""Describe Yahoo snapshot coverage and fitness for offline research."""

from __future__ import annotations

from datetime import datetime, time
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.data.calendar import NY, NYSE_START, expected_bar_starts
from quant_ai.data.models import BAR_COLUMNS, AssetClass, Timeframe, load_watchlist
from quant_ai.data.store import MarketStore
from quant_ai.data.validation import PRICE_COLS, row_integrity_mask
from quant_ai.research.snapshot import verify_snapshot

PRICE_BASIS = (
    "Yahoo OHLC is split-adjusted to the fetch date. Prices exclude dividend adjustments, "
    "so price returns understate total return for dividend payers. Yahoo supplies actions on daily bars."
)
SURVIVORSHIP = (
    "The configured universe contains today's liquid names. Historical results are subject to survivorship "
    "and selection bias."
)
CALENDAR = (
    "Expected bars are regular NYSE bar starts from the first to the last stored timestamp, inclusive. "
    "Coverage before or after the stored range is unknown. Calendar coverage starts in 2000, "
    "with approximate early-close rules before 2010."
)
DIAGNOSTICS = (
    "Stale runs count equal closes on consecutive expected bars. Extreme returns compare consecutive "
    "observed daily closes, show any missing sessions between them and check for a split on the later bar."
)
STUDY = (
    "Chronological 60% train, 20% validation and 20% final test on the expected bar grid. "
    "Train and validation each need at least one consecutive pair of valid, positive-volume bars. "
    "The final test needs at least 60 valid, positive-volume bars in consecutive pairs to fit 30 "
    "non-overlapping two-bar round trips. This is a capacity screen. Strategy signals, warm-up, "
    "holding periods and execution constraints can require more history."
)
ETF = (
    "Daily-reset exposure compounds along the realized price path. Volatile paths can cause decay. "
    "Check reverse splits and the adjusted share basis when interpreting price or volume jumps."
)
MIN_TEST_TRADES = 30
EXTREME_DAILY_RETURN = 0.25
MIN_STALE_BARS = 3


def _iso(timestamp: pd.Timestamp) -> str | None:
    return None if pd.isna(timestamp) else timestamp.isoformat()


def _runs(positions: np.ndarray) -> list[np.ndarray]:
    if not len(positions):
        return []
    return np.split(positions, np.flatnonzero(np.diff(positions) != 1) + 1)


def _calendar_grid(bars: pd.DataFrame, asset: AssetClass, tf: Timeframe):
    timestamps = pd.DatetimeIndex(bars["ts"].dropna().unique()).sort_values()
    supported_since = pd.Timestamp(datetime.combine(NYSE_START, time.min, tzinfo=NY)).tz_convert("UTC")
    supported = timestamps[timestamps >= supported_since]
    if not len(supported):
        return timestamps[:0], supported, len(timestamps)
    expected = expected_bar_starts(asset, tf, supported[0], supported[-1])
    return expected, supported, len(timestamps) - len(supported)


def _daily_extremes(daily: pd.DataFrame) -> list[dict]:
    close = daily["close"].where(np.isfinite(daily["close"]) & daily["close"].gt(0))
    returns = close / close.shift() - 1
    events = []
    for i in np.flatnonzero(returns.abs().gt(EXTREME_DAILY_RETURN) & np.isfinite(returns)):
        current, previous = daily.iloc[i], daily.iloc[i - 1]
        change = float(returns.iloc[i])
        ratio = float(current["split_ratio"])
        has_split = np.isfinite(ratio) and ratio > 0 and ratio != 1
        events.append(
            {
                "ts": _iso(current["ts"]),
                "previous_ts": _iso(previous["ts"]),
                "return": change,
                "missing_sessions_between": int(current["position"] - previous["position"] - 1),
                "split_ratio": ratio if has_split else None,
                "consistent_with_unadjusted_split": (
                    abs((1 + change) * ratio - 1) <= EXTREME_DAILY_RETURN if has_split else None
                ),
            }
        )
    return events


def _grade(metrics: dict) -> tuple[str, list[str]]:
    failures, caveats = [], []
    if not metrics["rows"]:
        return "insufficient", ["No stored bars for the configured series."]
    for key, reason in (
        ("duplicate_ts", "duplicate timestamps"),
        ("invalid_ts_rows", "rows with missing timestamps"),
        ("ohlc_sanity_errors", "rows with non-finite or inconsistent OHLC"),
        ("zero_price_rows", "rows with zero prices"),
        ("negative_price_rows", "rows with negative prices"),
        ("invalid_volume_rows", "rows with non-finite or negative volume"),
    ):
        if metrics[key]:
            failures.append(f"{metrics[key]} {reason}.")
    if not metrics["observed_bars"]:
        failures.append("No bars match the supported NYSE grid.")
    study = metrics["study"]
    if not study["train_has_bar_pair"]:
        failures.append("The training period lacks a consecutive pair of valid positive-volume bars.")
    if not study["validation_has_bar_pair"]:
        failures.append("The validation period lacks a consecutive pair of valid positive-volume bars.")
    if study["final_test_trade_capacity"] < MIN_TEST_TRADES:
        capacity = study["final_test_trade_capacity"]
        failures.append(f"Final test can fit at most {capacity} two-bar trades. The minimum is 30.")
    for key, reason in (
        ("missing_bars", "missing NYSE bars"),
        ("extra_bars", "bars outside the expected NYSE grid"),
        ("pre_calendar_bars", "unique bars before supported NYSE coverage"),
        ("stale_runs", "runs of at least three equal closes"),
        ("extreme_returns", "daily close-to-close moves above 25% in magnitude"),
    ):
        if metrics[key]:
            count = len(metrics[key]) if isinstance(metrics[key], list) else metrics[key]
            caveats.append(f"{count} {reason}.")
    if metrics["zero_volume_share"]:
        caveats.append(f"{metrics['zero_volume_share']:.2%} of stored bars have zero volume.")
    if failures:
        return "insufficient", failures + caveats
    if caveats:
        return "usable with caveats", caveats
    return "research-ready", ["Bars match the NYSE grid and pass the integrity and history screens."]


def _series_metrics(bars: pd.DataFrame, asset: AssetClass, tf: Timeframe) -> dict:
    expected, supported, pre_calendar = _calendar_grid(bars, asset, tf)
    observed = expected.intersection(supported)
    missing = expected.difference(supported)
    missing_runs = _runs(expected.get_indexer(missing))
    prices = bars[PRICE_COLS]
    sane_prices = (
        np.isfinite(prices).all(axis=1)
        & prices["high"].ge(prices[["open", "low", "close"]].max(axis=1))
        & prices["low"].le(prices[["open", "high", "close"]].min(axis=1))
    )
    volume = bars["volume"]
    timestamps = bars["ts"]
    duplicate = timestamps.notna() & timestamps.duplicated(keep=False)
    integrity = row_integrity_mask(bars)
    valid = integrity & volume.gt(0) & ~duplicate
    valid_positions = expected.get_indexer(timestamps[valid & timestamps.isin(observed)])
    train_end, test_start = len(expected) * 6 // 10, len(expected) * 8 // 10
    train, validation, test = np.split(valid_positions, valid_positions.searchsorted([train_end, test_start]))
    train_has_pair = bool((np.diff(train) == 1).any())
    validation_has_pair = bool((np.diff(validation) == 1).any())
    capacity = sum(len(run) // 2 for run in _runs(test))

    # Identical duplicates are one observation for diagnostics. Conflicts break the return/stale chain.
    closes = bars.loc[timestamps.isin(observed), ["ts", "close", "split_ratio"]].copy()
    closes.loc[~integrity, "close"] = np.nan
    closes = closes.drop_duplicates()
    conflicting = closes["ts"].duplicated(keep=False)
    closes.loc[conflicting, ["close", "split_ratio"]] = np.nan
    closes = closes.drop_duplicates("ts").assign(position=lambda frame: expected.get_indexer(frame["ts"]))
    close = closes["close"]
    starts_run = closes["position"].diff().ne(1) | close.ne(close.shift()) | ~np.isfinite(close) | close.le(0)
    run_starts = np.flatnonzero(starts_run)
    run_lengths = np.diff(run_starts, append=len(closes))
    stale = [
        {
            "first_ts": _iso(closes["ts"].iloc[start]),
            "last_ts": _iso(closes["ts"].iloc[start + length - 1]),
            "bars": int(length),
        }
        for start, length in zip(run_starts, run_lengths, strict=True)
        if length >= MIN_STALE_BARS
    ]
    split = bars["split_ratio"]
    dividend = bars["dividend"]
    split_rows = np.isfinite(split) & split.gt(0) & split.ne(1)
    dividend_rows = np.isfinite(dividend) & dividend.gt(0)
    metrics = {
        "rows": len(bars),
        "first_ts": _iso(timestamps.min()),
        "last_ts": _iso(timestamps.max()),
        "expected_sessions": expected.tz_convert(NY).normalize().nunique(),
        "observed_sessions": observed.tz_convert(NY).normalize().nunique(),
        "expected_bars": len(expected),
        "observed_bars": len(observed),
        "missing_bars": len(missing),
        "extra_bars": len(supported.difference(expected)),
        "longest_gap_bars": max(map(len, missing_runs), default=0),
        "pre_calendar_bars": pre_calendar,
        "duplicate_ts": int((timestamps.notna() & timestamps.duplicated()).sum()),
        "invalid_ts_rows": int(timestamps.isna().sum()),
        "ohlc_sanity_errors": int((~sane_prices).sum()),
        "zero_price_rows": int(prices.eq(0).any(axis=1).sum()),
        "negative_price_rows": int(prices.lt(0).any(axis=1).sum()),
        "invalid_volume_rows": int((~np.isfinite(volume) | volume.lt(0)).sum()),
        "zero_volume_share": float(volume.eq(0).mean()) if len(bars) else None,
        "stale_runs": stale,
        "extreme_returns": _daily_extremes(closes) if tf is Timeframe.D1 else [],
        "split_count": int(timestamps[split_rows].nunique()),
        "dividend_count": int(timestamps[dividend_rows].nunique()),
        "reverse_split_count": int(timestamps[split_rows & split.lt(1)].nunique()),
        "study": {
            "train_valid_bars": len(train),
            "validation_valid_bars": len(validation),
            "final_test_valid_bars": len(test),
            "train_has_bar_pair": train_has_pair,
            "validation_has_bar_pair": validation_has_pair,
            "final_test_trade_capacity": capacity,
            "minimum_final_test_trades": MIN_TEST_TRADES,
            "history_too_short": not (train_has_pair and validation_has_pair and capacity >= MIN_TEST_TRADES),
        },
    }
    metrics["grade"], metrics["reasons"] = _grade(metrics)
    metrics["usable_start"] = (
        _iso(expected[valid_positions[0]]) if metrics["grade"] != "insufficient" else None
    )
    return metrics


def validate_snapshot(root: Path, universe: Path) -> dict:
    """Read only verified snapshot bars through the catalog-free market store."""
    manifest = verify_snapshot(root)
    if manifest["venue"] != "yahoo":
        raise ValueError("validation requires a Yahoo snapshot")
    store = MarketStore(root, read_only=True, initialize_catalog=False)
    configured = {}
    for item in load_watchlist(universe):
        if item.provider == "yahoo":
            if not item.asset_class.is_us_session:
                raise ValueError(f"Yahoo validation expects a US session asset: {item.symbol}")
            for tf in item.timeframes:
                key = item.symbol, tf
                if key in configured:
                    raise ValueError(f"duplicate Yahoo universe series: {item.symbol} {tf}")
                configured[key] = item
    series = []
    stored_paths = {entry["path"] for entry in manifest["files"]}
    by_path = {
        store.path("yahoo", symbol, tf).relative_to(root).as_posix(): (symbol, tf)
        for symbol, tf in configured
    }
    for path in sorted(stored_paths - by_path.keys()):
        relative = Path(path)
        if len(relative.parts) != 4:
            raise ValueError(f"unexpected Yahoo series path: {path}")
        symbol = bytes.fromhex(relative.parent.name.removeprefix("id-")).decode("utf-8")
        tf = Timeframe(relative.stem)
        if store.path("yahoo", symbol, tf).relative_to(root) != relative:
            raise ValueError(f"unexpected Yahoo series path: {path}")
        configured[symbol, tf] = None

    for (symbol, tf), item in sorted(configured.items()):
        bars = store.read("yahoo", symbol, tf, columns=BAR_COLUMNS, relabel=False)
        asset = item.asset_class if item else AssetClass.EQUITY
        metrics = _series_metrics(bars, asset, tf)
        if item is None and metrics["grade"] != "insufficient":
            metrics["grade"] = "usable with caveats"
        if item is None:
            metrics["reasons"].append("Series is absent from the Yahoo universe configuration.")
        etf_note = (
            ETF
            if item
            and ({"leveraged", "inverse"}.intersection(item.tags) or item.leverage_multiple is not None)
            else None
        )
        series.append({"symbol": symbol, "timeframe": tf.value, "etf_note": etf_note, **metrics})

    timeframes = {}
    for tf in sorted({row["timeframe"] for row in series}, key=lambda value: Timeframe(value).seconds):
        rows = [row for row in series if row["timeframe"] == tf]
        starts = [row["usable_start"] for row in rows if row["usable_start"] is not None]
        timeframes[tf] = {
            "earliest_usable_start": min(starts, default=None),
            "usable_series": len(starts),
            "total_series": len(rows),
        }
    return {
        "venue": manifest["venue"],
        "snapshot_created_at": manifest["created_at"],
        "price_basis_note": PRICE_BASIS,
        "survivorship_note": SURVIVORSHIP,
        "calendar_note": CALENDAR,
        "diagnostics_note": DIAGNOSTICS,
        "study_note": STUDY,
        "timeframes": timeframes,
        "series": series,
    }
