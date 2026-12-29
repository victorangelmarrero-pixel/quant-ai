"""IFVG exits: audit the recorded ones, look at what followed, and test four longer ones. See docs/ifvg_exits_preregistration.md."""

import json

import numpy as np
import pandas as pd

from quant_ai.api import flow
from quant_ai.lab.data import lab_root, load_dataset
from quant_ai.lab.ifvg import OPEN, swing_lows

DEV_END = "2022-07-18"
VERSIONS = ("3R", "cierre", "sube 1R", "sube mínimos")


def exit_of(version, o, h, l, c, bar, entry, stop, last, buffer, first):  # noqa: E741
    """(bar, price, reason) reading one closed minute at a time. Prices are ticks, mirrored for shorts."""
    risk = entry - stop
    target = {"2R": entry + 2 * risk, "3R": entry + 3 * risk}.get(version)
    swings = {}
    if version == "sube mínimos":
        lows = l[: len(l) // 5 * 5].reshape(-1, 5).min(1)
        for k in swing_lows(lows, 3, first):
            swings[(int(k) + 4) * 5] = int(lows[k])  # known once three later candles have closed
    top = entry
    for b in range(bar, last + 1):
        if b in swings:
            low = swings[b]
            stop = max(stop, int(np.floor(low - max(buffer * abs(low), 1))))
        if l[b] <= stop:
            return b, int(min(o[b], stop)) if b > bar else stop, "stop"
        if target is not None and h[b] > target:
            return b, target, "objetivo"
        top = max(top, int(h[b]))
        if version == "sube 1R":
            stop = max(stop, top - risk)
    return last, int(c[last]), "cierre"


def trades_of(side):
    f = flow._family(side)
    out = []
    for _, setups in f.found(f.reference):
        out += f.day_trades(setups, f.reference)
    return f, out


def audit(f, trades):
    """Walk the separately imported regular-session candles and compare every exit."""
    s = load_dataset(lab_root(), "NQ-1min")
    where = {str(d): i for i, d in enumerate(s.dates)}
    bad, early = [], 0
    for t in trades:
        i, p = where[str(f.dates[t["s"].day])], t["p"]
        bars = [f.sign * x[i].astype(int) for x in ((s.o, s.h, s.l, s.c) if f.sign > 0 else (s.o, s.l, s.h, s.c))]
        last = f.end(t["s"].day) - f.a.flat_before_close - 1 - OPEN
        got = exit_of("2R", *bars, p["bar"] - OPEN, p["entry"], p["stop"], last, 0, 0)
        if (got[0] + OPEN, got[1]) != (t["exit_bar"], round(t["exit"])):
            bad.append((str(f.dates[t["s"].day]), got, t["exit_bar"], t["exit"]))
        early += t["exit_bar"] < p["bar"]
    return {"trades": len(trades), "different": len(bad), "before_entry": early, "examples": bad[:5]}


def aftermath(f, trades):
    rows = []
    for t in trades:
        o, h, l, c = (x[t["s"].day] for x in f.bars)  # noqa: E741
        p, x, last = t["p"], t["exit_bar"], f.end(t["s"].day) - f.a.flat_before_close - 1
        d = f.describe(t)
        after = slice(x + 1, last + 1)
        row = {"date": d["date"], "reason": t["reason"], "entry_time": d["entry_time"], "entry": d["entry"], "stop": d["stop"],
               "exit_time": d["exit_time"], "exit": d["exit"], "quantity": t["n"], "net": t["net"], "minutes": last - x}  # fmt: skip
        if last > x:
            row |= {"more": max(int(h[after].max()) - t["exit"], 0) / p["risk"], "end": (int(c[last]) - t["exit"]) / p["risk"],
                    "back_to_entry": bool(l[after].min() <= p["entry"]), "end_price": f.price(int(c[last])),
                    "best_price": f.price(int(h[after].max())), "to_target": bool(h[after].max() > p["targets"][1])}  # fmt: skip
        rows.append(row)
    return pd.DataFrame(rows)


def study(f, trades, side):
    dates = np.asarray(f.dates, str)
    value = f.inst.tick * f.inst.multiplier
    dev, out, net_of = dates <= DEV_END, [], {}
    for v in ("2R", *VERSIONS):
        net, gross, cost, held = (np.zeros(len(dates)) for _ in range(4))
        why = []
        for t in trades:
            i, p = t["s"].day, t["p"]
            bars = [x[i].astype(int) for x in f.bars]
            last = f.end(i) - f.a.flat_before_close - 1
            b, price, reason = exit_of(v, *bars, p["bar"], p["entry"], p["stop"], last, f.a.buffer, 1)
            gross[i], cost[i], held[i] = t["n"] * (price - p["entry"]) * value, t["cost"], b - p["bar"]
            net[i] = gross[i] - cost[i]
            why.append(reason)
        net_of[v] = net
        if v == "2R":
            assert abs(net.sum() - sum(t["net"] for t in trades)) < 0.01
        for name, m in (("búsqueda", dev), ("después", ~dev)):
            x, on = net[m], cost[m] > 0
            years = pd.Series(x).groupby(np.char.ljust(dates[m], 4).astype("U4")).sum()
            curve = np.cumsum(x)
            out.append({"side": side, "version": v, "period": name, "trades": int(on.sum()), "gross": gross[m].sum(), "cost": cost[m].sum(),
                        "net": x.sum(), "pf": x[x > 0].sum() / -x[x < 0].sum(), "drawdown": (np.maximum(np.maximum.accumulate(curve), 0) - curve).max(),
                        "wins": (x > 0).sum() / on.sum(), "years": f"{(years > 0).sum()}/{len(years)}", "minutes": held[m][on].mean(),
                        "p": None if v == "2R" or name != "búsqueda" else better(x - net_of["2R"][m])})  # fmt: skip
    return pd.DataFrame(out)


def better(d, block=10, reps=10_000):
    """One-sided p that the mean daily improvement is above zero."""
    rng, n = np.random.default_rng(0), len(d)
    k = int(np.ceil(n / block))
    ring = np.cumsum(np.r_[0, d, d[:block]])
    sums = ring[block:][:n] - ring[:-block][:n]
    boot = np.array([sums[rng.integers(0, n, k)].sum() for _ in range(reps)]) / (k * block)
    return float((1 + (boot - d.mean() >= d.mean()).sum()) / (reps + 1))


def main():
    folder = lab_root() / "studies"
    folder.mkdir(exist_ok=True)
    result = {}
    for side in ("largo", "corto"):
        f, trades = trades_of(side)
        after, table = aftermath(f, trades), study(f, trades, side)
        result[side] = {"audit": audit(f, trades), "versions": table.to_dict("records"), "aftermath": after.to_dict("records")}
        print(side, result[side]["audit"])
        for reason, g in after.dropna(subset=["end"]).groupby("reason"):
            print(f"  {reason}: {len(g)} | avanzó 0.5R+ más {(g.more >= 0.5).mean():.0%}, 1R+ {(g.more >= 1).mean():.0%} | a las 15:55 mejor {(g.end > 0).mean():.0%}, "
                  f"peor {(g.end < 0).mean():.0%} | promedio {g.end.mean():+.3f}R mediana {g.end.median():+.2f}R | regresó a la entrada {g.back_to_entry.mean():.0%} "
                  f"| llegó al objetivo después {g.to_target.mean():.0%}")  # fmt: skip
        print("  por motivo", after.reason.value_counts().to_dict())
        w = after[after.reason == "objetivo"].dropna(subset=["end"]).sort_values("end")
        print(w.iloc[[0, len(w) // 2, -1]].to_string())
        print(table.round(3).to_string())
    (folder / "ifvg-salidas.json").write_text(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
