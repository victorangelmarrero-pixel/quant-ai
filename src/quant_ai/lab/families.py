"""One interface for every strategy family, so search, statistics and reports never depend on the strategy.

A family owns its data window. `window(a, b)` returns a family that cannot see day b or later and only trades from
day a. Rows are always (configurations × days of the window) and include configurations that never trade.
"""

from __future__ import annotations

from typing import NamedTuple, Protocol

import numpy as np
import pandas as pd

from quant_ai.lab import daily, orb
from quant_ai.lab.data import Sessions
from quant_ai.lab.space import Space, config_hash
from quant_ai.lab.specs import Instrument


class Rows(NamedTuple):
    net: np.ndarray
    entered: np.ndarray
    cost: np.ndarray
    ambiguous: np.ndarray
    booked: np.ndarray | None = None

    def metrics(self, dates=None):
        from quant_ai.lab.metrics import table

        return table(self.net, self.entered, self.cost, self.ambiguous, dates=dates, booked=self.booked)


class Family(Protocol):
    name: str
    version: str
    dates: np.ndarray
    size: int  # valid configurations
    possible: int  # before constraints

    def window(self, start: int, end: int) -> Family: ...
    def variant(self, *, costs: float = 1.0, delay: int = 0, optimistic: bool = False) -> Family: ...
    def rows(self, ids) -> Rows: ...
    def chunks(self, parts: int = 1): ...
    def config(self, i: int) -> dict: ...
    def neighbours(self, i: int, radius: int = 1) -> np.ndarray: ...
    def ledger(self, i: int) -> list[dict]: ...
    def identity(self, i: int) -> str: ...


class OrbFamily:
    """The 100,000-configuration opening range grid on any instrument with one-minute bars."""

    name, version, space, reference = "ORB", orb.VERSION, orb.SPACE, orb.REFERENCE

    def __init__(self, sessions: Sessions, inst: Instrument, *, delay=0, optimistic=False):
        self.s, self.inst, self._how = sessions, inst, {"delay": delay, "optimistic": optimistic}
        self.engine = orb.OrbEngine(sessions, inst, **self._how)
        self.dates = sessions.dates
        self.size = self.possible = self.space.size

    def window(self, start, end):
        return OrbFamily(self.s.take(slice(start, end)), self.inst, **self._how)

    def variant(self, *, costs=1.0, delay=0, optimistic=False):
        return OrbFamily(
            self.s, self.inst.with_costs(self.inst.costs.scaled(costs)), delay=delay, optimistic=optimistic
        )

    def rows(self, ids):
        return Rows(*self.engine.matrix([self.space.config(int(i)) for i in ids]))

    def custom(self, configs: list[dict]) -> Rows:
        """Values outside the grid, for perturbation tests."""
        return Rows(*self.engine.matrix(configs))

    def chunks(self, parts=1):
        """One block per range length; `parts` splits each block by target when memory is short. Same rows, same order."""
        ranges, targets, stops, exits, sides = self.space.values
        per = len(stops) * len(exits) * len(sides)
        first = 0
        for r in ranges:
            for piece in np.array_split(np.arange(len(targets)), parts):
                n = len(piece) * per
                got = self.engine.evaluate(r, [targets[k] for k in piece], stops, exits, sides)
                yield np.arange(first, first + n), Rows(*(x.reshape(n, -1) for x in got))
                first += n

    def config(self, i):
        return self.space.config(int(i))

    def neighbours(self, i, radius=1):
        return self.space.neighbours(int(i), radius)

    def market(self, i) -> tuple[pd.DataFrame, int]:
        s = self.s
        f = (
            pd.DataFrame({"open": s.o[:, 0], "high": s.h.max(1), "low": s.l.min(1), "close": s.c[:, -1]})
            * s.tick
        )
        return f.assign(volume=s.v.sum(1), date=s.dates), 0

    def ledger(self, i, config=None):
        return orb.ledger(self.s, self.inst, config or self.config(i), optimistic=self._how["optimistic"])

    def identity(self, i):
        return config_hash(self.name, self.version, self.s.fingerprint(), self.inst.to_dict(), self.config(i))


