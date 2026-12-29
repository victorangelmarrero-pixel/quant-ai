"""Experiment registry (SQLite in WAL mode, so the dashboard reads while the runner writes) plus result files."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

STATUSES = ("GENERATED", "BACKTESTING", "OPTIMIZING", "STATISTICAL_VALIDATION", "WALK_FORWARD_VALIDATION",
            "HOLDOUT_PENDING", "HOLDOUT_EVALUATED", "PAPER_TRADING_ELIGIBLE", "PAPER_TRADING", "REJECTED",
            "INCONCLUSIVE", "ARCHIVED")  # fmt: skip
FINAL = {"REJECTED", "INCONCLUSIVE", "ARCHIVED", "PAPER_TRADING_ELIGIBLE", "PAPER_TRADING"}
RUN_STATES = ("queued", "running", "paused", "done", "failed", "cancelled")
SCHEMA = """
CREATE TABLE IF NOT EXISTS experiments (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, parent TEXT REFERENCES experiments(id),
  version INTEGER NOT NULL, spec TEXT NOT NULL, spec_hash TEXT NOT NULL, dataset TEXT NOT NULL, fingerprint TEXT NOT NULL,
  code_version TEXT NOT NULL, seed INTEGER NOT NULL, status TEXT NOT NULL, run_state TEXT NOT NULL, stage TEXT,
  progress REAL NOT NULL DEFAULT 0, control TEXT, reasons TEXT NOT NULL DEFAULT '[]', possible INTEGER, attempted INTEGER,
  completed INTEGER, candidate INTEGER, score REAL, seconds REAL NOT NULL DEFAULT 0, peak_mb REAL,
  created TEXT NOT NULL, started TEXT, finished TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, experiment TEXT NOT NULL, at TEXT NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS holdout_access (
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, experiment TEXT NOT NULL, dataset TEXT NOT NULL, start TEXT NOT NULL,
  end TEXT NOT NULL, candidate TEXT NOT NULL, purpose TEXT NOT NULL, seen_before TEXT NOT NULL, previous TEXT NOT NULL,
  hash TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS holdout_no_update BEFORE UPDATE ON holdout_access
  BEGIN SELECT RAISE(ABORT, 'el registro de la reserva no se puede cambiar'); END;
CREATE TRIGGER IF NOT EXISTS holdout_no_delete BEFORE DELETE ON holdout_access
  BEGIN SELECT RAISE(ABORT, 'el registro de la reserva no se puede borrar'); END;
CREATE TRIGGER IF NOT EXISTS experiments_no_delete BEFORE DELETE ON experiments
  BEGIN SELECT RAISE(ABORT, 'los experimentos no se borran: se archivan'); END;
CREATE INDEX IF NOT EXISTS events_by_experiment ON events(experiment, id);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def code_version() -> str:
    """Git commit plus a hash of the lab's own files, because work may be uncommitted."""
    here = Path(__file__).parent
    digest = hashlib.sha256()
    for path in sorted(here.glob("*.py")):
        digest.update(path.name.encode() + path.read_bytes())
    try:
        head = subprocess.run(["git", "-C", str(here), "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              timeout=5).stdout.strip()  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        head = ""
    return f"{head or 'sin-git'}+{digest.hexdigest()[:10]}"


def clean(v):
    """JSON without NaN or NumPy types."""
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, np.ndarray) or hasattr(v, "to_numpy"):
        return clean(v.tolist())
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, float) and not np.isfinite(v):
        return None
    return v


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "lab.sqlite"
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    # ------------------------------------------------------------ experiments
    def create(self, spec: dict, fingerprint: str, parent: str | None = None) -> str:
        text = json.dumps(spec, sort_keys=True, ensure_ascii=False)
        spec_hash = hashlib.sha256((text + fingerprint).encode()).hexdigest()[:16]
        with self.db() as db:
            count = db.execute("SELECT COUNT(*) FROM experiments WHERE spec_hash=?", (spec_hash,)).fetchone()[
                0
            ]
            eid = f"{spec['name']}-{spec_hash[:6]}" + (f"-r{count + 1}" if count else "")
            version = 1
            if parent:
                row = db.execute("SELECT version FROM experiments WHERE id=?", (parent,)).fetchone()
                if row is None:
                    raise KeyError(parent)
                version = row[0] + 1
            db.execute(
                "INSERT INTO experiments (id,name,kind,parent,version,spec,spec_hash,dataset,fingerprint,code_version,"
                "seed,status,run_state,created) VALUES (?,?,?,?,?,?,?,?,?,?,?,'GENERATED','queued',?)",
                (eid, spec["name"], spec["kind"], parent, version, text, spec_hash, spec["dataset"], fingerprint,
                 code_version(), int(spec.get("seed", 0)), now()))  # fmt: skip
        self.event(eid, "creado y en cola")
        return eid

    def update(self, eid: str, **fields):
        if "status" in fields and fields["status"] not in STATUSES:
            raise ValueError(fields["status"])
        if "run_state" in fields and fields["run_state"] not in RUN_STATES:
            raise ValueError(fields["run_state"])
        if "reasons" in fields:
            fields["reasons"] = json.dumps(clean(fields["reasons"]), ensure_ascii=False)
        names = ",".join(f"{k}=?" for k in fields)
        with self.db() as db:
            if (
                db.execute(f"UPDATE experiments SET {names} WHERE id=?", (*fields.values(), eid)).rowcount
                != 1
            ):
                raise KeyError(eid)

    def get(self, eid: str) -> dict:
        with self.db() as db:
            row = db.execute("SELECT * FROM experiments WHERE id=?", (eid,)).fetchone()
        if row is None:
            raise KeyError(eid)
        return self._row(row)

    @staticmethod
    def _row(row) -> dict:
        d = dict(row)
        return d | {"spec": json.loads(d["spec"]), "reasons": json.loads(d["reasons"])}

    def list(self, *, status=None, run_state=None, dataset=None, text=None) -> list[dict]:
        where, values = [], []
        for name, value in (("status", status), ("run_state", run_state), ("dataset", dataset)):
            if value:
                where.append(f"{name}=?")
                values.append(value)
        if text:
            where.append("(id LIKE ? OR spec LIKE ?)")
            values += [f"%{text}%"] * 2
        sql = "SELECT * FROM experiments" + (" WHERE " + " AND ".join(where) if where else "")
        with self.db() as db:
            return [self._row(r) for r in db.execute(sql + " ORDER BY created, rowid", values)]

    def next_queued(self) -> str | None:
        with self.db() as db:
            row = db.execute(
                "SELECT id FROM experiments WHERE run_state='queued' ORDER BY created, rowid"
            ).fetchone()
        return row[0] if row else None

    def event(self, eid: str, message: str, level="info"):
        with self.db() as db:
            db.execute(
                "INSERT INTO events (experiment,at,level,message) VALUES (?,?,?,?)",
                (eid, now(), level, message),
            )

    def events(self, eid: str) -> list[dict]:
        with self.db() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT at,level,message FROM events WHERE experiment=? ORDER BY id", (eid,)
                )
            ]

    def totals(self) -> dict:
        """Every configuration ever tried, winners and losers."""
        with self.db() as db:
            row = db.execute("SELECT COUNT(*) n, SUM(possible) p, SUM(attempted) a, SUM(completed) c, SUM(seconds) s "
                             "FROM experiments").fetchone()  # fmt: skip
            unique = db.execute(
                "SELECT SUM(c) FROM (SELECT MAX(completed) c FROM experiments GROUP BY spec_hash)"
            ).fetchone()[0]
        return {"experiments": row["n"], "unique": unique or 0, "possible": row["p"] or 0, "attempted": row["a"] or 0,
                "completed": row["c"] or 0, "seconds": row["s"] or 0}  # fmt: skip

    # ------------------------------------------------------------ files
    def folder(self, eid: str) -> Path:
        if "/" in eid or ".." in eid:
            raise KeyError(eid)
        path = self.root / "experiments" / eid
        path.mkdir(parents=True, exist_ok=True)
        return path

    def save(self, eid: str, name: str, result) -> None:
        path = self.folder(eid) / f"{name}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(clean(result), ensure_ascii=False, allow_nan=False))
        tmp.replace(path)

    def load(self, eid: str, name: str):
        path = self.folder(eid) / f"{name}.json"
        return json.loads(path.read_text()) if path.exists() else None

    # ------------------------------------------------------------ holdout ledger
    def log_holdout(self, eid, dataset, start, end, candidate: dict, purpose, seen_before) -> int:
        """Append-only. Written before the data is released; each entry carries the hash of the previous one."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            last = db.execute("SELECT hash FROM holdout_access ORDER BY id DESC LIMIT 1").fetchone()
            row = [now(), eid, dataset, start, end, json.dumps(candidate, sort_keys=True, ensure_ascii=False), purpose,
                   seen_before, last[0] if last else "inicio"]  # fmt: skip
            row.append(hashlib.sha256(json.dumps(row, ensure_ascii=False).encode()).hexdigest())
            return db.execute("INSERT INTO holdout_access (at,experiment,dataset,start,end,candidate,purpose,seen_before,"
                              "previous,hash) VALUES (?,?,?,?,?,?,?,?,?,?)", row).lastrowid  # fmt: skip

    def holdout_log(self) -> list[dict]:
        with self.db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM holdout_access ORDER BY id")]
        previous = "inicio"
        for r in rows:
            body = [r[k] for k in ("at", "experiment", "dataset", "start", "end", "candidate", "purpose", "seen_before",
                                   "previous")]  # fmt: skip
            r["valid"] = (
                r["previous"] == previous
                and r["hash"] == hashlib.sha256(json.dumps(body, ensure_ascii=False).encode()).hexdigest()
            )
            previous = r["hash"]
        return rows
