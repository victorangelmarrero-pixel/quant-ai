"""Crypto Breakout Lab: stored results, replays on request and the simulated live account. Nothing here can send a real order."""

from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
import threading
import time
from datetime import date
from functools import lru_cache
from typing import Literal

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from quant_ai.hyper import paper, study, video
from quant_ai.hyper.data import ALL, ROOT, load_panel, write_json
from quant_ai.hyper.engine import Config
from quant_ai.hyper.register import verdict
from quant_ai.hyper.rules import Costs, Limits
from quant_ai.hyper.signals import Features
from quant_ai.hyper.synthetic import KINDS, synthetic_panel
from quant_ai.lab.store import clean

router = APIRouter(prefix="/api/breakout")
STORED = ("base-development", "replay-a", "replay-b", "replay-chosen", "changes", "wide", "extras")
PAPER = ROOT / "paper"
# Off until Victor decides: the strategy lost the last year and Hyperliquid's site is restricted from here.
START_ALLOWED = False
_busy = threading.Lock()


def _need(name: str) -> dict:
    d = study.load(name)
    if d is None:
        raise HTTPException(409, "ese resultado todavía no existe")
    return d


@router.get("/overview")
def overview():
    a, b, v, p = _need("replay-a"), _need("replay-b"), _need("validation"), _need("pick")
    extras, w = _need("extras"), _need("wide")
    return clean({
        "verdict": verdict(p, v),
        "periods": [{"name": n, "from": x["period"][0], "to": x["period"][1], **x["summary"], "bitcoin": x["btc"][-1] / 10_000 - 1}
                    for n, x in (("2020 a 2024", _need("base-development")), ("2024 a 2025", v["base"]), ("Último año", b))],
        "video": {"reported": video.REPORTED, "rows": video.compare(a, b)},
        "certainty": extras["certainty"], "accounts": extras["accounts"],
        "tried": {"versions": p["configurations"] + len(study.changes()), "pbo": p["pbo"]["pbo"], "chosen": v["chosen"]["summary"],
                  "chosen_last_year": _need("replay-chosen")["summary"]},
        "removed_coins": {"base": w["base"], "symbols": w["symbols"], "removed": w["removed_before_the_end"]},
    })  # fmt: skip


@router.get("/result/{name}")
def result(name: str):
    if name == "validation":
        return _need("validation")["base"]
    if name not in STORED:
        raise HTTPException(404, "ese resultado no existe")
    return _need(name)


@router.get("/export/{name}")
def export(name: str):
    trades = result(name).get("trades")
    if trades is None:
        raise HTTPException(404, "ese resultado no tiene operaciones")
    return _csv(trades, name)


def _csv(trades, name):
    out = io.StringIO()
    if trades:
        w = csv.DictWriter(out, fieldnames=list(trades[0]))
        w.writeheader()
        w.writerows(trades)
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


# ---------------------------------------------------------------- replays on request
class Ask(BaseModel):
    mode: Literal["real", "inventado"] = "real"
    start: date = date(2025, 12, 24)
    end: date = date(2026, 12, 24)
    capital: float = Field(10_000, ge=100, le=1_000_000)
    funding: bool = True
    btc: Literal["A", "B", "C", "D", "none"] = "A"
    sides: Literal["both", "long", "short"] = "both"
    kind: Literal["tendencias", "sin rumbo", "caída"] = "tendencias"
    seed: int = Field(0, ge=0, le=9999)


@lru_cache(maxsize=1)
def _all_prices() -> Features:
    return Features(load_panel(ALL, end=study.REPLAY[1]))


@lru_cache(maxsize=1)
def _stored_market() -> dict:
    return paper.scanner(Features(load_panel(ALL)), Config())


@router.post("/replay")
def replay(q: Ask):
    """The fixed version over any dates. Each run is written down: a tried idea counts even when nobody likes it."""
    if q.mode == "real" and not (date(2020, 3, 1) <= q.start < q.end <= date(2026, 12, 24) and (q.end - q.start).days >= 14):
        raise HTTPException(422, "Escoge al menos dos semanas entre el 1 de marzo de 2020 y el 24 de diciembre de 2026.")
    if not _busy.acquire(timeout=20):
        raise HTTPException(409, "Ya hay otra prueba corriendo. Intenta de nuevo en unos segundos.")
    try:
        if q.mode == "real":
            f, period = _all_prices(), (str(q.start), str(q.end))
        else:
            f = Features(synthetic_panel(q.kind, q.seed))
            period = tuple(str(np.datetime64(int(f.p.time[i]), "ms").astype("datetime64[D]")) for i in (400, -1))
        cfg = Config(btc=q.btc, sides=q.sides)
        r, a, days, eq = study.evaluate(f, cfg, period, costs=Costs(funding=q.funding), limits=Limits(capital=q.capital))
        summary = study.brief(a, days, eq, q.capital)
        from quant_ai.hyper import analysis as an

        btc = an.buy_hold(f.p, r.start, r.end, ["BTC"], q.capital)
        out = {"ask": q.model_dump(mode="json"), "summary": summary, "days": [str(d) for d in days], "equity": eq.round(2), "btc": btc.round(2),
               "trades": a["trades"], "kills": len(r.kills), "reasons": dict(r.counts), "verified": a["verified"]}  # fmt: skip
        if q.mode == "real":
            study.OUT.mkdir(parents=True, exist_ok=True)
            with (study.OUT / "requested.jsonl").open("a") as log:
                log.write(json.dumps({"at": time.time(), **out["ask"], "net": summary["net"], "trades": summary["trades"]}) + "\n")
        return clean(out)
    finally:
        _busy.release()


@router.get("/kinds")
def kinds():
    return list(KINDS)


# ---------------------------------------------------------------- simulated live account
def _read(name):
    try:
        return json.loads((PAPER / name).read_text())
    except (OSError, ValueError):
        return None


@router.get("/account")
def account():
    """The simulated account when it exists. Before that, the market as of the last stored candle."""
    snap, scan = _read("snapshot.json"), _read("scanner.json")
    if scan is None:
        scan = _stored_market() | {"stored": True}
    age = time.time() - snap["as_of"] / 1000 if snap else None
    return clean({"started": snap is not None, "running": paper.running(PAPER), "paused": bool(paper.control(PAPER).get("paused")),
                  "age_seconds": age, "account": snap, "market": scan})  # fmt: skip


class Order(BaseModel):
    action: Literal["empezar", "pausar", "seguir", "detener"]


@router.post("/account")
def command(q: Order):
    """Only a person pressing the button gets here. Pausing never touches the protective stops."""
    PAPER.mkdir(parents=True, exist_ok=True)
    on = paper.running(PAPER)
    if q.action == "empezar":
        if not START_ALLOWED:
            raise HTTPException(409, "La prueba en vivo está desactivada por ahora.")
        if on:
            raise HTTPException(409, "La prueba ya está corriendo.")
        write_json(PAPER / "control.json", {})
        log = (PAPER / "run.log").open("a")
        subprocess.Popen([sys.executable, "-u", "-m", "quant_ai.hyper.paper", "run"], stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                         start_new_session=True)  # fmt: skip
        return {"ok": True}
    if not on:
        raise HTTPException(409, "La prueba no está corriendo.")
    write_json(PAPER / "control.json", {"pausar": {"paused": True}, "seguir": {}, "detener": {"stop": True}}[q.action])
    return {"ok": True}
