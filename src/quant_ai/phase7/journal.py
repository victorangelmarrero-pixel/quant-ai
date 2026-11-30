"""Local, append-only audit records for the Phase 7 paper experiment."""

import csv
import fcntl
import hashlib
import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

PROJECT_DATA = Path(__file__).resolve().parents[3] / "data"
DEFAULT_ROOT = PROJECT_DATA / "paper/phase7"
DEFAULT_ANCHORS = Path("~/Library/Application Support/QuantAI/anchors")
GENESIS = "0" * 64
KINDS = {"observation", "signal", "order", "fill", "accounting"}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def event(kind, payload, *identity):
    return {"kind": kind, "event_id": event_id(kind, *identity), "payload": payload}


def event_id(kind, *identity):
    return digest([kind, *identity])


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _seal(records, previous):
    for record in records:
        body = record | {"prev_hash": previous}
        previous = digest(body)
        yield body | {"hash": previous}


def _read_lines(stream, label):
    stream.seek(0)
    for number, line in enumerate(stream, 1):
        try:
            row = json.loads(line)
            if not isinstance(row, dict) or line != canonical(row).encode("utf-8") + b"\n":
                raise ValueError("incomplete or noncanonical JSON record")
        except (ValueError, UnicodeError) as exc:
            raise ValueError(f"{label} line {number}: {exc}") from exc
        yield number, row


def _append(stream, rows):
    stream.seek(0, os.SEEK_END)
    for row in rows:
        stream.write(canonical(row).encode("utf-8") + b"\n")
    stream.flush()
    os.fsync(stream.fileno())


class Journal:
    def __init__(self, root=DEFAULT_ROOT, directory=None, anchors=None, *, kinds=KINDS):
        self.kinds = frozenset(kinds)
        self.directory = Path(directory if directory is not None else root / "journal").expanduser().resolve()
        self.path = self.directory / "journal.jsonl"
        anchor_dir = Path(anchors if anchors is not None else DEFAULT_ANCHORS).expanduser().resolve()
        if anchor_dir.is_relative_to(self.directory) or self.directory.is_relative_to(anchor_dir):
            raise ValueError("journal and anchors require separate directories")
        self.anchor_path = anchor_dir / f"{digest(str(self.path))}.anchors.jsonl"

    @contextmanager
    def locked(self, *, write=False, wait=True):
        if write:
            self.directory.mkdir(parents=True, exist_ok=True)
        with self.path.open("a+b" if write else "rb") as stream:
            mode = fcntl.LOCK_EX if write else fcntl.LOCK_SH
            fcntl.flock(stream, mode if wait else mode | fcntl.LOCK_NB)
            yield stream, self._read(stream)

    def _read(self, stream):
        records, ids = [], set()
        previous = GENESIS
        for number, row in _read_lines(stream, "journal"):
            if (
                set(row) != {"kind", "event_id", "payload", "prev_hash", "hash"}
                or not isinstance(row["event_id"], str)
                or not isinstance(row["kind"], str)
                or row["kind"] not in self.kinds
                or not isinstance(row["payload"], dict)
            ):
                raise ValueError(f"journal line {number}: invalid record schema")
            if row["event_id"] in ids:
                raise ValueError(f"journal line {number}: duplicate event id {row['event_id']}")
            if row["prev_hash"] != previous or row["hash"] != digest(
                {key: value for key, value in row.items() if key != "hash"}
            ):
                raise ValueError(f"journal line {number}: broken hash chain")
            ids.add(row["event_id"])
            previous = row["hash"]
            records.append(row)
        return records

    @staticmethod
    def head(records):
        return {"count": len(records), "head": records[-1]["hash"] if records else GENESIS}

    def check_anchors(self, records):
        try:
            stream = self.anchor_path.open("rb")
        except FileNotFoundError:
            return 0
        with stream:
            fcntl.flock(stream, fcntl.LOCK_SH)
            return self._check_anchors(stream, records)[0]

    def _check_anchors(self, stream, records):
        last_count = total = 0
        last = None
        for number, anchor in _read_lines(stream, "anchor"):
            count = anchor.get("count")
            if type(count) is not int or count < last_count or count < 1 or count > len(records):
                raise ValueError(f"anchor line {number}: invalid count or journal truncated since anchoring")
            if anchor.get("head") != records[count - 1]["hash"]:
                raise ValueError(f"anchor line {number}: journal head differs at record {count}")
            try:
                if datetime.fromisoformat(anchor["timestamp"]).utcoffset() != UTC.utcoffset(None):
                    raise ValueError("timestamp must be UTC")
            except (KeyError, ValueError, TypeError) as exc:
                raise ValueError(f"anchor line {number}: invalid timestamp") from exc
            last_count, total, last = count, number, anchor
        return total, last

    def anchor(self, *, only_new=False):
        with self.locked() as (_, records):
            if not records:
                raise ValueError("cannot anchor an empty journal")
            self.anchor_path.parent.mkdir(parents=True, exist_ok=True)
            with self.anchor_path.open("a+b") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                _, previous = self._check_anchors(stream, records)
                row = self.head(records) | {"timestamp": datetime.now(UTC).isoformat()}
                if only_new and previous and previous["count"] == row["count"]:
                    return previous
                _append(stream, [row])
                sync_directory(self.anchor_path.parent)
                return row

    def checkpoint_suffix(self, records, checkpoint):
        """Return the missing suffix of an otherwise matching checkpoint."""
        base = checkpoint["base"]
        count = base["count"]
        if type(count) is not int or not 0 <= count <= len(records) or self.head(records[:count]) != base:
            raise ValueError("journal differs from the committed checkpoint prefix")
        expected = list(_seal(checkpoint["events"], base["head"]))
        existing = records[count:]
        if len(existing) > len(expected) or existing != expected[: len(existing)]:
            raise ValueError("journal differs from the committed tick outbox")
        return expected[len(existing) :]

    def finish(self, stream, records, checkpoint):
        """Validate the committed prefix and append only missing outbox records."""
        missing = self.checkpoint_suffix(records, checkpoint)
        pending = checkpoint["pending"]
        if type(pending) is not bool:
            raise ValueError("invalid journal checkpoint status")
        if missing and not pending:
            raise ValueError("journal truncated after a completed checkpoint")
        if missing:
            self.validate_new(records, missing)
            _append(stream, missing)
            records.extend(missing)
        if pending:
            if not missing:
                os.fsync(stream.fileno())
            sync_directory(self.directory)

    @staticmethod
    def validate_new(records, events):
        ids = {row["event_id"] for row in records}
        for row in events:
            if row["event_id"] in ids:
                raise ValueError(f"duplicate event id {row['event_id']}")
            ids.add(row["event_id"])

    def export(self, stream, format):
        with self.locked() as (_, records):
            self.check_anchors(records)
            if format == "json":
                json.dump(records, stream, ensure_ascii=False, allow_nan=False, indent=2)
                stream.write("\n")
                return
            writer = csv.DictWriter(stream, fieldnames=["kind", "event_id", "prev_hash", "hash", "payload"])
            writer.writeheader()
            writer.writerows(row | {"payload": canonical(row["payload"])} for row in records)
