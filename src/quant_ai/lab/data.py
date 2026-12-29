"""One-minute bars: import, validation, session matrix, contract rolls and dataset storage.

A dataset is a matrix of sessions by minutes in integer ticks. A minute with no trades keeps the last price and is
counted; a session with missing bars where the rules need them is excluded and the reason is stored.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.data.calendar import NY, is_early_close, is_session

MINUTES = 390
RESERVED_FROM = date(2026, 11, 28)  # project-wide reserved period: never imported without an explicit release
ALIASES = {
    "ts": ("ts", "t", "timestamp", "ts_event", "datetime", "date", "time"),
    "open": ("open", "o"),
    "high": ("high", "h"),
    "low": ("low", "l"),
    "close": ("close", "c"),
    "volume": ("volume", "v", "vol"),
    "contract": ("instrument_id", "contract", "raw_symbol"),
    "symbol": ("symbol",),
}


class DataError(ValueError):
    pass


@dataclass(frozen=True)
class Sessions:
    """`o,h,l,c` are int32 ticks with shape (sessions, 390). `close_min` is 210 on early-close days."""

    dates: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray  # noqa: E741
    c: np.ndarray
    v: np.ndarray
    close_min: np.ndarray
    tick: float

    def __len__(self):
        return len(self.dates)

    def take(self, index) -> Sessions:
        """An independent copy. The result keeps no reference to the sessions that were left out."""
        arrays = {
            k: np.array(getattr(self, k)[index]) for k in ("dates", "o", "h", "l", "c", "v", "close_min")
        }
        return replace(self, **arrays)

    def between(self, start=None, end=None) -> Sessions:
        """Sessions with start <= date <= end."""
        keep = np.ones(len(self), bool)
        if start is not None:
            keep &= self.dates >= np.datetime64(start)
        if end is not None:
            keep &= self.dates <= np.datetime64(end)
        return self.take(keep)

    def fingerprint(self) -> str:
        digest = hashlib.sha256(repr((self.tick, self.o.shape)).encode())
        for a in (self.dates, self.o, self.h, self.l, self.c, self.close_min):
            digest.update(np.ascontiguousarray(a).tobytes())
        return digest.hexdigest()[:24]


def read_bars(paths, *, tz: str | None = None) -> pd.DataFrame:
    """Read CSV (optionally .zst or .gz) or Parquet. Naive timestamps need `tz`. A bar is labelled by its start."""
    paths = [Path(p) for p in ([paths] if isinstance(paths, (str, Path)) else paths)]
    frames = []
    for path in paths:
        if path.suffix == ".parquet":
            import pyarrow.parquet as pq

            frame = pq.read_table(path).to_pandas(ignore_metadata=True, integer_object_nulls=True)
        else:
            import pyarrow as pa
            import pyarrow.csv as csv

            packed = {".zst": "zstd", ".gz": "gzip"}.get(path.suffix)
            with pa.input_stream(str(path), compression=packed) as stream:
                frame = csv.read_csv(stream).to_pandas()
        lower = {str(c).lower(): c for c in frame.columns}
        chosen = {}
        for target, names in ALIASES.items():
            found = next((lower[n] for n in names if n in lower), None)
            if found is not None:
                chosen[found] = target
        missing = {"ts", "open", "high", "low", "close"} - set(chosen.values())
        if missing:
            raise DataError(f"{path.name}: faltan las columnas {sorted(missing)}")
        frames.append(frame[list(chosen)].rename(columns=chosen))
    if not frames:
        raise DataError("no hay archivos")
    df = pd.concat(frames, ignore_index=True)
    if "symbol" in df:
        df = df[~df["symbol"].astype(str).str.contains("-", regex=False)].reset_index(
            drop=True
        )  # calendar spreads
        if "contract" not in df:
            df["contract"] = df["symbol"]
        df = df.drop(columns="symbol")
    ts = df["ts"]
    if pd.api.types.is_numeric_dtype(ts):
        ts = pd.to_datetime(ts, unit="ns", utc=True)
    else:
        ts = pd.to_datetime(ts, format="ISO8601") if not pd.api.types.is_datetime64_any_dtype(ts) else ts
        if ts.dt.tz is None:
            if tz is None:
                raise DataError("las fechas no dicen su zona horaria: indica --tz")
            ts = ts.dt.tz_localize(tz, ambiguous="raise", nonexistent="raise")
        ts = ts.dt.tz_convert("UTC")
    df["ts"] = ts.astype("datetime64[us, UTC]")
    if "volume" not in df:
        df["volume"] = np.nan
    return df


def front_by_day(df: pd.DataFrame) -> dict[date, object]:
    """Roll rule fixed in advance: trade the contract with the most volume on the previous day; never go back."""
    day = df["ts"].dt.tz_convert(NY).dt.date
    volume = df.groupby([day, "contract"])["volume"].sum().unstack(fill_value=0)
    first_seen = {c: i for i, c in enumerate(df.groupby("contract")["ts"].max().sort_values().index)}
    held, choice = None, {}
    for previous, today in zip([None, *volume.index[:-1]], volume.index, strict=True):
        best = volume.loc[today if previous is None else previous].idxmax()
        if held is None or first_seen[best] > first_seen[held]:
            held = best
        choice[today] = held
    return choice


def pick_front_contract(df: pd.DataFrame) -> pd.DataFrame:
    if "contract" not in df or df["contract"].nunique() < 2:
        return df
    if not df.duplicated("ts").any():
        return df  # already one contract at a time (for example a continuous series)
    day = df["ts"].dt.tz_convert(NY).dt.date
    return df[df["contract"].to_numpy() == day.map(front_by_day(df)).to_numpy()].reset_index(drop=True)


def build_sessions(
    df: pd.DataFrame,
    tick: float,
    *,
    range_minutes: int = 100,
    max_missing: int = 60,
    allow_reserved: bool = False,
) -> tuple[Sessions, dict]:
    """Validate the bars and lay them out as sessions. Returns the sessions and a full quality report."""
    issues = {"filas": int(len(df)), "filas_reservadas_descartadas": 0}
    local = df["ts"].dt.tz_convert(NY)
    if not allow_reserved:
        reserved = (local.dt.date >= RESERVED_FROM).to_numpy()
        issues["filas_reservadas_descartadas"] = int(reserved.sum())
        df, local = df[~reserved], local[~reserved]
    if df.empty:
        raise DataError("no quedan velas utilizables")
    df = pick_front_contract(df.reset_index(drop=True))
    local = df["ts"].dt.tz_convert(NY)
    minute = (local.dt.hour * 60 + local.dt.minute - 570).to_numpy()
    if (local.dt.second != 0).any():
        raise DataError("las velas no empiezan en minutos exactos")
    regular = (minute >= 0) & (minute < MINUTES)
    df, minute = df[regular], minute[regular]
    days = local[regular].dt.date.to_numpy()
    duplicate = df.duplicated("ts", keep="first").to_numpy()
    issues["velas_duplicadas"] = int(duplicate.sum())
    df, minute, days = df[~duplicate], minute[~duplicate], days[~duplicate]
    price = df[["open", "high", "low", "close"]].to_numpy(float)
    with np.errstate(invalid="ignore"):
        bad = (
            ~np.isfinite(price).all(1)
            | (price <= 0).any(1)
            | (price[:, 1] < price.max(1) - 1e-9)
            | (price[:, 2] > price.min(1) + 1e-9)
        )
    issues["velas_invalidas"] = int(bad.sum())
    df, minute, days, price = df[~bad], minute[~bad], days[~bad], price[~bad]
    off_tick = np.abs(price / tick - np.rint(price / tick)) > 1e-4
    issues["precios_redondeados_al_tick"] = int(off_tick.any(1).sum())

    unique = np.unique(days)
    calendar = [d for d in _days(unique[0], unique[-1]) if is_session(d)]
    row = {d: i for i, d in enumerate(calendar)}
    issues["dias_fuera_del_calendario"] = [str(d) for d in unique if d not in row]
    known = np.array([d in row for d in days])
    rows = np.array([row[d] for d in days[known]])
    minute, price = minute[known], price[known]
    n = len(calendar)
    cube = np.zeros((4, n, MINUTES), np.int32)
    present = np.zeros((n, MINUTES), bool)
    for k in range(4):
        cube[k, rows, minute] = np.rint(price[:, k] / tick).astype(np.int32)
    present[rows, minute] = True
    volume = np.zeros((n, MINUTES), np.float32)
    volume[rows, minute] = np.nan_to_num(df["volume"].to_numpy(float)[known])
    contracts = None
    if "contract" in df:
        contracts = pd.Series(df["contract"].to_numpy()[known]).groupby(rows).nunique()
    closes = np.array([210 if is_early_close(d) else MINUTES for d in calendar], np.int32)

    excluded, keep, quiet = [], np.zeros(n, bool), 0
    for i, day in enumerate(calendar):
        close = closes[i]
        gaps = ~present[i, :close]
        reason = None
        if gaps.all():
            reason = "sin datos"
        elif gaps[:range_minutes].any():
            reason = f"rango inicial incompleto: faltan {int(gaps[:range_minutes].sum())} minutos"
        elif gaps.sum() > max_missing:
            reason = f"faltan {int(gaps.sum())} minutos"
        elif contracts is not None and contracts.get(i, 1) > 1:
            reason = "cambia de contrato durante la sesión"
        if reason:
            excluded.append({"fecha": str(day), "motivo": reason})
            continue
        keep[i] = True
        quiet += int(gaps.sum())
        # A minute without trades holds the last traded price. That uses only the past.
        last = np.maximum.accumulate(np.where(present[i], np.arange(MINUTES), 0))
        held = cube[3, i, last]
        for k in range(4):
            cube[k, i] = np.where(present[i], cube[k, i], held)
        for k in range(4):
            cube[k, i, close:] = cube[3, i, close - 1]
        volume[i, close:] = 0
    s = Sessions(
        np.array(calendar, "datetime64[D]")[keep],
        *(cube[k][keep] for k in range(4)),
        volume[keep],
        closes[keep],
        tick,
    )
    if not len(s):
        raise DataError("ninguna sesión pasó la validación")
    move = np.abs(np.diff(np.log(np.maximum(s.c, 1)), axis=1))
    jump = move > np.maximum(0.02, 25 * np.median(move[move > 0]) if (move > 0).any() else 0.02)
    flat = (s.h == s.l) & (np.arange(MINUTES)[None] < s.close_min[:, None])
    issues |= {
        "sesiones_calendario": n,
        "sesiones_validas": int(keep.sum()),
        "sesiones_excluidas": excluded,
        "minutos_sin_operaciones": quiet,
        "dias_cortos": int((s.close_min < MINUTES).sum()),
        "saltos_anormales": [
            {"fecha": str(s.dates[i]), "minuto": int(m), "cambio": round(float(move[i, m]), 4)}
            for i, m in np.argwhere(jump)[:50]
        ],
        "sesiones_con_precio_congelado_15min": int(sum(_longest_run(f) >= 15 for f in flat)),
        "desde": str(s.dates[0]),
        "hasta": str(s.dates[-1]),
    }
    return s, issues


def _days(start: date, end: date):
    while start <= end:
        yield start
        start += timedelta(days=1)


def _longest_run(mask) -> int:
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False].astype(np.int8)))
    return int((edges[1::2] - edges[::2]).max()) if len(edges) else 0


# ---------------------------------------------------------------- storage
def lab_root(data_dir: Path | None = None) -> Path:
    if data_dir is None:
        from quant_ai.dashboard.sources import data_dir as default

        data_dir = default()
    return Path(data_dir) / "lab"


def save_dataset(root: Path, name: str, sessions: Sessions, report: dict, source: str, symbol: str) -> dict:
    if not name.replace("-", "").replace("_", "").isalnum():
        raise DataError("el nombre del conjunto solo puede tener letras, números y guiones")
    folder = root / "datasets" / name
    folder.mkdir(parents=True, exist_ok=True)
    meta = {
        "name": name, "symbol": symbol, "source": source, "tick": sessions.tick, "synthetic": False,
        "fingerprint": sessions.fingerprint(), "sessions": len(sessions), "start": str(sessions.dates[0]),
        "end": str(sessions.dates[-1]), "report": report,
    }  # fmt: skip
    old = folder / "meta.json"
    if old.exists() and json.loads(old.read_text())["fingerprint"] != meta["fingerprint"]:
        raise DataError(f"ya existe otro conjunto con el nombre {name}: usa un nombre nuevo")
    tmp = folder / "sessions.tmp.npz"
    np.savez_compressed(
        tmp,
        **{k: getattr(sessions, k) for k in ("dates", "o", "h", "l", "c", "v", "close_min")},
        tick=sessions.tick,
    )
    tmp.replace(folder / "sessions.npz")
    old.write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    return meta


def dataset_meta(root: Path, name: str) -> dict:
    path = root / "datasets" / name / "meta.json"
    if not path.exists():
        raise DataError(f"no existe el conjunto de datos {name}")
    return json.loads(path.read_text())


def list_datasets(root: Path) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((root / "datasets").glob("*/meta.json"))]


def load_dataset(root: Path, name: str) -> Sessions:
    """Every session, holdout included. Experiments must go through `vault.development` instead."""
    meta = dataset_meta(root, name)
    with np.load(root / "datasets" / name / "sessions.npz", allow_pickle=False) as z:
        s = Sessions(*(z[k] for k in ("dates", "o", "h", "l", "c", "v", "close_min")), float(z["tick"]))
    if s.fingerprint() != meta["fingerprint"]:
        raise DataError(f"los datos de {name} cambiaron desde que se importaron")
    return s


def synthetic_sessions(n=300, seed=0, *, tick=0.25, start="2020-01-02", price=16000.0, drift=0.0) -> Sessions:
    """Random walk for tests and demonstrations. Never a performance result."""
    rng = np.random.default_rng(seed)
    days, day = [], date.fromisoformat(start)
    while len(days) < n:
        if is_session(day) and not is_early_close(day):
            days.append(day)
        day += timedelta(days=1)
    steps = (
        rng.normal(drift, 0.00035, (n, MINUTES, 6))
        * (1 + 1.5 * np.exp(-np.arange(MINUTES) / 40))[None, :, None]
    )
    gaps = rng.normal(0, 0.004, n)
    path = np.log(price) + np.cumsum(steps.reshape(n, -1), axis=1)
    path += np.r_[0, np.cumsum(path[:-1, -1] - np.log(price) + gaps[1:])][:, None] * 1.0
    ticks = np.maximum(np.rint(np.exp(path).reshape(n, MINUTES, 6) / tick), 1).astype(np.int32)
    o = np.concatenate([ticks[:, :1, 0], ticks[:, :-1, -1]], axis=1)
    return Sessions(
        np.array(days, "datetime64[D]"), o, np.maximum(ticks.max(2), o), np.minimum(ticks.min(2), o), ticks[:, :, -1],
        np.ones((n, MINUTES), np.float32), np.full(n, MINUTES, np.int32), tick,
    )  # fmt: skip
