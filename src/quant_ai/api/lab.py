"""Strategy Lab API: read stored results, queue and control experiments. No endpoint can reach a broker."""

from __future__ import annotations

import json
import sqlite3
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from quant_ai.lab import accounts, auction, ifvg, robustness, runner, service, vault
from quant_ai.lab.daily import FAMILIES
from quant_ai.lab.data import DataError, lab_root, list_datasets
from quant_ai.lab.families import OrbFamily
from quant_ai.lab.metrics import FORMULAS
from quant_ai.lab.orb import SPACE
from quant_ai.lab.presets import PRESETS
from quant_ai.lab.score import HOW, WEIGHTS
from quant_ai.lab.store import Store, clean

router = APIRouter(prefix="/api/lab")
AGGREGATES = {"mejor": "max", "mediana": "median", "promedio": "mean"}


def root() -> Path:
    return lab_root()


def _store() -> Store:
    return Store(root())


def _row(eid: str) -> dict:
    try:
        return _store().get(eid)
    except KeyError:
        raise HTTPException(404, "ese experimento no existe") from None


def _brief(row: dict) -> dict:
    s = row["spec"]
    keep = ("id", "name", "kind", "parent", "version", "dataset", "status", "run_state", "stage", "progress", "control",
            "reasons", "possible", "attempted", "completed", "candidate", "score", "seconds", "peak_mb", "created",
            "finished", "error", "seed", "code_version", "fingerprint")  # fmt: skip
    return {k: row[k] for k in keep} | {"title": s.get("title"), "only": s.get("only"), "family": s.get("family"), "side": s.get("side")}


@router.get("/overview")
def overview():
    store = _store()
    spaces = {n: {"parameters": x.to_dict(), "possible": x.size, "valid": x.size}
              for n, x in (("ORB", SPACE), ("IFVG", ifvg.SPACE), ("SUBASTA", auction.SPACE))}  # fmt: skip
    for name, (_, space) in FAMILIES.items():
        spaces[name] = {
            "parameters": space.to_dict(),
            "possible": space.size,
            "valid": len(space.valid_indices()),
        }
    return clean({
        "datasets": list_datasets(root()), "experiments": [_brief(r) for r in store.list()], "totals": store.totals(),
        "running": runner.is_running(root()), "holdout_log": store.holdout_log(), "spaces": spaces, "formulas": FORMULAS,
        "presets": {k: v["title"] for k, v in PRESETS.items()}, "score": {"weights": WEIGHTS, "how": HOW},
        "account_modes": accounts.MODES,
    })  # fmt: skip


@router.get("/experiments/{eid}")
def experiment(eid: str):
    row, store = _row(eid), _store()
    names = [n for n in service.RESULTS if (store.folder(eid) / f"{n}.json").exists()]
    return clean(_brief(row) | {"spec": row["spec"], "events": store.events(eid), "results": names})


@router.get("/experiments/{eid}/result/{name}")
def result(eid: str, name: str):
    _row(eid)
    if name not in service.RESULTS:
        raise HTTPException(404, "ese resultado no existe")
    return _store().load(eid, name)


@lru_cache(maxsize=2)
def _read(path: str, changed: int) -> pd.DataFrame:
    return pd.read_parquet(path)


def _table(eid: str) -> pd.DataFrame:
    path = _store().folder(eid) / "configs.parquet"
    if not path.exists():
        raise HTTPException(409, "las configuraciones aparecen cuando termina la búsqueda")
    return _read(str(path), path.stat().st_mtime_ns)


def _filtered(t: pd.DataFrame, filters: str | None) -> pd.DataFrame:
    try:
        chosen = json.loads(filters) if filters else {}
    except ValueError:
        raise HTTPException(422, "filtro inválido") from None
    if not isinstance(chosen, dict):
        raise HTTPException(422, "filtro inválido")
    for name, value in chosen.items():
        if name not in t:
            raise HTTPException(422, f"parámetro desconocido: {name}")
        t = t[t[name].astype(str) == str(value)]
    return t


@router.get("/experiments/{eid}/surface")
def surface(
    eid: str, x: str, y: str, metric: str = "sharpe", aggregate: str = "mejor", filters: str | None = None
):
    """One metric over two parameters. Each cell also returns the number of the configuration it stands for."""
    t = _filtered(_table(eid), filters)
    if x == y or any(n not in t for n in (x, y, metric)) or not pd.api.types.is_numeric_dtype(t[metric]):
        raise HTTPException(422, "parámetros o métrica inválidos")
    if aggregate not in AGGREGATES:
        raise HTTPException(422, "agregación inválida")
    t = t.dropna(subset=[x, y, metric])
    if t.empty:
        raise HTTPException(422, "ninguna configuración cumple el filtro")
    group = t.groupby([x, y], sort=True)[metric]
    z = group.agg(AGGREGATES[aggregate]).unstack(x)
    best = t.loc[(t[metric] if metric != "max_drawdown" else -t[metric]).idxmax()]
    # The cell's own best configuration, so a click always opens a real strategy.
    ids = (
        t.loc[group.idxmax() if metric != "max_drawdown" else group.idxmin()]
        .set_index([y, x])["config"]
        .unstack(x)
    )
    return clean({
        "x": z.columns.tolist(), "y": z.index.tolist(), "z": z.to_numpy(float), "config": ids.to_numpy(float),
        "count": len(t), "per_cell": len(t) / max(z.size, 1), "aggregate": aggregate,
        "best": {"x": best[x], "y": best[y], "z": best[metric], "config": best["config"]},
    })  # fmt: skip


