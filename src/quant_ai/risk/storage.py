"""Transactional kill switch, deduplication and append-only decision history."""

from contextlib import contextmanager, suppress
from pathlib import Path
from threading import Lock, RLock

import duckdb

_LOCKS = {}
_LOCK_REGISTRY = Lock()


class RiskJournal:
    def __init__(self, data_dir: Path | None):
        self._path = (Path(data_dir) / "risk.duckdb").resolve() if data_dir is not None else None
        with _LOCK_REGISTRY:
            self._lock = _LOCKS.setdefault(self._path, RLock()) if self._path is not None else RLock()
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
                connection.begin()
                connection.execute("""
                    CREATE TABLE IF NOT EXISTS risk_decisions (
                        evaluated_at TIMESTAMPTZ NOT NULL, inputs_hash VARCHAR NOT NULL,
                        order_key VARCHAR, fingerprint VARCHAR, decision JSON NOT NULL,
                        accepted BOOLEAN NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS risk_switch_events (
                        seq UBIGINT PRIMARY KEY, engaged BOOLEAN NOT NULL, reason VARCHAR NOT NULL
                    );
                """)
                yield connection
                connection.commit()
            except BaseException:
                with suppress(duckdb.Error):
                    connection.rollback()
                raise
            finally:
                if self._path is not None:
                    connection.close()


def switch_status(connection):
    row = connection.execute(
        "SELECT engaged, reason FROM risk_switch_events ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    return row or (False, "initial")


def engage(connection, reason):
    if not switch_status(connection)[0]:
        connection.execute(
            """INSERT INTO risk_switch_events
               SELECT coalesce(max(seq), 0) + 1, true, ? FROM risk_switch_events""",
            [reason],
        )
