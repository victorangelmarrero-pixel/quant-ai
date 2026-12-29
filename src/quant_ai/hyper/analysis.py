"""What the result depends on: concentration, streaks, drawdown, direction, missed moves and benchmarks."""

from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

from quant_ai.hyper.audit import EVEN, statistics
from quant_ai.hyper.data import BAR, Panel
from quant_ai.hyper.engine import Config, Result, daily, initial_stop, replay
from quant_ai.hyper.rules import Costs
from quant_ai.hyper.signals import Features

YEAR = 365


def performance(days: np.ndarray, equity: np.ndarray, capital: float, bench: np.ndarray | None = None) -> dict:
    """Daily close-to-close figures. `equity` starts after the first day; `capital` is the value before it."""
    curve = np.r_[capital, equity]
    r = curve[1:] / curve[:-1] - 1
    top = np.maximum.accumulate(curve)
    under = 1 - curve / top
    low = int(under.argmax())
    peak = int(curve[: low + 1].argmax())
    after = np.flatnonzero(curve[low:] >= curve[peak])
    wet, run = 0, 0
    for u in under:
        run = run + 1 if u > 1e-12 else 0
        wet = max(wet, run)
    years = len(r) / YEAR
    sd, down = r.std(ddof=1) if len(r) > 1 else 0.0, math.sqrt(np.mean(np.minimum(r, 0) ** 2))
    annual = (curve[-1] / capital) ** (1 / years) - 1 if curve[-1] > 0 else -1.0
    date = lambda i: str(days[max(i - 1, 0)])  # noqa: E731
    out = {
        "final": float(curve[-1]), "net": float(curve[-1] - capital), "return": float(curve[-1] / capital - 1), "annual_return": annual,
        "volatility": float(sd * math.sqrt(YEAR)), "sharpe": float(r.mean() / sd * math.sqrt(YEAR)) if sd > 1e-12 else None,
        "sortino": float(r.mean() / down * math.sqrt(YEAR)) if down > 1e-12 else None,
        "max_drawdown": float(under.max()), "max_drawdown_dollars": float((top - curve).max()),
        "calmar": annual / float(under.max()) if under.max() > 0 else None,
        "return_to_drawdown": float((curve[-1] / capital - 1) / under.max()) if under.max() > 0 else None,
        "drawdown_start": date(peak), "drawdown_low": date(low), "drawdown_days": low - peak,
        "recovery_days": int(after[0]) if len(after) else None, "longest_underwater_days": wet,
        "time_underwater": float((under > 1e-12).mean()), "current_drawdown": float(under[-1]), "days": len(r),
    }  # fmt: skip
    for n in (7, 30, 90):
        if len(curve) > n:
            out[f"worst_{n}_days"] = float((curve[n:] / curve[:-n] - 1).min())
    if bench is not None and np.std(bench) > 0:
        up, dn = bench > 0, bench < 0
        out |= {"beta": float(np.cov(r, bench)[0, 1] / np.var(bench, ddof=1)), "correlation": float(np.corrcoef(r, bench)[0, 1]) if sd else None,
                "upside_capture": float(r[up].mean() / bench[up].mean()), "downside_capture": float(r[dn].mean() / bench[dn].mean())}  # fmt: skip
    return out


def by_period(days, equity, capital, unit="M") -> dict[str, float]:
    marks = days.astype(f"datetime64[{unit}]")
    ends = np.r_[np.flatnonzero(marks[1:] != marks[:-1]), len(marks) - 1]
    values = np.r_[capital, equity[ends]]
    return {str(marks[e]): float(b - a) for e, a, b in zip(ends, values, values[1:], strict=False)}


# ---------------------------------------------------------------- streaks
def streaks(net: list[float]) -> dict:
    lost, runs, run = [x < -EVEN for x in net], [], 0
    for x in lost:
        if x:
            run += 1
        elif run:
            runs.append(run)
            run = 0
    current = run
    runs += [run] if run else []
    best = run = 0
    for x in net:
        run = run + 1 if x > EVEN else 0
        best = max(best, run)
    return {"longest_losing": max(runs, default=0), "average_losing": float(np.mean(runs)) if runs else 0.0, "current_losing": current,
            "longest_winning": best, "histogram": {str(n): runs.count(n) for n in sorted(set(runs))}}  # fmt: skip


