"""Read-only price comparison for accepted Phase 7 crypto bars."""

import fcntl
import logging
import os
from datetime import UTC, datetime
from math import isclose, isfinite
from pathlib import Path
from statistics import median

import pandas as pd

from quant_ai.data.models import Timeframe
from quant_ai.data.providers.ccxt_provider import CcxtProvider
from quant_ai.data.validation import PRICE_COLS
from quant_ai.phase7 import engine
from quant_ai.phase7.journal import _append

OPEN_CLOSE_LIMIT_BPS = 50
WICK_LIMIT_BPS = 300
DEFAULT_LOOKBACK_HOURS = 48
MIN_OVERLAP_FRACTION = 0.8

_LIMITS = {
    "open": OPEN_CLOSE_LIMIT_BPS,
    "high": WICK_LIMIT_BPS,
    "low": WICK_LIMIT_BPS,
    "close": OPEN_CLOSE_LIMIT_BPS,
}
_STATUS_PRIORITY = ("ok", "insufficient_overlap", "source_error", "mismatch")
_LOGGER = logging.getLogger(__name__)


def _base_report(primary, symbol, primary_name, secondary_name):
    count = len(primary) if primary is not None else 0
    return {
        "symbol": symbol,
        "sources": {"primary": primary_name, "secondary": secondary_name},
        "checked_range": {
            "start": primary["ts"].min().isoformat() if count else None,
            "end": primary["ts"].max().isoformat() if count else None,
        },
        "overlap_count": 0,
        "primary_bar_count": count,
        "missing_in_secondary": count,
        "fields": {field: {"median_bps": None, "max_bps": None} for field in PRICE_COLS},
        "flagged": [],
    }


def _finite_or_none(value):
    return value if isfinite(value) else None


def compare_sources(
    primary: pd.DataFrame,
    secondary: pd.DataFrame,
    *,
    symbol: str,
    primary_name: str = "Coinbase",
    secondary_name: str = "Kraken",
) -> dict:
    """Compare exact timestamp matches. The primary range has inclusive endpoints.

    Statistics use finite differences from valid price pairs. Flags take precedence
    over low overlap, and undefined differences are represented by JSON null.
    """
    report = _base_report(primary, symbol, primary_name, secondary_name)
    before = primary.set_index("ts")
    after = secondary.set_index("ts")
    if not before.index.is_unique or not after.index.is_unique:
        raise ValueError("price cross-check requires unique timestamps in each source")
    timestamps = before.index.intersection(after.index).sort_values()
    report["overlap_count"] = len(timestamps)
    report["missing_in_secondary"] -= len(timestamps)
    for field, limit in _LIMITS.items():
        primary_prices = before.loc[timestamps, field].to_numpy(dtype=float, na_value=float("nan"))
        secondary_prices = after.loc[timestamps, field].to_numpy(dtype=float, na_value=float("nan"))
        differences = []
        for ts, primary_price, secondary_price in zip(
            timestamps, primary_prices.tolist(), secondary_prices.tolist(), strict=True
        ):
            primary_price = _finite_or_none(primary_price)
            secondary_price = _finite_or_none(secondary_price)
            diff_bps = None
            if (
                primary_price is not None
                and secondary_price is not None
                and primary_price > 0
                and secondary_price > 0
            ):
                diff_bps = _finite_or_none(abs(secondary_price - primary_price) / primary_price * 10_000)
            if diff_bps is not None:
                differences.append(diff_bps)
            if diff_bps is None or (diff_bps > limit and not isclose(diff_bps, limit, rel_tol=1e-12)):
                report["flagged"].append(
                    {
                        "ts": ts.isoformat(),
                        "field": field,
                        "primary": primary_price,
                        "secondary": secondary_price,
                        "diff_bps": diff_bps,
                    }
                )
        if differences:
            report["fields"][field] = {
                "median_bps": _finite_or_none(median(differences)),
                "max_bps": max(differences),
            }
    if report["flagged"]:
        report["status"] = "mismatch"
    elif not len(timestamps) or len(timestamps) < MIN_OVERLAP_FRACTION * len(primary):
        report["status"] = "insufficient_overlap"
    else:
        report["status"] = "ok"
    return report


def run(
    feed_dir: Path | str,
    out_dir: Path | str,
    *,
    provider=None,
    now: datetime | None = None,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
) -> list[dict]:
    """Check the latest accepted bars and publish one monitor snapshot."""
    feed_dir = Path(feed_dir).resolve()
    out_dir = Path(out_dir).resolve()
    if out_dir == feed_dir or (out_dir.is_dir() and feed_dir.is_dir() and out_dir.samefile(feed_dir)):
        raise ValueError("out_dir must differ from feed_dir")
    if lookback_hours < 1:
        raise ValueError("lookback_hours must be positive")

    checked_at = engine.utc(now if now is not None else datetime.now(UTC)).isoformat()
    if provider is None:
        provider = CcxtProvider("kraken")

    reports = []
    for symbol in engine.SYMBOLS:
        primary = None
        try:
            path = feed_dir / f"{symbol.replace('/', '-')}.parquet"
            bars = pd.read_parquet(path, columns=["ts", *PRICE_COLS])
            if not isinstance(bars["ts"].dtype, pd.DatetimeTZDtype) or bars["ts"].hasnans:
                raise ValueError("feed timestamps must be timezone-aware and non-null")
            primary = bars.sort_values("ts").tail(lookback_hours)
            secondary = primary
            if not primary.empty:
                start = primary["ts"].iloc[0].to_pydatetime()
                end = (primary["ts"].iloc[-1] + engine.HOUR).to_pydatetime()
                secondary = provider.fetch_ohlcv(symbol, Timeframe.H1, start, end)
            report = compare_sources(primary, secondary, symbol=symbol)
        except Exception as exc:
            report = _base_report(primary, symbol, "Coinbase", "Kraken")
            report.update(status="source_error", error=str(exc) or type(exc).__name__)
        if report["status"] != "ok":
            detail = report.get("error", f"{len(report['flagged'])} flags")
            _LOGGER.warning(
                "%s price cross-check %s (%s/%s bars overlap, %s)",
                symbol, report["status"], report["overlap_count"], report["primary_bar_count"], detail,
            )
        reports.append({"checked_at": checked_at, **report})

    overall_status = max((report["status"] for report in reports), key=_STATUS_PRIORITY.index)
    out_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(out_dir / "crosscheck.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "ab") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        _append(stream, reports)
        engine.write_json(
            out_dir / "latest.json",
            {"checked_at": checked_at, "overall_status": overall_status, "reports": reports},
        )
    return reports
