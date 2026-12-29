"""The only door to prices. Search code gets development data; the holdout needs a frozen candidate and leaves a trace."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from quant_ai.lab import daily
from quant_ai.lab.auction import FailedAuctionFamily
from quant_ai.lab.data import dataset_meta, load_dataset
from quant_ai.lab.families import DailyFamilies, OrbFamily
from quant_ai.lab.ifvg import IfvgFamily, load_days
from quant_ai.lab.specs import instrument_from_dict
from quant_ai.lab.splits import boundaries
from quant_ai.lab.store import Store


class HoldoutLocked(PermissionError):
    pass


def _family(root: Path, spec: dict):
    kind = dataset_meta(root, spec["dataset"]).get("kind")
    if kind == "daily":
        return DailyFamilies(daily.load_panel(root, spec["dataset"]), only=spec.get("only"))
    if kind == "24h":
        inst = instrument_from_dict(spec["instrument"])
        family = FailedAuctionFamily if spec.get("family") == "subasta" else IfvgFamily
        return family(load_days(root, spec["dataset"]), inst, spec.get("side") or "largo")
    return OrbFamily(load_dataset(root, spec["dataset"]), instrument_from_dict(spec["instrument"]))


def edges(root: Path, spec: dict, dates=None) -> dict:
    """Index ranges of each period: development, validation (or comparison) and holdout (None in a reproduction)."""
    dates = _family(root, spec).dates if dates is None else dates
    split = spec["split"]
    if "fractions" in split:
        a, b = boundaries(len(dates), split["fractions"])
        return {"development": (0, a), "validation": (a, b), "holdout": (b, len(dates))}
    at = lambda day, side: int(np.searchsorted(dates, np.datetime64(day), side))  # noqa: E731
    first, last = split["development"]
    start, end = split["comparison"]
    out = {"development": (at(first, "left"), at(last, "right")), "validation": (at(start, "left"), at(end, "right")),
           "holdout": None}  # fmt: skip
    if not 0 <= out["development"][0] < out["development"][1] <= out["validation"][0] < out["validation"][1]:
        raise ValueError("los períodos están vacíos o se superponen")
    return out


def development(root: Path, spec: dict):
    """Independent copy that ends with development. Validation and holdout prices are not in the object."""
    whole = _family(root, spec)
    return whole.window(*edges(root, spec, whole.dates)["development"])


def validation(root: Path, spec: dict, store: Store, eid: str):
    """Only after the candidate is frozen on disk."""
    if store.load(eid, "candidate") is None:
        raise HoldoutLocked("primero hay que congelar un candidato")
    whole = _family(root, spec)
    return whole.window(*edges(root, spec, whole.dates)["validation"])


def holdout(root: Path, spec: dict, store: Store, eid: str):
    """Opens once per experiment, only when every earlier criterion passed. The access is logged before the release."""
    frozen, verdict = store.load(eid, "candidate"), store.load(eid, "criteria")
    if frozen is None or verdict is None or not verdict.get("all_passed"):
        raise HoldoutLocked(
            "la reserva sigue cerrada: falta un candidato congelado que pase todos los criterios"
        )
    if any(r["experiment"] == eid for r in store.holdout_log()):
        raise HoldoutLocked("esta reserva ya se abrió una vez para este experimento")
    whole = _family(root, spec)
    where = edges(root, spec, whole.dates)["holdout"]
    if where is None:
        raise HoldoutLocked("una reproducción histórica no tiene reserva")
    start, end = str(whole.dates[where[0]]), str(whole.dates[where[1] - 1])
    before = [
        r["experiment"] for r in store.holdout_log() if r["dataset"] == spec["dataset"] and r["end"] >= start
    ]
    seen = spec.get("holdout_seen", "") or ("; ".join(before) if before else "no consta")
    store.log_holdout(
        eid, spec["dataset"], start, end, frozen["config"], "evaluación única del candidato", seen
    )
    return whole.window(*where)


def freeze(store: Store, eid: str, candidate: dict) -> dict:
    """Write once. A second, different candidate for the same experiment is an error."""
    old = store.load(eid, "candidate")
    if old is not None:
        if json.dumps(old["config"], sort_keys=True) != json.dumps(candidate["config"], sort_keys=True):
            raise HoldoutLocked("el candidato ya estaba congelado y no se puede cambiar")
        return old
    store.save(eid, "candidate", candidate)
    return candidate


def history(root: Path, spec: dict, store: Store, eid: str):
    """Development plus validation in one window, to give indicators their past. Same condition as `validation`."""
    if store.load(eid, "candidate") is None:
        raise HoldoutLocked("primero hay que congelar un candidato")
    whole = _family(root, spec)
    where = edges(root, spec, whole.dates)
    return whole.window(where["development"][0], where["validation"][1])
