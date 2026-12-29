"""Volume at price: point of control, value area, nodes, shape and what the auction did around value."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from quant_ai.lab.flow.bars import Bars

COVERAGE = 0.68  # from the Fabervaale video; other coverages are configurable
SHAPES = {
    "D": "un solo reparto centrado", "P": "volumen concentrado arriba", "b": "volumen concentrado abajo",
    "doble": "dos repartos separados por poco volumen", "múltiple": "tres o más repartos", "delgado": "avance con poco volumen repartido",
}  # fmt: skip


@dataclass(frozen=True)
class Profile:
    low: int  # price of the first row, in ticks
    volume: np.ndarray  # one row per `step` ticks
    step: int = 1

    @property
    def prices(self):
        return self.low + np.arange(len(self.volume)) * self.step

    @property
    def total(self):
        return float(self.volume.sum())

    def poc(self) -> int:
        """Row with the most volume; a tie goes to the row nearest the middle of the range."""
        best = np.flatnonzero(self.volume == self.volume.max())
        middle = (len(self.volume) - 1) / 2
        return int(self.prices[best[np.argmin(np.abs(best - middle))]])

    def value_area(self, coverage=COVERAGE) -> tuple[int, int]:
        """(VAL, VAH). Grows from the POC toward the side with more volume, one row at a time, until covered."""
        v, k = self.volume, (self.poc() - self.low) // self.step
        a = b = int(k)
        inside, need = v[k], coverage * v.sum()
        while inside < need - 1e-9:
            down, up = v[a - 1] if a else -1, v[b + 1] if b + 1 < len(v) else -1
            if up >= down:
                b += 1
                inside += up
            else:
                a -= 1
                inside += down
        return int(self.prices[a]), int(self.prices[b])

    def smooth(self, rows=None) -> np.ndarray:
        """Triangular average. Width defaults to 1/20 of the range so nodes do not depend on the tick size."""
        n = rows or max(len(self.volume) // 20, 1)
        w = np.r_[np.arange(1, n + 1), np.arange(n - 1, 0, -1)].astype(float)
        return np.convolve(np.pad(self.volume.astype(float), n - 1), w / w.sum(), "valid")

    def nodes(self, depth=0.5, share=0.1) -> dict:
        """High and low volume nodes.

        Two peaks are separate when the valley between them falls below `depth` of the smaller peak and each side holds at
        least `share` of the volume. The valley is the low volume node.
        """
        s = self.smooth()
        inner = np.r_[-1.0, s, -1.0]
        peaks = np.flatnonzero((inner[1:-1] > inner[:-2]) & (inner[1:-1] >= inner[2:])).tolist()
        while len(peaks) > 1:
            valleys = [a + int(np.argmin(s[a : b + 1])) for a, b in zip(peaks[:-1], peaks[1:], strict=True)]
            cut = np.r_[0, valleys, len(s)]
            held = [
                self.volume[a:b].sum() / max(self.total, 1) for a, b in zip(cut[:-1], cut[1:], strict=True)
            ]
            score = [s[v] / min(s[a], s[b]) for v, a, b in zip(valleys, peaks[:-1], peaks[1:], strict=True)]
            small = [k for k, h in enumerate(held) if h < share]
            if small:
                k = small[0]
                j = k if k < len(valleys) and (k == 0 or score[k] >= score[k - 1]) else k - 1
            elif max(score) > depth:
                j = int(np.argmax(score))
            else:
                break
            peaks.pop(j if s[peaks[j]] < s[peaks[j + 1]] else j + 1)
        valleys = [a + int(np.argmin(s[a : b + 1])) for a, b in zip(peaks[:-1], peaks[1:], strict=True)]
        cut = np.r_[0, valleys, len(s)].astype(int)
        lows = []
        for v, a, b in zip(valleys, peaks[:-1], peaks[1:], strict=True):
            edge = depth * min(s[a], s[b])
            x = y = v
            while x - 1 > a and s[x - 1] < edge:
                x -= 1
            while y + 1 < b and s[y + 1] < edge:
                y += 1
            lows.append({"price": int(self.prices[v]), "low": int(self.prices[x]), "high": int(self.prices[y]),
                         "deficit": float(1 - s[v] / min(s[a], s[b]))})  # fmt: skip
        return {
            "hvn": [int(self.prices[k]) for k in peaks], "lvn": lows,
            "distributions": [{"low": int(self.prices[a]), "high": int(self.prices[b - 1]), "poc": int(self.prices[k]),
                               "share": float(self.volume[a:b].sum() / max(self.total, 1))}
                              for a, b, k in zip(cut[:-1], cut[1:], peaks, strict=True)],
        }  # fmt: skip

    def describe(self, coverage=COVERAGE) -> dict:
        v, n = self.volume.astype(float), len(self.volume)
        val, vah = self.value_area(coverage)
        x = (np.arange(n) + 0.5) / n
        w = v / v.sum()
        mean = float(w @ x)
        sd = float(np.sqrt(w @ (x - mean) ** 2))
        nodes = self.nodes()
        place = (self.poc() - self.low + self.step / 2) / (n * self.step)
        width = (vah - val + self.step) / (n * self.step)
        count = len(nodes["distributions"])
        if count > 1:
            shape = "doble" if count == 2 else "múltiple"
        elif width > 0.62:
            shape = "delgado"
        elif place >= 0.6 and mean > 0.52:
            shape = "P"
        elif place <= 0.4 and mean < 0.48:
            shape = "b"
        else:
            shape = "D"
        return {
            "poc": self.poc(), "val": val, "vah": vah, "low": int(self.low), "high": int(self.prices[-1]), "volume": self.total,
            "vwap": float(w @ self.prices), "shape": shape, "poc_location": float(place), "upper_share": float(w[x > 0.5].sum()),
            "skew": float(w @ (x - mean) ** 3 / sd**3) if sd > 0 else 0.0, "value_width": float(width),
            "density": self.total / n, "concentration": float((w**2).sum() * n), **nodes,
        }  # fmt: skip


def from_cells(price, volume, step=1) -> Profile:
    row = np.asarray(price, np.int64) // step
    low = int(row.min())
    return Profile(low * step, np.bincount(row - low, np.asarray(volume, float)), step)


def from_bars(b: Bars, start=0, end=None, step=1) -> Profile:
    end = len(b) if end is None else end
    s = slice(b.first[start], b.first[end])
    return from_cells(b.price[s], b.cell_volume[s], step)


def estimated(high, low, volume, step=1) -> Profile:
    """ESTIMATE from candles: each candle's volume spread evenly over its range. Never mixed with observed profiles."""
    high, low, volume = (np.asarray(x) for x in (high, low, volume))
    a, b = low // step, high // step
    base = int(a.min())
    edge = np.zeros(int(b.max()) - base + 2)
    each = volume / (b - a + 1)
    np.add.at(edge, a - base, each)
    np.add.at(edge, b - base + 1, -each)
    return Profile(base * step, np.maximum(np.cumsum(edge)[:-1], 0), step)


