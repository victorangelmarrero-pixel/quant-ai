"""Strategies A to J: what each needs, whether it could be tested, and how its conditions read one real day.

Three sample days show that the machinery works. They cannot say whether a strategy makes money, so no result from them
is ever added up into a profit figure.
"""

from __future__ import annotations

from dataclasses import asdict

import numpy as np
import pandas as pd

from quant_ai.lab.flow import bars, depth, detect, profile

TESTED, WAITING = "PROBADA", "FALTAN DATOS"
CATALOG = {
    "A": ("IFVG original", 1, TESTED, "barrido, inversión del gap y objetivo de liquidez"),
    "B": (
        "IFVG + perfil de volumen",
        2,
        "PROBADA CON ESTIMACIÓN",
        "A más la posición frente al valor de ayer",
    ),
    "C": ("IFVG + footprint", 2, WAITING, "A más venta agresiva que no avanza y compra que responde"),
    "D": (
        "IFVG + libro de órdenes",
        3,
        WAITING,
        "A más compra mostrada que persiste o se repone y menos resistencia arriba",
    ),
    "E": ("Confluencia completa", 3, WAITING, "A más perfil, footprint, absorción o agotamiento y libro"),
    "F": ("Subasta fallida", 2, "PROBADA CON ESTIMACIÓN", "sale del valor, no es aceptado y regresa"),
    "G": ("Doble distribución", 2, WAITING, "ruptura, zona fina, segundo reparto y retroceso débil"),
    "H": ("Participantes atrapados", 2, WAITING, "agresión en congestión sin avance y salida contraria"),
    "I": ("Continuación en nodo de bajo volumen", 2, WAITING, "regreso a la zona fina y rechazo"),
    "J": ("Momentum de order flow", 2, WAITING, "iniciativa con ejecuciones grandes que avanzan"),
}
EVENT_OF = {
    "F": "subasta fallida",
    "G": "doble distribución",
    "H": "posibles atrapados",
    "I": "LVN rechazado",
    "J": "iniciativa",
}
NEEDED = {1: "velas", 2: "operaciones con lado agresor (trades)", 3: "libro de órdenes completo (mbo)"}


def catalog(days_with_book: int) -> list[dict]:
    return [{"id": k, "name": n, "tier": t, "status": s, "rule": r, "needs": NEEDED[t],
             "available": "10 años" if t == 1 else f"{days_with_book} días de muestra"} for k, (n, t, s, r) in CATALOG.items()]  # fmt: skip


class Day:
    """One real session with everything the detectors need, computed once."""

    def __init__(self, raw: dict, seconds=60, value: dict | None = None):
        self.raw, self.start, self.seconds = raw, raw["start"], seconds
        end = self.start + 390 * 60 * 10**9
        self.bars = bars.build(raw["trades"], self.start, "tiempo", seconds, raw["report"]["tick"], until=end)
        self.value = value
        self.events = detect.scan(self.bars, value)
        self.large = bars.large_trades(raw["trades"], self.start)
        self.levels = depth.behaviour(raw["depth"], raw["events"])
        self.book = depth.path(raw["depth"])
        self.effort = detect.effort_result(self.bars)

    def conditions(self, second: int, side: int, entry: float) -> list[dict]:
        """Every confirmation as it stood `second` seconds after the open. `entry` in ticks."""
        k = int(second // self.seconds)  # bars closed by then
        past = [e for e in self.events if k - 15 * 60 // self.seconds <= e.known < k]
        out = []

        def add(name, group, ok, detail):
            out.append(
                {"name": name, "group": group, "passed": None if ok is None else bool(ok), "detail": detail}
            )

        if self.value:
            val, vah = self.value["val"], self.value["vah"]
            add("Regresa hacia el valor de ayer", "perfil", entry < val if side > 0 else entry > vah,
                f"valor de ayer {val * 0.25:,.2f} a {vah * 0.25:,.2f}")  # fmt: skip
        else:
            add(
                "Regresa hacia el valor de ayer",
                "perfil",
                None,
                "no hay operaciones reales de la sesión anterior",
            )
        if k:
            p = profile.from_bars(self.bars, 0, k).describe()
            add(
                "Del lado favorable del POC de hoy",
                "perfil",
                side * (entry - p["poc"]) > 0,
                f"POC hasta ese momento {p['poc'] * 0.25:,.2f}",
            )
        for kind, group in (
            ("absorción", "footprint"),
            ("agotamiento", "footprint"),
            ("posibles atrapados", "footprint"),
            ("iniciativa", "footprint"),
        ):
            mine = [e for e in past if e.kind == kind]
            add(f"{kind.capitalize()} a favor en los 15 minutos previos", group, any(e.side == side for e in mine),
                f"{sum(e.side == side for e in mine)} a favor y {sum(e.side != side for e in mine)} en contra")  # fmt: skip
        if k >= 3:
            d = int(self.bars.delta[k - 3 : k].sum())
            add("Agresión a favor en las últimas 3 barras", "footprint", side * d > 0, f"delta {d:+,}")
        s = min(max(int(second) - 1, 0), len(self.book) - 1)
        x = self.book["imbalance"][s]
        add(
            "Camino más fácil a favor en el libro",
            "libro",
            None if np.isnan(x) else side * x > 0.15,
            "libro incompleto" if np.isnan(x) else f"desequilibrio {x:+.2f}",
        )
        near = self.levels[
            (self.levels["known"] < second)
            & (self.levels["known"] >= second - 900)
            & (self.levels["side"] == ("bid" if side > 0 else "ask"))
        ]
        held = near[near["kind"].isin(["absorbente", "reposición"])]
        add(
            "Liquidez que aguantó o se repuso a favor",
            "libro",
            len(held) > 0,
            f"{len(held)} niveles en 15 minutos",
        )
        big = self.large[(self.large["second"] < second) & (self.large["second"] >= second - 300)]
        net = int((big["side"] * big["size"]).sum())
        add(
            "Ejecuciones grandes a favor en 5 minutos",
            "footprint",
            side * net > 0,
            f"{net:+,} contratos netos",
        )
        return out

    def signals(self) -> list[dict]:
        out = []
        for name, kind in EVENT_OF.items():
            for e in self.events:
                if e.kind != kind:
                    continue
                if name == "J":
                    w = slice(self.bars.start[e.known], self.bars.end[e.known])
                    g = self.large[
                        (self.large["ts"] >= w.start)
                        & (self.large["ts"] < w.stop)
                        & (self.large["side"] == e.side)
                    ]
                    if not len(g):
                        continue
                out.append({"strategy": name, **asdict(e), "second": int((e.known + 1) * self.seconds)})
        return out


def previous_value(raw: dict | None) -> dict | None:
    """Real value area of an earlier session, or None when that session has no trades."""
    if raw is None:
        return None
    b = bars.build(raw["trades"], raw["start"], until=raw["start"] + 390 * 60 * 10**9)
    p = profile.from_bars(b).describe()
    return {k: p[k] for k in ("poc", "val", "vah")}


def table(day: Day) -> pd.DataFrame:
    return pd.DataFrame(day.signals())
