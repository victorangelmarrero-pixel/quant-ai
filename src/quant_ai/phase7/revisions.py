"""Compare and audit provider revisions to immutable Phase 7 bars."""

import fcntl
import logging
import os

import pandas as pd

from quant_ai.data.validation import PRICE_COLS
from quant_ai.phase7.journal import _append, _read_lines, digest

PRICE_REVISION_LIMIT = 0.0025  # 25 basis points for open and close
EXTREME_REVISION_LIMIT = 0.01  # 100 basis points for high and low (wicks are revised more)
VOLUME_REVISION_LIMIT = 0.50
WORST_TIMESTAMP_COUNT = 5

_LOGGER = logging.getLogger(__name__)


def compare_revisions(
    accepted: pd.DataFrame,
    refetched: pd.DataFrame,
    *,
    context: str,
    price_limit=PRICE_REVISION_LIMIT,
    extreme_limit=EXTREME_REVISION_LIMIT,
    identify_changes=False,
):
    """Compare bars by timestamp and return a JSON-ready report or raise on a mismatch.

    Every accepted timestamp must be present. Relative changes use the accepted
    value as the denominator. An accepted zero volume can only match another zero.
    """
    old = accepted.set_index("ts")
    new = refetched.set_index("ts")
    missing = old.index.difference(new.index)
    if len(missing):
        raise ValueError(f"{context}: ts at {missing[0].isoformat()} missing from response")
    new = new.reindex(old.index)

    counts, max_diffs = {}, {}
    worst = pd.Series(0.0, index=old.index)
    limits = (
        dict.fromkeys(PRICE_COLS, price_limit)
        | dict.fromkeys(("high", "low"), extreme_limit)
        | {"volume": VOLUME_REVISION_LIMIT}
    )
    for field, limit in limits.items():
        before, after = old[field], new[field]
        changed = ~before.eq(after).fillna(False)
        relative = ((after - before).abs() / before.abs()).where(changed, 0.0).fillna(float("inf"))
        # Allow for binary float round-off at the new profile's exact limits.
        cutoff = limit * (1 + 1e-12) if identify_changes else limit
        if relative.gt(cutoff).any():
            stamp = relative.idxmax()
            size = f"{relative.at[stamp]:.9%}"
            if before.at[stamp] == 0:
                size = "undefined relative to zero"
            raise ValueError(
                f"{context}: {field} at {stamp.isoformat()} changed from "
                f"{before.at[stamp]} to {after.at[stamp]} ({size}, limit {limit:.2%})"
            )
        counts[field] = int(changed.sum())
        max_diffs[field] = float(relative.max()) if len(relative) else 0.0
        worst = worst.where(worst.ge(relative), relative)

    for field in ("dividend", "split_ratio"):
        before, after = old[field], new[field]
        matches = before.eq(after).fillna(False) | (before.isna() & after.isna())
        if not matches.all():
            stamp = matches.idxmin()
            raise ValueError(
                f"{context}: {field} at {stamp.isoformat()} changed from "
                f"{before.at[stamp]} to {after.at[stamp]} (exact match required)"
            )
        counts[field] = 0
        max_diffs[field] = 0.0

    report = {
        "counts": counts,
        "max_relative_diffs": max_diffs,
        "worst_timestamps": [
            stamp.isoformat() for stamp in worst[worst.gt(0)].nlargest(WORST_TIMESTAMP_COUNT).index
        ],
    }
    if identify_changes:
        changes = [
            (stamp.isoformat(), field, float(old.at[stamp, field]), float(new.at[stamp, field]))
            for field in limits
            for stamp in old.index[old[field].ne(new[field])]
        ]
        report["changes_sha256"] = digest(changes)
    return report


def audit_revisions(directory, *, checked_at, source, symbol, timeframe, report, deduplicate=False):
    """Append one report for a changed series under a lock shared by both feeds."""
    if not any(report["counts"].values()):
        return
    row = {
        "ts": checked_at.isoformat(),
        "source": source,
        "symbol": symbol,
        "timeframe": timeframe,
        **report,
    }
    path = directory / "revisions.jsonl"
    access = os.O_RDWR if deduplicate else os.O_WRONLY
    fd = os.open(path, access | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a+b" if deduplicate else "ab") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        if deduplicate:
            previous = None
            for _, entry in _read_lines(stream, "revisions"):
                if (entry["source"], entry["symbol"], entry["timeframe"]) == (source, symbol, timeframe):
                    previous = entry
            if previous is not None and previous.get("changes_sha256") == row["changes_sha256"]:
                return
        _append(stream, [row])
    _LOGGER.warning(
        "%s %s %s tolerated revisions to accepted bars: %s", symbol, source, timeframe, report["counts"]
    )
