"""Copy a venue's Parquet files without opening any catalog."""

from __future__ import annotations

import hashlib
import json
import shutil
import stat
from datetime import UTC, datetime
from pathlib import Path

import pyarrow.compute as pc
import pyarrow.types as pa_types
from pyarrow.parquet import ParquetFile

from quant_ai.data.models import safe_name

MANIFEST = "snapshot_manifest.json"


def _raise_walk_error(exc: OSError) -> None:
    raise exc


def _parquet_files(directory: Path) -> list[Path]:
    if directory.is_symlink():
        raise ValueError(f"symlinked Parquet directory: {directory}")
    files = []
    for parent, _, names in directory.walk(on_error=_raise_walk_error):
        for name in names:
            path = parent / name
            if path.is_symlink():
                raise ValueError(f"symlink in Parquet tree: {path}")
            if path.suffix == ".parquet":
                files.append(path)
    return sorted(files)


def _file_state(path: Path) -> tuple[int, int, int, int, int]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"expected a regular Parquet file: {path}")
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_dev, info.st_ino


def _source_inventory(source: Path, venue: str) -> dict[Path, tuple[int, int, int, int, int]]:
    ohlcv = source / "ohlcv"
    if ohlcv.is_symlink():
        raise ValueError(f"symlinked Parquet directory: {ohlcv}")
    return {path.relative_to(source): _file_state(path) for path in _parquet_files(ohlcv / safe_name(venue))}


def _assert_unchanged(source: Path, relative: Path, original: tuple[int, ...]) -> None:
    try:
        unchanged = _file_state(source / relative) == original
    except (OSError, ValueError) as exc:
        raise ValueError(f"source file changed during snapshot: {relative}") from exc
    if not unchanged:
        raise ValueError(f"source file changed during snapshot: {relative}")


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _parquet_summary(path: Path) -> tuple[int, str | None, str | None]:
    first = last = None
    with ParquetFile(path) as parquet:
        if "ts" not in parquet.schema_arrow.names:
            raise ValueError(f"missing ts column: {path}")
        if not pa_types.is_timestamp(parquet.schema_arrow.field("ts").type):
            raise ValueError(f"ts must be a Parquet timestamp column: {path}")
        for batch in parquet.iter_batches(columns=["ts"]):
            bounds = pc.min_max(batch.column(0)).as_py()
            if bounds["min"] is not None:
                low, high = (
                    value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)
                    for value in (bounds["min"], bounds["max"])
                )
                first = low if first is None else min(first, low)
                last = high if last is None else max(last, high)
        return (
            parquet.metadata.num_rows,
            first.isoformat() if first is not None else None,
            last.isoformat() if last is not None else None,
        )


def _acquisition(source: Path, venue: str) -> dict:
    path = source / "manifest.json"
    if venue != "coinbase" or not path.exists():
        return {}
    return {
        key: record
        for key, record in json.loads(path.read_bytes())["series"].items()
        if record.get("provider") == venue
    }


def create_snapshot(source: Path, venue: str, out: Path) -> dict:
    """Create a snapshot and publish its manifest only after the source checks pass."""
    source, out = source.resolve(), out.absolute()
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    if out.resolve().is_relative_to(source / "ohlcv"):
        raise ValueError("snapshot destination must be outside the source Parquet tree")
    acquisition = _acquisition(source, venue)
    originals = _source_inventory(source, venue)
    if not originals:
        raise ValueError(f"no Parquet files for venue {venue!r}")
    out.mkdir(parents=True, exist_ok=False)
    try:
        files = []
        for relative, original in originals.items():
            entry = out / relative
            entry.parent.mkdir(parents=True, exist_ok=True)
            _assert_unchanged(source, relative, original)
            shutil.copyfile(source / relative, entry)
            _assert_unchanged(source, relative, original)
            if entry.stat().st_size != original[0]:
                raise ValueError(f"copied Parquet size differs from source: {relative}")
            rows, first, last = _parquet_summary(entry)
            files.append(
                {
                    "path": relative.as_posix(),
                    "rows": rows,
                    "min_ts": first,
                    "max_ts": last,
                    "size_bytes": original[0],
                    "source_mtime_ns": original[1],
                    "sha256": _sha256(entry),
                }
            )
        for relative, original in originals.items():
            _assert_unchanged(source, relative, original)
        if _source_inventory(source, venue) != originals:
            raise ValueError("source Parquet inventory changed during snapshot")
        if _acquisition(source, venue) != acquisition:
            raise ValueError("venue acquisition manifest changed during snapshot")
        manifest = {
            "version": 1,
            "venue": venue,
            "created_at": datetime.now(UTC).isoformat(),
            "files": files,
            **({"acquisition": acquisition} if acquisition else {}),
        }
        (out / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    except BaseException:
        shutil.rmtree(out)
        raise
    return manifest


def verify_snapshot(root: Path) -> dict:
    """Verify the snapshot's venue, Parquet inventory and SHA-256 digests."""
    for name in ("quant.duckdb", "risk.duckdb"):
        catalog = root / name
        if catalog.exists() or catalog.is_symlink():
            raise ValueError(f"snapshot must be catalog-free: {catalog}")
    manifest_path = root / MANIFEST
    if manifest_path.is_symlink():
        raise ValueError(f"symlinked snapshot manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (
        not isinstance(manifest, dict)
        or manifest.get("version") != 1
        or not isinstance(manifest.get("venue"), str)
        or not isinstance(manifest.get("files"), list)
        or not manifest["files"]
    ):
        raise ValueError("invalid snapshot manifest")
    entries = {}
    for entry in manifest["files"]:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("path"), str)
            or not isinstance(entry.get("sha256"), str)
            or entry["path"] in entries
        ):
            raise ValueError("invalid or duplicate snapshot manifest entry")
        entries[entry["path"]] = entry
    prefix = root / "ohlcv" / safe_name(manifest["venue"])
    actual = _parquet_files(root / "ohlcv")
    if (
        any(not path.is_relative_to(prefix) for path in actual)
        or {path.relative_to(root).as_posix() for path in actual} != entries.keys()
    ):
        raise ValueError("snapshot Parquet inventory does not match the manifest")
    for path in actual:
        state = _file_state(path)
        entry = entries[path.relative_to(root).as_posix()]
        if _sha256(path) != entry["sha256"] or state[0] != entry.get("size_bytes"):
            raise ValueError(f"snapshot SHA-256 or size mismatch: {path}")
        if _file_state(path) != state:
            raise ValueError(f"snapshot file changed during verification: {path}")
    return manifest
