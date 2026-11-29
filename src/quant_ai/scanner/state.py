"""Persistent scanner state in the DuckDB catalog: per-series result cache (incremental
processing) and alert registry (duplicate prevention + expiry bookkeeping)."""

from __future__ import annotations

from datetime import datetime

from quant_ai.anomaly.base import AnomalyEvent
from quant_ai.data.calendar import age_in_bars, latest_complete_bar_start
from quant_ai.data.models import AssetClass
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
                "times_seen BIGINT, bar_ts TIMESTAMPTZ, source_bar_ts TIMESTAMPTZ)"
            )

            con.execute("ALTER TABLE scan_alerts ADD COLUMN IF NOT EXISTS bar_ts TIMESTAMPTZ")
            con.execute("ALTER TABLE scan_alerts ADD COLUMN IF NOT EXISTS source_bar_ts TIMESTAMPTZ")

    # ---- per-series cache ------------------------------------------------------------
    def get_cached(self, key: str, last_bar_ts: datetime, cfg_hash: str) -> str | None:
        with self.store.connect(read_only=True) as con:
            row = con.execute(
                "SELECT last_bar_ts, cfg_hash, payload FROM scan_cache WHERE series_key=?", [key]
            ).fetchone()
        if row and row[0] == last_bar_ts and row[1] == cfg_hash:
            return row[2]
        return None

    def put_cached(self, key: str, last_bar_ts: datetime, cfg_hash: str, payload: str) -> None:
        with self.store.connect() as con:
            con.execute(
                "INSERT OR REPLACE INTO scan_cache VALUES (?,?,?,?)", [key, last_bar_ts, cfg_hash, payload]
            )

    # ---- alert registry --------------------------------------------------------------
    def register(
        self, key: str, event: AnomalyEvent, asset: AssetClass, now: datetime, cooldown_bars: int
    ) -> str:
        """Register an accepted event. Cooldown counts completed bars between event closes."""
        with self.store.connect() as con:
            row = con.execute(
                "SELECT event_ts, bar_ts, source_bar_ts FROM scan_alerts WHERE signal_key=?", [key]
            ).fetchone()
            if row is not None:
                prev_known, prev_bar, prev_source = row
                same_trigger = (
                    (event.bar_ts, event.source_bar_ts) == (prev_bar, prev_source)
                    if prev_bar is not None
                    else event.known_at == prev_known
                )
                if same_trigger:
                    con.execute(
                        "UPDATE scan_alerts SET last_seen=?, times_seen=times_seen+1 WHERE signal_key=?",
                        [now, key],
                    )
                    return ONGOING
                prev_bar = prev_bar or latest_complete_bar_start(asset, event.timeframe, prev_known)
                if prev_bar is None or event.bar_ts <= prev_bar:
                    return SUPPRESSED
                if age_in_bars(asset, event.timeframe, prev_bar, event.known_at) <= cooldown_bars:
                    return SUPPRESSED
                con.execute(
                    "UPDATE scan_alerts SET event_ts=?, bar_ts=?, source_bar_ts=?, last_seen=?, "
                    "times_seen=times_seen+1 WHERE signal_key=?",
                    [event.known_at, event.bar_ts, event.source_bar_ts, now, key],
                )
            else:
                con.execute(
                    "INSERT INTO scan_alerts VALUES (?,?,?,?,?,?,?)",
                    [key, now, event.known_at, now, 1, event.bar_ts, event.source_bar_ts],
                )
        return NEW
