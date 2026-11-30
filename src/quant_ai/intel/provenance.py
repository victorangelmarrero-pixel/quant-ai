"""Append-only provenance for local intelligence, independent of the paper journal."""

import fcntl
import hashlib
import os
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from .client import canonical, decode

PROJECT_DATA = Path(__file__).resolve().parents[3] / "data"
DEFAULT_ROOT = PROJECT_DATA / "intel"
GENESIS = "0" * 64


@dataclass(frozen=True)
class Source:
    source_id: str
    observed_at: datetime
    available_at: datetime


def check_cutoff(as_of, sources):
    def aware(value):
        return isinstance(value, datetime) and value.utcoffset() is not None

    if not aware(as_of) or as_of > datetime.now(UTC) or not sources:
        raise ValueError("a nonfuture, timezone-aware cutoff and source metadata are required")
    for source in sources:
        if (
            not isinstance(source, Source)
            or not isinstance(source.source_id, str)
            or not 0 < len(source.source_id) <= 128
            or not aware(source.observed_at)
            or not aware(source.available_at)
            or not source.observed_at <= source.available_at <= as_of
        ):
            raise ValueError("invalid source or source unavailable at cutoff")


def _hash(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class Provenance:
    def __init__(self, directory=DEFAULT_ROOT):
        self.directory = Path(directory)
        self.path = self.directory / "provenance.jsonl"

    @staticmethod
    def _head(stream):
        stream.seek(0)
        previous, count = GENESIS, 0
        for count, line in enumerate(stream, 1):
            try:
                record = decode(line)
                if canonical(record).encode() + b"\n" != line:
                    raise ValueError("noncanonical or partial record")
                stored = record.pop("hash")
                if record["prev_hash"] != previous or stored != _hash(record):
                    raise ValueError("broken hash chain")
                previous = stored
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                raise ValueError(f"invalid provenance line {count}") from exc
        return count, previous

    def verify(self, *, expected=None):
        try:
            stream = self.path.open("rb")
        except FileNotFoundError:
            head = (0, GENESIS)
        else:
            with stream:
                fcntl.flock(stream, fcntl.LOCK_SH)
                head = self._head(stream)
        if expected is not None and head != expected:
            raise ValueError("provenance head differs from trusted checkpoint")
        return head

    def append(self, *, as_of, sources, record):
        check_cutoff(as_of, sources)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_NOFOLLOW | os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a+b") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            _, previous = self._head(stream)
            row = record | {
                "recorded_at": datetime.now(UTC).isoformat(),
                "as_of": as_of.isoformat(),
                "sources": [
                    {
                        key: value.isoformat() if isinstance(value, datetime) else value
                        for key, value in asdict(source).items()
                    }
                    for source in sources
                ],
                "prev_hash": previous,
            }
            row["hash"] = _hash(row)
            stream.write(canonical(row).encode() + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        return row["hash"]
