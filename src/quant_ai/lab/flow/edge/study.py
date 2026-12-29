"""Runs the written plan (docs/orderflow_edge_preregistration.md) on one market: design, one test, and a reserve opened once."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from quant_ai.lab.flow.edge import context, execute, measure, models
from quant_ai.lab.flow.edge.features import NAMES, STEP, WINDOWED, WINDOWS, Day, compute, info
from quant_ai.lab.flow.edge.measure import DELAYS, MS

NS = 10**9
HOLDS = (1, 10, 60, 300)  # seconds
CUTS = (0.90, 0.99)
MODEL_HOLDS = (1, 10, 60)
SIZE = measure.BLOCK * NS // STEP


@dataclass
class Sample:
    """Several stretches of one market side by side. Each is a whole number of five-minute blocks, so blocks never mix days."""

    days: list[Day]
    t: list
    X: np.ndarray
    context: dict
    edges: list

    @classmethod
    def of(cls, days: list[Day], previous: dict | None = None):
        parts, ctx, keep = [], [], []
        for d in days:
            t, X, extra = compute(d)
            c = context.compute(d, t, extra, (previous or {}).get(d.name))
            n = len(t) // SIZE * SIZE
            parts.append(X[:, :n])
            ctx.append({k: v[:n] for k, v in c.items()})
            keep.append(t[:n])
        edges = np.cumsum([0] + [len(t) for t in keep]).tolist()
        return cls(days, keep, np.concatenate(parts, 1), {k: np.concatenate([c[k] for c in ctx]) for k in ctx[0]}, edges)

    def future(self, h, delay=0):
        return np.concatenate([measure.future(d, t, h, delay) for d, t in zip(self.days, self.t, strict=True)])

    def past(self, seconds):
        return np.concatenate([d.mid[np.maximum(d.at(t), 0)] - d.mid[np.maximum(d.at(t - seconds * NS), 0)] for d, t in zip(self.days, self.t, strict=True)])

    @property
    def seconds(self):
        return self.X.shape[1] * STEP / NS

    @property
    def blocks(self):
        return self.X.shape[1] // SIZE


def ic_table(s: Sample, hs) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(signals × horizons × blocks) contributions, plus the ranked inputs and targets."""
    X = measure.ranks(s.X)
    Y = np.stack([measure.ranks(s.future(h))[0] for h in hs])
    return np.stack([measure.by_block(X, y) for y in Y], 1), X, Y


def strong(x, side_low, side_high):
    """+1 in the signal's top tenth, -1 in its bottom tenth, cuts from the design days."""
    return np.where(x >= side_high, 1, np.where(x <= side_low, -1, 0)) if side_high > side_low else np.zeros(len(x), int)


def block_mean(values, mask) -> tuple[float, float]:
    """Mean over chosen samples and its t from five-minute blocks."""
    v = np.where(mask, values, 0.0)
    n, k = np.add.reduceat(mask.astype(float), np.arange(0, len(v), SIZE)), np.add.reduceat(v, np.arange(0, len(v), SIZE))
    if n.sum() == 0:
        return float("nan"), 0.0
    m = k.sum() / n.sum()
    e = np.sqrt(((k - n * m) ** 2).sum()) / n.sum()
    return float(m), float(m / e) if e > 0 else 0.0


