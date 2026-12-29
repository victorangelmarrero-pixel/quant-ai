"""Liquidity sweep + inverse fair value gap on one-minute futures bars (docs/ifvg_preregistration.md).

Only the long rule is written; shorts run the same code on mirrored prices. Every level carries the minute at which it
became known, and a setup only reads bars that finished before its confirmation minute, so signals cannot repaint.
Minute 0 is 18:00 New York on the previous evening; 930 is 09:30 and 1320 is 16:00.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.data.calendar import NY
from quant_ai.lab.data import MINUTES, DataError, Sessions, dataset_meta, front_by_day
from quant_ai.lab.space import Space, config_hash
from quant_ai.lab.specs import Instrument

VERSION = "ifvg-1"
DAY, OPEN, LONDON = 1380, 930, 540
SESSION_LEVELS = ("día anterior", "sesión anterior", "Asia", "Londres")
SPACE = Space(
    ("velas", "ventana", "niveles", "entrada", "stop", "objetivo", "por_dia"),
    ((1, 3, 5), (30, 60), ("sesión", "estructura", "todos"),
     ("confirmación", "primer retest", "mitad", "borde", "retest confirmado"), ("barrido", "gap", "estructura"),
     ("1R", "1.5R", "2R", "liquidez", "parcial"), (1, 2)),
)  # fmt: skip
REFERENCE = {"velas": 5, "ventana": 60, "niveles": "todos", "entrada": "confirmación", "stop": "barrido",
             "objetivo": "2R", "por_dia": 1}  # fmt: skip


@dataclass(frozen=True)
class Assumptions:
    """Experimental numbers that the source does not give. Changing one is a new experiment."""

    swing: int = 3  # five-minute candles on each side
    near: float = 0.0002  # equal lows and trendline tolerance, as a fraction of price
    min_gap: float = 0.0001
    gap_age: int = 60  # minutes before the sweep
    buffer: float = 0.0001
    expires: int = 30  # minutes an entry order waits
    last_signal: int = 1260  # 15:00
    flat_before_close: int = 5
    budget: float = 200.0
    max_contracts: int = 20


@dataclass(frozen=True)
class Days:
    """Whole trading days in ticks. `prev` holds the held contract's previous day high/low and regular high/low."""

    dates: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray  # noqa: E741
    c: np.ndarray
    v: np.ndarray
    first: np.ndarray  # first minute with a real trade
    prev: np.ndarray
    close_min: np.ndarray  # minutes of regular session (390 or 210)
    tick: float

    def __len__(self):
        return len(self.dates)

    def take(self, index) -> Days:
        return replace(self, **{k: np.array(getattr(self, k)[index]) for k in ARRAYS})

    def fingerprint(self) -> str:
        digest = hashlib.sha256(repr((self.tick, self.o.shape)).encode())
        for k in ARRAYS:
            digest.update(np.ascontiguousarray(getattr(self, k)).tobytes())
        return digest.hexdigest()[:24]


ARRAYS = ("dates", "o", "h", "l", "c", "v", "first", "prev", "close_min")


