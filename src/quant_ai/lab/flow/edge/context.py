"""Market context as numbers. Each rule has a definition, a source and an on/off condition known at the decision time."""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_ai.lab.flow.edge.features import Day, _trailing

NS = 10**9
# name: (definition, how it splits). Cuts marked "diseño" are medians or terciles of the design day only.
DEFINITIONS = {
    "tendencia": ("|movimiento de 5 min| / suma de |movimientos de 1 s| en esos 5 min", "alta o baja según la mediana de diseño"),
    "volatilidad": ("desviación de los movimientos de 1 s en 5 min", "alta o baja según la mediana de diseño"),
    "liquidez": ("contratos medios en la mejor oferta durante 1 min", "alta o baja según la mediana de diseño"),
    "volumen_relativo": ("volumen de 1 min / promedio de los 5 min anteriores", "alto o bajo según la mediana de diseño"),
    "diferencial": ("precio de venta − precio de compra, en ticks", "alto o bajo según la mediana de diseño"),
    "hora": ("minutos desde la apertura", "primera media hora, medio, última media hora"),
    "vwap": ("(precio − VWAP) / desviación de 5 min", "sobre o bajo el VWAP"),
    "nivel_de_ayer": ("distancia al máximo o mínimo regular de ayer, el más cercano", "a 0.1% o menos, o lejos"),
    "ruptura": ("precio contra el máximo y mínimo del día hasta hace 1 min", "rompe hacia arriba, hacia abajo o dentro"),
}  # fmt: skip
MISSING = {
    "noticias, tasas y datos económicos": "3 días no traen eventos suficientes para medir ninguno",
    "geopolítica": "no hay una fuente con hora confiable",
    "dirección del mercado y otros mercados": "no hay ES ni bonos con libro para esos días",
    "condiciones macro": "no cambian dentro de 3 días",
}


def _open(ns: int) -> int:
    """9:30 in New York on that day, so an hour taken from the middle of a session keeps its real time."""
    day = pd.Timestamp(ns, tz="America/New_York").normalize()
    return (day + pd.Timedelta(hours=9, minutes=30)).value


def compute(d: Day, t: np.ndarray, extra: dict, previous: tuple[float, float] | None) -> dict[str, np.ndarray]:
    now = d.at(t)
    mid = d.mid[now]
    seconds = np.arange(d.start, t[-1] + NS, NS)
    m = d.mid[np.maximum(d.at(seconds), 0)]
    step = np.abs(np.diff(m, prepend=m[0]))
    c, c2 = np.cumsum(step), np.cumsum(step**2)
    s = (t - d.start) // NS
    walked, square = c[s] - c[s - 300], c2[s] - c2[s - 300]
    vol = np.sqrt(square / 300)
    total = np.concatenate([[0], np.cumsum(d.tsize, dtype=float)])  # every trade, also those whose side is unknown
    traded = lambda x: total[np.searchsorted(d.tts, x, "right")]  # noqa: E731
    minute = traded(t) - traded(t - 60 * NS)
    count = np.searchsorted(d.ts, t, "right") - np.searchsorted(d.ts, t - 60 * NS, "right")
    depth = (extra["depth"][np.searchsorted(d.ts, t, "right")] - extra["depth"][np.searchsorted(d.ts, t - 60 * NS, "right")]) / np.maximum(count, 1)
    pv = np.concatenate([[0], np.cumsum(d.tprice.astype(float) * d.tsize)])[np.searchsorted(d.tts, t, "right")]
    vwap = pv / np.maximum(traded(t), 1)
    high, low = np.maximum.accumulate(m)[s - 60], np.minimum.accumulate(m)[s - 60]
    near = np.full(len(t), np.nan)
    if previous:
        near = np.minimum(np.abs(mid - previous[0]), np.abs(mid - previous[1])) / mid
    return {
        "tendencia": np.abs(m[s] - m[s - 300]) / np.maximum(walked, 1e-9), "volatilidad": vol, "liquidez": depth,
        "volumen_relativo": minute / np.maximum(_trailing(minute, "mean"), 1e-9), "diferencial": (d.ask - d.bid)[now].astype(float),
        "hora": (t - _open(d.start)) / (60 * NS), "vwap": (mid - vwap) / np.maximum(vol * np.sqrt(300), 1e-9), "nivel_de_ayer": near,
        "ruptura": np.where(mid > high, 1.0, np.where(mid < low, -1.0, 0.0)),
    }  # fmt: skip


def cuts(c: dict) -> dict:
    return {k: float(np.nanmedian(c[k])) for k in ("tendencia", "volatilidad", "liquidez", "volumen_relativo", "diferencial")}


def regimes(c: dict, cut: dict) -> dict[str, np.ndarray]:
    """Boolean mask per named context."""
    out = {}
    for k, v in cut.items():
        out[f"{k}: alta"], out[f"{k}: baja"] = c[k] > v, c[k] <= v
    h = c["hora"]
    out |= {"hora: primera media hora": (h >= 0) & (h < 30), "hora: medio": (h >= 30) & (h < 360), "hora: última media hora": (h >= 360) & (h < 390)}
    out |= {"vwap: sobre": c["vwap"] > 0, "vwap: bajo": c["vwap"] <= 0}
    if np.isfinite(c["nivel_de_ayer"]).any():
        out |= {"nivel de ayer: cerca": c["nivel_de_ayer"] <= 0.001, "nivel de ayer: lejos": c["nivel_de_ayer"] > 0.001}
    out |= {"ruptura: arriba": c["ruptura"] > 0, "ruptura: abajo": c["ruptura"] < 0, "ruptura: dentro": c["ruptura"] == 0}
    return out


def model_inputs(c: dict) -> np.ndarray:
    """Context as model columns: levels, plus the signed ones as they are."""
    rows = [c[k] for k in ("tendencia", "volatilidad", "liquidez", "volumen_relativo", "diferencial", "vwap", "ruptura")]
    h = c["hora"]
    return np.nan_to_num(np.stack([*rows, h < 30, h >= 360, np.nan_to_num(c["nivel_de_ayer"], nan=1.0) <= 0.001]).astype(np.float32))
