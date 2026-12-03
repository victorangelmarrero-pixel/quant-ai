"""Fetch one free OpenBB dataset in the repository's isolated environment."""

from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

_DATASETS = {
    "effr": ("fixedincome.rate.effr", "federal_reserve", {}),
    "cpi_us": ("economy.cpi", "oecd", {"country": "united_states"}),
    "cot_btc": ("cftc.cot", "cftc", {"code": "133741"}),
    "deribit_btc_curve": ("derivatives.futures.curve", "deribit", {"symbol": "BTC"}),
    "deribit_eth_curve": ("derivatives.futures.curve", "deribit", {"symbol": "ETH"}),
    "cboe_vx_curve": ("derivatives.futures.curve", "cboe", {"symbol": "VX_EOD"}),
}
_SERIES = {"effr", "cpi_us", "cot_btc"}
_VENV = Path(__file__).resolve().parents[2] / ".venv-openbb"


def _fetch(name: str, out: Path) -> None:
    import pandas as pd
    from openbb import obb

    route, provider, kwargs = _DATASETS[name]
    fetch = obb
    for part in route.split("."):
        fetch = getattr(fetch, part)
    frame = fetch(provider=provider, **kwargs).to_df(index=None)
    fetched_at = datetime.now(UTC)
    if frame.empty:
        raise ValueError(f"{provider} returned no rows")
    if name in _SERIES:
        if "date" not in frame and frame.index.name == "date":
            frame = frame.reset_index()
        dates = pd.to_datetime(frame.pop("date"), utc=True).dt.normalize()
        if dates.isna().any():
            raise ValueError(f"{provider} returned missing observation dates")
        frame.insert(0, "as_of", dates)
    else:
        frame.insert(0, "as_of", pd.Timestamp(fetched_at))
    packages = ("openbb-core", "openbb-platform-api", f"openbb-{provider.replace('_', '-')}")
    meta = {
        "dataset": name,
        "provider": provider,
        "fetched_at": fetched_at.isoformat(),
        "rows": len(frame),
        "first_as_of": frame["as_of"].min().isoformat(),
        "last_as_of": frame["as_of"].max().isoformat(),
        "openbb_versions": {package: version(package) for package in packages},
    }
    with TemporaryDirectory(dir=out) as scratch:
        pending = Path(scratch)
        frame.to_parquet(pending / "data.parquet", index=False)
        (pending / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        (out / "error.json").unlink(missing_ok=True)
        (pending / "data.parquet").replace(out / "data.parquet")
        (pending / "meta.json").replace(out / "meta.json")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", required=True, choices=_DATASETS)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    # Keep SDK settings, dotenv files and caches away from the user's credentials.
    env_values = sorted({value for value in os.environ.values() if value}, key=len, reverse=True)
    cwd = Path.cwd()
    try:
        if Path(sys.prefix).resolve() != _VENV or sys.version_info[:2] != (3, 12):
            raise RuntimeError("Run this bridge with .venv-openbb/bin/python (Python 3.12)")
        os.environ.clear()
        with (
            TemporaryDirectory(prefix="quant-ai-openbb-") as home,
            open(os.devnull, "w", encoding="utf-8") as quiet,
        ):
            os.environ["HOME"] = home
            os.chdir(home)
            try:
                with redirect_stdout(quiet), redirect_stderr(quiet):
                    _fetch(args.dataset, out)
            finally:
                os.chdir(cwd)
        return 0
    except Exception as exc:
        message = str(exc)
        cause = exc.__cause__ or exc.__context__
        if cause and str(cause) not in message:
            message = f"{message} ({cause})"
        for value in env_values:
            message = message.replace(value, "[redacted]")
        error = {
            "type": type(exc).__name__,
            "message": message[:500],
            "fetched_at": datetime.now(UTC).isoformat(),
        }
        with TemporaryDirectory(dir=out) as scratch:
            pending = Path(scratch) / "error.json"
            pending.write_text(json.dumps(error), encoding="utf-8")
            pending.replace(out / "error.json")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
