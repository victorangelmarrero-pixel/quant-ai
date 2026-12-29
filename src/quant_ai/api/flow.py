"""Order-flow API: real sample days, their detectors, and the IFVG scanner. Reads only; nothing can reach a broker."""

from __future__ import annotations

from dataclasses import asdict
from functools import lru_cache

import numpy as np
from fastapi import APIRouter, HTTPException, Query

from quant_ai.lab import studies, vault
from quant_ai.lab.auction import REFERENCE as AUCTION_REFERENCE
from quant_ai.lab.confluence import FEATURES, FILTERS
from quant_ai.lab.data import lab_root
from quant_ai.lab.flow import bars, depth, detect, features, manage, mbo, profile, strategies
from quant_ai.lab.ifvg import OPEN, REFERENCE, clock
from quant_ai.lab.presets import IFVG
from quant_ai.lab.store import Store, clean

router = APIRouter(prefix="/api/lab/flow")
TIERS = [
    {"tier": 1, "name": "Velas de 1 minuto", "gives": "barridos, FVG e IFVG, niveles de sesión, estructura"},
    {
        "tier": 2,
        "name": "Operaciones con lado agresor",
        "gives": "footprint, delta, CVD, perfil real, operaciones grandes, absorción",
    },
    {
        "tier": 3,
        "name": "Libro completo (cada orden)",
        "gives": "mapa de liquidez, retiros, reposición, resistencia por lado",
    },
]


def _raw(name: str) -> dict:
    try:
        return _load(name)
    except KeyError:
        raise HTTPException(404, "no hay datos reales de ese día") from None


@lru_cache(maxsize=3)
def _load(name: str) -> dict:
    return mbo.load_day(lab_root(), name)


@lru_cache(maxsize=6)
def _day(name: str, seconds: int) -> strategies.Day:
    names = [d["name"] for d in mbo.list_days(lab_root())]
    k = names.index(name)
    return strategies.Day(_load(name), seconds, strategies.previous_value(_load(names[k - 1]) if k else None))


@lru_cache(maxsize=8)
def _bars(name: str, kind: str, size: int) -> bars.Bars:
    raw = _load(name)
    return bars.build(
        raw["trades"], raw["start"], kind, size, raw["report"]["tick"], until=raw["start"] + 390 * 60 * 10**9
    )


@lru_cache(maxsize=2)
def _family(side: str):
    """Development and validation days of the registered IFVG experiment. The holdout is never read here."""
    root = lab_root()
    store, spec = Store(root), IFVG[side]
    done = [r for r in store.list() if r["name"] == spec["name"] and r["run_state"] == "done"]
    if not done:
        raise LookupError(side)
    return vault.history(root, spec, store, done[0]["id"])


def _need(side: str):
    if side not in IFVG:
        raise HTTPException(422, "la dirección debe ser largo o corto")
    try:
        return _family(side)
    except LookupError:
        raise HTTPException(404, "primero hay que correr el experimento IFVG") from None


@router.get("/overview")
def overview():
    root = lab_root()
    days = [{k: v for k, v in d.items() if k != "symbols"} for d in mbo.list_days(root)]
    return clean({
        "days": days, "tiers": TIERS, "strategies": strategies.catalog(len(days)), "bar_kinds": bars.KINDS, "shapes": profile.SHAPES,
        "behaviour": depth.BEHAVIOUR, "management": manage.RULES, "thresholds": asdict(detect.Thresholds()),
        "features": [{"name": n, "tier": t, "definition": d} for n, (t, d) in features.DEFINITIONS.items()]
        + [{"name": n, "tier": 1, "definition": d} for n, (_, d) in FEATURES.items()],
        "filters": FILTERS, "studies": {s: studies.load(root, f"confluencia-{s}") for s in ("largo", "corto")},
        "profile_error": studies.load(root, "perfil-estimado"), "references": {"ifvg": REFERENCE, "subasta": AUCTION_REFERENCE},
    })  # fmt: skip


