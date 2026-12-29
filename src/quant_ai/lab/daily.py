"""Daily-bar strategy families: signals at the close, fills at the next open, one position per strategy.

The families, their values and the simulator were fixed before any result (docs/strategy_lab_preregistration.md, C).
Every signal uses data up to that close only; `tests/test_lab_daily.py` checks it by cutting the future off.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai import indicators as ind
from quant_ai.lab.data import RESERVED_FROM, DataError
from quant_ai.lab.space import Space
from quant_ai.lab.specs import Costs, Instrument
from quant_ai.strategies.mean_reversion import MeanReversion, MeanReversionParams
from quant_ai.strategies.momentum import Momentum, MomentumParams
from quant_ai.strategies.trend import TrendFollowing, TrendParams

SYMBOLS = ("QQQ", "SPY", "IWM", "GLD", "TLT")
PAIRS = ("QQQ/SPY", "IWM/SPY", "GLD/TLT")
VERSION = "daily-1"
PAIR_STOP = 0.04  # of the stake
FIELDS = ("o", "h", "l", "c", "v")


@dataclass(frozen=True)
class Panel:
    """Aligned daily bars. Arrays have shape (symbols, days); a symbol that did not exist yet is NaN."""

    symbols: tuple[str, ...]
    dates: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray  # noqa: E741
    c: np.ndarray
    v: np.ndarray

    def __len__(self):
        return len(self.dates)

    def head(self, end: int) -> Panel:
        """An independent copy of the first `end` days."""
        return replace(
            self, dates=self.dates[:end].copy(), **{k: getattr(self, k)[:, :end].copy() for k in FIELDS}
        )

    def frame(self, symbol: str) -> pd.DataFrame:
        i = self.symbols.index(symbol)
        names = ("open", "high", "low", "close", "volume")
        return pd.DataFrame({n: getattr(self, k)[i] for n, k in zip(names, FIELDS, strict=True)})

    def fingerprint(self) -> str:
        digest = hashlib.sha256(repr(self.symbols).encode())
        for a in (self.dates, *(getattr(self, k) for k in FIELDS)):
            digest.update(np.ascontiguousarray(a).tobytes())
        return digest.hexdigest()[:24]


def panel_from_frames(frames: dict[str, pd.DataFrame], start: str) -> Panel:
    """Frames need ts, open, high, low, close, volume. Dates come from the first symbol; gaps are an error."""
    days = {s: pd.DatetimeIndex(f["ts"]).tz_convert("America/New_York").date for s, f in frames.items()}
    first = next(iter(frames))
    calendar = np.array([d for d in days[first] if str(d) >= start and d < RESERVED_FROM], "datetime64[D]")
    out = {k: np.full((len(frames), len(calendar)), np.nan) for k in FIELDS}
    for i, (symbol, f) in enumerate(frames.items()):
        d = np.array(days[symbol], "datetime64[D]")
        if len(np.unique(d)) != len(d):
            raise DataError(f"{symbol}: fechas repetidas")
        _, at, src = np.intersect1d(calendar, d, return_indices=True)
        if len(at) != len(calendar) - at[0]:
            raise DataError(f"{symbol}: faltan días después de su primer precio")
        for k, name in zip(FIELDS, ("open", "high", "low", "close", "volume"), strict=True):
            out[k][i, at] = f[name].to_numpy(float)[src]
        price = np.stack([out[k][i, at] for k in "ohlc"])
        if (
            not (price > 0).all()
            or (price[1] < price.max(0) - 1e-6).any()
            or (price[2] > price.min(0) + 1e-6).any()
        ):
            raise DataError(f"{symbol}: velas inválidas")
    return Panel(tuple(frames), calendar, **out)


def save_panel(root: Path, name: str, panel: Panel, source: str) -> dict:
    folder = root / "datasets" / name
    folder.mkdir(parents=True, exist_ok=True)
    meta = {"name": name, "symbol": ", ".join(panel.symbols), "source": source, "kind": "daily", "tick": 0.01,
            "synthetic": False, "fingerprint": panel.fingerprint(), "sessions": len(panel),
            "start": str(panel.dates[0]), "end": str(panel.dates[-1]),
            "report": {"sesiones_validas": len(panel), "sesiones_excluidas": [], "velas_duplicadas": 0,
                       "velas_invalidas": 0, "notas": "ajustado por splits, sin dividendos ni préstamo"}}  # fmt: skip
    old = folder / "meta.json"
    if old.exists() and json.loads(old.read_text())["fingerprint"] != meta["fingerprint"]:
        raise DataError(f"ya existe otro conjunto con el nombre {name}: usa un nombre nuevo")
    np.savez_compressed(folder / "panel.npz", dates=panel.dates, symbols=np.array(panel.symbols),
                        **{k: getattr(panel, k) for k in FIELDS})  # fmt: skip
    old.write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    return meta


def load_panel(root: Path, name: str) -> Panel:
    meta = json.loads((root / "datasets" / name / "meta.json").read_text())
    with np.load(root / "datasets" / name / "panel.npz", allow_pickle=False) as z:
        p = Panel(tuple(str(s) for s in z["symbols"]), z["dates"], *(z[k] for k in FIELDS))
    if p.fingerprint() != meta["fingerprint"]:
        raise DataError(f"los datos de {name} cambiaron desde que se importaron")
    return p


def etf(symbol: str, stake=1500.0) -> Instrument:
    costs = Costs(spread_ticks=1, slippage_ticks=1, rate=0.0002)
    return Instrument(symbol, 0.01, 1.0, costs, contracts=None, stake=stake)


# ---------------------------------------------------------------- signals
@dataclass
class Signals:
    """`enter` is +1, -1 or 0 at each close. Distances are dollars from the fill; NaN target means none."""

    enter: np.ndarray
    leave_long: np.ndarray
    leave_short: np.ndarray
    stop: np.ndarray
    target: np.ndarray | None = None
    trail: bool = False
    max_hold: int = 0  # days; 0 = no limit


def _atr(f, n=14):
    return ind.atr(f["high"], f["low"], f["close"], n).to_numpy()


def _side(long, short=None):
    long = np.nan_to_num(np.asarray(long, float)) > 0
    if short is None:
        return long.astype(np.int8)
    return long.astype(np.int8) - (np.nan_to_num(np.asarray(short, float)) > 0).astype(np.int8)


def _never(f):
    return np.zeros(len(f), bool)


def momentum(f, q):
    r = f["close"].pct_change(q["lookback"], fill_method=None)
    both = q["side"] == "ambas"
    return Signals(_side(r > 0, (r < 0) if both else None), (r <= 0).to_numpy(), (r >= 0).to_numpy(),
                   q["stop_atr"] * _atr(f))  # fmt: skip


def reversion(f, q):
    c = f["close"]
    z = (c - ind.sma(c, q["window"])) / c.rolling(q["window"], min_periods=q["window"]).std()
    long, short = z < -q["z"], z > q["z"]
    if q["trend_filter"] == "sí":
        up = c > ind.sma(c, 200)
        ready = ind.sma(c, 200).notna()
        long, short = long & up, short & ~up & ready
    return Signals(
        _side(long, short), (z >= 0).to_numpy(), (z <= 0).to_numpy(), 3 * _atr(f), max_hold=q["hold"]
    )


def averages(f, q):
    fast, slow = ind.sma(f["close"], q["fast"]), ind.sma(f["close"], q["slow"])
    wide = q["trail_atr"] or 4
    return Signals(_side(fast > slow, fast < slow), (fast <= slow).to_numpy(), (fast >= slow).to_numpy(),
                   wide * _atr(f), trail=q["trail_atr"] > 0)  # fmt: skip


def breakout(f, q):
    c, n, m = f["close"], q["entry_days"], q["exit_days"]
    top, bottom = f["high"].rolling(n).max().shift(1), f["low"].rolling(n).min().shift(1)
    long, short = c > top, c < bottom
    if q["volume_filter"] == "sí":
        busy = f["volume"] > ind.sma(f["volume"], 20).shift(1)
        long, short = long & busy, short & busy
    return Signals(_side(long, short), (c < f["low"].rolling(m).min().shift(1)).to_numpy(),
                   (c > f["high"].rolling(m).max().shift(1)).to_numpy(), 3 * _atr(f))  # fmt: skip


def contraction(f, q):
    """Narrowest range of the last n days, then the side where that day closed (or the opposite)."""
    rng = f["high"] - f["low"]
    narrow = rng <= rng.rolling(q["window"], min_periods=q["window"]).min()
    up = f["close"] > (f["high"] + f["low"]) / 2
    if q["side"] == "contraria":
        up = ~up
    return Signals(_side(narrow & up, narrow & ~up), _never(f), _never(f), 2 * _atr(f), max_hold=q["hold"])


def regime(f, q):
    """Long only while price is above its average and volatility is below its own one-year quantile."""
    c = f["close"]
    vol = np.log(c).diff().rolling(q["vol_window"]).std()
    calm = vol <= vol.rolling(252, min_periods=252).quantile(q["quantile"])
    on = calm & (c > ind.sma(c, q["average"]))
    return Signals(_side(on), (~on).to_numpy(), _never(f), 3 * _atr(f))


def existing(f, q):
    """The strategies that already live in the project, unchanged."""
    name, stop, tp = q["strategy"], q["stop_atr"], q["target_r"]
    strategy = {
        "tendencia": lambda: TrendFollowing(TrendParams(stop_atr=stop, tp_r=tp)),
        "reversión": lambda: MeanReversion(MeanReversionParams(stop_atr=stop)),
        "momentum": lambda: Momentum(MomentumParams(stop_atr=stop, tp_r=tp)),
    }[name]()
    x = strategy.compute(f)
    bools = {k: np.nan_to_num(x[k].to_numpy(float)) > 0 for k in ("exit_long", "exit_short")}
    target = x["tp_dist"].to_numpy(float) if "tp_dist" in x else None
    return Signals(_side(x["long_entry"], x["short_entry"]), bools["exit_long"], bools["exit_short"],
                   x["stop_dist"].to_numpy(float), target)  # fmt: skip


def ridge(f, q, *, refit=126, minimum=750):
    """Ridge regression of the next `horizon`-day move. Refitted twice a year on the past only.

    A sample is used only after its outcome is known (purge). The penalty is chosen inside the training part, on its
    last 20% after a gap, and scaling comes from the training part.
    """
    h, o, c = q["horizon"], f["open"].to_numpy(), f["close"]
    logc = np.log(c)
    vol = logc.diff().rolling(20).std()
    columns = [logc.diff(n) / (vol * np.sqrt(n)) for n in (1, 5, 20, 60, 120)]
    columns += [
        vol / logc.diff().rolling(60).std() - 1,
        (c / ind.sma(c, 50) - 1) / vol,
        (c / ind.sma(c, 200) - 1) / vol,
    ]
    x = np.column_stack([k.to_numpy() for k in columns])
    n = len(c)
    y = np.full(n, np.nan)
    if n > h + 1:
        y[: n - h - 1] = np.log(o[1 + h :] / o[1 : n - h]) / vol.to_numpy()[: n - h - 1]
    usable, enter = np.isfinite(x).all(1), np.zeros(n, np.int8)
    for start in range(refit, n, refit):
        past = np.flatnonzero(usable[: max(start - h - 1, 0)] & np.isfinite(y[: max(start - h - 1, 0)]))
        if len(past) < minimum:
            continue
        cut = int(len(past) * 0.8)
        inner, outer = past[: cut - h - 1], past[cut:]
        errors = {}
        for a in (1.0, 10.0, 100.0, 1000.0):
            predict = _fit(x[inner], y[inner], a)
            errors[a] = float(((predict(x[outer]) - y[outer]) ** 2).mean())
        predict = _fit(x[past], y[past], min(errors, key=errors.get))
        scale = predict(x[past]).std()
        block = np.arange(start, min(start + refit, n))
        block = block[usable[block]]
        guess = predict(x[block])
        enter[block] = np.where(np.abs(guess) > q["threshold"] * scale, np.sign(guess), 0)
    return Signals(enter, _never(f), _never(f), 3 * _atr(f), max_hold=h)


def _fit(x, y, alpha):
    mean, scale = x.mean(0), x.std(0)
    scale = np.where(scale > 1e-12, scale, 1)
    z = (x - mean) / scale
    beta = np.linalg.solve(z.T @ z + alpha * np.eye(z.shape[1]), z.T @ (y - y.mean()))
    return lambda new: y.mean() + ((new - mean) / scale) @ beta


FAMILIES = {
    "momentum": (momentum, Space(("symbol", "lookback", "side", "stop_atr"),
                                 (SYMBOLS, (20, 60, 120, 250), ("largo", "ambas"), (2, 4)))),
    "reversión": (reversion, Space(("symbol", "window", "z", "hold", "trend_filter"),
                                   (SYMBOLS, (3, 5, 10), (1.0, 1.5, 2.0), (5, 10), ("no", "sí")))),
    "medias": (averages, Space(("symbol", "fast", "slow", "trail_atr"),
                               (SYMBOLS, (10, 20, 50), (50, 100, 200), (0, 3, 5)), lambda q: q["fast"] < q["slow"])),
    "ruptura": (breakout, Space(("symbol", "entry_days", "exit_days", "volume_filter"),
                                (SYMBOLS, (20, 55, 100), (10, 20, 50), ("no", "sí")),
                                lambda q: q["exit_days"] <= q["entry_days"])),
    "contracción": (contraction, Space(("symbol", "window", "hold", "side"),
                                       (SYMBOLS, (4, 7, 10), (3, 5, 10), ("cierre", "contraria")))),
    "régimen": (regime, Space(("symbol", "average", "vol_window", "quantile"),
                              (SYMBOLS, (100, 200), (20, 60), (0.5, 0.7, 0.9)))),
    "existentes": (existing, Space(("symbol", "strategy", "stop_atr", "target_r"),
                                   (SYMBOLS, ("tendencia", "reversión", "momentum"), (1.5, 2.0, 3.0), (2.0, 3.0)),
                                   lambda q: q["strategy"] != "reversión" or q["target_r"] == 2.0)),
    "ridge": (ridge, Space(("symbol", "horizon", "threshold"), (SYMBOLS, (1, 5), (0.0, 0.5)))),
    "pares": (None, Space(("symbol", "lookback", "z", "exit_z", "hold"),
                          (PAIRS, (20, 60, 120), (1.5, 2.0, 2.5), (0.0, 0.5), (20, 40)))),
}  # fmt: skip


# ---------------------------------------------------------------- simulator
def simulate(
    f: pd.DataFrame, g: Signals, inst: Instrument, start: int, *, delay=0, optimistic=False
) -> list[dict]:
    """Trade list. Only fills on day `start` or later. Unknown order inside a day counts against us."""
    o, h, low, c = (f[k].tolist() for k in ("open", "high", "low", "close"))
    end = len(o)
    stop_d = g.stop
    enter = np.where(np.isfinite(stop_d) & (stop_d > 0), g.enter, 0)
    where = np.flatnonzero(enter)
    out, t = [], max(start - 1 - delay, 0)
    while True:
        k = np.searchsorted(where, t)
        if k == len(where) or where[k] + 1 + delay >= end:
            return out
        t = int(where[k])
        d, side, dist = t + 1 + delay, int(enter[t]), float(stop_d[t])
        entry = o[d]
        stop = entry - side * dist
        reach = float(g.target[t]) if g.target is not None and np.isfinite(g.target[t]) else None
        target = None if reach is None else entry + side * reach
        leave = g.leave_long if side > 0 else g.leave_short
        price = reason = None
        unknown = False
        for day in range(d, end):
            if day > d:
                if side * (o[day] - stop) <= 0:
                    price, reason = o[day], "stop con salto"
                elif target is not None and side * (o[day] - target) >= 0:
                    price, reason = target, "objetivo"
                elif leave[day - 1 - delay] and day - 1 - delay >= d:
                    price, reason = o[day], "señal"
                elif g.max_hold and day - d >= g.max_hold:
                    price, reason = o[day], "tiempo"
            if price is None:
                bad, good = (low[day], h[day]) if side > 0 else (h[day], low[day])
                hit = side * (bad - stop) <= 0
                win = target is not None and side * (good - target) >= 0
                unknown = hit and win
                if hit and not (optimistic and win):
                    price, reason = stop, "stop"
                elif win:
                    price, reason = target, "objetivo"
            if price is not None:
                break
            if g.trail:
                stop = max(stop, c[day] - dist) if side > 0 else min(stop, c[day] + dist)
        else:
            day, price, reason = end - 1, c[-1], "fin de datos"
        quantity = float(inst.quantity(entry / inst.tick))
        cost = float(inst.cost(entry / inst.tick))
        gross = side * (price - entry) * quantity
        out.append({"entry_day": d, "exit_day": day, "sign": side, "entry": entry, "exit": price, "quantity": quantity,
                    "gross": gross, "cost": cost, "net": gross - cost, "reason": reason, "ambiguous": unknown,
                    "stop": entry - side * dist, "target": target})  # fmt: skip
        t = day  # the next signal is that day's close at the earliest, so positions never overlap


def simulate_pair(fa, fb, q, legs: tuple[Instrument, Instrument], start: int, *, delay=0) -> list[dict]:
    """Equal dollars long one fund and short the other when their price ratio is stretched."""
    ca, cb = fa["close"], fb["close"]
    ratio = np.log(ca) - np.log(cb)
    n = q["lookback"]
    z = ((ratio - ratio.rolling(n, min_periods=n).mean()) / ratio.rolling(n, min_periods=n).std()).to_numpy()
    oa, ob, a, b = (x.to_numpy() for x in (fa["open"], fb["open"], ca, cb))
    end = len(a)
    where = np.flatnonzero(np.nan_to_num(np.abs(z)) > q["z"])
    out, t = [], max(start - 1 - delay, 0)
    stake = legs[0].stake + legs[1].stake
    while True:
        k = np.searchsorted(where, t)
        if k == len(where) or where[k] + 1 + delay >= end:
            return out
        t = int(where[k])
        d, side = t + 1 + delay, -int(np.sign(z[t]))
        qa, qb = (float(i.quantity(p / 0.01)) for i, p in zip(legs, (oa[d], ob[d]), strict=True))
        cost = float(legs[0].cost(oa[d] / 0.01) + legs[1].cost(ob[d] / 0.01))
        value = lambda x, y, s=side, d=d, qa=qa, qb=qb: s * ((x - oa[d]) * qa - (y - ob[d]) * qb)  # noqa: E731
        reason = None
        for day in range(d + 1 + delay, end):
            last = day - 1 - delay
            if value(a[last], b[last]) <= -PAIR_STOP * stake:
                reason = "stop"
            elif side * z[last] >= -q["exit_z"]:
                reason = "señal"
            elif day - d >= q["hold"]:
                reason = "tiempo"
            if reason:
                gross, exits = value(oa[day], ob[day]), (oa[day], ob[day])
                break
        else:
            day, reason, gross, exits = end - 1, "fin de datos", value(a[-1], b[-1]), (a[-1], b[-1])
        out.append({"entry_day": d, "exit_day": day, "sign": side, "entry": float(oa[d]), "exit": float(exits[0]),
                    "entry_b": float(ob[d]), "exit_b": float(exits[1]), "quantity": qa, "quantity_b": qb,
                    "gross": float(gross), "cost": cost, "net": float(gross - cost), "reason": reason,
                    "ambiguous": False, "stop": None, "target": None})  # fmt: skip
        t = day


def marks(trades: list[dict], days: int, a: np.ndarray, b: np.ndarray | None = None):
    """Daily marked-to-market net plus per-trade columns placed on the exit day. The cost falls on the entry day."""
    net, booked, cost = np.zeros(days), np.zeros(days), np.zeros(days)
    entered, unknown = np.zeros(days, bool), np.zeros(days, bool)
    for t in trades:
        d, x = t["entry_day"], t["exit_day"]
        path = t["sign"] * (a[d:x] - t["entry"]) * t["quantity"]
        if b is not None:
            path = path - t["sign"] * (b[d:x] - t["entry_b"]) * t["quantity_b"]
        net[d : x + 1] += np.diff(np.r_[0.0, path, t["gross"]])
        net[d] -= t["cost"]
        booked[x], cost[x], entered[x], unknown[x] = t["net"], t["cost"], True, t["ambiguous"]
    return net, entered, cost, unknown, booked