def streak_odds(net: list[float], horizon: int, *, sims=10_000, block=5, seed=0) -> dict:
    """Chance of at least one losing run of each length inside `horizon` trades, by block bootstrap."""
    x = np.asarray(net) < -EVEN
    if len(x) < 20:
        return {"note": "muy pocas operaciones"}
    rng = np.random.default_rng(seed)
    fresh = rng.random((sims, horizon)) < 1 / block
    fresh[:, 0] = True
    at = np.maximum.accumulate(np.where(fresh, np.arange(horizon), 0), 1)
    starts = np.take_along_axis(rng.integers(0, len(x), (sims, horizon)), at, 1)
    lost = x[(starts + np.arange(horizon) - at) % len(x)]
    run, longest = np.zeros(sims, int), np.zeros(sims, int)
    for t in range(horizon):
        run = np.where(lost[:, t], run + 1, 0)
        longest = np.maximum(longest, run)
    return {"horizon": horizon, "simulations": sims, "block": block, "median": float(np.median(longest)), "p95": float(np.quantile(longest, 0.95)),
            "odds": {str(n): float((longest >= n).mean()) for n in (5, 10, 15, 20, 25, 30)}}  # fmt: skip


def drawdown_odds(returns: np.ndarray, *, horizon=YEAR, sims=5_000, block=10, seed=0) -> dict:
    """Future drawdown and result if the daily returns repeat in random blocks."""
    from quant_ai.lab.montecarlo import _blocks

    x = np.asarray(returns)[_blocks(np.random.default_rng(seed), len(returns), sims, horizon, block)]
    curve = np.cumprod(1 + x, 1)
    top = np.maximum(np.maximum.accumulate(curve, 1), 1)
    worst, final = (1 - curve / top).max(1), curve[:, -1] - 1
    q = lambda v: {str(p): float(np.quantile(v, p / 100)) for p in (5, 25, 50, 75, 95)}  # noqa: E731
    at = np.unique(np.linspace(0, horizon - 1, 60).astype(int))
    return {"drawdown": q(worst), "final": q(final), "p_loss": float((final < 0).mean()), "p_drawdown_over_30": float((worst > 0.3).mean()),
            "simulations": sims, "horizon": horizon, "day": (at + 1).tolist(),
            "bands": {str(p): np.quantile(curve[:, at] - 1, p / 100, axis=0).round(4).tolist() for p in (5, 25, 50, 75, 95)}}  # fmt: skip


# ---------------------------------------------------------------- concentration
def concentration(trades: list[dict]) -> dict:
    done = [t for t in trades if not t["open_quantity"]]
    net = np.sort([t["net"] for t in done])[::-1]
    total = float(net.sum())
    share = lambda v: None if total <= 0.01 * max(abs(net).sum(), 1) else float(v / total)  # noqa: E731
    top = {f"top_{n}": float(net[:n].sum()) for n in (1, 3, 5, 10)}
    top |= {f"top_{n}pct": float(net[: max(1, math.ceil(len(net) * n / 100))].sum()) for n in (10, 20)}

    def group(key):
        out = defaultdict(lambda: [0.0, 0, 0])
        for t in done:
            g = out[key(t)]
            g[0], g[1], g[2] = g[0] + t["net"], g[1] + 1, g[2] + (t["net"] > EVEN)
        return {str(k): {"net": v[0], "trades": v[1], "win_rate": v[2] / v[1]} for k, v in sorted(out.items(), key=lambda x: str(x[0]))}

    return {
        "net": total, "largest_win": float(net[0]) if len(net) else None, "largest_loss": float(net[-1]) if len(net) else None,
        "median": float(np.median(net)) if len(net) else None, "sums": top, "shares": {k: share(v) for k, v in top.items()},
        "share_note": None if share(1.0) is not None else "el neto total es negativo o casi cero: el porcentaje no tiene sentido",
        "by_coin": group(lambda t: t["coin"]), "by_side": group(lambda t: "compras" if t["side"] > 0 else "cortos"),
        "by_month": group(lambda t: np.datetime64(t["closed"], "ms").astype("datetime64[M]")),
        "by_exit": group(lambda t: t["exit_kind"]), "by_regime": group(lambda t: t.get("regime", "sin dato")),
    }  # fmt: skip