@router.get("/day/{name}")
def day(name: str, kind: str = "tiempo", size: int = Query(60, ge=5, le=100_000)):
    raw = _raw(name)
    if kind not in bars.KINDS:
        raise HTTPException(422, "tipo de barra desconocido")
    b = _bars(name, kind, size)
    if not 5 <= len(b) <= 5_000:
        raise HTTPException(422, "ese tamaño da muy pocas o demasiadas barras")
    base = _day(name, 60)
    start, tick = raw["start"], b.tick
    second = lambda x: ((np.asarray(x) - start) / 1e9).round(1)  # noqa: E731
    events = detect.scan(b, base.value)
    after = detect.outcomes(b, events)
    d, v, e = bars.delta_table(b), profile.developing(b), detect.effort_result(b)
    whole = profile.from_bars(b, step=4)
    return clean({
        "name": name, "report": raw["report"], "tick": tick, "bars": {
            "start": second(b.start), "end": second(b.end), "o": b.o * tick, "h": b.h * tick, "l": b.l * tick, "c": b.c * tick,
            "volume": b.volume, "buy": b.buy, "sell": b.sell, "trades": b.trades, **{k: d[k] for k in d},
            **{k: v[k] * tick for k in v}, "effort": e["class"], "intensity": e["intensity"], "relative_volume": e["relative_volume"],
        },
        "events": [{**asdict(x), "low": x.low * tick, "high": x.high * tick, "second": float(second(b.end[x.known])),
                    "since_second": float(second(b.start[x.since])), "after": o} for x, o in zip(events, after, strict=True)],
        "precision": detect.precision(b, events), "auction": detect_state(b, base.value),
        "large": [{"second": float(r.second), "side": int(r.side), "size": int(r.size_), "price": r.price * tick, "levels": int(r.levels)}
                  for r in base.large.rename(columns={"size": "size_"}).itertuples()],
        "previous_value": None if base.value is None else {k: x * tick for k, x in base.value.items()},
        "profile": {"price": whole.prices * tick, "volume": whole.volume, **_priced(whole.describe(), tick)},
        "signals": [{**s, "low": s["low"] * tick, "high": s["high"] * tick} for s in base.signals()],
    })  # fmt: skip


def detect_state(b, value):
    return None if value is None else profile.auction_state(b, (value["val"], value["vah"]))


def _priced(d: dict, tick: float) -> dict:
    out = {k: d[k] * tick for k in ("poc", "val", "vah", "vwap", "low", "high")}
    out |= {k: d[k] for k in ("shape", "poc_location", "upper_share", "skew", "value_width", "concentration")}
    out["total"] = d["volume"]
    out["hvn"] = [x * tick for x in d["hvn"]]
    out["lvn"] = [{**x, **{k: x[k] * tick for k in ("price", "low", "high")}} for x in d["lvn"]]
    out["distributions"] = [
        {**x, **{k: x[k] * tick for k in ("low", "high", "poc")}} for x in d["distributions"]
    ]
    return out


