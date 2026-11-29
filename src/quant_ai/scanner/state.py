"""Persistent scanner state in the DuckDB catalog: per-series result cache (incremental
processing) and alert registry (duplicate prevention + expiry bookkeeping)."""

from __future__ import annotations

from datetime import datetime, timedelta

from quant_ai.data.store import MarketStore

NEW, ONGOING, SUPPRESSED = "NEW", "ONGOING", "SUPPRESSED"


class ScanState:
    def __init__(self, store: MarketStore):
        self.store = store
        with store.connect() as con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS scan_cache (series_key VARCHAR PRIMARY KEY, "
                "last_bar_ts TIMESTAMPTZ, cfg_hash VARCHAR, payload VARCHAR)"
            )
            con.execute(
                "CREATE TABLE IF NOT EXISTS scan_alerts (signal_key VARCHAR PRIMARY KEY, "
                "first_seen TIMESTAMPTZ, event_ts TIMESTAMPTZ, last_seen TIMESTAMPTZ, "
                "times_seen BIGINT)"
            )

    # ---- per-series cache ------------------------------------------------------------
    def get_cached(self, key: str, last_bar_ts: datetime, cfg_hash: str) -> str | None:
        with self.store.connect() as con:
            row = con.execute(
                "SELECT last_bar_ts, cfg_hash, payload FROM scan_cache WHERE series_key=?", [key]
            ).fetchone()
        if row and row[0] == last_bar_ts and row[1] == cfg_hash:
            return row[2]
        return None

    def put_cached(self, key: str, last_bar_ts: datetime, cfg_hash: str, payload: str) -> None:
        with self.store.connect() as con:
            con.execute("DELETE FROM scan_cache WHERE series_key=?", [key])
            con.execute("INSERT INTO scan_cache VALUES (?,?,?,?)", [key, last_bar_ts, cfg_hash, payload])

    # ---- alert registry --------------------------------------------------------------
    def register(
        self, key: str, event_ts: datetime, now: datetime, cooldown: timedelta, write: bool = True
    ) -> str:
        """NEW: first sighting, or beyond the cooldown. ONGOING: same event seen again.
        SUPPRESSED: a repeat of the same key inside the cooldown (not re-alerted)."""
        with self.store.connect() as con:
            row = con.execute(
                "SELECT event_ts, first_seen, times_seen FROM scan_alerts WHERE signal_key=?", [key]
            ).fetchone()
            if row is None:
                status = NEW
                if write:
                    con.execute("INSERT INTO scan_alerts VALUES (?,?,?,?,?)", [key, now, event_ts, now, 1])
                return status
            prev_ts, first_seen, seen = row
            if event_ts == prev_ts:
                status = ONGOING
            elif event_ts > prev_ts and event_ts - prev_ts > cooldown:
                status = NEW
            else:
                status = SUPPRESSED
            if write:
                if status == NEW:
                    con.execute(
                        "UPDATE scan_alerts SET event_ts=?, last_seen=?, times_seen=? WHERE signal_key=?",
                        [event_ts, now, seen + 1, key],
                    )
                else:
                    con.execute(
                        "UPDATE scan_alerts SET last_seen=?, times_seen=? WHERE signal_key=?",
                        [now, seen + 1, key],
                    )
            return status
