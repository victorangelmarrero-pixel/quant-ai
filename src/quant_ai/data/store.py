"""Local storage: one Parquet file per (venue, symbol, timeframe) + a DuckDB catalog.

Parquet holds bars; DuckDB (data_dir/quant.duckdb) holds the fetch log and is used to
query Parquet files. Writes are atomic (temp file + rename) and deduplicated by `ts`.
"""

from __future__ import annotations

import io
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

import duckdb
import pandas as pd

from quant_ai.data.calendar import NY, NYSE_START, bar_end_times
from quant_ai.data.models import STORED_COLUMNS, AssetClass, DataClass, Timeframe, safe_name
from quant_ai.data.validation import utc_timestamps

_US = "datetime64[us, UTC]"


class StorageBudgetExceeded(OSError):
    """A temporary output would exceed the disk budget."""


class BoundedWriter(io.BufferedWriter):
    def __init__(self, raw, limit):
        super().__init__(raw)
        self.limit = limit

    def write(self, buffer):
        if self.tell() + len(buffer) > self.limit:
            raise StorageBudgetExceeded("temporary output would exceed the storage hard stop")
        return super().write(buffer)


class MarketStore:
    def __init__(self, data_dir: Path | str, *, read_only: bool = False, initialize_catalog: bool = True):
        self.root = Path(data_dir)
        self.db_path = self.root / "quant.duckdb"
        self.read_only = read_only
        if read_only or not initialize_catalog:
            return
        (self.root / "ohlcv").mkdir(parents=True, exist_ok=True)
        with self._db() as con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS fetch_log (venue VARCHAR, symbol VARCHAR, "
                "timeframe VARCHAR, fetched_at TIMESTAMPTZ, status VARCHAR, new_rows BIGINT, "
                "rejected_rows BIGINT, total_rows BIGINT, message VARCHAR)"
            )

    def connect(self, *, read_only: bool = False) -> duckdb.DuckDBPyConnection:
        return self._db(read_only=read_only)

    def _db(self, read_only: bool = False) -> duckdb.DuckDBPyConnection:
        read_only = read_only or self.read_only
        if read_only and not self.db_path.exists():
            con = duckdb.connect(":memory:")
        else:
            con = duckdb.connect(str(self.db_path), read_only=read_only)
        con.execute("SET TimeZone='UTC'")
        return con

    def path(self, venue: str, symbol: str, tf: Timeframe) -> Path:
        series = Path(safe_name(venue)) / safe_name(symbol, trading_pair=True) / f"{tf.value}.parquet"
        path = self.root / "ohlcv" / series
        if path.resolve() != self.root.resolve() / "ohlcv" / series:
            raise ValueError(f"series path must stay within its storage directory: {path}")
        return path

    @staticmethod
    def _norm(df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["ts"] = pd.to_datetime(df["ts"], utc=True).astype(_US)
        df["ingested_at"] = pd.to_datetime(df["ingested_at"], utc=True).astype(_US)
        return df.sort_values("ts", kind="stable").reset_index(drop=True)

    @classmethod
    def _latest_versions(cls, df: pd.DataFrame) -> pd.DataFrame:
        # At equal ingestion times the later input wins (incoming rows follow stored rows).
        if not utc_timestamps(df["ts"]) or df["ts"].isna().any():
            raise ValueError("bar timestamps must be non-null and tz-aware UTC")
        normalized = cls._norm(df)
        return (
            normalized.assign(input_order=range(len(normalized)))
            .sort_values(["ts", "ingested_at", "input_order"], na_position="first")
            .drop(columns="input_order")
            .drop_duplicates("ts", keep="last")
            .reset_index(drop=True)
        )

    def _empty(self) -> pd.DataFrame:
        return pd.DataFrame({c: [] for c in STORED_COLUMNS}).astype({"ts": _US, "ingested_at": _US})

    def read(
        self,
        venue: str,
        symbol: str,
        tf: Timeframe,
        start: datetime | None = None,
        end: datetime | None = None,
        now: datetime | None = None,
        *,
        asset_class: AssetClass | None = None,
        relabel: bool = True,
        columns: list[str] | tuple[str, ...] | None = None,
        limit: int | None = None,
    ) -> pd.DataFrame:
        """Bars with start in [start, end). With relabel=False, preserve stored provenance."""
        selected = None if columns is None else list(columns)
        if selected is not None and (
            not selected or len(set(selected)) != len(selected) or not set(selected) <= set(STORED_COLUMNS)
        ):
            raise ValueError("columns must be unique stored column names")
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("limit must be a positive integer")
        query_columns = selected
        if relabel and selected is not None and "data_class" in selected:
            query_columns = list(dict.fromkeys([*selected, "ts"]))
        df = self._read(venue, symbol, tf, start, end, query_columns, limit)
        if relabel and "data_class" in df:
            ac = asset_class or (AssetClass.EQUITY if venue in {"yahoo", "alpaca"} else AssetClass.CRYPTO)
            valid = df["ts"].notna()
            if ac.is_us_session:
                valid &= df["ts"].dt.tz_convert(NY).dt.date >= NYSE_START
            now = now or datetime.now(UTC)
            ends = bar_end_times(df[valid], ac, tf)
            old = ends[ends < pd.Timestamp(now - timedelta(hours=24))].index
            df.loc[old, "data_class"] = DataClass.HISTORICAL.value
        return df if selected is None else df[selected]

    def _read(self, venue, symbol, tf, start=None, end=None, columns=None, limit=None) -> pd.DataFrame:
        p = self.path(venue, symbol, tf)
        if not p.exists():
            empty = self._empty()
            return empty if columns is None else empty[columns]
        projection = "*" if columns is None else ", ".join(f'"{c}"' for c in columns)
        sql, params = f"SELECT {projection} FROM read_parquet(?) WHERE true", [str(p)]
        if start is not None:
            sql, params = sql + " AND ts >= ?", [*params, start]
        if end is not None:
            sql, params = sql + " AND ts < ?", [*params, end]
        if limit is None:
            sql += " ORDER BY ts"
        else:
            sql += " ORDER BY ts DESC LIMIT ?"
            params.append(limit)
        with self._db(read_only=True) as con:
            df = con.execute(sql, params).df()
        for column in ("ts", "ingested_at"):
            if column in df:
                df[column] = pd.to_datetime(df[column], utc=True).astype(_US)
        return df if limit is None else df.iloc[::-1].reset_index(drop=True)

    def _write(self, venue, symbol, tf, df, *, temporary_limit=None) -> None:
        if self.read_only:
            raise ValueError("market store is read-only")
        p = self.path(venue, symbol, tf)
        p.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=p.parent, prefix=p.name + ".", suffix=".tmp", delete=False) as handle:
            tmp = Path(handle.name)
        try:
            if temporary_limit is None:
                df[STORED_COLUMNS].to_parquet(tmp, index=False, compression="zstd")
            else:
                with BoundedWriter(io.FileIO(tmp, "wb"), temporary_limit) as output:
                    df[STORED_COLUMNS].to_parquet(output, index=False, compression="zstd")
                    output.flush()
                    os.fsync(output.fileno())
            os.replace(tmp, p)
        finally:
            tmp.unlink(missing_ok=True)

    def upsert(
        self, venue: str, symbol: str, tf: Timeframe, new: pd.DataFrame, *, temporary_limit=None
    ) -> int:
        """Merge by `ts` (newest ingest wins). Returns the number of previously unseen bars."""
        if new.empty:
            return 0
        old = self._read(venue, symbol, tf)
        merged = pd.concat([old, self._norm(new)], ignore_index=True) if len(old) else new
        merged = self._latest_versions(merged)
        self._write(venue, symbol, tf, merged, temporary_limit=temporary_limit)
        return len(merged) - len(old)

    def series_summary(self, venue, symbol, tf):
        path = self.path(venue, symbol, tf)
        if not path.exists():
            return 0, None, None, 0
        with self._db(read_only=True) as db:
            rows, first, last = db.execute(
                "SELECT count(*), min(ts), max(ts) FROM read_parquet(?)", [str(path)]
            ).fetchone()
        return rows, first, last, path.stat().st_size

    def replace(self, venue: str, symbol: str, tf: Timeframe, df: pd.DataFrame) -> None:
        self._write(venue, symbol, tf, self._latest_versions(df))

    def log_fetch(self, venue, symbol, tf: Timeframe, when: datetime, status, new, rej, total, msg):
        with self._db() as con:
            con.execute(
                "INSERT INTO fetch_log VALUES (?,?,?,?,?,?,?,?,?)",
                [venue, symbol, tf.value, when, status, new, rej, total, msg[:500]],
            )

    def last_fetch(self, venue: str, symbol: str, tf: Timeframe) -> tuple[datetime, str] | None:
        with self._db(read_only=True) as con:
            row = con.execute(
                "SELECT fetched_at, status FROM fetch_log WHERE venue=? AND symbol=? "
                "AND timeframe=? ORDER BY fetched_at DESC LIMIT 1",
                [venue, symbol, tf.value],
            ).fetchone()
        return (row[0], row[1]) if row else None

    def series_actions(self, venue: str, symbol: str, tf: Timeframe) -> dict:
        with self._db(read_only=True) as con:
            exists = con.execute(
                "SELECT 1 FROM information_schema.tables WHERE table_name='series_actions'"
            ).fetchone()
            if exists is None:
                return {}
            row = con.execute(
                "SELECT actions FROM series_actions WHERE venue=? AND symbol=? AND timeframe=?",
                [venue, symbol, tf.value],
            ).fetchone()
        return json.loads(row[0]) if row else {}

    def remember_series_actions(self, venue: str, symbol: str, tf: Timeframe, actions: dict) -> None:
        with self._db() as con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS series_actions (venue VARCHAR, symbol VARCHAR, "
                "timeframe VARCHAR, actions VARCHAR, PRIMARY KEY (venue, symbol, timeframe))"
            )
            con.execute(
                "INSERT OR REPLACE INTO series_actions VALUES (?,?,?,?)",
                [venue, symbol, tf.value, json.dumps(actions)],
            )

    def sql(self, query: str, params: list | None = None) -> pd.DataFrame:
        """Ad-hoc read-only analytics, e.g. SELECT ... FROM read_parquet('data/ohlcv/**/*.parquet')."""
        with self._db(read_only=True) as con:
            statements = con.extract_statements(query)
            if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
                raise ValueError("sql() requires a single read-only SELECT statement")
            return con.execute(query, params or []).df()