@router.get("/profile/{name}")
def until(name: str, second: float = Query(23_400, ge=60)):
    """The session profile as it was at that second."""
    _raw(name)
    b = _bars(name, "tiempo", 60)
    p = profile.from_bars(b, 0, max(min(int(second // 60), len(b)), 1), 4)
    return clean({"price": p.prices * b.tick, "volume": p.volume, **_priced(p.describe(), b.tick)})


@router.get("/footprint/{name}")
def footprint(name: str, kind: str = "tiempo", size: int = Query(60, ge=5, le=100_000), first: int = Query(0, ge=0), count: int = Query(8, ge=1, le=20),
              group: int = Query(8, ge=1, le=40), ratio: float = Query(3, ge=1, le=20), minimum: int = Query(10, ge=0, le=10_000)):  # fmt: skip
    _raw(name)
    if kind not in bars.KINDS:
        raise HTTPException(422, "tipo de barra desconocido")
    b = _bars(name, kind, size)
    start, out = _load(name)["start"], []
    for i in range(first, min(first + count, len(b))):
        c = b.cells(i, group)
        found = bars.imbalances(c, ratio, minimum, 3, group)
        p = profile.from_cells(
            b.price[b.first[i] : b.first[i + 1]], b.cell_volume[b.first[i] : b.first[i + 1]]
        )
        val, vah = p.value_area()
        t = b.tick
        out.append({
            "index": i, "start": (b.start[i] - start) / 1e9, "end": (b.end[i] - start) / 1e9, "o": b.o[i] * t, "h": b.h[i] * t, "l": b.l[i] * t,
            "c": b.c[i] * t, "delta": b.delta[i], "volume": b.volume[i], "max_delta": b.max_delta[i], "min_delta": b.min_delta[i],
            "price": c["price"] * t, "buy": c["buy"], "sell": c["sell"], "total": c["volume"], "poc": p.poc() * t, "val": val * t, "vah": vah * t,
            "diagonal": [{**x, "price": x["price"] * t} for x in found["diagonal"]], "horizontal": [{**x, "price": x["price"] * t} for x in found["horizontal"]],
            "stacked": [{**x, "low": x["low"] * t, "high": x["high"] * t} for x in found["stacked"]],
        })  # fmt: skip
    return clean({"bars": out, "count": len(b), "row": group * b.tick})


@router.get("/heatmap/{name}")
def heatmap(name: str, start: int = Query(0, ge=0, le=23_399), seconds: int = Query(600, ge=60, le=3_600)):
    """Displayed quantity by second and price, from the stored book. Empty cells were outside the 20 stored levels."""
    raw = _raw(name)
    end = min(start + seconds, len(raw["depth"]))
    step = max((end - start) // 400, 1)
    at = np.arange(start, end, step)
    d, tick = raw["depth"][at], raw["report"]["tick"]
    p, q = d[:, :, 0], d[:, :, 1]
    low, high = int(p[q > 0].min()), int(p[q > 0].max())
    grid = np.full((high - low + 1, len(at)), np.nan)
    s, side, k = np.nonzero(q)
    grid[p[s, side, k] - low, s] = q[s, side, k]
    base = _day(name, 60)
    t = raw["trades"]
    w = t[(t["ts"] >= raw["start"] + start * 10**9) & (t["ts"] < raw["start"] + end * 10**9)]
    if len(w):
        g = w.assign(second=(w["ts"] - raw["start"]) // 10**9 // step * step).groupby(["second", "side"])
        money = w["price"] * w["size"]
        prints = [{"second": int(a), "side": int(z), "size": int(v), "price": float(m / v * tick)}
                  for (a, z), v, m in zip(g.groups, g["size"].sum(), money.groupby([(w["ts"] - raw["start"]) // 10**9 // step * step, w["side"]]).sum(), strict=True)]  # fmt: skip
    else:
        prints = []
    lv = base.levels
    lv = lv[(lv["known"] >= start) & (lv["since"] < end)]
    ev = raw["events"]
    ev = (
        ev[(ev["bucket"] >= start // mbo.BUCKET) & (ev["bucket"] < end // mbo.BUCKET)]
        .groupby("bucket")[["añadida", "retirada", "ejecutada"]]
        .sum()
    )
    return clean({
        "second": at, "price": (low + np.arange(high - low + 1)) * tick, "quantity": grid, "bid": p[:, 0, 0] * tick, "ask": p[:, 1, 0] * tick,
        "trades": prints, "levels": [{**r, "price": r["price"] * tick} for r in lv.to_dict("records")],
        "flow": {"second": ev.index.to_numpy() * mbo.BUCKET, "added": ev["añadida"], "removed": ev["retirada"], "executed": ev["ejecutada"]},
        "path": base.book.iloc[at][["imbalance", "path", "bid_depth", "ask_depth", "bid_zone", "ask_zone"]].to_dict("list"),
        "counts": base.levels["kind"].value_counts().to_dict(),
    })  # fmt: skip


@router.get("/ladder/{name}")
def ladder(name: str, second: int = Query(0, ge=0, le=23_399)):
    raw = _raw(name)
    state, tick = raw["depth"][second], raw["report"]["tick"]
    t = raw["trades"]
    t = t[t["ts"] < raw["start"] + second * 10**9]
    recent = t[t["ts"] >= raw["start"] + (second - 60) * 10**9]
    rows = []
    for k, side in ((1, "venta"), (0, "compra")):
        order = range(mbo.LEVELS - 1, -1, -1) if k else range(mbo.LEVELS)
        for j in order:
            p, q = int(state[k, 0, j]), int(state[k, 1, j])
            if q:
                here = recent[recent["price"] == p]
                rows.append({"side": side, "price": p * tick, "quantity": q, "bought": int(here.loc[here["side"] > 0, "size"].sum()),
                             "sold": int(here.loc[here["side"] < 0, "size"].sum())})  # fmt: skip
    windows = [{"levels": n, "bid": int(state[0, 1, :n].sum()), "ask": int(state[1, 1, :n].sum()),
                "imbalance": float(depth.imbalance(state[None], n)[0])} for n in depth.WINDOWS]  # fmt: skip
    asks = [(int(p) * tick, int(q)) for p, q in zip(*state[1], strict=True) if q]
    return clean({"second": second, "rows": rows, "windows": windows, "move": {str(n): depth.cost_to_move(state, n) for n in (4, 8, 16)},
                  "example": {str(n): {k: v for k, v in mbo.walk_book(asks, n).items() if k != "remaining"} for n in (1, 10, 50)}})  # fmt: skip


@router.get("/level/{name}")
def level(name: str, price: float, side: str = Query("compra", pattern="^(compra|venta)$")):
    """Displayed quantity at one price through the session. Missing means outside the 20 stored levels."""
    raw = _raw(name)
    p, k = round(price / raw["report"]["tick"]), 0 if side == "compra" else 1
    d = raw["depth"][::5, k]
    best, last = d[:, 0, 0], np.where(d[:, 1] > 0, d[:, 0], d[:, 0, :1]).min(1) if k == 0 else d[:, 0].max(1)
    seen = np.where((d[:, 0] == p) & (d[:, 1] > 0), d[:, 1], 0).sum(1).astype(float)
    inside = (p <= best) & (p >= last) if k == 0 else (p >= best) & (p <= last)
    seen[~inside] = np.nan
    e = raw["events"]
    e = e[(e["price"] == p) & (e["side"] == ("B" if k == 0 else "A"))]
    return clean({"second": np.arange(len(seen)) * 5, "quantity": seen,
                  "totals": {c: int(e[c].sum()) for c in ("añadida", "retirada", "ejecutada")}})  # fmt: skip


@router.get("/trades")
def trades(side: str = "largo"):
    f = _need(side)
    keep = (
        "date",
        "entry_time",
        "exit_time",
        "entry",
        "exit",
        "stop",
        "target",
        "quantity",
        "net",
        "r",
        "mfe_r",
        "mae_r",
        "reason",
        "level",
    )
    rows = [{k: t[k] for k in keep} for t in _ledger(side)]
    return clean(
        {
            "config": f.reference,
            "side": side,
            "rows": rows,
            "start": str(f.dates[0]),
            "end": str(f.dates[-1]),
            "sessions": len(f.dates),
        }
    )


@lru_cache(maxsize=2)
def _ledger(side: str):
    f = _family(side)
    return f.ledger(None, f.reference)


@router.get("/scan")
def scan(date: str, side: str = "largo"):
    """One historical day as the IFVG rule saw it, with what happened afterwards kept apart."""
    f = _need(side)
    try:
        at = np.flatnonzero(f.dates == np.datetime64(date))
    except ValueError:
        at = np.array([], int)
    if not len(at):
        raise HTTPException(404, "ese día no está en los datos abiertos (la reserva sigue cerrada)")
    i = int(at[0])
    out, d, s = f.explain(i, f.reference), f.d, slice(OPEN - 90, f.end(i))
    out["candles"] = {
        "time": [clock(m) for m in range(s.start, s.stop)],
        **{k: getattr(d, k)[i, s] * d.tick for k in "ohlc"},
        "volume": d.v[i, s],
    }
    name = f"NQ-{date}"
    if name in [x["name"] for x in mbo.list_days(lab_root())]:
        flow = _day(name, 60)
        for x in out["setups"]:
            h, m = map(int, x["confirmed"].split(":"))
            entry = d.o[i, (h * 60 + m + 360) % 1440]
            x["flow"] = flow.conditions((h * 60 + m - 570) * 60, 1 if side == "largo" else -1, float(entry))
    return clean(out)