@router.get("/experiments/{eid}/configs")
def configs(eid: str, sort: str = "sharpe", ascending: bool = False, limit: int = Query(50, ge=1, le=500),
            offset: int = Query(0, ge=0), min_trades: int = 0, filters: str | None = None):  # fmt: skip
    t = _filtered(_table(eid), filters)
    if sort not in t:
        raise HTTPException(422, "orden inválido")
    t = t[t["trades"] >= min_trades].sort_values([sort, "config"], ascending=[ascending, True])
    page = t.iloc[offset : offset + limit]
    return clean({"total": len(t), "columns": list(t.columns), "rows": page.to_dict("records")})


@lru_cache(maxsize=2)
def _families(eid: str):
    store = _store()
    spec = store.get(eid)["spec"]
    dev = vault.development(store.root, spec)
    later = vault.validation(store.root, spec, store, eid) if store.load(eid, "candidate") else None
    return dev, later


@router.get("/experiments/{eid}/config/{i}")
def config(eid: str, i: int):
    """Any single configuration, simulated again on request: curves, metrics and its trades. Never the holdout."""
    _row(eid)
    dev, later = _families(eid)
    if not 0 <= i < dev.size:
        raise HTTPException(404, "esa configuración no existe")
    out = {"index": i, "config": dev.config(i), "identity": dev.identity(i), "periods": {}}
    for name, f in (("development", dev), ("validation", later)):
        if f is not None:
            trades = f.ledger(i)
            keep = ("date", "exit_date", "symbol", "side", "entry_time", "exit_time", "entry", "exit", "stop", "target",
                    "quantity", "gross", "cost", "net", "reason", "ambiguous")  # fmt: skip
            out["periods"][name] = robustness.equity(f, i) | {
                "trades": [{k: t[k] for k in keep if k in t} for t in trades]
            }
    return clean(out)


@router.get("/experiments/{eid}/export/{kind}")
def export(eid: str, kind: str):
    _row(eid)
    if kind not in ("csv", "json", "parquet"):
        raise HTTPException(422, "formato inválido")
    if kind != "json":
        _table(eid)
    with NamedTemporaryFile(suffix=f".{kind}", delete=False) as tmp:
        path = Path(tmp.name)
    service.export(root(), eid, kind, path)
    return FileResponse(
        path, filename=f"{eid}.{kind}", background=BackgroundTask(path.unlink, missing_ok=True)
    )


@router.get("/report")
def report():
    return {"text": service.report(root())}


class Queue(BaseModel):
    preset: str | None = None
    spec: dict | None = None
    parent: str | None = None


@router.post("/queue")
def queue(body: Queue):
    spec = PRESETS.get(body.preset) if body.preset else body.spec
    if spec is None:
        raise HTTPException(422, "indica un experimento")
    try:
        eid = service.queue(root(), spec, body.parent)
    except (ValueError, KeyError, DataError, TypeError) as error:
        raise HTTPException(422, str(error)) from None
    runner.start(root())
    return {"id": eid}


@router.post("/experiments/{eid}/{action}")
def act(eid: str, action: str):
    _row(eid)
    if action not in service.ACTIONS:
        raise HTTPException(404, "acción desconocida")
    try:
        out = service.act(root(), eid, action)
    except (ValueError, sqlite3.Error) as error:
        raise HTTPException(409, str(error)) from None
    if action in ("resume", "rerun"):
        runner.start(root())
    return {"id": out}


class AccountRequest(BaseModel):
    config: int = Field(ge=0)
    rules: dict = {}


@router.post("/experiments/{eid}/accounts/simulate")
def simulate_accounts(eid: str, body: AccountRequest):
    """Try other account rules on development and validation. Exploratory: it changes no verdict."""
    _row(eid)
    dev, later = _families(eid)
    if not isinstance(dev, OrbFamily) or later is None:
        raise HTTPException(422, "la cuenta simulada necesita un experimento de un minuto ya elegido")
    if body.config >= dev.size:
        raise HTTPException(404, "esa configuración no existe")
    try:
        rules = accounts.Rules(**body.rules)
    except (TypeError, ValueError) as error:
        raise HTTPException(422, str(error)) from None
    split, path = len(dev.dates), {}
    for shift, f in ((0, dev), (split, later)):
        path |= {k + shift: v for k, v in accounts.excursions(f.s, f.inst, f.ledger(body.config)).items()}
    dates = np.r_[dev.dates, later.dates]
    return clean(
        accounts.simulate(path, dates, rules, {"desarrollo": (0, split), "no visto": (split, len(dates))})
    )
