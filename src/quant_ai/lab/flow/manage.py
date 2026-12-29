"""Order-flow trade management on completed bars, for simulation only. A stop may only move toward less risk."""

from __future__ import annotations

from quant_ai.lab.flow.bars import Bars
from quant_ai.lab.flow.detect import Event

RULES = {
    "fijo": "stop y objetivo sin cambios",
    "equilibrio por iniciativa": "stop a la entrada tras una barra de iniciativa a favor",
    "equilibrio por congestión": "stop a la entrada al cerrar fuera de la congestión de las 6 barras previas a la entrada",
    "parcial": "mitad en 1R y el resto al objetivo",
    "detrás de ejecuciones grandes": "stop detrás de cada zona de ejecución grande a favor que logró avanzar",
    "detrás de absorciones": "stop detrás de cada absorción nueva a favor",
    "salir por absorción contraria": "salir si aparece absorción en contra",
    "salir por agotamiento": "salir si aparece agotamiento en contra",
    "salir sin continuación": "salir si tras 10 barras no llegó a 0.5R",
}


def tighter(side: int, old: float, new: float) -> float:
    return max(old, new) if side > 0 else min(old, new)


def manage(b: Bars, bar: int, side: int, stop: float, target: float, rule="fijo", events: list[Event] = (), large=None,
           *, last: int | None = None, slip=1, buffer=2) -> dict:  # fmt: skip
    """Enter at the open of `bar`. Decisions use bars already closed and act on the next one.

    When one bar reaches the stop and the target, the stop counts. Stops and market exits slip `slip` ticks.
    """
    if rule not in RULES:
        raise ValueError(f"regla desconocida: {rule}")
    last = len(b) - 1 if last is None else last
    entry = float(b.o[bar])
    risk = side * (entry - stop)
    if risk <= 0:
        raise ValueError("el stop debe quedar del lado de la pérdida")
    known: dict[int, list[Event]] = {}
    for e in events:
        known.setdefault(e.known, []).append(e)
    waiting, stops, half, best = [], [(bar, stop)], None, 0.0
    before = slice(max(0, bar - 6), bar)
    wall = (float(b.h[before].max()) if side > 0 else float(b.l[before].min())) if bar else entry

    def done(i, price, why):
        price = float(price)
        ticks = side * (price - entry) if half is None else (risk + side * (price - entry)) / 2
        return {"exit_bar": i, "exit": price, "reason": why, "ticks": ticks, "r": ticks / risk, "partial": half, "stops": stops,
                "entry": entry, "risk": risk}  # fmt: skip

    for i in range(bar, last + 1):
        hit = b.l[i] <= stop if side > 0 else b.h[i] >= stop
        if hit:
            gap = b.o[i] < stop if side > 0 else b.o[i] > stop
            return done(i, (b.o[i] if gap else stop) - side * slip, "stop")
        if (
            rule == "parcial"
            and half is None
            and (b.h[i] > entry + risk if side > 0 else b.l[i] < entry - risk)
        ):
            half = i
        if b.h[i] > target if side > 0 else b.l[i] < target:
            return done(i, target, "objetivo")
        if i == last:
            break
        best = max(best, side * ((b.h[i] if side > 0 else b.l[i]) - entry))
        now, new, leave = known.get(i, []), stop, None
        if rule == "equilibrio por iniciativa" and any(
            e.kind == "iniciativa" and e.side == side for e in now
        ):
            new = entry
        elif (
            rule == "equilibrio por congestión" and side * (b.c[i] - wall) > 0 and side * (b.c[i] - entry) > 0
        ):
            new = entry
        elif rule == "detrás de absorciones":
            for e in now:
                if e.kind == "absorción" and e.side == side:
                    new = tighter(side, new, (e.low if side > 0 else e.high) - side * buffer)
        elif rule == "detrás de ejecuciones grandes" and large is not None:
            fresh = large[(large["ts"] >= b.start[i]) & (large["ts"] < b.end[i]) & (large["side"] == side)]
            waiting += [float(p) for p in fresh["price"]]
            won = [
                p for p in waiting if side * (b.c[i] - p) >= 0.5 * risk
            ]  # the buying worked before it is trusted
            waiting = [p for p in waiting if p not in won]
            for p in won:
                new = tighter(side, new, p - side * buffer)
        elif rule == "salir por absorción contraria" and any(
            e.kind == "absorción" and e.side == -side for e in now
        ):
            leave = "absorción contraria"
        elif rule == "salir por agotamiento" and any(
            e.kind == "agotamiento" and e.side == -side for e in now
        ):
            leave = "agotamiento"
        elif rule == "salir sin continuación" and i - bar + 1 == 10 and best < 0.5 * risk:
            leave = "sin continuación"
        if leave:
            return done(i + 1, b.o[i + 1] - side * slip, leave)
        # A stop beyond the current price would be an instant exit, so it is not placed there.
        if side * (b.c[i] - new) > 0 and tighter(side, stop, new) != stop:
            stop = tighter(side, stop, new)
            stops.append((i + 1, stop))
    return done(last, b.c[last], "cierre")
