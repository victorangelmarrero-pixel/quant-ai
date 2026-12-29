"""Detectors on completed bars. Each event says at which bar it became known, and uses nothing after that bar.

These are descriptions of what trades did, not claims about who traded or why. Every number in `Thresholds` is an
experimental assumption: the sources describe the patterns with words. Relative measures use trailing percentiles of the
same instrument, so no absolute size is carried from one market to another.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from quant_ai.lab.flow.bars import Bars, delta_table, percentile, rolling_sum
from quant_ai.lab.flow.profile import from_bars


@dataclass(frozen=True)
class Thresholds:
    window: int = 60  # bars of history for percentiles
    minimum: int = 20
    high: float = 0.7
    low: float = 0.3
    absorb_bars: int = 3
    absorb_zone: float = 0.33  # part of the range where volume must concentrate
    absorb_share: float = 0.4  # volume share needed there (an even spread would give 0.33)
    extreme: int = 20  # bars for a new high or low
    close_strong: float = 0.7  # close location of an initiative bar
    congestion: int = 6
    congestion_range: float = 0.4  # percentile of the congestion's height
    release: int = 6  # bars allowed for the breakout from congestion
    range_bars: int = 30
    range_tests: int = 2
    thin_extreme: float = 0.35  # volume of the extreme rows over the typical row
    accept: int = 10  # closes in a row outside value that mean acceptance
    distribution_share: float = 0.2
    pullback: float = 0.8  # pullback volume over breakout volume
    lvn_retest: int = 60
    lvn_away: float = 0.25  # distance to leave before a return counts, over the node's width


@dataclass(frozen=True)
class Event:
    kind: str
    side: int  # direction the pattern points to: 1 up, -1 down
    known: int  # bar after whose close this is known
    since: int
    low: float
    high: float
    measures: dict


def effort_result(b: Bars, t: Thresholds = Thresholds()) -> pd.DataFrame:  # noqa: B008
    """Effort is |delta|; result is the bar's move in the direction of the delta, in ticks."""
    d = b.delta
    move = np.sign(d) * (b.c - b.o)
    effort, result = (
        percentile(np.abs(d), t.window, t.minimum),
        percentile(np.maximum(move, 0), t.window, t.minimum),
    )
    kind = np.full(len(b), "", object)
    big, small = effort >= t.high, effort <= t.low
    far, short = result >= t.high, result <= t.low
    kind[big & far], kind[big & short], kind[small & far], kind[small & short] = "A", "B", "C", "D"
    seconds = np.maximum((b.end - b.start) / 1e9, 1e-9)
    with np.errstate(divide="ignore", invalid="ignore"):
        per_tick = np.where(move != 0, b.volume / np.abs(move), np.nan)
        per_volume = np.where(d != 0, move / np.abs(d), np.nan)
    return pd.DataFrame({
        "class": kind, "effort": effort, "result": result, "move": move, "volume_per_tick": per_tick, "ticks_per_contract": per_volume,
        "intensity": b.volume / seconds, "relative_volume": percentile(b.volume, t.window, t.minimum),
        "close_location": (b.c - b.l) / np.maximum(b.h - b.l, 1),
    })  # fmt: skip


