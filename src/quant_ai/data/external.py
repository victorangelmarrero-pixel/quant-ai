"""Cache and load free OpenBB datasets without importing OpenBB."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import pandas as pd

DEFAULT_ROOT = Path("data/external/openbb")
_PROJECT = Path(__file__).resolve().parents[3]
_INTERPRETER = _PROJECT / ".venv-openbb/bin/python"
_BRIDGE = _PROJECT / "integrations/openbb/bridge.py"
Runner = Callable[[str, Path, float], None]


@dataclass(frozen=True)
class ExternalDatasetSpec:
    name: str
    provider: str
    kind: Literal["series", "snapshot"]
    frequency: str
    publication_lag: timedelta
    ttl: timedelta
    reliability: Literal["reliable", "unreliable"]
    description: str
    # When set, availability is this many US business days (federal holidays skipped) after the
    # observation date, at publication_lag past midnight UTC. Avoids weekend/holiday look-ahead.
    business_days: int = 0


DATASETS = {
    spec.name: spec
    for spec in (
        ExternalDatasetSpec(
            "effr",
            "federal_reserve",
            "series",
            "daily",
            timedelta(hours=18),
            timedelta(days=1),
            "reliable",
            "Effective federal funds rate",
            business_days=1,
        ),
        ExternalDatasetSpec(
            "cpi_us",
            "oecd",
            "series",
            "monthly",
            timedelta(days=60),
            timedelta(days=30),
            "reliable",
            "US consumer price index",
        ),
        ExternalDatasetSpec(
            "cot_btc",
            "cftc",
            "series",
            "weekly",
            timedelta(days=3, hours=21, minutes=30),
            timedelta(days=7),
            "reliable",
            "CME Bitcoin COT",
        ),
        ExternalDatasetSpec(
            "deribit_btc_curve",
            "deribit",
            "snapshot",
            "on demand",
            timedelta(0),
            timedelta(hours=1),
            "reliable",
            "Deribit BTC futures curve",
        ),
        ExternalDatasetSpec(
            "deribit_eth_curve",
            "deribit",
            "snapshot",
            "on demand",
            timedelta(0),
            timedelta(hours=1),
            "reliable",
            "Deribit ETH futures curve",
        ),
        ExternalDatasetSpec(
            "cboe_vx_curve",
            "cboe",
            "snapshot",
            "on demand",
            timedelta(0),
            timedelta(days=1),
            "unreliable",
            "CBOE VX_EOD futures curve",
        ),
    )
}


def _utc(value: date | datetime | str) -> datetime:
    timestamp = pd.Timestamp(value)
    if pd.isna(timestamp):
        raise ValueError("Expected a valid timestamp")
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize(UTC)
    return timestamp.tz_convert(UTC).to_pydatetime(warn=False)


def _fetch_stamp(fetched_at: datetime) -> str:
    return fetched_at.isoformat(timespec="microseconds")


def _read_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as source:
        data = json.load(source)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")
    return data


def _cached_versions(directory: Path, spec: ExternalDatasetSpec) -> list[tuple[datetime, Path, dict]]:
    if not directory.is_dir():
        return []
    versions = []
    for version in directory.iterdir():
        if version.name.startswith(".") or not (version / "data.parquet").is_file():
            continue
        try:
            meta = _read_json(version / "meta.json")
            fetched = _utc(meta["fetched_at"])
            if (
                version.name == _fetch_stamp(fetched)
                and meta["dataset"] == spec.name
                and meta["provider"] == spec.provider
                and type(meta["rows"]) is int
                and meta["rows"] > 0
            ):
                versions.append((fetched, version, meta))
        except (OSError, KeyError, TypeError, ValueError):
            continue
    return sorted(versions, key=lambda entry: entry[0])


def _run_bridge(name: str, out: Path, timeout: float) -> None:
    if not _INTERPRETER.is_file():
        raise FileNotFoundError("Missing .venv-openbb/bin/python. Set up the isolated OpenBB environment.")
    subprocess.run(
        [str(_INTERPRETER), "-I", str(_BRIDGE), "--dataset", name, "--out", str(out)],
        check=True,
        timeout=timeout,
        env={},
        cwd=out,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _redact(value: str) -> str:
    values = sorted(
        {
            v
            for k, v in os.environ.items()
            if v and (len(v) >= 4 or re.search(r"key|token|secret|pass|cred", k, re.IGNORECASE))
        },
        key=len,
        reverse=True,
    )
    if not values:
        return value
    return re.sub("|".join(map(re.escape, values)), "[redacted]", value)


def _record_failure(directory: Path, out: Path, exc: Exception, failed_at: datetime) -> None:
    error_type = type(exc).__name__
    message = str(exc)
    if isinstance(exc, subprocess.TimeoutExpired):
        message = f"OpenBB bridge timed out after {exc.timeout} seconds"
    elif isinstance(exc, subprocess.CalledProcessError):
        message = f"OpenBB bridge exited with status {exc.returncode}"
    try:
        error = _read_json(out / "error.json")
        error_type = str(error["type"])
        message = str(error["message"])
    except (OSError, KeyError, ValueError):
        pass
    error = {
        "type": _redact(error_type)[:100],
        "message": _redact(message)[:500],
        "fetched_at": failed_at.isoformat(),
    }
    pending = out.parent / "error.json"
    pending.write_text(json.dumps(error), encoding="utf-8")
    pending.replace(directory / "error.json")


def _validate_fetch(out: Path, spec: ExternalDatasetSpec) -> datetime:
    meta = _read_json(out / "meta.json")
    if meta["dataset"] != spec.name or meta["provider"] != spec.provider:
        raise ValueError("OpenBB metadata does not match the requested dataset")
    fetched = _utc(meta["fetched_at"])
    dates = pd.to_datetime(pd.read_parquet(out / "data.parquet", columns=["as_of"])["as_of"], utc=True)
    if dates.empty or dates.isna().any() or len(dates) != meta["rows"]:
        raise ValueError("OpenBB metadata or observation dates are invalid")
    if spec.kind == "snapshot" and not dates.eq(fetched).all():
        raise ValueError("OpenBB snapshot observations must match its fetch time")
    if spec.kind == "series" and not dates.eq(dates.dt.normalize()).all():
        raise ValueError("OpenBB series observations must be UTC dates")
    versions = {package: _redact(str(number)) for package, number in meta["openbb_versions"].items()}
    # Persist only the defined metadata, using the contents of the parquet for the row bounds.
    clean = {
        "dataset": spec.name,
        "provider": spec.provider,
        "fetched_at": fetched.isoformat(),
        "rows": len(dates),
        "first_as_of": dates.min().isoformat(),
        "last_as_of": dates.max().isoformat(),
        "openbb_versions": {_redact(package): number for package, number in versions.items()},
    }
    (out / "meta.json").write_text(json.dumps(clean), encoding="utf-8")
    return fetched


def refresh(
    name: str,
    *,
    root: Path = DEFAULT_ROOT,
    runner: Runner = _run_bridge,
    now: datetime | None = None,
    timeout: float = 120,
    force: bool = False,
) -> bool:
    """Return whether the cache was fresh or successfully refreshed.

    A runner takes the dataset name, an empty output directory and a timeout in seconds.
    It raises on failure and can write error.json to supply the provider's error.
    """
    spec = DATASETS[name]
    directory = Path(root) / name
    current = _utc(now) if now is not None else datetime.now(UTC)
    versions = _cached_versions(directory, spec)
    if not force and versions and timedelta(0) <= current - versions[-1][0] < spec.ttl:
        return True

    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory, prefix=".refresh-") as scratch:
        out = Path(scratch) / "result"
        out.mkdir()
        try:
            runner(name, out, timeout)
            fetched = _validate_fetch(out, spec)
            destination = directory / _fetch_stamp(fetched)
            try:
                out.rename(destination)
            except OSError:
                if not (destination / "meta.json").is_file():
                    raise
        except Exception as exc:
            _record_failure(directory, out, exc, current if now is not None else datetime.now(UTC))
            return False
    return True


def available_at(spec: ExternalDatasetSpec, as_of: pd.Series) -> pd.Series:
    """Earliest UTC time each observation could have been known (no look-ahead)."""
    observed = pd.to_datetime(as_of, utc=True)
    if spec.business_days:
        from pandas.tseries.holiday import USFederalHolidayCalendar
        from pandas.tseries.offsets import CustomBusinessDay

        step = CustomBusinessDay(n=spec.business_days, calendar=USFederalHolidayCalendar())
        days = observed.dt.normalize().dt.tz_localize(None).map(lambda day: day + step)
        observed = days.dt.tz_localize("UTC")
    return observed + spec.publication_lag


def load_point_in_time(name: str, as_of: date | datetime | str, *, root: Path = DEFAULT_ROOT) -> pd.DataFrame:
    """Load the latest eligible snapshot or series vintage, with UTC availability."""
    spec = DATASETS[name]
    cutoff = _utc(as_of)
    versions = _cached_versions(Path(root) / name, spec)
    eligible = [entry for entry in versions if entry[0] <= cutoff]
    if not eligible and (not versions or spec.kind == "snapshot"):
        return pd.DataFrame(columns=["as_of", "available_at"])
    # Before the first series fetch, apply nominal release lags to the oldest archived history.
    fetched, version, _ = eligible[-1] if eligible else versions[0]
    frame = pd.read_parquet(version / "data.parquet")
    if spec.kind == "snapshot":
        return frame.assign(available_at=fetched)
    frame["available_at"] = available_at(spec, frame["as_of"])
    return frame.loc[frame["available_at"] <= cutoff].reset_index(drop=True)


def health(*, root: Path = DEFAULT_ROOT, now: datetime | None = None) -> dict[str, dict]:
    """Report freshness and the latest unresolved refresh error for each dataset."""
    current = _utc(now) if now is not None else datetime.now(UTC)
    result = {}
    for name, spec in DATASETS.items():
        directory = Path(root) / name
        versions = _cached_versions(directory, spec)
        last_success, _, meta = versions[-1] if versions else (None, None, {})
        age = current - last_success if last_success is not None else None
        last_error = None
        try:
            error = _read_json(directory / "error.json")
            if last_success is None or _utc(error["fetched_at"]) >= last_success:
                last_error = error["message"] or error["type"]
        except (OSError, KeyError, TypeError, ValueError):
            pass
        result[name] = {
            "last_success": last_success,
            "age": age,
            "stale": age is None or age > spec.ttl * 2,
            "last_error": last_error,
            "reliability": spec.reliability,
            "rows": meta.get("rows", 0),
        }
    return result