def without(trades: list[dict], drop: set[str], capital: float) -> dict:
    """Simple removal: the other trades keep the size they had."""
    rest = [t for t in trades if t["trade"] not in drop and not t["open_quantity"]]
    s = statistics(rest)
    curve = np.r_[capital, capital + np.cumsum([t["net"] for t in sorted(rest, key=lambda t: t["closed"])])]
    top = np.maximum.accumulate(curve)
    return {k: s[k] for k in ("trades", "net", "profit_factor", "win_rate", "expectancy")} | {
        "removed": len(drop), "final": float(curve[-1]), "return": float(curve[-1] / capital - 1), "max_drawdown": float((1 - curve / top).max())}  # fmt: skip


def counterfactuals(f: Features, cfg: Config, r: Result, trades: list[dict], costs: Costs, capital=10_000.0) -> list[dict]:
    done = [t for t in trades if not t["open_quantity"]]
    order = sorted(done, key=lambda t: -t["net"])
    c = concentration(trades)
    best = lambda g: max(c[g], key=lambda k: c[g][k]["net"])  # noqa: E731
    cases = [(f"sin las {n} mejores" if n > 1 else "sin la mejor", {t["trade"] for t in order[:n]}) for n in (1, 3, 5, 10)]
    coin, month, regime = best("by_coin"), best("by_month"), best("by_regime")
    cases.append((f"sin {coin}, la mejor moneda", {t["trade"] for t in done if t["coin"] == coin}))
    cases.append((f"sin {month}, el mejor mes", {t["trade"] for t in done if str(np.datetime64(t["closed"], "ms").astype("datetime64[M]")) == month}))
    cases.append((f"sin el mejor mercado ({regime})", {t["trade"] for t in done if t.get("regime", "sin dato") == regime}))
    bar = {x["trade"]: x["bar"] for x in r.fills if x["opening"]}
    out = []
    for name, drop in cases:
        gone = frozenset((t["coin"], bar[t["trade"]] - 1) for t in done if t["trade"] in drop)
        again = replay(f, cfg, r.start, r.end, costs=costs, exclude=gone, log=False)
        from quant_ai.hyper.audit import rebuild

        s = statistics(rebuild(again.fills, again.funding))
        days, eq = daily(again, f.p)
        perf = performance(days, eq, capital)
        out.append({"case": name, "simple": without(trades, drop, capital),
                    "replayed": {k: s[k] for k in ("trades", "net", "profit_factor", "win_rate", "expectancy")}
                    | {k: perf[k] for k in ("final", "return", "sharpe", "max_drawdown")}})  # fmt: skip
    return out


# ---------------------------------------------------------------- one signal alone
def isolated(f: Features, cfg: Config, k: int, i: int, side: int, end: int, costs: Costs) -> dict | None:
    """Follow one signal by itself under the trailing exit. Written apart from the engine, so it also checks it.

    Returns the result in planned-risk units (R) before funding, and the net after costs without funding.
    """
    p = f.p
    if i + 1 >= end or not np.isfinite(p.open[k, i + 1]) or not np.isfinite(f.atr[k, i]):
        return None
    entry = p.open[k, i + 1]
    stop = first = initial_stop(cfg, f, k, i, side, entry)
    best = entry
    out, when = None, None
    for j in range(i + 1, end):
        if not np.isfinite(p.close[k, j]):
            continue
        worst = p.low[k, j] if side > 0 else p.high[k, j]
        if (worst - stop) * side <= 0:
            out = p.open[k, j] if (p.open[k, j] - stop) * side < 0 else stop
            when = j
            break
        best = max(best, p.close[k, j]) if side > 0 else min(best, p.close[k, j])
        level = best - side * cfg.trail_mult * f.atr[k, j]
        stop = max(stop, level) if side > 0 else min(stop, level)
    stopped = out is not None
    out = p.close[k, end - 1] if out is None else out
    buy, sell = entry * (1 + side * costs.slip), out * (1 - side * (costs.stop_slip if stopped else 0))
    net = (sell - buy) * side - (buy + (sell if stopped else 0)) * costs.fee
    return {"r": float(net / abs(entry - first)), "entry": float(buy), "exit": float(sell), "bar": when, "return": float(net / entry)}


