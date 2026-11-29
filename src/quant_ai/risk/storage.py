"""Transactional kill switch, deduplication and append-only decision history."""

import json
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Lock, RLock

import duckdb

_LOCKS = {}
_LOCK_REGISTRY = Lock()
_FAULTS = {}

POLICY_VERSION = "offline-risk-v2"


class RiskJournal:
    def __init__(self, data_dir: Path | None):
        self._path = (Path(data_dir) / "risk.duckdb").resolve() if data_dir is not None else None
        with _LOCK_REGISTRY:
            self._lock = _LOCKS.setdefault(self._path, RLock()) if self._path is not None else RLock()
        self._ready = False
        self._memory = duckdb.connect(":memory:") if self._path is None else None

    @contextmanager
    def transaction(self):
        with self._lock:
            if self._path is not None:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                connection = duckdb.connect(str(self._path))
            else:
                connection = self._memory
            try:
                connection.execute("SET TimeZone='UTC'")
                connection.begin()
                if not self._ready:
                    connection.execute("""
                    CREATE TABLE IF NOT EXISTS risk_decisions (
                        evaluated_at TIMESTAMPTZ NOT NULL, inputs_hash VARCHAR NOT NULL,
                        order_key VARCHAR, fingerprint VARCHAR, decision JSON NOT NULL,
                        accepted BOOLEAN NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS risk_switch_events (
                        seq UBIGINT PRIMARY KEY, engaged BOOLEAN NOT NULL, reason VARCHAR NOT NULL
                    );
                    ALTER TABLE risk_decisions ADD COLUMN IF NOT EXISTS account_id VARCHAR;
                    CREATE TABLE IF NOT EXISTS risk_snapshots (
                        account_id VARCHAR PRIMARY KEY, session_id VARCHAR NOT NULL,
                        version UBIGINT NOT NULL, as_of TIMESTAMPTZ NOT NULL,
                        snapshot_hash VARCHAR NOT NULL, total_trades UBIGINT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS risk_reservations (
                        id VARCHAR PRIMARY KEY, account_id VARCHAR NOT NULL, session_id VARCHAR NOT NULL,
                        symbol VARCHAR NOT NULL, cluster VARCHAR NOT NULL, side SMALLINT NOT NULL,
                        notional DOUBLE NOT NULL, cash DOUBLE NOT NULL, expires_at TIMESTAMPTZ NOT NULL,
                        status VARCHAR NOT NULL, settled_at TIMESTAMPTZ
                    );
                """)
                    _initialize_chains(connection)
                yield connection
                connection.commit()
                self._ready = True
            except BaseException:
                with suppress(duckdb.Error):
                    connection.rollback()
                raise
            finally:
                if self._path is not None:
                    connection.close()

    @property
    def fault(self):
        return _FAULTS.get(self._path) if self._path is not None else getattr(self, "_fault", None)

    @fault.setter
    def fault(self, reason):
        if self._path is not None:
            _FAULTS[self._path] = reason
        else:
            self._fault = reason