def overlap(a: tuple[int, int], b: tuple[int, int]) -> float:
    """Shared part of two value areas over the smaller one."""
    common = min(a[1], b[1]) - max(a[0], b[0])
    return max(common, 0) / max(min(a[1] - a[0], b[1] - b[0]), 1)


def join(profiles: list[Profile]) -> Profile:
    step = profiles[0].step
    if any(p.step != step for p in profiles):
        raise ValueError("los perfiles tienen filas de distinto tamaño")
    return from_cells(
        np.concatenate([p.prices for p in profiles]), np.concatenate([p.volume for p in profiles]), step
    )


def merge_sessions(profiles: list[Profile], least=0.6, coverage=COVERAGE) -> list[dict]:
    """Join neighbouring completed sessions while the new value area overlaps the running composite."""
    out: list[dict] = []
    for k, p in enumerate(profiles):
        if out and overlap(out[-1]["profile"].value_area(coverage), p.value_area(coverage)) >= least:
            out[-1] = {"sessions": [*out[-1]["sessions"], k], "profile": join([out[-1]["profile"], p])}
        else:
            out.append({"sessions": [k], "profile": p})
    return out


def migration(old: dict, new: dict, least=0.6) -> dict:
    """Bias from two completed profiles. Overlapping value is neutral."""
    shared = overlap((old["val"], old["vah"]), (new["val"], new["vah"]))
    moves = [np.sign(new[k] - old[k]) for k in ("poc", "val", "vah")]
    up, down = all(m > 0 for m in moves), all(m < 0 for m in moves)
    bias = "neutral" if shared >= least or not (up or down) else "alcista" if up else "bajista"
    return {"bias": bias, "overlap": shared, "poc_move": new["poc"] - old["poc"]}


def developing(b: Bars, coverage=COVERAGE, step=1) -> dict[str, np.ndarray]:
    """POC, value area and VWAP after each bar, using only bars completed by then."""
    low = int(b.l.min()) // step
    v = np.zeros(int(b.h.max()) // step - low + 1)
    out = {k: np.zeros(len(b)) for k in ("poc", "val", "vah", "vwap")}
    money = total = 0.0
    for i in range(len(b)):
        s = slice(b.first[i], b.first[i + 1])
        np.add.at(v, b.price[s] // step - low, b.cell_volume[s])
        used = np.flatnonzero(v)
        p = Profile((low + used[0]) * step, v[used[0] : used[-1] + 1], step)
        out["poc"][i] = p.poc()
        out["val"][i], out["vah"][i] = p.value_area(coverage)
        money += float((b.price[s] * b.cell_volume[s]).sum())
        total += float(b.cell_volume[s].sum())
        out["vwap"][i] = money / total
    return out


def auction_state(b: Bars, value: tuple[int, int], accept=10, window=20) -> list[str]:
    """Label each bar against a value area known before the session (or before the bar).

    Acceptance needs `accept` closes in a row outside. `accept` and `window` are experimental.
    """
    val, vah = value
    out, outside, side, before = [], 0, 0, 0
    for i in range(len(b)):
        now = 1 if b.c[i] > vah else -1 if b.c[i] < val else 0
        outside = outside + 1 if now and now == side else int(now != 0)
        w = slice(max(0, i - window + 1), i + 1)
        flow, total = b.delta[w].sum(), max(b.volume[w].sum(), 1)
        if now == 0:
            label = ("subasta fallida" if side and before < accept else "rechazo de valor" if side else
                     "equilibrio" if abs(flow) / total < 0.05 else "subasta en rango")  # fmt: skip
        elif outside >= accept:
            strong = now * flow / total > 0.05
            label = (
                ("iniciativa compradora" if now > 0 else "iniciativa vendedora")
                if strong
                else "aceptación de valor nuevo"
            )
            if outside >= 3 * accept:
                label = "tendencia en desarrollo"
        else:
            label = "descubrimiento de precio" if outside > 1 else "desequilibrio"
        out.append(label)
        side, before = now, outside
    return out
