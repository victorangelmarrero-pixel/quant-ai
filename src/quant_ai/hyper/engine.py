"""Portfolio replay on closed four-hour bars.

Order of events inside bar i: exits decided at the previous close fill at the open, then new entries, then protective
stops and targets against the bar's range, then funding, then the close is marked and the daily loss is checked.
The replay writes raw fills and funding flows. `audit.py` rebuilds every figure from them without this file.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from dataclasses import asdict, dataclass, field

import numpy as np

from quant_ai.hyper.data import Panel
from quant_ai.hyper.rules import MAX_LEVERAGE, SIZE_DECIMALS, Costs, Limits, size_position
from quant_ai.hyper.signals import Features, breakouts

STOPS = ("atr", "pct", "range", "candle", "swing", "structural", "chandelier")
EXITS = ("trail", "donchian", "btc", "time", "target", "opposite", "momentum", "structure", "partial", "chandelier")
RANKINGS = ("strength", "liquidity", "correlation", "funding", "quality")
DAY = 86_400_000


@dataclass(frozen=True)
class Config:
    lookback: int = 20
    buffer: float = 0.25
    expansion: float = 1.5
    volume: float = 0.0
    btc: str = "A"
    neutral: str = "block"  # or "allow"
    sides: str = "both"  # or "long", "short"
    funding_limit: float | None = 0.0005  # adverse, per eight hours
    stop: str = "atr"
    stop_mult: float = 2.0
    exit: str = "trail"
    trail_mult: float = 3.0
    target_r: float = 3.0
    channel: int = 10
    bars: int = 42
    ranking: str = "strength"
    max_correlation: float | None = None
    streak: str = "none"  # "half5": half risk after 5 losses in a row; "pause10": 5 days off after 10
    confirm: str = ""  # comma list of flow, profile, sweep, absorption, regime
    min_volume: float = 2_000_000.0

    def __post_init__(self):
        if self.stop not in STOPS or self.exit not in EXITS or self.ranking not in RANKINGS:
            raise ValueError("configuración desconocida")

    def to_dict(self):
        return asdict(self)


@dataclass
class Position:
    coin: int
    side: int
    entry: float
    quantity: float
    stop: float
    initial_stop: float
    opened: int
    risk: float
    best_close: float
    extreme: float
    trade: str
    target: float | None = None
    halved: bool = False


@dataclass
class Result:
    start: int
    end: int
    equity: np.ndarray  # at the close of each bar
    fills: list[dict]
    funding: list[dict]
    decisions: list[dict]
    kills: list[dict]
    open_positions: list[dict]
    exposure: np.ndarray  # gross dollars over equity at each close
    net_exposure: np.ndarray
    counts: Counter = field(default_factory=Counter)


def tie_break(coin: str, time: int) -> str:
    """Fixed, and unrelated to the alphabet or to the order of the list."""
    return hashlib.sha256(f"{coin}:{time}".encode()).hexdigest()


def risk_scale(policy: str, losses: int) -> float:
    """Losing streaks may only lower the risk. There is no rule that raises it."""
    return 0.5 if policy == "half5" and losses >= 5 else 1.0


def initial_stop(cfg: Config, f: Features, k: int, i: int, side: int, entry: float) -> float:
    """Stop for an entry at `entry`, from what was known at the close of bar i."""
    a = f.atr[k, i]
    if cfg.stop == "atr":
        return entry - side * cfg.stop_mult * a
    if cfg.stop == "pct":
        return entry * (1 - side * cfg.stop_mult / 100)
    if cfg.stop == "candle":
        return f.p.low[k, i] if side > 0 else f.p.high[k, i]
    if cfg.stop == "range":
        top, bottom = f.range(cfg.lookback)
        return top[k, i] - 0.5 * a if side > 0 else bottom[k, i] + 0.5 * a
    if cfg.stop == "chandelier":
        at = slice(max(i - 21, 0), i + 1)
        return f.p.high[k, at].max() - 3 * a if side > 0 else f.p.low[k, at].min() + 3 * a
    swing = f.swings[k, 1 if side > 0 else 0, i]
    return swing - side * (0.5 * a if cfg.stop == "structural" else 0.0)


def signal_reasons(cfg: Config, f: Features, side: np.ndarray, *, btc=None) -> dict[str, np.ndarray]:
    """Per-bar rejection masks for every raw breakout, in the order in which they are reported."""
    p = f.p
    btc = f.btc(cfg.btc) if btc is None else btc
    adverse = p.rate8h * side
    out = {
        "datos incompletos": ~(np.isfinite(p.close) & np.isfinite(f.atr) & np.isfinite(f.expansion)),
        "moneda no elegible (historia o volumen)": (f.history < 360) | ~(f.dollar_volume >= cfg.min_volume),
        "lado no permitido": (side < 0) if cfg.sides == "long" else (side > 0) if cfg.sides == "short" else side == 9,
        "Bitcoin en contra": (btc != 0) & (side != btc) if cfg.btc != "none" else side == 9,
        "Bitcoin neutral": (btc == 0) & np.ones(side.shape, bool) if cfg.btc != "none" and cfg.neutral == "block" else side == 9,
        "poca volatilidad": ~(f.expansion >= cfg.expansion),
        "poco volumen": ~(f.volume_expansion >= cfg.volume) if cfg.volume else side == 9,
    }  # fmt: skip
    if cfg.funding_limit is not None:
        out["funding desconocido"] = ~np.isfinite(adverse)
        out["funding muy caro"] = adverse > cfg.funding_limit
    for name in filter(None, cfg.confirm.split(",")):
        if name == "flow":
            good = f.flow * side > 0.05
        elif name == "profile":
            top, bottom = f.value_area
            good = np.where(side > 0, p.close > top, p.close < bottom)
        elif name == "sweep":
            under, over = f.swept
            good = np.where(side > 0, under, over)
        elif name == "absorption":
            good = f.absorbed
        elif name == "regime":
            good = np.broadcast_to(f.btc("E"), side.shape) == side
        else:
            raise ValueError(name)
        out[f"sin confirmación: {name}"] = ~good
    return out


def _rank(cfg: Config, f: Features, k: int, i: int, side: int, strength: float, held: list[Position]) -> float:
    if cfg.ranking == "liquidity":
        return f.dollar_volume[k, i]
    if cfg.ranking == "funding":
        return -(f.p.rate8h[k, i] * side)
    if cfg.ranking == "quality":
        return f.momentum[k, i] * side / (f.volatility[k, i] * math.sqrt(12))
    if cfg.ranking == "correlation":
        return -max((correlation(f, k, q.coin, i) * side * q.side for q in held), default=0.0)
    return strength


def correlation(f: Features, a: int, b: int, i: int, n=180) -> float:
    x, y = f.returns[a, max(i - n + 1, 0) : i + 1], f.returns[b, max(i - n + 1, 0) : i + 1]
    ok = np.isfinite(x) & np.isfinite(y)
    return float(np.corrcoef(x[ok], y[ok])[0, 1]) if ok.sum() > 30 else 1.0


def replay(f: Features, cfg: Config, start: int, end: int, *, costs=Costs(), limits=Limits(), tradable=None,  # noqa: B008
           exclude: frozenset = frozenset(), log=True, btc=None) -> Result:  # fmt: skip
    """Trade bars start..end-1. Signals of bar i fill at the open of i+1, so the first entry is at start+1 or later.

    `exclude` holds (coin, bar) signals to drop, for the counterfactual without some trades.
    """
    p = f.p
    names = p.coins
    side, strength = breakouts(f, cfg.lookback, cfg.buffer)
    masks = signal_reasons(cfg, f, side, btc=btc)
    raw = (side != 0) & np.array([n != "BTC" if tradable is None else n in tradable for n in names])[:, None]
    blocked = np.zeros(side.shape, bool)
    for m in masks.values():
        blocked |= m
    ready: dict[int, list[int]] = {}
    for k, i in zip(*np.nonzero((raw & ~blocked)[:, start : end - 1]), strict=True):
        ready.setdefault(int(i) + start, []).append(int(k))
    decimals = [SIZE_DECIMALS.get(n, 3) for n in names]
    max_leverage = [MAX_LEVERAGE.get(n, 5) for n in names]
    o, h, low, c = p.open, p.high, p.low, p.close
    direction = f.btc(cfg.btc) if btc is None else btc
    donchian = f.range(cfg.channel) if cfg.exit == "donchian" else None
    chandelier = f.range(22) if cfg.exit == "chandelier" else None

    # A coin whose candles end for good before the period does was removed: the exchange settles it at its last price.
    alive = np.isfinite(c)
    removed = {k: int(np.flatnonzero(alive[k])[-1]) for k in range(len(names)) if alive[k].any()}
    removed = {k: i for k, i in removed.items() if i < end - 1}

    cash = day_start = limits.capital
    last = np.full(len(names), np.nan)  # last seen price, for marking through a missing candle
    held: list[Position] = []
    leaving: dict[int, str] = {}
    entering: list[tuple[int, int, float]] = []
    fills, flows, decisions, kills, counts = [], [], [], [], Counter()
    equity, gross_path, net_path = np.empty(end - start), np.zeros(end - start), np.zeros(end - start)
    locked, losses, rest_until, trade_profit = False, 0, -1, {}

    def fill(q: Position, i: int, quantity: float, price: float, slip: float, kind: str, opening=False):
        nonlocal cash
        way = q.side if opening else -q.side
        paid = price * (1 + way * slip)
        fee = quantity * paid * costs.fee
        cash += -way * quantity * paid - fee
        trade_profit[q.trade] = trade_profit.get(q.trade, 0.0) - way * quantity * paid - fee
        fills.append({"trade": q.trade, "coin": names[q.coin], "time": int(p.time[i]), "bar": i, "way": way, "quantity": quantity,
                      "price": paid, "reference": price, "fee": fee, "slip_cost": abs(paid - price) * quantity, "kind": kind,
                      "opening": opening})  # fmt: skip

    def close(q: Position, i: int, price: float, slip: float, kind: str):
        nonlocal losses, rest_until
        fill(q, i, q.quantity, price, slip, kind)
        held.remove(q)
        lost = trade_profit[q.trade] < 0
        losses = losses + 1 if lost else 0
        if cfg.streak == "pause10" and losses and losses % 10 == 0:
            rest_until = i + 30

    for i in range(start, end):
        n = i - start
        if p.time[i] % DAY == 0 or n == 0:
            # Equity at the previous close is the equity at the start of the day.
            day_start, locked = (equity[n - 1] if n else cash), False
        # 1. exits decided at the previous close
        for q in held.copy():
            why = leaving.get(q.coin)
            if why and np.isfinite(o[q.coin, i]):
                close(q, i, o[q.coin, i], costs.slip, why)
                leaving.pop(q.coin)
        # 2. entries decided at the previous close
        for k, s, power in entering:
            reason, j, price = "", i - 1, o[k, i]
            mark = {q.coin: (o[q.coin, i] if np.isfinite(o[q.coin, i]) else last[q.coin]) for q in held}
            worth = cash + sum(q.side * q.quantity * mark[q.coin] for q in held)
            if locked:
                reason = "límite diario activo"
            elif len(held) >= limits.positions:
                reason = "máximo de posiciones"
            elif i <= rest_until:
                reason = "descanso tras racha"
            elif not np.isfinite(price):
                reason = "falta la vela de entrada"
            elif cfg.max_correlation is not None and any(
                correlation(f, k, q.coin, j) * s * q.side > cfg.max_correlation for q in held
            ):
                reason = "muy correlacionada con otra posición"
            if not reason:
                stop = initial_stop(cfg, f, k, j, s, price)
                gap = (price - stop) * s / f.atr[k, j]
                if not np.isfinite(gap) or not 0.25 <= gap <= 8:
                    reason = "stop inválido"
            if not reason:
                dollars = [q.quantity * mark[q.coin] for q in held]
                lev = [min(limits.leverage, max_leverage[q.coin]) for q in held]
                quantity, risk, reason = size_position(
                    equity=worth, entry=price, stop=stop, decimals=decimals[k], max_leverage=max_leverage[k], costs=costs,
                    limits=limits, open_risk=sum(open_risk(q, mark[q.coin]) for q in held), gross=sum(dollars),
                    net=sum(q.side * d for q, d in zip(held, dollars, strict=True)),
                    margin=sum(d / v for d, v in zip(dollars, lev, strict=True)), side=s,
                    risk_scale=risk_scale(cfg.streak, losses))  # fmt: skip
            if not reason:
                trade = f"{names[k]}-{int(p.time[i])}"
                q = Position(k, s, price, quantity, stop, stop, i, risk, price, price, trade)
                if cfg.exit in ("target", "partial"):
                    q.target = price + s * (2.0 if cfg.exit == "partial" else cfg.target_r) * abs(price - stop)
                held.append(q)
                fill(q, i, quantity, price, costs.slip, "entrada", opening=True)
            counts[reason or "aceptada"] += 1
            if log:
                decisions.append({"coin": names[k], "time": int(p.time[j]), "bar": j, "side": s, "strength": float(power),
                                  "accepted": not reason, "reason": reason})  # fmt: skip
        entering = []
        # 3. protection inside the bar: the stop is assumed to come first
        for q in held.copy():
            k, s = q.coin, q.side
            if not np.isfinite(c[k, i]):
                continue
            adverse, favourable = (low[k, i], h[k, i]) if s > 0 else (h[k, i], low[k, i])
            stopped = bool((adverse - q.stop) * s <= 0)
            if stopped:
                gap = (o[k, i] - q.stop) * s < 0
                exit_price = o[k, i] if gap else q.stop
            elif q.target is not None and (favourable - q.target) * s >= 0:
                if cfg.exit == "partial" and not q.halved:
                    part = math.floor(q.quantity * 10 ** decimals[k] / 2) / 10 ** decimals[k]
                    if 0 < part < q.quantity:
                        fill(q, i, part, q.target, costs.slip, "mitad en 2R")
                        q.quantity = q.quantity - part
                    q.halved, q.target = True, None
                else:
                    stopped, exit_price = None, q.target
            # 4. funding. When the position closes inside the bar only a charge is booked, never an uncertain credit.
            if costs.funding and p.paid[k, i]:
                amount = -s * q.quantity * o[k, i] * p.paid[k, i]
                if stopped is not False:
                    amount = min(amount, 0.0)
                if amount:
                    cash += amount
                    trade_profit[q.trade] += amount
                    flows.append({"trade": q.trade, "coin": names[k], "time": int(p.time[i]), "bar": i, "amount": amount,
                                  "rate": float(p.paid[k, i])})  # fmt: skip
            if stopped:
                close(q, i, exit_price, costs.stop_slip, "stop")
                leaving.pop(k, None)
            elif stopped is None:
                close(q, i, exit_price, costs.slip, "objetivo")
        for q in held.copy():
            if removed.get(q.coin) == i:
                close(q, i, c[q.coin, i], costs.stop_slip, "moneda retirada")
                leaving.pop(q.coin, None)
        # 5. close: mark, daily loss, new stops and exits, new signals
        seen = np.isfinite(c[:, i])
        last[seen] = c[seen, i]
        equity[n] = cash + sum(q.side * q.quantity * last[q.coin] for q in held)
        if held and equity[n] > 0:
            gross_path[n] = sum(q.quantity * last[q.coin] for q in held) / equity[n]
            net_path[n] = sum(q.side * q.quantity * last[q.coin] for q in held) / equity[n]
        if not locked and (day_start - equity[n]) / day_start >= limits.daily_loss:
            locked = True
            kills.append({"time": int(p.time[i]), "bar": i, "equity": float(equity[n]), "day_start": float(day_start),
                          "loss": float((day_start - equity[n]) / day_start), "open": [names[q.coin] for q in held]})  # fmt: skip
        for q in held:
            k, s = q.coin, q.side
            if not seen[k]:
                continue
            q.best_close = max(q.best_close * s, c[k, i] * s) * s
            q.extreme = max(q.extreme * s, (h[k, i] if s > 0 else low[k, i]) * s) * s
            a, new, why = f.atr[k, i], None, None
            if cfg.exit in ("trail", "partial") and (cfg.exit == "trail" or q.halved):
                new = q.best_close - s * cfg.trail_mult * a
            elif cfg.exit == "chandelier" and chandelier is not None:
                new = q.extreme - s * 3 * a
            elif cfg.exit == "structure":
                new = f.swings[k, 1 if s > 0 else 0, i]
            elif cfg.exit == "donchian":
                why = "canal" if (c[k, i] - donchian[1 if s > 0 else 0][k, i]) * s < 0 else None
            elif cfg.exit == "btc":
                why = "giro de Bitcoin" if direction[i] == -s else None
            elif cfg.exit == "time":
                why = "tiempo" if i - q.opened + 1 >= cfg.bars else None
            elif cfg.exit == "momentum":
                why = "pierde fuerza" if f.momentum[k, i] * s < 0 else None
            elif cfg.exit == "opposite":
                why = "ruptura contraria" if side[k, i] == -s else None
            if new is not None and np.isfinite(new) and (new - q.stop) * s > 0:
                q.stop = float(new)  # protection only moves in favour of the position
            if why:
                leaving[k] = why
        if i in ready and i + 1 < end:
            busy = {q.coin for q in held}
            options = []
            for k in ready[i]:
                if k in busy or (names[k], i) in exclude:
                    counts["ya hay posición" if k in busy else "excluida"] += 1
                    if log:
                        decisions.append({"coin": names[k], "time": int(p.time[i]), "bar": i, "side": int(side[k, i]),
                                          "strength": float(strength[k, i]), "accepted": False,
                                          "reason": "ya hay posición" if k in busy else "excluida"})  # fmt: skip
                    continue
                s = int(side[k, i])
                options.append((-_rank(cfg, f, k, i, s, strength[k, i], held), tie_break(names[k], int(p.time[i])), k, s,
                                strength[k, i]))  # fmt: skip
            entering = [(k, s, power) for _, _, k, s, power in sorted(options)]
    if log:
        first = {}
        for name, m in masks.items():
            for k, i in zip(*np.nonzero((raw & m)[:, start:end]), strict=True):
                first.setdefault((int(k), int(i) + start), name)
        for (k, i), name in first.items():
            counts[name] += 1
            decisions.append({"coin": names[k], "time": int(p.time[i]), "bar": i, "side": int(side[k, i]),
                              "strength": float(strength[k, i]), "accepted": False, "reason": name})  # fmt: skip
        decisions.sort(key=lambda d: (d["bar"], d["coin"]))
    still = [{"trade": q.trade, "coin": names[q.coin], "side": q.side, "quantity": q.quantity, "mark": float(last[q.coin]),
              "entry": q.entry, "stop": q.stop, "opened": int(p.time[q.opened])} for q in held]  # fmt: skip
    return Result(start, end, equity, fills, flows, decisions, kills, still, gross_path, net_path, counts)


def open_risk(q: Position, price: float) -> float:
    """What is still lost from the planned risk if the stop is hit now. A stop beyond the entry leaves none."""
    return max((q.entry - q.stop) * q.side, 0.0) * q.quantity


def daily(result: Result, p: Panel) -> tuple[np.ndarray, np.ndarray]:
    """UTC days and the equity at the end of each one."""
    day = p.time[result.start : result.end] // DAY
    ends = np.r_[np.flatnonzero(np.diff(day)), len(day) - 1]
    return (day[ends] * DAY).astype("datetime64[ms]").astype("datetime64[D]"), result.equity[ends]
