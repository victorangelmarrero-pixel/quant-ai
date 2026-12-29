"""Runs the preregistered study in stages. Each stage writes its own file, so a stop loses at most one of them.

    python -m quant_ai.hyper.study grid | changes | base | pick | validate | replay | extras
(the coins that disappeared are in `quant_ai.hyper.wide`)
Rules: docs/hyper_breakout_preregistration.md
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

from quant_ai.hyper import analysis as an
from quant_ai.hyper.audit import audit
from quant_ai.hyper.data import ALL, ROOT, load_panel, write_json
from quant_ai.hyper.engine import Config, Result, daily, replay
from quant_ai.hyper.rules import Costs, Limits
from quant_ai.hyper.signals import Features
from quant_ai.lab.guard import hourly_pause
from quant_ai.lab.space import Space
from quant_ai.lab.store import clean

OUT = ROOT / "results"
DEV = ("2020-03-01", "2024-09-01")
VALID = ("2024-10-01", "2025-12-24")
REPLAY = ("2025-12-24", "2026-12-24")
BASE = Config()
SPACE = Space(
    ("lookback", "buffer", "expansion", "btc", "stop_mult", "exit"),
    ((10, 20, 30, 55), (0.0, 0.25, 0.5), (0.0, 1.5), ("none", "A", "B", "C", "D"), (1.5, 2.0, 3.0, 4.0),
     ("trail", "donchian", "btc", "time", "target", "opposite")),
)  # fmt: skip


def grid_config(i: int) -> Config:
    return replace(BASE, **SPACE.config(int(i)))


def changes() -> dict[str, Config]:
    """One change at a time over the base. Names are what the report shows."""
    b = BASE
    out = {f"stop {m} ATR": replace(b, stop_mult=m) for m in (1.0, 1.5, 2.5, 3.0, 3.5, 4.0)}
    out |= {"stop fijo 3%": replace(b, stop="pct", stop_mult=3.0), "stop fijo 5%": replace(b, stop="pct", stop_mult=5.0)}
    out |= {f"stop: {n}": replace(b, stop=s) for s, n in (
        ("range", "borde del rango"), ("candle", "vela de ruptura"), ("swing", "último giro"), ("structural", "giro más 0.5 ATR"),
        ("chandelier", "chandelier"))}  # fmt: skip
    out |= {f"objetivo {r}R": replace(b, exit="target", target_r=float(r)) for r in (1, 2, 3, 4, 5)}
    out |= {f"salida: {n}": replace(b, exit=e) for e, n in (
        ("donchian", "canal de 10"), ("opposite", "ruptura contraria"), ("btc", "giro de Bitcoin"), ("momentum", "pierde fuerza"),
        ("time", "7 días"), ("partial", "mitad en 2R"), ("structure", "último giro"), ("chandelier", "chandelier"))}  # fmt: skip
    out |= {f"stop que sigue a {m} ATR": replace(b, trail_mult=m) for m in (2.0, 4.0, 6.0)}
    out |= {f"Bitcoin: {n}": replace(b, btc=m) for m, n in (
        ("none", "sin filtro"), ("B", "estructura"), ("C", "momentum"), ("D", "4 horas y diario"), ("E", "motor de mercado existente"))}  # fmt: skip
    out |= {"Bitcoin neutral permite entrar": replace(b, neutral="allow")}
    out |= {f"funding hasta {x}%": replace(b, funding_limit=x / 100) for x in (0.01, 0.03, 0.10, 0.20)}
    out |= {"sin filtro de funding": replace(b, funding_limit=None), "con filtro de volumen": replace(b, volume=1.5),
            "sin filtro de expansión": replace(b, expansion=0.0)}  # fmt: skip
    out |= {f"primero: {n}": replace(b, ranking=r) for r, n in (
        ("liquidity", "más líquida"), ("correlation", "menos correlacionada"), ("funding", "funding más barato"), ("quality", "mejor calidad"))}  # fmt: skip
    out |= {"sin monedas muy correlacionadas": replace(b, max_correlation=0.7)}
    out |= {"solo compras": replace(b, sides="long"), "solo cortos": replace(b, sides="short")}
    out |= {"mitad de riesgo tras 5 pérdidas": replace(b, streak="half5"), "descanso tras 10 pérdidas": replace(b, streak="pause10")}
    out |= {f"confirmación: {n}": replace(b, confirm=c) for c, n in (
        ("profile", "perfil de volumen"), ("flow", "flujo comprador"), ("sweep", "barrida de liquidez"), ("absorption", "absorción"),
        ("regime", "tipo de mercado"), ("profile,flow", "perfil y flujo"))}  # fmt: skip
    out |= {"ruptura simple (sin ningún filtro)": replace(b, btc="none", expansion=0.0, funding_limit=None)}
    return out


# ---------------------------------------------------------------- one run
def evaluate(f: Features, cfg: Config, period, *, costs=Costs(), limits=Limits(), log=False, tradable=None):  # noqa: B008
    start, end = f.p.at(period[0]), f.p.at(period[1])
    r = replay(f, cfg, start, end, costs=costs, limits=limits, log=log, tradable=tradable)
    marks = {q["coin"]: q["mark"] for q in r.open_positions}
    a = audit(capital=limits.capital, fills=r.fills, funding=r.funding, marks=marks, final_equity=float(r.equity[-1]),
              positions=r.open_positions, max_positions=limits.positions)  # fmt: skip
    if not a["verified"]:
        raise RuntimeError(f"la contabilidad no cuadra: {a['problems'][:3]}")
    days, eq = daily(r, f.p)
    return r, a, days, eq


def brief(a: dict, days, eq, capital=10_000.0) -> dict:
    yearly = an.by_period(days, eq, capital, "Y")
    keep = ("trades", "wins", "losses", "breakeven", "win_rate", "profit_factor", "average_win", "average_loss", "expectancy", "fees",
            "slippage", "funding", "before_costs", "cost_to_gross")  # fmt: skip
    return {k: a["statistics"][k] for k in keep} | an.performance(days, eq, capital) | {
        "yearly": yearly, "positive_years": sum(v > 0 for v in yearly.values()), "years": len(yearly)}  # fmt: skip


def big_winners(f: Features, trades: list[dict], r: Result, multiple=5.0) -> dict:
    """Trades that made at least five times the 1% planned at entry, per calendar year."""
    out: dict[str, int] = {str(y): 0 for y in np.unique(f.p.time[r.start : r.end].astype("datetime64[ms]").astype("datetime64[Y]"))}
    equity = dict(zip(f.p.time[r.start : r.end].tolist(), np.r_[10_000.0, r.equity[:-1]].tolist(), strict=True))
    for t in trades:
        if not t["open_quantity"] and t["net"] >= multiple * 0.01 * equity[t["opened"]]:
            out[str(np.datetime64(t["opened"], "ms").astype("datetime64[Y]"))] += 1
    return out


_F: Features | None = None


def _features(period_end: str) -> Features:
    return Features(load_panel(ALL, end=period_end))


def _start(end):
    global _F
    _F = _features(end)


def _grid_part(ids):
    net, count, rows = [], [], []
    for i in ids:
        while hourly_pause():
            time.sleep(5)
        r, a, days, eq = evaluate(_F, grid_config(i), DEV)
        curve = np.r_[10_000.0, eq]
        net.append((curve[1:] / curve[:-1] - 1).astype(np.float32))
        opened = np.array([x["time"] for x in r.fills if x["opening"]], np.int64).astype("datetime64[ms]").astype("datetime64[D]")
        count.append(np.bincount(np.searchsorted(days, opened), minlength=len(days)).astype(np.int16))
        s = a["statistics"]
        rows.append([s["trades"], eq[-1] - 10_000, s["profit_factor"] or np.nan, s["cost_to_gross"] if s["cost_to_gross"] is not None else np.nan])
    return ids, np.array(net), np.array(count), np.array(rows, float), days


def grid():
    """One process: about five minutes, and it leaves the other cores to the paper bots."""
    _start(DEV[1])
    parts = []
    for n, ids in enumerate(np.array_split(np.arange(SPACE.size), 60), 1):
        parts.append(_grid_part(ids))
        print(f"{n}/60", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT / "grid.npz", net=np.concatenate([x[1] for x in parts]), entered=np.concatenate([x[2] for x in parts]),
                        rows=np.concatenate([x[3] for x in parts]), days=parts[0][4])  # fmt: skip


def save(name: str, value):
    write_json(OUT / f"{name}.json", clean(value))


def load(name: str):
    path = OUT / f"{name}.json"
    return json.loads(path.read_text()) if path.exists() else None


def run_changes():
    f = _features(DEV[1])
    base = brief(*evaluate(f, BASE, DEV)[1:])
    out = {"base": base}
    for name, cfg in changes().items():
        r = brief(*evaluate(f, cfg, DEV)[1:])
        r["better_years"] = sum(r["yearly"][y] > base["yearly"][y] for y in base["yearly"])
        out[name] = r | {"config": cfg.to_dict()}
    save("changes", out)


def pick():
    """Everything that decides the selected version, on development only."""
    from quant_ai.lab import optimize as op
    from quant_ai.lab import overfit as ov
    from quant_ai.lab.splits import Months, walk_forward

    g = np.load(OUT / "grid.npz")
    net, entered, rows, days = g["net"].astype(float), g["entered"], g["rows"], g["days"]
    curve = np.cumprod(1 + net, 1)
    drop = (1 - curve / np.maximum(np.maximum.accumulate(curve, 1), 1)).max(1)
    sd = net.std(1, ddof=1)
    sharpe = np.where(sd > 1e-12, net.mean(1) / np.where(sd > 0, sd, 1) * np.sqrt(365), 0)
    ok = (rows[:, 0] >= 100) & (drop <= 0.35)
    score = np.where(ok, sharpe, -np.inf)
    best = int(score.argmax())
    near = SPACE.neighbours(best)
    months = Months(days)
    months.add(months.reduce(net, entered))
    months.close()
    wf = walk_forward(months, train=24, test=3, step=3, min_trades=100, max_drawdown=0.35)
    live = sd > 1e-9
    dep = ov.dependence([net[live]], net.shape[1])
    extra = len(changes())
    # The searches never see anything new: they only show how close each one gets to the exhaustive answer.
    searches = {}
    for name in ("genético", "bayesiana", "aleatoria"):
        res = op.METHODS[name](op.Objective(SPACE, lambda i: score[np.asarray(i)], 300), seed=0)
        searches[name] = {"best": res["best"], "fitness": res["fitness"], "unique": res["unique"], "found_optimum": res["best"] == best}
    result = {
        "configurations": SPACE.size, "eligible": int(ok.sum()), "chosen": best, "config": grid_config(best).to_dict(),
        "sharpe": float(sharpe[best]), "drawdown": float(drop[best]), "net": float(rows[best, 1]), "trades": int(rows[best, 0]),
        "share_positive": float((rows[:, 1] > 0).mean()), "median_net": float(np.median(rows[:, 1])),
        "neighbours": len(near), "neighbours_positive": float((rows[near, 1] > 0).mean()),
        "pbo": ov.pbo(*ov.block_stats([net], 16)), "reality_check": ov.reality_check(lambda: [net], net.shape[1], replications=5000),
        "deflated_sharpe": ov.deflated_sharpe(net[best], dep, prior_trials=extra),
        "walk_forward": {k: v for k, v in wf.items() if k != "picks"}, "searches": searches,
        "by_value": {n: {str(v): {"share_positive": float((rows[m, 1] > 0).mean()), "median_net": float(np.median(rows[m, 1])),
                                  "median_sharpe": float(np.median(sharpe[m]))}
                         for j, v in enumerate(vals) for m in [SPACE.genes(np.arange(SPACE.size))[:, k] == j]}
                     for k, (n, vals) in enumerate(zip(SPACE.names, SPACE.values, strict=True))},
    }  # fmt: skip
    save("pick", result)


def full(f: Features, cfg: Config, period, name: str, *, costs=Costs(), variants=True) -> dict:  # noqa: B008
    """The complete report of one version over one period."""
    r, a, days, eq = evaluate(f, cfg, period, costs=costs, log=True)
    p, trades = f.p, a["trades"]
    an.label_trades(f, trades)
    start, end = r.start, r.end
    hold = lambda coins: an.buy_hold(p, start, end, coins)  # noqa: E731
    btc = hold(["BTC"])
    b = np.r_[10_000.0, btc]
    btc_r = b[1:] / b[:-1] - 1
    done = [t for t in trades if not t["open_quantity"]]
    net = [t["net"] for t in done]
    curve = np.r_[10_000.0, eq]
    ret = curve[1:] / curve[:-1] - 1
    out = {"name": name, "period": list(period), "config": cfg.to_dict(), "costs": costs.__dict__, "summary": brief(a, days, eq),
           "audit": {k: a[k] for k in ("verified", "problems", "realised", "unrealised", "rebuilt_equity", "final_equity", "difference")},
           "days": [str(d) for d in days], "equity": eq.round(2), "btc": btc.round(2), "monthly": an.by_period(days, eq, 10_000.0),
           "trades": trades, "kills": r.kills, "counts": dict(r.counts), "open": r.open_positions,
           "market_time": float((r.exposure > 0).mean()), "average_gross": float(r.exposure.mean()), "max_gross": float(r.exposure.max()),
           "average_net": float(r.net_exposure.mean())}  # fmt: skip
    out["summary"] |= {k: v for k, v in an.performance(days, eq, 10_000.0, btc_r).items() if k in ("beta", "correlation", "upside_capture", "downside_capture")}
    out["concentration"] = an.concentration(trades)
    out["streaks"] = an.streaks(net)
    out["streak_odds"] = an.streak_odds(net, 80)
    out["future"] = an.drawdown_odds(ret)
    wins = [t["closed"] for t in done if t["net"] > 0]
    marks = np.r_[p.time[start], np.sort(np.array(wins, np.int64)), p.time[end - 1]]
    out["longest_days_without_win"] = float(np.diff(marks).max() / 86_400_000)
    out["holding_hours"] = {s: float(np.mean([(t["closed"] - t["opened"]) / 3.6e6 + 4 for t in done if t["side"] == w] or [0]))
                            for s, w in (("compras", 1), ("cortos", -1))}  # fmt: skip
    out["big_winners"] = big_winners(f, trades, r)
    if not variants:
        return out
    out["counterfactuals"] = an.counterfactuals(f, cfg, r, trades, costs)
    out["missed"] = an.missed(f, cfg, r, trades, costs) if cfg.exit == "trail" else None
    from quant_ai.hyper.audit import statistics

    out["sides"] = {n: statistics([t for t in trades if t["side"] == s]) for n, s in (("compras", 1), ("cortos", -1))}
    out["when_losing"] = losing_context(done)
    bench = {"Bitcoin sin vender": btc, "Ethereum sin vender": hold(["ETH"]), "Las 8 monedas sin vender": hold(list(p.coins[1:])), "Efectivo": np.full(len(btc), 10_000.0)}
    out["benchmarks"] = {n: an.performance(days, v, 10_000.0, btc_r) for n, v in bench.items()}
    out["benchmark_curves"] = {n: v.round(2) for n, v in bench.items()}
    others = {"sin filtro de Bitcoin": replace(cfg, btc="none"), "sin filtro de funding": replace(cfg, funding_limit=None),
              "solo compras": replace(cfg, sides="long"), "solo cortos": replace(cfg, sides="short"),
              "ruptura simple": replace(cfg, btc="none", expansion=0.0, funding_limit=None)}  # fmt: skip
    out["variants"] = {n: brief(*evaluate(f, c, period, costs=costs)[1:]) for n, c in others.items()}
    out["cost_stress"] = {f"{k}x": brief(*evaluate(f, cfg, period, costs=costs.times(k))[1:]) for k in (0, 2, 3)}
    return out


def losing_context(done: list[dict]) -> dict:
    """Loss rate in each situation, and how many of the trades inside runs of 5 or more losses belong to it."""
    inside, run = set(), []
    for t in [*done, {"net": 1.0}]:
        if t["net"] < 0:
            run.append(t["trade"])
        else:
            inside |= set(run) if len(run) >= 5 else set()
            run = []
    limit = np.median([t["funding_side"] for t in done]) if done else 0
    groups = {"mercado": lambda t: t["regime"], "volatilidad de Bitcoin": lambda t: t["volatility"],
              "lado": lambda t: "compras" if t["side"] > 0 else "cortos",
              "funding en contra": lambda t: "más caro" if t["funding_side"] > limit else "más barato"}  # fmt: skip
    out = {}
    for name, key in groups.items():
        out[name] = {}
        for v in sorted({key(t) for t in done}):
            rows = [t for t in done if key(t) == v]
            out[name][v] = {"trades": len(rows), "loss_rate": float(np.mean([t["net"] < 0 for t in rows])),
                            "in_long_streaks": float(np.mean([t["trade"] in inside for t in rows])), "net": float(sum(t["net"] for t in rows))}  # fmt: skip
    return out


def base():
    f = _features(DEV[1])
    save("base-development", full(f, BASE, DEV, "base, desarrollo"))


def validate():
    """Once. The file is the record that it was opened; a second run refuses."""
    if load("validation") is not None:
        raise SystemExit("la validación ya se abrió: no se repite")
    chosen = grid_config(load("pick")["chosen"])
    f = _features(VALID[1])
    save("validation", {"opened": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "base": full(f, BASE, VALID, "base, validación"),
                        "chosen": full(f, chosen, VALID, "escogida, validación")})  # fmt: skip


def replays():
    f = Features(load_panel(ALL, end=REPLAY[1]))
    p = f.p
    a, b = p.at(REPLAY[0]), p.at(REPLAY[1])
    ok = p.funding_ok[1:, a:b]
    save("replay-a", full(f, BASE, REPLAY, "Replay A, como el video (sin funding)", costs=Costs(funding=False)))
    result = full(f, BASE, REPLAY, "Replay B, con funding real")
    result["funding_coverage"] = {n: float(x.mean()) for n, x in zip(p.coins[1:], ok, strict=True)}
    result["complete"] = bool(ok.mean() > 0.999)
    save("replay-b", result)
    chosen = grid_config(load("pick")["chosen"])
    save("replay-chosen", full(f, chosen, REPLAY, "La escogida, con funding real", variants=False))


def extras():
    """Descriptive, after the verdict: how sure is the base's average day, and what happens with small accounts."""
    f = Features(load_panel(ALL, end=REPLAY[1]))
    dev = _features(DEV[1])
    out = {"certainty": {}, "accounts": {}}
    spans = {"desarrollo": (dev, DEV), "validación": (f, VALID), "replay 365": (f, REPLAY), "todo Hyperliquid": (f, (VALID[0], REPLAY[1]))}
    for name, (g, period) in spans.items():
        _, a, days, eq = evaluate(g, BASE, period)
        curve = np.r_[10_000.0, eq]
        out["certainty"][name] = brief(a, days, eq) | certainty(curve[1:] / curve[:-1] - 1)
    for money in (100.0, 250.0, 500.0, 1_000.0, 10_000.0):
        limits = Limits(capital=money)
        out["accounts"][str(int(money))] = {}
        for name, (g, period) in spans.items():
            r, a, days, eq = evaluate(g, BASE, period, limits=limits)
            out["accounts"][str(int(money))][name] = {
                "trades": a["statistics"]["trades"], "return": float(eq[-1] / money - 1), "reasons": dict(r.counts)}  # fmt: skip
    r, a, _, _ = evaluate(dev, grid_config(load("pick")["chosen"]), DEV)
    out["chosen_big_winners_development"] = big_winners(dev, a["trades"], r)
    save("extras", out)


def certainty(ret: np.ndarray, block=10, times=10_000) -> dict:
    """Circular block bootstrap of the average day. `p_not_positive` is one-sided, with the mean moved to zero."""
    rng = np.random.default_rng(0)
    n = len(ret)
    starts = rng.integers(0, n, (times, int(np.ceil(n / block))))
    means = ret[(starts[:, :, None] + np.arange(block)).reshape(times, -1)[:, :n] % n].mean(1)
    return {"mean_day": float(ret.mean()), "low": float(np.quantile(means, 0.025)), "high": float(np.quantile(means, 0.975)),
            "p_not_positive": float((1 + (means - ret.mean() >= ret.mean()).sum()) / (times + 1))}  # fmt: skip


STAGES = {"grid": grid, "changes": run_changes, "base": base, "pick": pick, "validate": validate, "replay": replays, "extras": extras}

if __name__ == "__main__":
    Path(OUT).mkdir(parents=True, exist_ok=True)
    for stage in sys.argv[1:]:
        began = time.time()
        STAGES[stage]()
        print(stage, "listo en", round(time.time() - began), "s", flush=True)
