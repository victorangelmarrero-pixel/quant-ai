"""Convert the preregistered frozen daily bars into a local Qlib provider."""

import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from quant_ai.data.calendar import NY
from quant_ai.data.models import Timeframe
from quant_ai.data.store import MarketStore
from quant_ai.research.qlib_weekly import SYMBOLS
from quant_ai.research.snapshot import MANIFEST, verify_snapshot

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "data/snapshots/yahoo-20261129T223957Z"
DEST = ROOT / "data/qlib" / SNAPSHOT.name
SNAPSHOT_SHA256 = "28b08afa69b9f1d5006f3b1fb559161e8143d746fba5571876b71cf30e5a91a9"
DUMP_SHA256 = "b8f34c57ce1ef4b1772f3909735e66058f21b25bd7ab8a5f16318822401fe53f"
FIELDS = ["open", "high", "low", "close", "volume", "dividend"]


def read_daily(store, symbol):
    daily = pd.read_parquet(store.path("yahoo", symbol, Timeframe.D1), columns=["ts", *FIELDS])
    sessions = daily.pop("ts").dt.tz_convert(NY)
    if not sessions.dt.strftime("%H:%M:%S").eq("09:30:00").all():
        raise ValueError(f"{symbol} contains an unexpected daily timestamp")
    daily.insert(0, "date", sessions.dt.tz_localize(None).dt.normalize())
    daily = daily.sort_values("date").reset_index(drop=True)
    daily["dividend"] = daily["dividend"].fillna(0)
    values = daily[FIELDS].to_numpy(dtype=float)
    if (
        daily.empty
        or daily.date.duplicated().any()
        or not np.isfinite(values).all()
        or (values[:, :4] <= 0).any()
        or (values[:, 4:] < 0).any()
    ):
        raise ValueError(f"{symbol} contains invalid daily bars")
    return daily


def verify_bins(provider, bars):
    dates = pd.DatetimeIndex(sorted(bars.date.unique()))
    calendar = pd.read_csv(provider / "calendars/day.txt", header=None, parse_dates=[0])[0]
    if not dates.equals(pd.DatetimeIndex(calendar)):
        raise ValueError("Qlib calendar differs from the source session dates")
    instruments = pd.read_csv(provider / "instruments/all.txt", sep="\t", header=None)
    if len(instruments) != len(SYMBOLS) or set(instruments[0]) != set(SYMBOLS):
        raise ValueError("Qlib instrument inventory differs from the fixed universe")
    for symbol, rows in bars.groupby("symbol"):
        start = dates.get_loc(rows.date.iloc[0])
        end = dates.get_loc(rows.date.iloc[-1])
        expected = rows.set_index("date")[FIELDS].reindex(dates[start : end + 1])
        for field in FIELDS:
            path = provider / "features" / symbol.lower() / f"{field}.day.bin"
            actual = np.fromfile(path, dtype="<f4")
            if (
                len(actual) != len(expected) + 1
                or actual[0] != start
                or not np.array_equal(actual[1:], expected[field].to_numpy(dtype="<f4"), equal_nan=True)
            ):
                raise ValueError(f"Qlib binary differs from source float32 values: {path.name} ({symbol})")
    return len(dates)


def main():
    if DEST.exists():
        raise FileExistsError(f"Conversion destination already exists: {DEST}")
    if hashlib.sha256((SNAPSHOT / MANIFEST).read_bytes()).hexdigest() != SNAPSHOT_SHA256:
        raise ValueError("Frozen snapshot manifest does not match the pinned SHA-256")
    if verify_snapshot(SNAPSHOT)["venue"] != "yahoo":
        raise ValueError("Expected the verified Yahoo snapshot")
    script = Path(__file__).with_name("dump_bin.py")
    if hashlib.sha256(script.read_bytes()).hexdigest() != DUMP_SHA256:
        raise ValueError("Vendored Qlib script does not match the pinned SHA-256")
    store = MarketStore(SNAPSHOT, read_only=True)
    DEST.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".qlib-", dir=DEST.parent) as directory:
        stage = Path(directory)
        source = stage / "source"
        source.mkdir()
        batches = []
        for symbol in SYMBOLS:
            rows = read_daily(store, symbol)
            rows.to_parquet(source / f"{symbol}.parquet", index=False)
            batches.append(rows.assign(symbol=symbol))
        bars = pd.concat(batches, ignore_index=True)
        provider = stage / "provider"
        subprocess.run(
            [
                str(ROOT / ".venv-qlib/bin/python"),
                str(script),
                "dump_all",
                "--data_path",
                str(source),
                "--qlib_dir",
                str(provider),
                "--file_suffix",
                ".parquet",
                "--include_fields",
                ",".join(FIELDS),
                "--max_workers",
                "1",
            ],
            check=True,
        )
        session_count = verify_bins(provider, bars)
        companion = provider / "bars.parquet"
        bars.to_parquet(companion, index=False)
        (provider / "conversion.json").write_text(
            json.dumps(
                {
                    "snapshot_manifest_sha256": SNAPSHOT_SHA256,
                    "dump_bin_sha256": DUMP_SHA256,
                    "bars_sha256": hashlib.sha256(companion.read_bytes()).hexdigest(),
                    "rows": len(bars),
                    "sessions": session_count,
                    "symbols": list(SYMBOLS),
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        provider.rename(DEST)
    print(f"{DEST} · {len(bars):,} source bars across {session_count:,} sessions")


if __name__ == "__main__":
    main()