def simulate(s: Sample, x, low, high, contract, delay, hold, mode="taker") -> tuple[dict, np.ndarray]:
    """One version over all stretches: summary and net ticks per five-minute block."""
    rows, sums, sent = [], [], 0
    for d, t, a, b in zip(s.days, s.t, s.edges, s.edges[1:], strict=False):
        k, side = execute.signals(x[a:b], low, high)
        if mode == "taker":
            trades = execute.taker(d, t[k], side, delay, hold)
        else:
            trades, n = execute.maker(d, t[k], side, delay, hold)
            sent += n
        if execute.overlapping(trades):
            raise AssertionError("posiciones superpuestas")
        net = execute.net_ticks(trades, contract)
        at = ((trades["signal"] - t[0]) // (measure.BLOCK * NS)).astype(int)
        n = (b - a) // SIZE
        sums.append(np.stack([np.bincount(at, net, n), np.bincount(at, minlength=n)]))
        rows.append(trades)
    trades, sums = np.concatenate(rows), np.concatenate(sums, 1)
    if not len(trades):
        return {"trades": 0, "net": None, "gross": None, "cost": None, "t": 0.0, "sent": sent}, sums[0]
    net, value = execute.net_ticks(trades, contract), execute.CONTRACTS[contract]["tick_value"]
    m = float(net.mean())
    e = float(np.sqrt(((sums[0] - sums[1] * m) ** 2).sum()) / len(net))
    curve = np.cumsum(net)
    gross = float(trades["gross"].mean())
    out = {"trades": len(net), "net": m, "gross": gross, "cost": gross - m, "t": m / e if e > 0 else 0.0, "net_usd": m * value,
           "gross_usd": gross * value, "cost_usd": (gross - m) * value, "total_usd": float(net.sum() * value), "win_rate": float((net > 0).mean()),
           "profit_factor": float(net[net > 0].sum() / max(-net[net < 0].sum(), 1e-9)), "sent": sent,
           "drawdown_usd": float((np.maximum(np.maximum.accumulate(curve), 0) - curve).max() * value)}  # fmt: skip
    return out, sums[0]


def explore(name: str, contract: str, design: Sample, test: Sample, latency: dict, *, precision_ms=1.0, trade=True, note=lambda s: None) -> dict:
    """Everything decided on `design` and measured on `test`. The reserve is not touched here.

    `trade=False` only measures prediction: for recordings that by the written rules cannot approve anything.
    """
    hs = measure.horizons(test.seconds, precision_ms)
    have = np.isfinite(design.X).all(1)
    ok_h = np.array([h["enough"] for h in hs])
    real, slow = latency["realistic_ms"], latency["pessimistic_ms"]
    note("correlaciones")
    c0, _, _ = ic_table(design, hs)
    c1, R1, Y1 = ic_table(test, hs)
    t0, t1 = measure.t_of(c0), measure.t_of(c1)
    p = measure.p_of(t1)
    q = np.ones_like(p)
    q[np.ix_(have, ok_h)] = measure.benjamini_hochberg(p[np.ix_(have, ok_h)])
    note("control al azar")
    use = [i for i, h in enumerate(hs) if h["enough"]]
    null = measure.shifted_max(R1[have], Y1[use])
    worst = null.reshape(len(null), -1).max(1)
    top = np.abs(t1[np.ix_(have, ok_h)]).max()
    random_pass = float(np.mean([(measure.benjamini_hochberg(measure.p_of(n)) < 0.05).mean() for n in null]))
    del R1
    note("predicción fuera de muestra")
    scale = measure.Scale(design.X)
    Z0, Z1 = scale(design.X), scale(test.X)
    low, high = np.nanquantile(design.X, 0.1, axis=1), np.nanquantile(design.X, 0.9, axis=1)
    deciles = np.nanquantile(design.X, np.arange(0.1, 1, 0.1), axis=1)
    past = {w: (design.past(w), test.past(w)) for w in WINDOWS}
    F0, F1 = [design.future(h) for h in hs], [test.future(h) for h in hs]
    lines = [measure.fit_line(Z0, y) for y in F0]
    move = {}  # move still ahead after each delay, for every horizon that can be the end
    signals = []
    for i, n in enumerate(NAMES):
        kind, needs, seen, definition = info(n)
        row = {"name": n, "family": kind, "needs": needs, "seen": seen, "definition": definition, "available": bool(have[i])}
        signals.append(row)
        if not have[i]:
            continue
        w = int(n.rsplit("_", 1)[1][:-1]) if n.rsplit("_", 1)[0] in WINDOWED else 1
        a, b = past[w]
        slope, icpt = measure.fit_line(Z0[i : i + 1], a)
        # The control signal IS the past move, so its "explanation" would be a tautology.
        row["explains_r2"] = None if n.startswith("precio_reciente") else measure.r2(slope[0] * Z1[i] + icpt[0], b, b.mean())
        side = strong(test.X[i], low[i], high[i])
        row["horizons"] = []
        for j, h in enumerate(hs):
            y = F1[j]
            fin = np.isfinite(y)
            gross, tg = block_mean(np.where(fin, side * np.nan_to_num(y), 0), (side != 0) & fin)
            moved = fin & (side != 0) & (y != 0)
            row["horizons"].append({
                "key": h["key"], "enough": h["enough"], "ic": float(c1[i, j].mean()), "ic_design": float(c0[i, j].mean()), "t": float(t1[i, j]),
                "t_design": float(t0[i, j]), "p": float(p[i, j]), "q": float(q[i, j]), "r2": measure.r2(lines[j][0][i] * Z1[i] + lines[j][1][i], y, np.nanmean(F0[j])),
                "gross": gross, "gross_t": tg, "hit": float((np.sign(y[moved]) == side[moved]).mean()) if moved.any() else None})  # fmt: skip
        good = [j for j, r in enumerate(row["horizons"]) if passes(r)]
        row["first_pass"] = bool(good)
        row["best"] = best = max(good or np.flatnonzero(ok_h).tolist(), key=lambda j: abs(t1[i, j]))
        row["best_key"] = hs[best]["key"]
        row["peak_key"] = hs[max(np.flatnonzero(ok_h & [h["ms"] is not None for h in hs]), key=lambda j: abs(c1[i, j].mean()))]["key"]
        row["ic_interval"] = measure.bootstrap(c1[i, best])
        row["dies_at"] = next((hs[j]["key"] for j in range(best, len(hs)) if hs[j]["ms"] and ok_h[j] and q[i, j] > 0.05), None)
        row["mutual_bits"] = measure.mutual_information(test.X[i][np.isfinite(F1[best])], F1[best][np.isfinite(F1[best])], np.unique(deciles[:, i]))
        row["autocorrelation"] = dict(zip(("0.1s", "1s", "10s", "60s"), measure.autocorrelation(Z1[i], (1, 10, 100, 600)), strict=True))
        row["change_point"] = measure.change_point(np.concatenate([c0[i, best], c1[i, best]]))
        row["signal_to_noise"] = float(abs(row["horizons"][best]["gross"]) / max(np.nanstd(F1[best]), 1e-9))
        # Decay: how much of the move to the end point is left when the order gets there later. The sign follows the design days.
        sign = 1 if c0[i, best].mean() >= 0 else -1
        ends = [j for j in range(len(hs)) if hs[j]["ms"] and ok_h[j] and hs[j]["ms"] <= 60_000]
        size = {j: sign * row["horizons"][j]["gross"] for j in ends}
        end = next(j for j in ends if size[j] >= 0.9 * max(size.values())) if max(size.values()) > 0 else ends[-1]
        row["decay_end"], left = hs[end]["key"], []
        for delay in DELAYS:
            if delay >= hs[end]["ms"]:
                break
            key = (end, delay)
            if key not in move:
                move[key] = test.future({"ms": hs[end]["ms"] - delay, "jumps": None}, delay * MS)
            y = move[key]
            left.append(sign * block_mean(np.where(np.isfinite(y), side * np.nan_to_num(y), 0), (side != 0) & np.isfinite(y))[0])
        row["decay"] = {"delays": DELAYS[: len(left)], "left": left}
        row["half_life_ms"] = measure.half_life(DELAYS, left)
        row["sign"] = sign
    del move
    note("contexto")
    cut = context.cuts(design.context)
    masks = context.regimes(test.context, cut)
    ranked = measure.ranks(test.X)
    for i, row in enumerate(signals):
        if not row["available"]:
            continue
        j, y = row["best"], Y1[row["best"]]
        row["contexts"] = []
        for label, m in masks.items():
            v, tv = block_mean(ranked[i] * y, m)
            row["contexts"].append({"name": label, "share": float(m.mean()), "ic": v, "t": tv})
    del ranked
    note("operaciones")
    sims, matrix = [], []
    delays = {"0": 0, "real": int(real * MS), "p95": int(slow * MS)}
    for i, row in enumerate(signals):
        if not row["available"] or not trade:
            continue
        for c in CUTS:
            lo, hi = np.quantile(design.X[i], 1 - c), np.quantile(design.X[i], c)
            for hold in HOLDS:
                v = {"signal": row["name"], "cut": c, "hold": hold, "sign": row["sign"]}
                for mode in ("taker", "maker"):
                    r = dict(v, mode=mode, low=float(lo), high=float(hi))
                    for label, dl in delays.items():
                        if mode == "maker" and label == "p95":
                            continue
                        r[f"test_{label}"], b1 = simulate(test, test.X[i] * row["sign"], *_cuts(lo, hi, row["sign"]), contract, dl, hold * NS, mode)
                        if label == "real":
                            r["design_real"], b0 = simulate(design, design.X[i] * row["sign"], *_cuts(lo, hi, row["sign"]), contract, dl, hold * NS, mode)
                            matrix.append(np.concatenate([b0, b1]))
                    sims.append(r)
        note(f"operaciones {i + 1} de {len(signals)}")
    luck, fitted, extra = None, [], {"ablation": [], "importance": []}
    if trade:
        luck = overfitting(np.array(matrix), sims)
        note("modelos")
        fitted, extra = combine(design, test, Z0, Z1, have, contract, delays)
    return {"market": name, "contract": contract, "design": [d.name for d in design.days], "test": [d.name for d in test.days], "decisions": int(test.X.shape[1]),
            "blocks": test.blocks, "horizons": hs, "signals": signals, "simulations": sims, "luck": luck, "models": fitted, **extra, "latency": latency,
            "tests": {"count": int(have.sum() * ok_h.sum()), "bonferroni": float(0.05 / max(have.sum() * ok_h.sum(), 1)), "max_t": float(top),
                      "random_max_t_p95": float(np.quantile(worst, 0.95)), "familywise_p": float((1 + (worst >= top).sum()) / (len(worst) + 1)), "random_pass_share": random_pass},
            "context_cuts": cut, "spread_ticks": float(np.mean([np.average((d.ask - d.bid)[:-1], weights=np.diff(d.ts)) for d in test.days])),
            "size_cost": [execute.size_cost(test.days[0], test.t[0][::50], n) for n in (1, 2, 5, 10, 20)]}  # fmt: skip


def _cuts(low, high, sign):
    return (low, high) if sign > 0 else (-high, -low)


def passes(r: dict) -> bool:
    """Predicts on the test days: survives the multiple-testing correction, same direction as the design days, R² above zero."""
    return bool(r["enough"] and r["q"] < 0.05 and r["ic"] * r["ic_design"] > 0 and r["r2"] > 0)


def overfitting(M: np.ndarray, sims) -> dict:
    """The laboratory's own controls, with five-minute blocks in the place of days."""
    from quant_ai.lab.overfit import block_stats, deflated_sharpe, dependence, pbo

    live = np.flatnonzero(M.std(1) > 1e-9)
    M = M[live]
    k = int((M.mean(1) / M.std(1)).argmax())
    dep = dependence([M], M.shape[1])
    groups = min(16, M.shape[1] // 4 * 2)  # each group needs at least two blocks
    p, d = pbo(*block_stats([M], groups)), deflated_sharpe(M[k], dep)
    v = sims[live[k]]
    return {"versions": len(M), "blocks": M.shape[1], "pbo": p["pbo"], "best": {x: v[x] for x in ("signal", "cut", "hold", "mode")},
            "best_total_ticks": float(M[k].sum()), "deflated_sharpe": d["dsr"], "positive_versions": int((M.sum(1) > 0).sum())}  # fmt: skip


def combine(design, test, Z0, Z1, have, contract, delays):
    """Linear combinations and the piece-by-piece comparison, same days and same execution for all."""
    names = np.array(NAMES)
    family = np.array([info(n)[0] for n in names])
    base = np.array([n.rsplit("_", 1)[0] if n.rsplit("_", 1)[0] in WINDOWED else n for n in names])
    cs = measure.Scale(context.model_inputs(design.context))
    C0, C1 = cs(context.model_inputs(design.context)), cs(context.model_inputs(test.context))
    flow, price = have & (family != "precio"), have & (family == "precio")
    rows, pieces, importance = [], [], []
    for hold in MODEL_HOLDS:
        h = {"ms": hold * 1000, "jumps": None}
        y0, y1 = design.future(h), test.future(h)
        purge = int((60 + hold) * NS // STEP)
        ok = np.isfinite(y1)

        def run(z0, z1, kind="ridge", y0=y0, y1=y1, purge=purge, hold=hold, ok=ok):
            m = models.fit(z0, y0, kind, purge)
            s0, s1 = models.score(m, z0), models.score(m, z1)
            lo, hi = np.quantile(s0, [0.1, 0.9])
            side = strong(s1, lo, hi)
            contribution = measure.by_block(measure.ranks(s1), measure.ranks(y1)[0])[0]
            out = {"hold": hold, "inputs": len(z0), "penalty": m["penalty"], "ic": float(contribution.mean()), "t": float(measure.t_of(contribution)), "by_block": contribution,
                   "r2": None if kind == "logística" else measure.r2(s1, y1, np.nanmean(y0)), "inference_us": models.inference_us(m),
                   "gross": block_mean(np.where(ok, side * np.nan_to_num(y1), 0), (side != 0) & ok)[0]}  # fmt: skip
            for label in ("0", "real"):
                out[f"test_{label}"] = simulate(test, s1, lo, hi, contract, delays[label], hold * NS)[0]
            return out, m

        for kind in ("mínimos cuadrados", "ridge", "lasso", "logística", *models.trees.KINDS):
            rows.append({"model": kind, **run(Z0[have], Z1[have], kind)[0]})
        simple = next(r for r in rows if r["model"] == "ridge" and r["hold"] == hold)
        for r in rows[-len(models.trees.KINDS) :]:
            r["better_t"] = float(measure.t_of(r["by_block"] - simple["by_block"]))
            real = r["test_real"]
            r["replaces_ridge"] = bool(r["r2"] - simple["r2"] >= 0.002 and r["better_t"] > 2 and (real["net"] or -1) > 0 and real["t"] > 2)
        roll = int(Z0.shape[1] * 0.37) // SIZE * SIZE
        sets = {
            "A. solo precio reciente": (Z0[price], Z1[price]), "B. solo operaciones": (Z0[have & (family == "operaciones")], Z1[have & (family == "operaciones")]),
            "C. order flow completo": (Z0[flow], Z1[flow]), "D. solo contexto": (C0, C1),
            "E. order flow y contexto": (np.vstack([Z0[flow], C0]), np.vstack([Z1[flow], C1])),
            "G. señales al azar": (np.roll(Z0[flow], roll, 1), np.roll(Z1[flow], roll // 2, 1)),
        }  # fmt: skip
        for label, (a, b) in sets.items():
            pieces.append({"set": label, **run(a, b)[0]})
        whole = next(p for p in pieces if p["set"].startswith("C") and p["hold"] == hold)
        for b in dict.fromkeys(base[flow]):
            keep = flow & (base != b)
            r = run(Z0[keep], Z1[keep])[0]
            importance.append({"without": b, "hold": hold, "r2_lost": whole["r2"] - r["r2"], "ic_lost": whole["ic"] - r["ic"], "net_real": r["test_real"]["net"]})
    for r in rows + pieces:
        r.pop("by_block")
    return rows, {"ablation": pieces, "importance": importance}


def by_context(first: dict, design: Sample, test: Sample, reserve: Sample | None) -> dict[str, list[str]]:
    """Signals that do not predict in general: do they in one context only? Same bar as the general case.

    Benjamini-Hochberg over every such signal and context on the test days, same sign on the design days, and again on the reserve.
    """
    samples = [s for s in (design, test, reserve) if s is not None]
    masks = [context.regimes(s.context, first["context_cuts"]) for s in samples]
    todo = [(i, r) for i, r in enumerate(first["signals"]) if r["available"] and not r["first_pass"]]
    if not todo or reserve is None:
        return {}
    labels, out = [k for k in masks[1] if all(k in m for m in masks)], {}
    values = np.zeros((len(samples), len(todo), len(labels), 2))
    for a, s in enumerate(samples):
        targets = {j: measure.ranks(s.future(first["horizons"][j]))[0] for j in {r["best"] for _, r in todo}}
        for b, (i, r) in enumerate(todo):
            product = measure.ranks(s.X[i])[0] * targets[r["best"]]
            values[a, b] = [block_mean(product, masks[a][k]) for k in labels]
    values = np.nan_to_num(values)
    q = measure.benjamini_hochberg(measure.p_of(values[1, :, :, 1]))
    good = (q < 0.05) & (values[0, :, :, 0] * values[1, :, :, 0] > 0) & (values[2, :, :, 0] * values[1, :, :, 0] > 0) & (measure.p_of(values[2, :, :, 1]) < 0.05)
    for b, (_, r) in enumerate(todo):
        if good[b].any():
            out[r["name"]] = [labels[k] for k in np.flatnonzero(good[b])]
    return out


def confirm(first: dict, reserve: Sample, design: Sample) -> dict:
    """Opens the reserve once, only for what the test days let through. Same cuts, same signs."""
    hs = first["horizons"]
    c, _, _ = ic_table(reserve, hs)
    t = measure.t_of(c)
    p = measure.p_of(t)
    out = {"days": [d.name for d in reserve.days], "signals": {}, "simulations": []}
    low, high = np.nanquantile(design.X, 0.1, axis=1), np.nanquantile(design.X, 0.9, axis=1)
    for i, row in enumerate(first["signals"]):
        if not row.get("first_pass"):
            continue
        rows = []
        for j, r in enumerate(row["horizons"]):
            if not passes(r):
                continue
            y = reserve.future(hs[j])
            side = strong(reserve.X[i], low[i], high[i])
            ok = np.isfinite(y) & (side != 0)
            rows.append({"key": r["key"], "ic": float(c[i, j].mean()), "t": float(t[i, j]), "p": float(p[i, j]), "gross": block_mean(np.where(ok, side * np.nan_to_num(y), 0), ok)[0],
                         "ok": bool(c[i, j].mean() * r["ic"] > 0 and p[i, j] < 0.05)})  # fmt: skip
        out["signals"][row["name"]] = rows
    for v in first["simulations"]:
        if (v["test_real"]["net"] or -1) > 0 and v["test_real"]["t"] > 2:
            i = NAMES.index(v["signal"])
            r = simulate(reserve, reserve.X[i] * v["sign"], *_cuts(v["low"], v["high"], v["sign"]), first["contract"], int(first["latency"]["realistic_ms"] * MS), v["hold"] * NS, v["mode"])[0]
            out["simulations"].append({k: v[k] for k in ("signal", "cut", "hold", "mode")} | {"reserve_real": r})
    return out


def write(path: Path, data: dict):
    from quant_ai.lab.store import clean

    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".tmp")
    part.write_text(json.dumps(clean(data), ensure_ascii=False))
    part.replace(path)