def absorption(b: Bars, t: Thresholds = Thresholds()) -> list[Event]:  # noqa: B008
    """Heavy one-sided aggression that did not move price, with volume packed at that extreme and a close away from it."""
    n = t.absorb_bars
    push = rolling_sum(b.delta, n)
    force = percentile(np.abs(push), t.window, t.minimum)
    opened = b.o[np.maximum(np.arange(len(b)) - n + 1, 0)]
    typical = percentile(np.abs(b.c - opened), t.window, t.minimum)
    out = []
    for i in np.flatnonzero(force >= t.high):
        side = -int(np.sign(push[i]))  # sellers pushed, buyers absorbed: points up
        a = i - n + 1
        low, high = int(b.l[a : i + 1].min()), int(b.h[a : i + 1].max())
        moved = side * (b.c[i] - opened[i])  # negative when the aggressors got somewhere
        place = (b.c[i] - low) / max(high - low, 1)
        place = place if side > 0 else 1 - place
        if (moved < 0 and typical[i] > t.low) or place < 0.5:
            continue
        s = slice(b.first[a], b.first[i + 1])
        reach = max(int((high - low) * t.absorb_zone), 1)
        zone = b.price[s] <= low + reach if side > 0 else b.price[s] >= high - reach
        volume, total = int(b.cell_volume[s][zone].sum()), int(b.volume[a : i + 1].sum())
        if volume / max(total, 1) < t.absorb_share:
            continue
        near = b.l[a : i + 1] <= low + reach if side > 0 else b.h[a : i + 1] >= high - reach
        z = (low, low + reach) if side > 0 else (high - reach, high)
        out.append(Event("absorción", side, int(i), int(a), *map(float, z), {
            "volume": volume, "share": volume / total, "tests": int(near.sum()), "delta": float(push[i]), "force": float(force[i]),
            "progress": float(-moved), "rejection": float(place), "seconds": float((b.end[i] - b.start[a]) / 1e9),
            "at_extreme": bool(low <= b.l[max(0, a - t.extreme) : a].min(initial=low)) if side > 0
            else bool(high >= b.h[max(0, a - t.extreme) : a].max(initial=high)),
        }))  # fmt: skip
    return out


def exhaustion(b: Bars, t: Thresholds = Thresholds()) -> list[Event]:  # noqa: B008
    """A new extreme on weak volume and weaker aggression than the previous extreme, then a bar against it."""
    volume, out = percentile(b.volume, t.window, t.minimum), []
    for sign, x in ((1, b.h), (-1, -b.l)):
        flow = (b.buy if sign > 0 else b.sell).astype(float)
        last = None
        for i in range(t.minimum, len(b) - 1):
            if x[i] <= x[max(0, i - t.extreme) : i].max():
                continue
            weaker = last is not None and flow[i] < flow[last] and b.volume[i] < b.volume[last]
            last = i
            j = i + 1
            against = sign * (b.c[j] - b.o[j]) < 0 and sign * b.delta[j] < 0 and x[j] <= x[i]
            if weaker and volume[i] <= 0.5 and against:
                edge = float(b.h[i] if sign > 0 else b.l[i])
                out.append(Event("agotamiento", -sign, j, i, min(edge, float(b.c[j])), max(edge, float(b.c[j])), {
                    "volume_percentile": float(volume[i]), "aggression": float(flow[i]), "opposing": float(-sign * b.delta[j])}))  # fmt: skip
    return sorted(out, key=lambda e: (e.known, e.side))


def initiative(b: Bars, t: Thresholds = Thresholds()) -> list[Event]:  # noqa: B008
    """Aggression, volume and movement all in one direction, closing strong and beyond the previous range."""
    e, d = effort_result(b, t), b.delta
    out = []
    for i in np.flatnonzero(
        (e["effort"] >= t.high) & (e["result"] >= t.high) & (e["relative_volume"] >= t.high)
    ):
        s = int(np.sign(d[i]))
        place = e["close_location"][i] if s > 0 else 1 - e["close_location"][i]
        past = slice(max(0, i - t.extreme), i)
        beyond = b.c[i] > b.h[past].max() if s > 0 else b.c[i] < b.l[past].min()
        if place >= t.close_strong and beyond:
            out.append(Event("iniciativa", s, int(i), int(i), float(b.l[i]), float(b.h[i]), {
                "delta": float(d[i]), "effort": float(e["effort"][i]), "result": float(e["result"][i]), "ticks": float(e["move"][i])}))  # fmt: skip
    return out