def trends(close: np.ndarray, start: int, size=0.25) -> list[tuple[int, int, int]]:
    """Moves of 25% or more between turning points, found afterwards. Descriptive only: no decision uses them."""
    x = close[start:]
    ok = np.flatnonzero(np.isfinite(x))
    if len(ok) < 2:
        return []
    out, low, high, way, mark = [], ok[0], ok[0], 0, ok[0]
    for i in ok:
        if way >= 0:
            high = i if x[i] > x[high] or way == 0 and x[i] >= x[high] else high
        if way <= 0:
            low = i if x[i] < x[low] or way == 0 and x[i] <= x[low] else low
        if way >= 0 and x[i] < x[high] * (1 - size):
            if way > 0:
                out.append((mark + start, high + start, 1))
            way, mark, low = -1, high, i
        elif way <= 0 and x[i] > x[low] * (1 + size):
            if way < 0:
                out.append((mark + start, low + start, -1))
            way, mark, high = 1, low, i
    last = high if way > 0 else low
    if way and abs(x[last] / x[mark] - 1) >= size:
        out.append((mark + start, last + start, way))
    return out


def missed(f: Features, cfg: Config, r: Result, trades: list[dict], costs: Costs) -> dict:
    p, coins, reasons = f.p, {}, defaultdict(list)
    spans = defaultdict(list)
    for t in trades:
        spans[t["coin"]].append((t["opened"], t["closed"] or math.inf, t["side"], t["net"]))
    for d in r.decisions:
        k = p.row(d["coin"])
        alone = isolated(f, cfg, k, d["bar"], d["side"], r.end, costs)
        if alone:
            reasons["aceptada" if d["accepted"] else d["reason"]].append(alone["r"])
    for k, name in enumerate(p.coins):
        if name == "BTC":
            continue
        c = p.close[k, r.start : r.end]
        seen = c[np.isfinite(c)]
        if not len(seen):
            continue
        moves = trends(p.close[k, : r.end], r.start)
        caught = sum(any(a < p.time[e] and b > p.time[s] and side == way and net > 0 for a, b, side, net in spans[name]) for s, e, way in moves)
        mine = [d for d in r.decisions if d["coin"] == name]
        coins[name] = {
            "buy_hold": float(seen[-1] / seen[0] - 1), "strategy_net": math.fsum(x[3] for x in spans[name]), "trades": len(spans[name]),
            "largest_rise": float((seen / np.minimum.accumulate(seen)).max() - 1), "largest_fall": float((seen / np.maximum.accumulate(seen)).min() - 1),
            "trends": len(moves), "caught": caught, "missed": len(moves) - caught, "breakouts": len(mine),
            "accepted": sum(d["accepted"] for d in mine), "rejected": sum(not d["accepted"] for d in mine),
        }  # fmt: skip
    table = {k: {"signals": len(v), "average_r": float(np.mean(v)), "total_r": float(np.sum(v)), "winners": float(np.mean(np.array(v) > 0)),
                 "big_winners": int(np.sum(np.array(v) >= 5))} for k, v in sorted(reasons.items(), key=lambda x: -len(x[1]))}  # fmt: skip
    return {"coins": coins, "reasons": table}


# ---------------------------------------------------------------- benchmarks
def buy_hold(p: Panel, start: int, end: int, coins, capital=10_000.0, fee=0.00075) -> np.ndarray:
    """Equal dollars at the start, never touched, cost of buying included. A coin not listed yet stays in cash."""
    day_end = np.flatnonzero((p.time[start:end] + BAR) % 86_400_000 == 0)
    if not len(day_end) or day_end[-1] != end - start - 1:
        day_end = np.r_[day_end, end - start - 1]
    total = np.zeros(len(day_end))
    for name in coins:
        k, part = p.row(name), capital / len(coins)
        c = p.close[k, start:end]
        if np.isfinite(p.open[k, start]):
            ff = c.copy()
            for i in range(1, len(ff)):
                ff[i] = ff[i] if np.isfinite(ff[i]) else ff[i - 1]
            total += part * (1 - fee) * ff[day_end] / p.open[k, start]
        else:
            total += part
    return total


def label_trades(f: Features, trades: list[dict], model="A") -> None:
    """Bitcoin's direction when each trade was decided, for grouping."""
    d = f.btc(model)
    for t in trades:
        i = int(np.searchsorted(f.p.time, t["opened"])) - 1
        t["regime"] = {1: "Bitcoin sube", -1: "Bitcoin baja", 0: "Bitcoin lateral"}[int(d[i])]
        t["volatility"] = "alta" if f.expansion_rank[i] > 0.5 else "baja"
        t["funding_side"] = float(f.p.rate8h[f.p.row(t["coin"]), i] * t["side"])