def switch_status(connection):
    row = connection.execute(
        "SELECT engaged, reason FROM risk_switch_events ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    return row or (False, "initial")


# Fixed column order is part of the hash format.
_DECISION_FIELDS = (
    "evaluated_at",
    "inputs_hash",
    "order_key",
    "fingerprint",
    "decision",
    "accepted",
    "account_id",
    "committed_at",
    "policy_version",
)
_SWITCH_FIELDS = ("engaged", "reason", "event_at", "committed_at", "actor", "policy_version")
_CHAIN_FIELDS = {"risk_decisions": _DECISION_FIELDS, "risk_switch_events": _SWITCH_FIELDS}
_INITIAL_HASH = "0" * 64


def _initialize_chains(db):
    db.execute("""
        ALTER TABLE risk_decisions ADD COLUMN IF NOT EXISTS seq UBIGINT;
        ALTER TABLE risk_decisions ADD COLUMN IF NOT EXISTS committed_at TIMESTAMPTZ;
        ALTER TABLE risk_decisions ADD COLUMN IF NOT EXISTS policy_version VARCHAR;
        ALTER TABLE risk_decisions ADD COLUMN IF NOT EXISTS record_hash VARCHAR;
        ALTER TABLE risk_switch_events ADD COLUMN IF NOT EXISTS event_at TIMESTAMPTZ;
        ALTER TABLE risk_switch_events ADD COLUMN IF NOT EXISTS committed_at TIMESTAMPTZ;
        ALTER TABLE risk_switch_events ADD COLUMN IF NOT EXISTS actor VARCHAR;
        ALTER TABLE risk_switch_events ADD COLUMN IF NOT EXISTS policy_version VARCHAR;
        ALTER TABLE risk_switch_events ADD COLUMN IF NOT EXISTS record_hash VARCHAR;
        CREATE TABLE IF NOT EXISTS risk_chain_heads (
            stream VARCHAR PRIMARY KEY, seq UBIGINT NOT NULL, record_hash VARCHAR NOT NULL
        );
    """)
    for table, fields in _CHAIN_FIELDS.items():
        if _head(db, table)[0]:
            continue
        selected = ", ".join(fields)
        ordering = "seq" if table == "risk_switch_events" else "rowid"
        previous = _INITIAL_HASH
        legacy = db.execute(f"SELECT rowid, {selected} FROM {table} ORDER BY {ordering}").fetchall()
        for seq, (rowid, *row) in enumerate(legacy, 1):
            row[-1] = "legacy-unversioned"
            digest = _record_hash(table, seq, previous, row)
            db.execute(
                f"UPDATE {table} SET seq = ?, policy_version = ?, record_hash = ? WHERE rowid = ?",
                [seq, row[-1], digest, rowid],
            )
            previous = digest
        db.execute("INSERT OR IGNORE INTO risk_chain_heads VALUES (?, ?, ?)", [table, len(legacy), previous])


def _record_hash(table, seq, previous, values):
    def serialize(value):
        if isinstance(value, datetime):
            return value.astimezone(UTC).isoformat(timespec="microseconds")
        raise TypeError(type(value))

    payload = json.dumps([table, seq, previous, *values], default=serialize, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def _head(db, table):
    return db.execute(
        "SELECT seq, record_hash FROM risk_chain_heads WHERE stream = ?", [table]
    ).fetchone() or (0, _INITIAL_HASH)


def _append(db, table, values):
    seq, previous = _head(db, table)
    seq += 1
    digest = _record_hash(table, seq, previous, values)
    fields = ", ".join(_CHAIN_FIELDS[table])
    placeholders = ", ".join("?" for _ in range(len(values) + 2))
    db.execute(
        f"INSERT INTO {table} (seq, record_hash, {fields}) VALUES ({placeholders})",
        [seq, digest, *values],
    )
    db.execute("INSERT OR REPLACE INTO risk_chain_heads VALUES (?, ?, ?)", [table, seq, digest])


def append_decision(db, event_at, inputs_hash, order_key, fingerprint, decision, account_id, policy):
    _append(
        db,
        "risk_decisions",
        [
            event_at,
            inputs_hash,
            order_key,
            fingerprint,
            decision.model_dump_json(),
            decision.status != "rejected",
            account_id,
            datetime.now(UTC),
            policy,
        ],
    )


def verify_integrity(db):
    for table, fields in _CHAIN_FIELDS.items():
        selected = ", ".join(fields)
        previous = _INITIAL_HASH
        seq = 0
        rows = db.execute(f"SELECT seq, record_hash, {selected} FROM {table} ORDER BY seq").fetchall()
        for expected, (seq, digest, *values) in enumerate(rows, 1):
            if seq != expected or digest != _record_hash(table, seq, previous, values):
                return False
            previous = digest
        if _head(db, table) != (seq, previous):
            return False
    return True


def switch_event(connection, active, reason, *, at=None, actor="risk_engine", policy=POLICY_VERSION):
    committed = datetime.now(UTC)
    _append(connection, "risk_switch_events", [active, reason, at or committed, committed, actor, policy])


def engage(connection, reason, *, at=None, actor="risk_engine", policy=POLICY_VERSION):
    if not switch_status(connection)[0]:
        switch_event(connection, True, reason, at=at, actor=actor, policy=policy)