def divergence(b: Bars, t: Thresholds = Thresholds()) -> list[Event]:  # noqa: B008
    """Price makes a new extreme while cumulative delta does not. Context only, never an entry by itself."""
    cvd, out = np.cumsum(b.delta), []
    for sign, x in ((1, b.h), (-1, -b.l)):
        for i in range(t.extreme, len(b)):
            w = slice(i - t.extreme, i)
            k = i - t.extreme + int(np.argmax(x[w]))
            if x[i] > x[k] and sign * cvd[i] < sign * cvd[k]:
                out.append(Event("divergencia", -sign, i, k, float(min(b.l[k], b.l[i])), float(max(b.h[k], b.h[i])), {
                    "price_ticks": float(x[i] - x[k]), "cvd_change": float(cvd[i] - cvd[k])}))  # fmt: skip
    return sorted(out, key=lambda e: (e.known, e.side))


def trapped(b: Bars, t: Thresholds = Thresholds()) -> list[Event]:  # noqa: B008
    """Aggression piles up in a narrow range without progress, then price leaves the other way with opposite delta."""
    n = t.congestion
    if len(b) <= n:
        return []
    top = np.r_[np.full(n - 1, np.nan), np.lib.stride_tricks.sliding_window_view(b.h, n).max(1)]
    low = np.r_[np.full(n - 1, np.nan), np.lib.stride_tricks.sliding_window_view(b.l, n).min(1)]
    height = np.r_[np.full(n - 1, np.nan), percentile((top - low)[n - 1 :], t.window, t.minimum)]
    push = rolling_sum(b.delta, n)
    force, out, busy = percentile(np.abs(push), t.window, t.minimum), [], -1
    for i in np.flatnonzero((height <= t.congestion_range) & (force >= t.high)):
        side = -int(np.sign(push[i]))
        if i <= busy:
            continue
        for j in range(i + 1, min(i + 1 + t.release, len(b))):
            wrong = b.c[j] < low[i] if side > 0 else b.c[j] > top[i]
            if wrong:
                break
            if (b.c[j] > top[i] if side > 0 else b.c[j] < low[i]) and side * b.delta[j] > 0:
                a = i - n + 1
                out.append(Event("posibles atrapados", side, j, int(a), float(low[i]), float(top[i]), {
                    "delta": float(push[i]), "volume": int(b.volume[a : i + 1].sum()), "bars": int(j - a + 1), "ticks": float(top[i] - low[i]),
                    "release_ticks": float(side * (b.c[j] - (top[i] if side > 0 else low[i])))}))  # fmt: skip
                busy = j
                break
    return out


def finished_auction(b: Bars, t: Thresholds = Thresholds()) -> list[Event]:  # noqa: B008
    """In a range tested several times, trading dries up at the extreme and the other side answers."""
    out = []
    for i in range(t.range_bars, len(b)):
        w = slice(i - t.range_bars, i)
        high, low = int(b.h[w].max()), int(b.l[w].min())
        height = high - low
        if height < 4 or abs(b.c[i - 1] - b.o[i - t.range_bars]) > 0.5 * height:
            continue  # it travelled, so it was not a range
        near = max(int(0.1 * height), 1)
        for side in (-1, 1):
            edge = high if side < 0 else low
            tests = (b.h[w] >= high - near) if side < 0 else (b.l[w] <= low + near)
            groups = int((np.diff(np.r_[0, tests.astype(int)]) == 1).sum())
            touch = (
                b.h[i] >= high - near and b.h[i] <= high + near
                if side < 0
                else b.l[i] <= low + near and b.l[i] >= low - near
            )
            if groups < t.range_tests or not touch or side * b.delta[i] <= 0 or side * (b.c[i] - b.o[i]) <= 0:
                continue
            s = slice(b.first[i], b.first[i + 1])
            p, v = b.price[s], b.cell_volume[s]
            rows = max(int(0.15 * (b.h[i] - b.l[i])), 1)
            tip = p > b.h[i] - rows if side < 0 else p < b.l[i] + rows
            typical = float(np.median(v[~tip])) if (~tip).any() else np.nan
            ratio = float(v[tip].mean()) / typical if typical else np.nan
            if ratio <= t.thin_extreme:
                out.append(Event("subasta terminada", side, i, i - t.range_bars, float(low), float(high), {
                    "tests": groups, "thin_ratio": ratio, "opposing": float(side * b.delta[i]), "edge": float(edge),
                    "targets": {"mitad": (high + low) / 2, "extremo opuesto": float(low if side < 0 else high)}}))  # fmt: skip
    return out