class DailyFamilies:
    """Every daily family together: they compete in one search and share the same multiple-testing correction."""

    name, version = "FAMILIAS", daily.VERSION

    def __init__(self, panel: daily.Panel, start=0, *, costs=1.0, delay=0, optimistic=False, only=None):
        self.p, self.start = panel, start
        self._how = {"costs": costs, "delay": delay, "optimistic": optimistic}
        self.dates = panel.dates[start:]
        self.only = only
        self.parts, self._ids = [], []
        self.possible = 0
        for name, (_, space) in daily.FAMILIES.items():
            if only is None or name in only:
                self.possible += space.size
                valid = space.valid_indices()
                self.parts.append((name, space, len(self._ids)))
                self._ids += [(name, int(i)) for i in valid]
        self._at = {key: k for k, key in enumerate(self._ids)}
        self.size = len(self._ids)
        self._frames: dict = {}
        self._done: dict[int, tuple] = {}

    def window(self, start, end):
        base = self.start
        return DailyFamilies(self.p.head(base + end), base + start, only=self.only, **self._how)

    def variant(self, *, costs=1.0, delay=0, optimistic=False):
        return DailyFamilies(
            self.p, self.start, only=self.only, costs=costs, delay=delay, optimistic=optimistic
        )

    def _frame(self, symbol):
        """The symbol's own history (it may start later than the panel) and its offset."""
        if symbol not in self._frames:
            f = self.p.frame(symbol)
            skip = int(np.flatnonzero(np.isfinite(f["close"].to_numpy()))[0])
            self._frames[symbol] = f.iloc[skip:].reset_index(drop=True), skip
        return self._frames[symbol]

    def _inst(self, symbol, stake=1500.0):
        inst = daily.etf(symbol, stake)
        return inst.with_costs(inst.costs.scaled(self._how["costs"]))

    def trades(self, i):
        return self._trades(self.config(i))

    def _trades(self, q):
        name, delay = q["family"], self._how["delay"]
        if name == "pares":
            a, b = q["symbol"].split("/")
            (fa, sa), (fb, sb) = self._frame(a), self._frame(b)
            skip = max(sa, sb)
            fa, fb = fa.iloc[skip - sa :].reset_index(drop=True), fb.iloc[skip - sb :].reset_index(drop=True)
            legs = self._inst(a, 750.0), self._inst(b, 750.0)
            found = daily.simulate_pair(fa, fb, q, legs, max(self.start - skip, 0), delay=delay)
        else:
            f, skip = self._frame(q["symbol"])
            signals = daily.FAMILIES[name][0](f, q)
            found = daily.simulate(f, signals, self._inst(q["symbol"]), max(self.start - skip, 0), delay=delay,
                                   optimistic=self._how["optimistic"])  # fmt: skip
        return [t | {"entry_day": t["entry_day"] + skip, "exit_day": t["exit_day"] + skip} for t in found]

    def _marks(self, q):
        closes = [self.p.c[self.p.symbols.index(s)] for s in q["symbol"].split("/")]
        got = daily.marks(self._trades(q), len(self.p), *closes)
        return tuple(x[self.start :].astype(np.float32 if x.dtype != bool else bool) for x in got)

    def _row(self, i):
        if i not in self._done:
            self._done[i] = self._marks(self.config(i))
        return self._done[i]

    def custom(self, configs: list[dict]) -> Rows:
        """Values outside the grid, for perturbation tests."""
        return Rows(*(np.stack(x) for x in zip(*(self._marks(q) for q in configs), strict=True)))

    def market(self, i) -> tuple[pd.DataFrame, int]:
        """Daily bars of the traded fund (first leg in pairs), with the history before the window, and its start."""
        f = self.p.frame(self.config(i)["symbol"].split("/")[0])
        return f.assign(date=self.p.dates).bfill(), self.start

    def rows(self, ids):
        return Rows(*(np.stack(x) for x in zip(*(self._row(int(i)) for i in ids), strict=True)))

    def chunks(self, parts=1, batch=200):
        for k in range(0, self.size, batch):
            ids = np.arange(k, min(k + batch, self.size))
            yield ids, self.rows(ids)

    def config(self, i):
        name, k = self._ids[int(i)]
        return {"family": name, **daily.FAMILIES[name][1].config(k)}

    def neighbours(self, i, radius=1):
        name, k = self._ids[int(i)]
        near = daily.FAMILIES[name][1].neighbours(k, radius)
        return np.array([self._at[(name, int(j))] for j in near if (name, int(j)) in self._at], int)

    def ledger(self, i):
        q, out = self.config(i), []
        for t in self.trades(i):
            side = "largo" if t["sign"] > 0 else "corto"
            out.append({**t, "date": str(self.p.dates[t["entry_day"]]), "exit_date": str(self.p.dates[t["exit_day"]]),
                        "symbol": q["symbol"], "side": side, "entry_time": "apertura",
                        "exit_time": "apertura" if t["reason"] in ("señal", "tiempo", "stop con salto") or
                        q["family"] == "pares" else "durante el día"})  # fmt: skip
        return out

    def identity(self, i):
        return config_hash(
            self.config(i)["family"], self.version, self.p.fingerprint(), self._how, self.config(i)
        )


def assert_no_overlap(trades: list[dict]) -> int:
    """One position at a time: a trade opens after the last one closed, by minute when minutes are known. Returns the count."""
    last = None
    for t in trades:
        start, end = t["date"], t.get("exit_date", t["date"])
        at = (start, t.get("entry_bar", 0) if "exit_date" not in t else 0)
        if end < start or (last is not None and (at <= last if "exit_date" not in t else start <= last[0])):
            raise AssertionError(f"posiciones superpuestas el {start}")
        if "exit_bar" in t and t["exit_bar"] < t["entry_bar"]:
            raise AssertionError(f"salida antes de la entrada el {start}")
        last = (end, t.get("exit_bar", 10**6) if "exit_date" not in t else 10**6)
    return len(trades)


def space_of(family) -> Space | None:
    return getattr(family, "space", None)
