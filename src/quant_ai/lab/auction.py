"""Failed auction at yesterday's value area (strategy F), on candles, with an ESTIMATED volume profile.

Registered in docs/ifvg_preregistration.md, amendment 1. Sizing, costs, fills and daily limits are the IFVG family's own.
"""

from __future__ import annotations

import numpy as np

from quant_ai.lab.data import MINUTES
from quant_ai.lab.flow.profile import Profile, estimated
from quant_ai.lab.ifvg import OPEN, Days, IfvgFamily, Setup, candles, leave
from quant_ai.lab.space import Space

VERSION = "subasta-1"
SPACE = Space(
    ("velas", "fuera", "excursion", "area", "objetivo", "por_dia"),
    ((1, 5), (15, 30, 60), (0.0, 0.1), (0.68, 0.8), ("POC", "lado opuesto", "1R", "2R"), (1, 2)),
)
REFERENCE = {"velas": 5, "fuera": 30, "excursion": 0.0, "area": 0.68, "objetivo": "POC", "por_dia": 1}


def previous_profile(d: Days, i: int) -> Profile | None:
    """Estimated profile of the previous regular session, only when it is the same contract and day in the data."""
    if i == 0:
        return None
    end = OPEN + int(d.close_min[i - 1])
    cash = slice(OPEN, end)
    if (
        d.h[i - 1, OPEN : OPEN + MINUTES].max() != d.prev[i, 2]
        or d.l[i - 1, OPEN : OPEN + MINUTES].min() != d.prev[i, 3]
    ):
        return None
    return estimated(d.h[i - 1, cash], d.l[i - 1, cash], d.v[i - 1, cash])


class FailedAuctionFamily(IfvgFamily):
    name, version, space, reference = "SUBASTA", VERSION, SPACE, REFERENCE

    def value(self, i, coverage):
        """(near edge, poc, far edge) in this family's orientation, or None."""
        key = ("valor", i, coverage)
        if key not in self._found:
            if ("perfil", i) not in self._found:
                self._found[("perfil", i)] = previous_profile(self.d, i)
            p = self._found[("perfil", i)]
            if p is None:
                self._found[key] = None
            else:
                val, vah = p.value_area(coverage)
                self._found[key] = (val, p.poc(), vah) if self.sign > 0 else (-vah, -p.poc(), -val)
        return self._found[key]

    def found(self, q):
        key = ("lista", q["velas"], q["fuera"], q["excursion"], q["area"])
        if key not in self._found:
            got = ((i, self._day(i, q)) for i in range(len(self.d)))
            self._found[key] = [(i, s) for i, s in got if s]
        return self._found[key]

    def _day(self, i, q) -> list[Setup]:
        value, size = self.value(i, q["area"]), int(q["velas"])
        if value is None:
            return []
        near, poc, far = value
        o, h, l, c = (x[i] for x in self.bars)  # noqa: E741
        _, _, low, close = candles(o, h, l, c, size)
        out, start, inside = [], None, False
        for e in range(OPEN // size, min(self.a.last_signal, self.end(i) - 60) // size):
            if start is None:
                if inside and close[e] < near:
                    start = e
                inside = near <= close[e] <= far
                continue
            minutes = (e - start) * size
            if (
                minutes > q["fuera"]
            ):  # accepted outside: wait for price to be inside again before a new break counts
                if close[e] >= near:
                    start, inside = None, close[e] <= far
                continue
            if close[e] < near:
                continue
            tip = int(low[start : e + 1].min())
            if near - tip >= q["excursion"] * (far - near):
                t = (e + 1) * size
                out.append(Setup(i, t, ("VAL" if self.sign > 0 else "VAH",), float(near), start * size, tip, e * size, minutes,
                                 near, far, 0, None, ((poc, "POC"), (far, "lado opuesto"))))  # fmt: skip
            start, inside = None, close[e] <= far
        return out

    def _path(self, s, q):
        o, h, l, c = (x[s.day] for x in self.bars)  # noqa: E741
        bar = s.t + self._how["delay"]
        entry = int(o[bar])
        stop = int(np.floor(s.low - max(self.a.buffer * abs(s.low), 1)))
        risk = entry - stop
        if risk < 2:
            return {"skip": "el precio ya pasó el stop", "until": bar}
        goal = q["objetivo"]
        if goal in ("1R", "2R"):
            target = entry + int(goal[0]) * risk
        else:
            target = s.targets[0 if goal == "POC" else 1][0]
            if target - entry < 0.5 * risk:
                return {"skip": "el objetivo queda a menos de 0.5R", "until": s.t}
        last = self.end(s.day) - self.a.flat_before_close - 1
        leg = leave(o, h, l, c, bar, entry, stop, target, True, last, self._how["optimistic"])
        return {
            "bar": bar,
            "entry": entry,
            "stop": stop,
            "risk": risk,
            "targets": (target, target),
            "aim": goal,
            "legs": [leg, leg],
        }
