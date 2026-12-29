"""Opening Range Breakout: fast grid engine, plain reference simulator and trade ledger.

Rules, all in integer ticks. The short side is the long side on mirrored prices.
- Range: highest high H and lowest low L of the first `range_min` minutes, A = H - L. A = 0 excludes the day.
- Long stop-entry at H + 1 tick, short at L - 1 tick, only after the range is complete. One trade per session.
- An open beyond the trigger fills at that open (worse). R = ceil(stop_mult * A), target = ceil(target_mult * R).
- A gap through the stop fills at the open (worse). A target never fills better than its own price.
- Time exit: open of the exit minute, or the last price of the session when the market closes first.
Unknown order inside one minute is resolved against us and counted as ambiguous: stop before target; a stop level
inside the entry minute's range counts as hit; if both triggers are touched, the worse of the two trades counts.
`optimistic=True` resolves the same cases in our favour, only to measure how much they matter.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

import numpy as np

from quant_ai.lab.data import MINUTES, Sessions
from quant_ai.lab.space import Space, tenths
from quant_ai.lab.specs import Instrument

DIRECTIONS = ("ambas", "largo", "corto", "a_favor", "en_contra")
EXITS = {"11:30": 120, "12:30": 180, "13:30": 240, "14:30": 300, "16:00": 390}
VERSION = "orb-1"
SPACE = Space(
    ("range_min", "target_mult", "stop_mult", "exit_time", "direction"),
    (tuple(range(5, 101, 5)), tenths(20, 5), tenths(10, 2), tuple(EXITS), DIRECTIONS),
)
REFERENCE = {
    "range_min": 30,
    "target_mult": 2.5,
    "stop_mult": 2.0,
    "exit_time": "14:30",
    "direction": "ambas",
}
_K = 1 << 24  # larger than any price in ticks: keeps each session in its own band of one sorted array


def _ceil(x):
    return np.ceil(np.asarray(x) - 1e-9).astype(np.int64)


def exit_minute(value) -> int:
    if value in EXITS:
        return EXITS[value]
    hour, minute = (int(p) for p in str(value).split(":"))
    return hour * 60 + minute - 570


@dataclass
class _Side:
    """Everything about one range length and one side that does not depend on stop, target or exit time."""

    entry_bar: np.ndarray
    entry: np.ndarray  # mirrored ticks
    size: np.ndarray  # A
    gap_entry: np.ndarray
    ups: np.ndarray  # sorted search array for targets
    downs: np.ndarray  # sorted search array for stops
    o: np.ndarray
    close_bar: np.ndarray
    price: np.ndarray  # real entry price in ticks


class OrbEngine:
    """Vectorised simulator. Reuses ranges and breakout events across stops, targets, exits and directions."""

    def __init__(self, sessions: Sessions, instrument: Instrument, *, optimistic=False, delay=0, cache=6):
        if abs(sessions.tick - instrument.tick) > 1e-12:
            raise ValueError("el tick de los datos no coincide con el del instrumento")
        if delay < 0:
            raise ValueError("delay must be non-negative")
        self.s, self.inst, self.optimistic, self.delay = sessions, instrument, optimistic, delay
        self._cache: OrderedDict = OrderedDict()
        self._limit = cache

    def _side(self, range_min: int, side: int) -> _Side:
        key = (range_min, side)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        s, n = self.s, len(self.s)
        o, c = side * s.o.astype(np.int64), side * s.c.astype(np.int64)
        h, low = (s.h, s.l) if side > 0 else (-s.l.astype(np.int64), -s.h.astype(np.int64))
        h, low = h.astype(np.int64), low.astype(np.int64)
        minutes = np.arange(MINUTES)
        top, bottom = h[:, :range_min].max(1), low[:, :range_min].min(1)
        trigger = top + 1
        touched = (h >= trigger[:, None]) & (minutes >= range_min) & (minutes < s.close_min[:, None])
        touched[top == bottom] = False
        bar = np.where(touched.any(1), touched.argmax(1), MINUTES)
        rows = np.arange(n)
        first = np.minimum(bar, MINUTES - 1)
        gap = o[rows, first] >= trigger
        entry = np.maximum(trigger, o[rows, first])
        if self.delay:  # latency test: act at the open `delay` minutes later
            late = bar + self.delay
            bar = np.where(late < s.close_min, late, MINUTES)
            first = np.minimum(bar, MINUTES - 1)
            entry, gap = o[rows, first].copy(), np.ones(n, bool)
        alive = minutes >= bar[:, None]
        stop_low = low
        if self.optimistic:
            stop_low = low.copy()
            inside = ~gap
            stop_low[rows[inside], first[inside]] = c[rows[inside], first[inside]]
        band = (rows * _K)[:, None]
        floor = -(_K // 2) + 1
        ups = np.maximum.accumulate(np.where(alive, h, floor), axis=1) + band
        downs = np.maximum.accumulate(np.where(alive, -stop_low, floor), axis=1) + band
        out = _Side(bar, entry, top - bottom, gap, ups.ravel(), downs.ravel(), o, s.close_min, side * entry)
        self._cache[key] = out
        if len(self._cache) > self._limit:
            self._cache.popitem(last=False)
        return out

    def outcomes(self, range_min: int, side: int, stops, targets, exits):
        """Net dollars, entered and ambiguous flags with shape (stops, targets, exits, sessions)."""
        p, n = self._side(range_min, side), len(self.s)
        rows = np.arange(n)
        base = rows * _K
        risk = np.maximum(_ceil(np.multiply.outer(np.asarray(stops, float), p.size)), 1)
        reach = np.maximum(_ceil(np.asarray(targets, float)[None, :, None] * risk[:, None, :]), 1)
        stop, target = p.entry - risk, p.entry + reach
        start = rows * MINUTES
        t_stop = np.searchsorted(p.downs, base - stop) - start
        t_target = np.searchsorted(p.ups, base + target) - start
        t_stop, t_target = np.minimum(t_stop, MINUTES), np.minimum(t_target, MINUTES)
        t_stop = np.broadcast_to(t_stop[:, None], t_target.shape)
        stop = np.broadcast_to(stop[:, None], target.shape)
        first = np.minimum(t_stop, t_target)
        at = np.minimum(first, MINUTES - 1)
        opened = p.o[rows, at]
        later = first > p.entry_bar
        same = (t_stop == t_target) & (first < MINUTES)
        target_first = (t_target < t_stop) | (same & later & (opened >= target))
        known_stop = later & (opened <= stop)
        if self.optimistic:
            target_first |= same & ~known_stop
        fill = np.where(target_first, target, np.where(later, np.minimum(stop, opened), stop))
        ambiguous = same & ~known_stop & ~(later & (opened >= target))
        # A stop level inside the entry minute, reached before or after the fill: unknown unless it closed below.
        entry_bar_stop = ~target_first & (first == p.entry_bar) & ~p.gap_entry
        closed_below = side * self.s.c[rows, at].astype(np.int64) <= stop
        ambiguous |= entry_bar_stop & (first < MINUTES) & ~closed_below

        minute = np.asarray([exit_minute(e) for e in exits])
        end = np.minimum(minute[:, None], self.s.close_min[None])  # (exits, sessions)
        timed = np.where(
            end < self.s.close_min,
            p.o[rows, np.minimum(end, MINUTES - 1)],
            side * self.s.c[rows, self.s.close_min - 1].astype(np.int64),
        )
        entered = p.entry_bar[None] < end
        by_time = first[:, :, None] >= end
        price = np.where(by_time, timed, fill[:, :, None])
        dollars = self.inst.quantity(p.price) * self.inst.tick * self.inst.multiplier
        gross = np.where(entered, (price - p.entry) * dollars, 0.0)
        net = gross - np.where(entered, self.inst.cost(p.price), 0.0)
        return net, entered, ambiguous[:, :, None] & ~by_time & entered

    def evaluate(self, range_min: int, targets, stops, exits, directions):
        """Net matrix (targets, stops, exits, directions, sessions) plus entered, cost and ambiguous arrays."""
        directions = list(directions)
        long = self.outcomes(range_min, 1, stops, targets, exits)
        short = self.outcomes(range_min, -1, stops, targets, exits)
        a, b = self._side(range_min, 1), self._side(range_min, -1)
        bias = np.sign(self.s.c[:, range_min - 1].astype(np.int64) - self.s.o[:, 0])
        shape = (len(targets), len(stops), len(exits), len(directions), len(self.s))
        net = np.empty(shape, np.float32)
        entered, ambiguous, cost = np.empty(shape, bool), np.empty(shape, bool), np.empty(shape, np.float32)
        cost_long, cost_short = self.inst.cost(a.price), self.inst.cost(b.price)
        tie = (a.entry_bar == b.entry_bar) & (a.entry_bar < MINUTES)
        if self.delay:
            tie = tie & False
        tie_long, tie_short = tie & a.gap_entry, tie & b.gap_entry
        unknown = tie & ~tie_long & ~tie_short
        swap = (1, 0, 2, 3)  # outcomes are (stops, targets, ...)
        nl, el, al = (x.transpose(swap) if x.ndim == 4 else x for x in long)
        ns, es, as_ = (x.transpose(swap) if x.ndim == 4 else x for x in short)
        for k, name in enumerate(directions):
            if name == "ambas":
                use_long = (a.entry_bar < b.entry_bar) | tie_long
                better = np.maximum if self.optimistic else np.minimum
                pick = np.where(unknown, better(nl, ns) == nl, use_long)
            elif name in ("largo", "corto"):
                pick = np.full(len(self.s), name == "largo")
            elif name in ("a_favor", "en_contra"):
                pick = (bias > 0) == (name == "a_favor")
            else:
                raise ValueError(f"dirección desconocida: {name}")
            allowed = np.full(len(self.s), True) if name in ("ambas", "largo", "corto") else bias != 0
            inside = np.where(pick, el, es) & allowed
            net[:, :, :, k] = np.where(inside, np.where(pick, nl, ns), 0)
            entered[:, :, :, k] = inside
            cost[:, :, :, k] = np.where(inside, np.where(pick, cost_long, cost_short), 0)
            ambiguous[:, :, :, k] = inside & (np.where(pick, al, as_) | ((name == "ambas") & unknown))
        return net, entered, cost, ambiguous

    def matrix(self, configs: list[dict]):
        """Arbitrary configurations, one row each. Same simulator as the full grid."""
        n = len(self.s)
        out = [np.zeros((len(configs), n), t) for t in (np.float32, bool, np.float32, bool)]
        for i in sorted(range(len(configs)), key=lambda j: configs[j]["range_min"]):
            q = configs[i]
            got = self.evaluate(
                q["range_min"], [q["target_mult"]], [q["stop_mult"]], [q["exit_time"]], [q["direction"]]
            )
            for store, value in zip(out, got, strict=True):
                store[i] = value[0, 0, 0, 0]
        return tuple(out)


# ---------------------------------------------------------------- reference implementation
def _walk(s: Sessions, i: int, side: int, q: dict, optimistic=False):
    """One session, one side, minute by minute. Written for clarity and used to check the fast engine."""
    n, close = q["range_min"], int(s.close_min[i])
    highs, lows = (s.h[i], s.l[i]) if side > 0 else (-s.l[i], -s.h[i])
    opens, closes = side * s.o[i], side * s.c[i]
    top, bottom = int(highs[:n].max()), int(lows[:n].min())
    if top == bottom:
        return None
    end = min(exit_minute(q["exit_time"]), close)
    trigger, risk = top + 1, max(int(_ceil(q["stop_mult"] * (top - bottom))), 1)
    reach = max(int(_ceil(q["target_mult"] * risk)), 1)
    entry = bar = None
    for m in range(n, close):
        if entry is None:
            if m >= end:
                return None
            if highs[m] < trigger:
                continue
            gap = bool(opens[m] >= trigger)
            entry, bar = int(max(trigger, opens[m])), m
            stop, target = entry - risk, entry + reach
            low = lows[m] if gap or not optimistic else closes[m]
            hit_stop, hit_target = low <= stop, highs[m] >= target
            unknown = bool((hit_stop and hit_target) or (hit_stop and not gap and closes[m] > stop))
            if hit_stop and not (optimistic and hit_target):
                return dict(side=side, bar=bar, entry=entry, exit_bar=m, exit=stop, reason="stop", gap=gap,
                            ambiguous=unknown, stop=stop, target=target)  # fmt: skip
            if hit_target:
                return dict(side=side, bar=bar, entry=entry, exit_bar=m, exit=target, reason="objetivo", gap=gap,
                            ambiguous=unknown, stop=stop, target=target)  # fmt: skip
            continue
        base = dict(side=side, bar=bar, entry=entry, gap=gap, stop=stop, target=target)
        if m >= end:
            return base | dict(exit_bar=m, exit=int(opens[m]), reason="hora", ambiguous=False)
        if opens[m] <= stop:
            return base | dict(exit_bar=m, exit=int(opens[m]), reason="stop con salto", ambiguous=False)
        if opens[m] >= target:
            return base | dict(exit_bar=m, exit=target, reason="objetivo", ambiguous=False)
        hit_stop, hit_target = lows[m] <= stop, highs[m] >= target
        if hit_stop and not (optimistic and hit_target):
            return base | dict(exit_bar=m, exit=stop, reason="stop", ambiguous=bool(hit_target))
        if hit_target:
            return base | dict(exit_bar=m, exit=target, reason="objetivo", ambiguous=bool(hit_stop))
    if entry is None:
        return None
    return dict(side=side, bar=bar, entry=entry, exit_bar=close, exit=int(closes[close - 1]), gap=gap, stop=stop,
                target=target, reason="hora" if end >= MINUTES else "cierre anticipado", ambiguous=False)  # fmt: skip


def ledger(s: Sessions, inst: Instrument, q: dict, *, optimistic=False) -> list[dict]:
    """Trade by trade record from the reference simulator, with real prices and New York times."""
    trades = []
    for i in range(len(s)):
        bias = int(np.sign(int(s.c[i, q["range_min"] - 1]) - int(s.o[i, 0])))
        want = {"ambas": (1, -1), "largo": (1,), "corto": (-1,), "a_favor": (bias,), "en_contra": (-bias,)}
        found = [t for side in want[q["direction"]] if side and (t := _walk(s, i, side, q, optimistic))]
        for t in found:
            price = t["side"] * t["entry"]
            value = float(inst.quantity(price)) * inst.tick * inst.multiplier
            t["gross"] = (t["exit"] - t["entry"]) * value
            t["cost"] = float(inst.cost(price))
            t["net"] = t["gross"] - t["cost"]
        if not found:
            continue
        t = found[0]
        if len(found) == 2:
            x, y = found
            if x["bar"] != y["bar"]:
                t = x if x["bar"] < y["bar"] else y
            elif x["gap"] or y["gap"]:
                t = x if x["gap"] else y
            else:
                t = (max if optimistic else min)(found, key=lambda z: z["net"]) | {"ambiguous": True}
        side = t["side"]
        trades.append({
            "date": str(s.dates[i]), "side": "largo" if side > 0 else "corto",
            "entry_time": _clock(t["bar"]), "exit_time": _clock(t["exit_bar"]),
            "entry": side * t["entry"] * s.tick, "exit": side * t["exit"] * s.tick,
            "stop": side * t["stop"] * s.tick, "target": side * t["target"] * s.tick,
            "quantity": float(inst.quantity(side * t["entry"])), "gross": t["gross"], "cost": t["cost"],
            "net": t["net"], "reason": t["reason"], "ambiguous": t["ambiguous"], "session": i,
            "entry_bar": t["bar"], "exit_bar": t["exit_bar"],
        })  # fmt: skip
    return trades


def _clock(minute: int) -> str:
    return f"{(minute + 570) // 60:02d}:{(minute + 570) % 60:02d}"


def assert_no_overlap(trades: list[dict]) -> None:
    """One position at a time, opened and closed in the same session."""
    seen = set()
    for t in trades:
        if t["date"] in seen or t["exit_bar"] < t["entry_bar"]:
            raise AssertionError(f"posiciones superpuestas o invertidas el {t['date']}")
        seen.add(t["date"])