def build_days(df: pd.DataFrame, regular: Sessions) -> tuple[Days, dict]:
    """Full trading days for exactly the dates that passed validation in the regular-session dataset."""
    held = front_by_day(df)
    local = df["ts"].dt.tz_convert(NY)
    shifted = local.dt.tz_localize(None) + pd.Timedelta(hours=6)  # 18:00 becomes midnight of the trading day
    day = shifted.dt.normalize().to_numpy().astype("datetime64[D]")
    minute = (shifted.dt.hour * 60 + shifted.dt.minute).to_numpy()
    price = np.rint(df[["open", "high", "low", "close"]].to_numpy(float) / regular.tick).astype(np.int32)
    contract, volume = df["contract"].to_numpy(), np.nan_to_num(df["volume"].to_numpy(float))
    keep = (minute < DAY) & (price > 0).all(1)
    order = np.flatnonzero(keep)[np.argsort(day[keep], kind="stable")]
    days, starts = np.unique(day[order], return_index=True)
    where = {d: order[a:b] for d, a, b in zip(days, starts, np.r_[starts[1:], len(order)], strict=True)}
    n = len(regular)
    cube, vol = np.zeros((4, n, DAY), np.int32), np.zeros((n, DAY), np.float32)
    first, prev, good, missing = np.zeros(n, np.int32), np.zeros((n, 4), np.int32), np.ones(n, bool), []
    before = {b: a for a, b in zip(days[:-1], days[1:], strict=True)}
    for i, d in enumerate(regular.dates):
        k = held[d.item()]
        rows = where[d][contract[where[d]] == k]
        m = minute[rows]
        cube[:, i, m], vol[i, m] = price[rows].T, volume[rows]
        present = np.zeros(DAY, bool)
        present[m] = True
        first[i] = m.min()
        last = np.maximum.accumulate(np.where(present, np.arange(DAY), 0))
        carried = cube[3, i, last]
        for j in range(4):
            cube[j, i] = np.where(present, cube[j, i], carried)
        # The previous day that had regular trading in this same contract. A holiday stub is skipped.
        p = before.get(d)
        while p is not None:
            old = where[p][contract[where[p]] == k]
            if ((minute[old] >= OPEN) & (minute[old] < OPEN + 210)).sum() >= 100:
                break
            p = before.get(p) if (d - p).astype(int) < 7 else None
        if p is None:
            missing.append(str(d))
            continue
        cash = old[(minute[old] >= OPEN) & (minute[old] < OPEN + MINUTES)]
        prev[i] = price[old, 1].max(), price[old, 2].min(), price[cash, 1].max(), price[cash, 2].min()
    same = (cube[3, :, OPEN : OPEN + MINUTES] == regular.c)[:, :200].all(1)
    good &= same
    out = Days(regular.dates, *cube, vol, first, prev, regular.close_min, regular.tick).take(good)
    return out, {
        "sesiones_validas": int(good.sum()), "sin_dia_anterior_del_mismo_contrato": missing,
        "sesiones_excluidas": [{"fecha": str(d), "motivo": "no coincide con la sesión regular"} for d in regular.dates[~good]],
        "velas_invalidas": 0, "velas_duplicadas": 0,
    }  # fmt: skip


def save_days(root: Path, name: str, days: Days, report: dict, source: str, symbol: str) -> dict:
    folder = root / "datasets" / name
    folder.mkdir(parents=True, exist_ok=True)
    meta = {"name": name, "symbol": symbol, "source": source, "kind": "24h", "tick": days.tick, "synthetic": False,
            "fingerprint": days.fingerprint(), "sessions": len(days), "start": str(days.dates[0]),
            "end": str(days.dates[-1]), "report": report}  # fmt: skip
    old = folder / "meta.json"
    if old.exists() and json.loads(old.read_text())["fingerprint"] != meta["fingerprint"]:
        raise DataError(f"ya existe otro conjunto con el nombre {name}: usa un nombre nuevo")
    tmp = folder / "days.tmp.npz"
    np.savez_compressed(tmp, **{k: getattr(days, k) for k in ARRAYS}, tick=days.tick)
    tmp.replace(folder / "days.npz")
    old.write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    return meta


def load_days(root: Path, name: str) -> Days:
    """Every day, holdout included. Experiments must go through `vault.development` instead."""
    with np.load(root / "datasets" / name / "days.npz", allow_pickle=False) as z:
        d = Days(*(z[k] for k in ARRAYS), float(z["tick"]))
    if d.fingerprint() != dataset_meta(root, name)["fingerprint"]:
        raise DataError(f"los datos de {name} cambiaron desde que se importaron")
    return d


def candles(o, h, l, c, size: int):  # noqa: E741
    n = len(o) // size
    k = n * size
    return (o[:k:size], h[:k].reshape(n, size).max(1), l[:k].reshape(n, size).min(1), c[size - 1 : k : size])


def swing_lows(low, k: int, start: int = 0) -> np.ndarray:
    """Lower than the k candles before and not above the k after. Known only when candle i+k has closed."""
    n = len(low)
    if n < 2 * k + 1:
        return np.empty(0, int)
    w = np.lib.stride_tricks.sliding_window_view(low, 2 * k + 1)
    at = np.flatnonzero((w[:, k] < w[:, :k].min(1)) & (w[:, k] <= w[:, k + 1 :].min(1))) + k
    return at[at - k >= start]