def failed_auction(b: Bars, value: dict, t: Thresholds = Thresholds()) -> list[Event]:  # noqa: B008
    """Price leaves a value area known beforehand and closes back inside before being accepted outside.

    `value` holds val, vah and poc of an earlier completed profile. Acceptance is its own event, so breakouts are not
    faded by default.
    """
    out, start, side, accepted = [], None, 0, False
    for i in range(len(b)):
        now = 1 if b.c[i] > value["vah"] else -1 if b.c[i] < value["val"] else 0
        if not now:
            accepted = False
        elif not accepted and (start is None or now != side):
            start, side = i, now
        if start is None:
            continue
        s = slice(start, i + 1)
        flow = float(side * b.delta[s].sum())
        edge = float(value["vah"] if side > 0 else value["val"])
        if not now:
            tip = float(b.h[s].max() if side > 0 else b.l[s].min())
            goal = value["val"] if side > 0 else value["vah"]
            out.append(Event("subasta fallida", -side, i, start, min(edge, tip), max(edge, tip), {
                "bars_outside": i - start, "aggression_outside": flow, "excursion": abs(tip - edge),
                "targets": {"POC": float(value["poc"]), "lado opuesto": float(goal)}}))  # fmt: skip
            start, side = None, 0
        elif i - start + 1 == t.accept:
            out.append(Event("aceptación fuera de valor", side, i, start, float(b.l[s].min()), float(b.h[s].max()), {
                "aggression_outside": flow, "volume": int(b.volume[s].sum())}))  # fmt: skip
            start, side, accepted = None, 0, True  # price must come back inside before another break counts
    return out


def double_distribution(b: Bars, t: Thresholds = Thresholds(), step=4) -> list[Event]:  # noqa: B008
    """Two accepted areas split by thin volume; then a quiet pullback to the newer one and renewed aggression."""
    out, used = [], set()
    for i in range(t.range_bars, len(b)):
        nodes = from_bars(b, 0, i + 1, step).nodes(share=t.distribution_share)
        parts = nodes["distributions"]
        if len(parts) != 2:
            continue
        gap = nodes["lvn"][0]
        above = b.c[: i + 1] > gap["high"]
        side = 1 if above[-1] else -1 if b.c[i] < gap["low"] else 0
        if not side:
            continue
        here = above if side > 0 else b.c[: i + 1] < gap["low"]
        left = np.flatnonzero(~here)
        broke = int(left[-1]) + 1 if len(left) else 0  # the last time price entered the newer area
        key = (side, broke)
        if key in used or broke < 5 or i - broke < 4:
            continue
        tail = slice(broke, i)
        x, against = (b.h, b.l) if side > 0 else (-b.l, -b.h)
        peak = broke + int(np.argmax(x[tail]))
        if i - peak < 2:
            continue
        edge = gap["high"] if side > 0 else -gap["low"]
        span = x[peak] - edge
        low = against[peak : i + 1].min()
        depth = (x[peak] - low) / max(span, 1)
        quiet = b.volume[peak + 1 : i].mean() / max(b.volume[max(broke - 2, 0) : peak + 1].mean(), 1)
        fades = side * b.delta[peak + 1 : i].sum() > -np.abs(b.delta[broke : peak + 1]).sum()
        turn = side * b.delta[i] > 0 and side * (b.c[i] - b.o[i]) > 0 and b.volume[i] >= b.volume[i - 1]
        if span > 4 and 0.5 <= depth <= 1.1 and quiet <= t.pullback and fades and turn:
            used.add(key)
            out.append(Event("doble distribución", side, i, broke, float(gap["low"]), float(gap["high"]), {
                "pullback": float(depth), "contraction": float(quiet), "first": parts[0 if side > 0 else 1],
                "second": parts[1 if side > 0 else 0], "invalid": float(gap["low"] if side > 0 else gap["high"]),
                "target": float(b.c[i] + side * span)}))  # fmt: skip
    return out