@dataclass(frozen=True)
class Level:
    name: str
    price: float  # at minute `known`
    known: int
    slope: float = 0.0  # ticks per minute, for trendlines
    broken: int = DAY  # first minute that traded through it

    def at(self, minute):
        return self.price + self.slope * (minute - self.known)


def low_levels(o, h, l, c, first: int, prev_low: int, prev_cash_low: int, a: Assumptions) -> list[Level]:  # noqa: E741
    """Resting sell-side liquidity of one day, each with the minute it became known and the minute it was broken."""
    found = []
    if prev_low:
        found += [Level("día anterior", prev_low, 0), Level("sesión anterior", prev_cash_low, 0)]
    if first < LONDON:
        found.append(Level("Asia", int(l[first:LONDON].min()), LONDON))
    found.append(Level("Londres", int(l[max(first, LONDON) : OPEN].min()) if first < OPEN else 0, OPEN))
    low5 = candles(o, h, l, c, 5)[2]
    at = swing_lows(low5, a.swing, first // 5 + 1)
    known, price, minute = (at + a.swing + 1) * 5, low5[at].astype(float), at * 5
    for k in range(len(at)):
        found.append(Level("mínimo confirmado", price[k], int(known[k])))
        tolerance = a.near * price[k]
        for j in range(k - 1, -1, -1):  # equal lows with nothing below them in between
            if price[j] < price[k] - tolerance:
                break
            if abs(price[j] - price[k]) <= tolerance:
                found.append(Level("mínimos iguales", min(price[j], price[k]), int(known[k])))
                break
        if k >= 2 and price[k - 2] < price[k - 1] < price[k]:
            slope = (price[k] - price[k - 2]) / (minute[k] - minute[k - 2])
            if abs(price[k - 2] + slope * (minute[k - 1] - minute[k - 2]) - price[k - 1]) <= tolerance:
                found.append(
                    Level(
                        "línea de tendencia", price[k] + slope * (known[k] - minute[k]), int(known[k]), slope
                    )
                )
            found.append(Level("LRLR", price[k - 2], int(known[k])))
    out = []
    for x in found:
        if x.price <= 0:
            continue
        x_known = max(x.known, first)
        under = l[x_known:] < (x.price if not x.slope else x.at(np.arange(x_known, DAY)))
        hit = int(under.argmax()) if len(under) else 0
        out.append(replace(x, broken=x_known + hit if len(under) and under[hit] else DAY))
    return out


def group_of(name: str) -> str:
    return "sesión" if name in SESSION_LEVELS else "estructura"


@dataclass(frozen=True)
class Setup:
    """One sweep that ended in an inversion, described with what was known at minute `t`."""

    day: int
    t: int
    levels: tuple[str, ...]
    level: float
    swept: int
    low: int
    recovered: int
    below: int  # minutes that closed under the level
    lo: int
    hi: int
    formed: int
    structure: int | None
    targets: tuple[tuple[int, str], ...]  # resting liquidity above, nearest first


def find_setups(day, o, h, l, c, first, end, lows, highs, size, window, a) -> tuple[list[Setup], list[dict]]:  # noqa: E741
    """All confirmed setups of one day, plus the sweeps that never confirmed."""
    co, ch, cl, cc = candles(o, h, l, c, size)
    gap = np.zeros(len(ch), bool)
    gap[2:] = (cl[:-2] - ch[2:]) >= np.maximum(a.min_gap * np.abs(cl[:-2]), 1)
    gap[: first // size + 3] = False  # needs three real candles
    gaps = np.flatnonzero(gap)
    swings = swing_lows(cl, 2, first // size + 1)
    last = min(a.last_signal, end - 60)
    setups, failed = {}, []
    for x in lows:
        if not OPEN <= x.broken < last:
            continue
        s, done = x.broken, False
        for e in range(s // size, min((s + window) // size, last // size)):
            t = (e + 1) * size
            if t > s + window or t > last:
                break
            if cc[e] <= x.at(t - 1) or cc[e] <= co[e]:
                continue
            for g in gaps[(gaps < e) & ((gaps + 1) * size > s - a.gap_age)][::-1]:
                top = int(cl[g - 2])
                if cc[e] > top and (cc[g + 1 : e] <= top).all():
                    path = c[s:t] > x.at(np.arange(s, t))
                    known = swings[(swings + 3) * size <= t]
                    up = sorted(
                        {
                            (int(np.ceil(y.at(t))), y.name)
                            for y in highs
                            if y.known <= t <= y.broken and y.at(t) > cc[e]
                        }
                    )
                    new = Setup(day, t, (x.name,), float(x.at(s)), s, int(l[s:t].min()), s + int(path.argmax()),
                                int((~path).sum()), int(ch[g]), top, (int(g) + 1) * size,
                                int(cl[known[-1]]) if len(known) else None, tuple(up))  # fmt: skip
                    setups.setdefault(t, []).append(new)
                    done = True
                    break
            if done:
                break
        if not done:
            stop = min(s + window, DAY)
            failed.append({"level": x.name, "price": float(x.at(s)), "swept": s, "low": int(l[s:stop].min()),
                           "accepted": bool((c[s:stop] < x.at(np.arange(s, stop))).mean() > 0.5)})  # fmt: skip
    return [s for t in sorted(setups) for s in setups[t]], failed


def merge(setups: list[Setup], which: str) -> list[Setup]:
    """Setups of the chosen level group; several levels confirmed by the same candle are one setup, not several."""
    out = {}
    for s in setups:
        if which != "todos" and group_of(s.levels[0]) != which:
            continue
        old = out.get(s.t)
        if old is None:
            out[s.t] = s
        else:
            names = tuple(dict.fromkeys(old.levels + s.levels))
            keep = old if (old.low, old.swept) <= (s.low, s.swept) else s
            out[s.t] = replace(keep, levels=names)
    return list(out.values())


def enter(s: Setup, how: str, o, l, c, size: int, a: Assumptions, delay=0):  # noqa: E741
    """(bar, price, touched) of the entry, or (None, minute the order died, reason). A limit needs one tick through."""
    t = s.t if how == "retest confirmado" else s.t + delay
    if how == "confirmación":
        return t, int(o[t]), "mercado"
    limit = {"primer retest": s.hi, "retest confirmado": s.hi, "mitad": (s.hi + s.lo) // 2, "borde": s.lo}[
        how
    ]
    touched = False
    for b in range(t, s.t + a.expires):
        if not touched and l[b] < limit:
            touched = True
            if how != "retest confirmado":
                return b, limit, "límite"
        if (b + 1) % size == 0:
            start = b + 1 - size
            if c[b] < s.lo:
                return None, b + 1, "el gap falló antes de entrar"
            if touched and how == "retest confirmado" and start >= s.t and c[b] > s.hi and c[b] > o[start]:
                return b + 1 + delay, int(o[b + 1 + delay]), "mercado"
    return None, s.t + a.expires, "el precio no regresó al gap"


def leave(o, h, l, c, bar, entry, stop, target, market: bool, last: int, optimistic=False):  # noqa: E741
    """(exit bar, price, reason, ambiguous). Stop first when one candle reaches both. The stop never moves."""
    lows, highs = l[bar : last + 1] <= stop, h[bar : last + 1] > target
    if not market:
        highs[0] = False  # the high may have come before the fill
    s = int(lows.argmax()) if lows.any() else DAY
    g = int(highs.argmax()) if highs.any() else DAY
    if s == g == DAY:
        return last, int(c[last]), "cierre del día", False
    if g < s or (g == s and optimistic):
        return bar + g, target, "objetivo", g == s
    b = bar + s
    return b, int(min(o[b], stop)) if s else stop, "stop", g == s


class IfvgFamily:
    """One direction of the strategy. `rows` are daily dollars with whole contracts sized to the day's risk budget."""

    name, version, space, reference = "IFVG", VERSION, SPACE, REFERENCE

    def __init__(self, days: Days, inst: Instrument, side="largo", *, delay=0, optimistic=False,
                 assumptions: Assumptions | None = None, shared=None):  # fmt: skip
        if side not in ("largo", "corto"):
            raise ValueError("la dirección debe ser largo o corto")
        self.d, self.inst, self.side = days, inst, side
        self._how = {"delay": delay, "optimistic": optimistic}
        self.a = assumptions or Assumptions()
        self.dates = days.dates
        self.size = self.possible = self.space.size
        self.sign = 1 if side == "largo" else -1
        x = days
        self.bars = (x.o, x.h, x.l, x.c) if self.sign > 0 else (-x.o, -x.l, -x.h, -x.c)
        self._found = (
            shared if shared is not None else {}
        )  # detections do not depend on costs, delay or order
        self._paths: dict = {}

    def window(self, start, end):
        return type(self)(
            self.d.take(slice(start, end)), self.inst, self.side, assumptions=self.a, **self._how
        )

    def variant(self, *, costs=1.0, delay=0, optimistic=False):
        inst = self.inst.with_costs(self.inst.costs.scaled(costs))
        return type(self)(
            self.d,
            inst,
            self.side,
            delay=delay,
            optimistic=optimistic,
            assumptions=self.a,
            shared=self._found,
        )

    def end(self, i):
        return OPEN + int(self.d.close_min[i])

    def levels(self, i):
        """(sell-side below, buy-side above) in this family's own orientation."""
        key = ("niveles", i)
        if key not in self._found:
            d, first, end = self.d, int(self.d.first[i]), self.end(i)
            o, h, l, c = (x[i] for x in self.bars)  # noqa: E741
            up = lambda k: int(d.prev[i, k])  # noqa: E731
            if self.sign > 0:
                low, high = (up(1), up(3)), (up(0), up(2))
            else:
                low, high = (up(0), up(2)), (up(1), up(3))
            # Mirrored prices are negative; shift them so every level stays positive inside the finder.
            out = []
            for sign, (day, cash) in ((1, low), (-1, high)):
                bars = (o, h, l, c) if sign > 0 else (-o, -l, -h, -c)
                base = 0 if bars[3][first] > 0 else 2 * int(-bars[3][first])
                bars = tuple(np.where(np.arange(DAY) < first, bars[3][first], b) + base for b in bars)
                q = self.sign * sign
                got = low_levels(
                    *bars, first, q * day + base if day else 0, q * cash + base if day else 0, self.a
                )
                out.append([replace(x, price=sign * (x.price - base), slope=sign * x.slope) for x in got])
            self._found[key] = out[0], out[1], end
        return self._found[key]

    def detect(self, i, size, window):
        key = (i, size, window)
        if key not in self._found:
            lows, highs, end = self.levels(i)
            self._found[key] = find_setups(i, *(x[i] for x in self.bars), int(self.d.first[i]), end, lows, highs, size,
                                           window, self.a)  # fmt: skip
        return self._found[key]

    def setups(self, size, window, which):
        key = ("lista", size, window, which)
        if key not in self._found:
            got = ((i, merge(self.detect(i, size, window)[0], which)) for i in range(len(self.d)))
            self._found[key] = [(i, s) for i, s in got if s]
        return self._found[key]

    def found(self, q) -> list[tuple[int, list[Setup]]]:
        return self.setups(q["velas"], q["ventana"], q["niveles"])

    def path(self, s: Setup, q) -> dict:
        """What one setup would have done under one entry, stop and target, before sizing."""
        key = (s.day, s.t, s.low, s.lo, s.hi, q["velas"], q.get("entrada"), q.get("stop"), q["objetivo"])
        if key not in self._paths:
            self._paths[key] = self._path(s, q)
        return self._paths[key]

    def _path(self, s, q):
        o, h, l, c = (x[s.day] for x in self.bars)  # noqa: E741
        a, last = self.a, self.end(s.day) - self.a.flat_before_close - 1
        bar, entry, kind = enter(s, q["entrada"], o, l, c, q["velas"], a, self._how["delay"])
        if bar is None:
            return {"skip": kind, "until": entry}
        base = {"barrido": s.low, "gap": s.lo, "estructura": s.structure}[q["stop"]]
        if base is None:
            return {"skip": "no hay un mínimo confirmado para el stop", "until": s.t}
        stop = int(np.floor(base - max(a.buffer * abs(base), 1)))
        risk = entry - stop
        if risk < 2:
            return {"skip": "el precio ya pasó el stop", "until": bar}
        multiple = {"1R": 1.0, "1.5R": 1.5, "2R": 2.0, "parcial": 1.0}.get(q["objetivo"])
        near = entry + int(np.ceil(risk * multiple)) if multiple else None
        far, aim = near, q["objetivo"]
        if q["objetivo"] in ("liquidez", "parcial"):
            pick = next(((p, n) for p, n in s.targets if p >= entry + risk), None)
            if pick is None:
                return {"skip": "no hay liquidez a 1R o más", "until": s.t}
            far, aim = pick
            near = near if multiple else far
        legs = [
            leave(o, h, l, c, bar, entry, stop, x, kind == "mercado", last, self._how["optimistic"])
            for x in (near, far)
        ]
        return {
            "bar": bar,
            "entry": entry,
            "stop": stop,
            "risk": risk,
            "targets": (near, far),
            "aim": aim,
            "legs": legs,
        }

    def day_trades(self, setups, q, log=None):
        """Apply the daily rules in time order: one order or position at a time, trade limit and daily risk limit."""
        a, value = self.a, self.inst.tick * self.inst.multiplier
        budget, left, free, out = a.budget / q["por_dia"], a.budget, 0, []
        for s in setups:
            why, p = None, None
            if len(out) >= q["por_dia"]:
                why = "ya se usaron las operaciones del día"
            elif left <= 0:
                why = "se alcanzó el riesgo del día"
            elif s.t < free:
                why = "ya había una orden o posición"
            else:
                p = self.path(s, q)
                if "skip" in p:
                    why, free = p["skip"], max(free, p["until"])
            if why is None:
                cost = float(self.inst.cost(abs(p["entry"])))
                n = min(int(min(budget, left) // (p["risk"] * value + cost)), a.max_contracts)
                if n < 1:
                    why = "un contrato arriesga más que el presupuesto"
                    free = max(free, p["bar"])
            if why is None:
                split = (max(n // 2, 1), n - max(n // 2, 1)) if q["objetivo"] == "parcial" else (n, 0)
                gross = sum(
                    k * (leg[1] - p["entry"]) * value for k, leg in zip(split, p["legs"], strict=True)
                )
                used = [leg for k, leg in zip(split, p["legs"], strict=True) if k]
                end = max(used, key=lambda leg: leg[0])
                t = {"s": s, "p": p, "n": n, "split": split, "gross": gross, "cost": n * cost, "net": gross - n * cost,
                     "exit_bar": end[0], "reason": end[2], "ambiguous": any(x[3] for x in used),
                     "exit": sum(k * leg[1] for k, leg in zip(split, p["legs"], strict=True)) / n}  # fmt: skip
                out.append(t)
                free = end[0] + 1
                left = min(left, a.budget + sum(x["net"] for x in out))
            if log is not None:
                log.append((s, why, out[-1] if why is None else None))
        return out

    def _row(self, q):
        shape = (4, len(self.d))
        net, count, cost, doubt = np.zeros(shape, np.float64)
        for i, setups in self.found(q):
            for t in self.day_trades(setups, q):
                net[i] += t["net"]
                count[i] += 1
                cost[i] += t["cost"]
                doubt[i] += t["ambiguous"]
        return net.astype(np.float32), count.astype(np.int16), cost.astype(np.float32), doubt.astype(np.int16)

    def custom(self, configs):
        from quant_ai.lab.families import Rows

        return Rows(*(np.stack(x) for x in zip(*(self._row(q) for q in configs), strict=True)))

    def rows(self, ids):
        return self.custom([self.config(i) for i in ids])

    def chunks(self, parts=1, batch=90):
        for k in range(0, self.size, batch):
            ids = np.arange(k, min(k + batch, self.size))
            yield ids, self.rows(ids)
            if (k + batch) % 450 == 0:
                self._paths.clear()

    def config(self, i):
        return self.space.config(int(i))

    def neighbours(self, i, radius=1):
        return self.space.neighbours(int(i), radius)

    def market(self, i):
        d, cash = self.d, slice(OPEN, OPEN + MINUTES)
        f = pd.DataFrame({"open": d.o[:, OPEN], "high": d.h[:, cash].max(1), "low": d.l[:, cash].min(1),
                          "close": d.c[:, OPEN + MINUTES - 1]}) * d.tick  # fmt: skip
        return f.assign(volume=d.v[:, cash].sum(1), date=d.dates), 0

    def price(self, ticks):
        return None if ticks is None else self.sign * float(ticks) * self.d.tick

    def describe(self, t) -> dict:
        s, p, price = t["s"], t["p"], self.price
        o, h, l, c = (x[s.day] for x in self.bars)  # noqa: E741
        held = slice(p["bar"], t["exit_bar"] + 1)
        return {
            "date": str(self.d.dates[s.day]), "side": self.side, "entry_time": clock(p["bar"]),
            "exit_time": clock(t["exit_bar"]), "entry": price(p["entry"]), "exit": price(t["exit"]), "stop": price(p["stop"]),
            "target": price(p["targets"][1]), "quantity": float(t["n"]), "gross": t["gross"], "cost": t["cost"],
            "net": t["net"], "reason": t["reason"], "ambiguous": bool(t["ambiguous"]), "session": s.day,
            "entry_bar": p["bar"], "exit_bar": t["exit_bar"], "r": t["net"] / (t["n"] * p["risk"] * self.inst.tick * self.inst.multiplier),
            "mfe_r": (int(h[held].max()) - p["entry"]) / p["risk"], "mae_r": (p["entry"] - int(l[held].min())) / p["risk"],
            "level": ", ".join(shown(n, self.side == "corto") for n in s.levels), "aim": p["aim"],
        }  # fmt: skip

    def ledger(self, i, config=None):
        q = config or self.config(i)
        return [self.describe(t) for _, setups in self.found(q)
                for t in self.day_trades(setups, q)]  # fmt: skip

    def explain(self, i: int, q: dict) -> dict:
        """Everything the rule saw on one day: levels, sweeps, inversions, and why each was taken or not."""
        price, (setups, failed), log = self.price, self.detect(i, q["velas"], q["ventana"]), []
        self.day_trades(merge(setups, q["niveles"]), q, log)
        lows, highs, _ = self.levels(i)

        def name(n, target=False):
            return shown(n, (self.side == "corto") != target)

        def level(x, kind):
            return {"name": name(x.name, kind == "objetivo"), "side": kind, "price": price(x.price), "known": clock(x.known),
                    "broken": clock(x.broken) if x.broken < DAY else None}  # fmt: skip

        return {
            "date": str(self.d.dates[i]), "side": self.side, "config": q,
            "levels": [level(x, "por barrer") for x in lows if x.known <= self.a.last_signal and x.broken >= OPEN]
            + [level(x, "objetivo") for x in highs if x.known <= self.a.last_signal and x.broken >= OPEN],
            "setups": [{
                "confirmed": clock(s.t), "levels": [name(n) for n in s.levels], "level": price(s.level), "swept": clock(s.swept),
                "extreme": price(s.low), "depth": abs(price(s.low) - price(s.level)), "minutes_beyond": s.below,
                "recovered": clock(s.recovered), "gap": sorted((price(s.lo), price(s.hi))), "gap_formed": clock(s.formed),
                "targets": [{"price": price(x), "name": name(n, True)} for x, n in s.targets[:5]],
                "accepted": why is None, "why": why, "trade": None if t is None else self.describe(t),
            } for s, why, t in log],
            "failed": [{**f, "level": name(f["level"]), "price": price(f["price"]), "low": price(f["low"]), "swept": clock(f["swept"])}
                       for f in failed if q["niveles"] in ("todos", group_of(f["level"]))],
        }  # fmt: skip

    def identity(self, i):
        return config_hash(f"{self.name}-{self.side}", self.version, self.d.fingerprint(),
                           {**self.inst.to_dict(), **self.a.__dict__}, self.config(i))  # fmt: skip


def shown(name: str, high: bool) -> str:
    """Level name for the screen. Detection mirrors prices, so a high is stored under the name of a low."""
    return name.replace("mínimo", "máximo") if high else name


def clock(minute: int) -> str:
    m = (minute + 18 * 60) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


__all__ = ["Assumptions", "Days", "IfvgFamily", "REFERENCE", "SPACE", "build_days"]