def low_volume_nodes(b: Bars, t: Thresholds = Thresholds(), step=4, every=5) -> list[Event]:  # noqa: B008
    """First return to a thin area left by a move, and whether it held.

    The profile is refreshed every few bars. A node is followed once price has moved away by a share of its width.
    """
    out, live, done = [], [], []
    for i in range(t.range_bars, len(b)):
        for n in list(live):
            side = n["side"]
            touch = b.l[i] < n["high"] if side > 0 else b.h[i] > n["low"]
            through = b.c[i] < n["low"] if side > 0 else b.c[i] > n["high"]
            if n["hit"] is None and touch:
                n["hit"] = i
            if n["hit"] is None:
                if i - n["born"] > t.lvn_retest:
                    live.remove(n)
                continue
            away = b.c[i] > n["high"] if side > 0 else b.c[i] < n["low"]
            kind = (
                "LVN aceptado"
                if through
                else "LVN rechazado"
                if away and side * b.delta[i] > 0 and i > n["hit"]
                else None
            )
            if kind:
                w = slice(n["hit"], i + 1)
                out.append(Event(kind, -side if through else side, i, n["born"], n["low"], n["high"], {
                    "width": n["high"] - n["low"], "deficit": n["deficit"], "bars_to_return": n["hit"] - n["born"],
                    "delta_inside": float(b.delta[w].sum())}))  # fmt: skip
                live.remove(n)
        if i % every:
            continue
        for x in from_bars(b, 0, i + 1, step).nodes(share=t.distribution_share)["lvn"]:
            low, high = float(x["low"]), float(x["high"] + step)
            side = 1 if b.c[i] > high else -1 if b.c[i] < low else 0
            away = b.c[i] - high if side > 0 else low - b.c[i]
            if not side or away < t.lvn_away * (high - low) or any(low <= d <= high for d in done):
                continue
            done.append(float(x["price"]))
            live.append(
                {"low": low, "high": high, "side": side, "born": i, "hit": None, "deficit": x["deficit"]}
            )
    return out


DETECTORS = {
    "absorción": absorption, "agotamiento": exhaustion, "iniciativa": initiative, "divergencia": divergence,
    "posibles atrapados": trapped, "subasta terminada": finished_auction, "doble distribución": double_distribution,
    "LVN": low_volume_nodes,
}  # fmt: skip


def scan(b: Bars, value: dict | None = None, t: Thresholds = Thresholds()) -> list[Event]:  # noqa: B008
    found = [e for f in DETECTORS.values() for e in f(b, t)]
    found += failed_auction(b, value, t) if value else []
    return sorted(found, key=lambda e: (e.known, e.kind, e.side))


def outcomes(b: Bars, events: list[Event], ahead=(5, 15, 30)) -> list[dict]:
    """What happened AFTER each event, in ticks in its direction. For evaluation only, never an input."""
    out = []
    for e in events:
        row = {}
        for n in ahead:
            j = e.known + n
            row[n] = float(e.side * (b.c[j] - b.c[e.known])) if j < len(b) else None
        out.append(row)
    return out


def precision(b: Bars, events: list[Event], ahead=15, cost_ticks=6.0) -> list[dict]:
    """Per pattern: how often price moved its way by more than the cost, next to the same count for all bars."""
    out = []
    every = {s: s * (b.c[ahead:] - b.c[:-ahead]) for s in (1, -1)}
    for kind, side in sorted({(e.kind, e.side) for e in events}):
        x = [o[ahead] for o in outcomes(b, [e for e in events if (e.kind, e.side) == (kind, side)], (ahead,))]
        x = np.array([v for v in x if v is not None])
        if len(x):
            out.append({"kind": kind, "side": side, "events": len(x), "mean_ticks": float(x.mean()), "hit": float((x > cost_ticks).mean()),
                        "false_positive": float((x <= cost_ticks).mean()), "base_hit": float((every[side] > cost_ticks).mean()),
                        "base_mean": float(every[side].mean())})  # fmt: skip
    return out


__all__ = ["DETECTORS", "Event", "Thresholds", "delta_table", "scan"]
