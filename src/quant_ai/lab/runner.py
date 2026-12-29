"""Run queued experiments: search, statistics, walk-forward, robustness, verdict and, only if earned, the holdout.

Each stage saves its result before the next one starts, so an interrupted run continues where it stopped. A detached
process does the work; the dashboard only writes to the queue and reads results.
"""

from __future__ import annotations

import fcntl
import json
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.lab import (
    accounts,
    execution,
    montecarlo,
    optimize,
    overfit,
    regimes,
    robustness,
    score,
    splits,
    vault,
)
from quant_ai.lab.families import OrbFamily, assert_no_overlap
from quant_ai.lab.guard import Cancelled, Guard, peak_mb
from quant_ai.lab.metrics import fitness, pareto_front, percentile_rank
from quant_ai.lab.orb import REFERENCE
from quant_ai.lab.store import Store

KEEP = ("net", "trades", "sharpe", "sortino", "max_drawdown", "calmar", "recovery", "profit_factor", "expectancy",
        "win_rate", "worst_day", "top5_share", "costs", "gross", "cost_to_gross", "ambiguous", "positive_years")  # fmt: skip

NO_LOSSES = 999.0  # shown instead of an infinite profit factor


class Run:
    def __init__(self, store: Store, eid: str, guard: Guard | None = None):
        self.store, self.eid = store, eid
        self.row = store.get(eid)
        self.spec, self.root = self.row["spec"], store.root
        self.before = self.row["seconds"]
        self.guard = guard or Guard(self._control, self._paused)
        self.folder = store.folder(eid)
        self.limit = self.spec["select"]["max_drawdown"]
        self.max_drawdown = np.inf if self.limit is None else float(self.limit)

    # ------------------------------------------------------------ plumbing
    def _control(self):
        return self.store.get(self.eid)["control"]

    def _paused(self, why):
        self.store.update(self.eid, run_state="paused" if why else "running")
        self.store.event(self.eid, why or "continúa")

    def progress(self, stage, value, **more):
        self.guard.tick()
        self.store.update(self.eid, stage=stage, progress=float(value), seconds=self.before + self.guard.seconds,
                          peak_mb=peak_mb(), **more)  # fmt: skip

    def stage(self, name, status, share, work):
        """Run one stage unless its result is already on disk."""
        old = self.store.load(self.eid, name)
        if old is not None:
            return old
        self.progress(name, share, status=status)
        began = time.perf_counter()
        result = work()
        result = {**result, "stage_seconds": time.perf_counter() - began}
        self.store.save(self.eid, name, result)
        self.store.event(self.eid, f"{name}: listo en {result['stage_seconds']:.1f} s")
        return self.store.load(self.eid, name)

    # ------------------------------------------------------------ search
    def scan(self):
        """Every configuration on development data. One checkpoint file per block."""
        f = self.dev
        self.months, self.table = splits.Months(f.dates), {}
        folder = self.folder / "parts"
        folder.mkdir(exist_ok=True)
        plan = folder / "plan.json"
        parts = json.loads(plan.read_text())["parts"] if plan.exists() else self.guard.parts()
        plan.write_text(json.dumps({"parts": parts}))
        have = {int(p.stem): p for p in folder.glob("*.npz")}
        first, second, tables, done, reused = [], [], [], 0, 0
        blocks = f.chunks(parts)
        k = 0
        if have and isinstance(f, OrbFamily):
            blocks = self._skip(f, parts, have)
        for ids, rows in blocks:
            path = folder / f"{int(ids[0]):07d}.npz"
            if path.exists():
                with np.load(path) as z:
                    piece = {n: z[n] for n in z.files}
                reused += 1
            else:
                m = rows.metrics(f.dates)
                a, b, counts = overfit.block_stats([rows.net], self.spec["pbo_blocks"])
                piece = {f"m_{n}": m[n].astype(np.float32) for n in KEEP}
                piece |= {f"d_{n}": v for n, v in self.months.reduce(rows.net, rows.entered).items()}
                piece |= {"first": a, "second": b, "counts": counts, "ids": ids}
                tmp = path.with_suffix(".tmp")
                with tmp.open("wb") as out:
                    np.savez(out, **piece)
                tmp.replace(path)
            first.append(piece["first"])
            second.append(piece["second"])
            self.counts = piece["counts"]
            self.months.add({n: piece[f"d_{n}"] for n in splits.FIELDS})
            tables.append({n: piece[f"m_{n}"] for n in KEEP})
            done += len(ids)
            k += 1
            self.progress("búsqueda", 0.02 + 0.13 * done / f.size, status="BACKTESTING", possible=f.possible,
                          attempted=done, completed=done)  # fmt: skip
        if done != f.size:
            raise RuntimeError(f"se esperaban {f.size} configuraciones y hay {done}")
        self.months.close()
        self.first, self.second = np.concatenate(first), np.concatenate(second)
        self.table = {n: np.concatenate([t[n] for t in tables]).astype(float) for n in KEEP}
        return {"configurations": done, "possible": f.possible, "blocks_reused": reused, "blocks": k}

    @staticmethod
    def _skip(f, parts, have):
        """Do not simulate blocks that already have a checkpoint."""
        ranges, targets, stops, exits, sides = f.space.values
        per, start = len(stops) * len(exits) * len(sides), 0
        for r in ranges:
            for piece in np.array_split(np.arange(len(targets)), parts):
                n = len(piece) * per
                ids = np.arange(start, start + n)
                if start in have:
                    yield ids, None
                else:
                    got = f.engine.evaluate(r, [targets[k] for k in piece], stops, exits, sides)
                    from quant_ai.lab.families import Rows

                    yield ids, Rows(*(x.reshape(n, -1) for x in got))
                start += n

    def scores(self):
        limits = {"min_trades": self.spec["select"]["min_trades"], "max_drawdown": self.max_drawdown}
        return fitness(self.table, limits, metric=self.spec["select"]["metric"])[0]

    def choose(self):
        value = self.scores()
        if not np.isfinite(value).any():
            return None
        i = int(value.argmax())  # the first maximum: ties go to the lowest number
        return {"index": i, "config": self.dev.config(i), "identity": self.dev.identity(i),
                "rule": self.spec["select"], "development": {n: self.table[n][i] for n in KEEP},
                "eligible": int(np.isfinite(value).sum())}  # fmt: skip

    def save_table(self, extra=None):
        data = {"config": np.arange(self.dev.size)}
        configs = [self.dev.config(i) for i in range(self.dev.size)]
        for name in dict.fromkeys(k for q in configs for k in q):
            column = [q.get(name) for q in configs]
            data[name] = (
                [None if v is None else str(v) for v in column]
                if len({type(v) for v in column}) > 1
                else column
            )
        for n in KEEP:
            data[n] = self.table[n].astype(np.float32)
        frame = pd.DataFrame(data | (extra or {}))
        tmp = self.folder / "configs.tmp"
        frame.to_parquet(tmp, index=False)
        tmp.replace(self.folder / "configs.parquet")

    # ------------------------------------------------------------ stages
    def optimizers(self):
        o = self.spec["optimizers"]
        value, n = self.scores(), self.dev.size
        best = float(value.max())
        ranks = percentile_rank(value)
        space = self.dev.space
        out = {"space": n, "evaluations": o["evaluations"], "seeds": o["seeds"], "exhaustive": {"best": int(value.argmax()),
               "fitness": best, "unique": n, "global_optimum_verified": True}, "methods": []}  # fmt: skip
        for name, method in optimize.METHODS.items():
            runs = []
            for s in range(o["seeds"]):
                r = method(optimize.Objective(space, lambda ids: value[ids], o["evaluations"]), seed=s,
                           generations=10_000, patience=10_000)  # fmt: skip
                self.guard.tick()
                if s == 0 and name == "genético":
                    out["genetic_example"] = r
                runs.append({k: r[k] for k in ("best", "fitness", "attempts", "unique", "seconds")} | {
                    "seed": s, "percentile": float(ranks[r["best"]]), "found_best": r["best"] == int(value.argmax())})  # fmt: skip
            got = np.array([-np.inf if r["fitness"] is None else r["fitness"] for r in runs])
            out["methods"].append({
                "method": name, "runs": runs, "median_fitness": float(np.median(got)), "worst_fitness": float(got.min()),
                "best_fitness": float(got.max()), "median_share_of_best": float(np.median(got) / best) if best > 0 else None,
                "median_percentile": float(np.median([r["percentile"] for r in runs])),
                "found_best": int(sum(r["found_best"] for r in runs)),
                "median_seconds": float(np.median([r["seconds"] for r in runs]))})  # fmt: skip
        # The rules asked for: 20 people, stops when it stalls. Scored with the simulator itself, not with the table.
        limits = {"min_trades": self.spec["select"]["min_trades"], "max_drawdown": self.max_drawdown}

        def real(ids):
            return fitness(self.dev.rows(ids).metrics(), limits, metric=self.spec["select"]["metric"])[0]

        out["genetic"] = optimize.genetic(optimize.Objective(space, real, 5_000), seed=self.spec["seed"])
        out["genetic"]["percentile"] = float(ranks[out["genetic"]["best"]])
        t = self.table
        goals = np.column_stack([np.nan_to_num(t["sharpe"], nan=-9), -t["max_drawdown"], np.nan_to_num(t["positive_years"]),
                                 -np.nan_to_num(t["cost_to_gross"], nan=9)])  # fmt: skip
        goals[t["trades"] < limits["min_trades"]] = -np.inf
        names = ("sharpe", "-caída máxima", "años positivos", "-costo/bruto")
        out["nsga2"] = optimize.nsga2(optimize.Objective(space, lambda ids: goals[ids], o["evaluations"]),
                                      seed=self.spec["seed"], names=names)  # fmt: skip
        front = pareto_front(goals)
        front = front[np.isfinite(goals[front]).all(1)]
        found = {f["config"] for f in out["nsga2"]["front"]}
        out["pareto"] = {"objectives": names, "size": len(front), "found_by_nsga2": len(found & set(front.tolist())),
                         "front": [{"config": int(i), "values": goals[i].tolist()} for i in front[:400]]}  # fmt: skip
        return out

    def statistics(self, i):
        s, r = self.spec, self.spec["reality_check"]
        parts = self.guard.parts()
        rows = lambda: (self._ticked(x.net) for _, x in self.dev.chunks(parts))  # noqa: E731
        days = len(self.dev.dates)
        out = {"pbo": overfit.pbo(self.first, self.second, self.counts, metric=s["select"]["metric"],
                                  tick=lambda *_: self.guard.tick())}  # fmt: skip
        self.progress("estadística", 0.35)
        for name, block in [
            ("reality_check", r["block"]),
            *((f"reality_check_{b}", b) for b in r["sensitivity"]),
        ]:
            out[name] = overfit.reality_check(
                rows, days, replications=r["replications"], block=block, seed=s["seed"]
            )
            self.progress("estadística", 0.4)
        dep = overfit.dependence(rows(), days)
        out["dependence"] = dep
        if i is not None:
            x = self.dev.rows([i]).net[0]
            out["deflated_sharpe"] = overfit.deflated_sharpe(x, dep, prior_trials=s["prior_trials"])
        return out

    def _ticked(self, x):
        self.guard.tick()
        return x

    def walk_forward(self, i):
        w, sel = self.spec["walk_forward"], self.spec["select"]
        how = dict(metric=sel["metric"], min_trades=sel["min_trades"], max_drawdown=self.max_drawdown)
        out = {"main": splits.walk_forward(self.months, **w, **how)}
        other = "creciente" if w["mode"] == "móvil" else "móvil"
        out["other"] = splits.walk_forward(self.months, **{**w, "mode": other}, **how)
        out["purged_cv"] = splits.purged_cv(self.months, **how)
        return out

    def comparison(self, i):
        """Development ranks against the next period for every configuration. Runs only after the freeze."""
        m = {n: [] for n in ("net", "sharpe", "trades", "max_drawdown", "profit_factor")}
        for _, rows in self.later.chunks(self.guard.parts()):
            got = rows.metrics()
            for n in m:
                m[n].append(got[n].astype(np.float32))
            self.guard.tick()
        later = {n: np.concatenate(v).astype(float) for n, v in m.items()}
        self.save_table({f"later_{n}": v.astype(np.float32) for n, v in later.items()})
        metric = self.spec["select"]["metric"]
        a, b = percentile_rank(self.table[metric]), percentile_rank(later[metric])
        order = np.argsort(-a, kind="stable")
        groups = [{"group": k + 1, "before": float(self.table[metric][g].mean()), "after": float(np.nanmean(later[metric][g])),
                   "net_after": float(later["net"][g].mean()), "rank_after": float(b[g].mean())}
                  for k, g in enumerate(np.array_split(order, 10))]  # fmt: skip
        top = order[:100]
        rng = np.random.default_rng(self.spec["seed"])
        pick = np.unique(np.r_[top, rng.choice(len(a), min(2_000, len(a)), replace=False)])
        return {
            "metric": metric, "rank_correlation": float(np.corrcoef(a, b)[0, 1]), "deciles": groups,
            "profitable_before": float((self.table["net"] > 0).mean()), "profitable_after": float((later["net"] > 0).mean()),
            "top100_profitable_after": float((later["net"][top] > 0).mean()),
            "candidate_rank_before": None if i is None else int((self.table[metric] > self.table[metric][i]).sum()) + 1,
            "candidate_rank_after": None if i is None else int((np.nan_to_num(later[metric]) > np.nan_to_num(later[metric][i])).sum()) + 1,
            "median_net_after": float(np.median(later["net"])), "best_net_after": float(later["net"].max()),
            "scatter": {"config": pick.tolist(), "before": self.table[metric][pick].tolist(), "after": later[metric][pick].tolist()},
        }  # fmt: skip

    def candidate_reports(self, i):
        out = {"development": robustness.equity(self.dev, i), "validation": robustness.equity(self.later, i)}
        trades = {"development": self.dev.ledger(i), "validation": self.later.ledger(i)}
        rows = []
        for part, t in trades.items():
            assert_no_overlap(t)
            total = float(
                self.dev.rows([i]).net.sum(dtype=float)
                if part == "development"
                else self.later.rows([i]).net.sum(dtype=float)
            )
            if abs(total - sum(x["net"] for x in t)) > 0.01 * max(len(t), 1):
                raise RuntimeError("el registro de operaciones no coincide con el simulador rápido")
            rows += [{"period": part, **x} for x in t]
        out["overlaps"] = 0
        out["trades"] = len(rows)
        if rows:
            pd.DataFrame(rows).to_parquet(self.folder / "trades.parquet", index=False)
            out["example"] = rows[len(rows) // 2]
        reference = getattr(self.dev, "reference", None)
        if reference:
            out["reference"] = {"config": reference, "index": self.dev.space.index(reference)}
            j = out["reference"]["index"]
            out["reference"] |= {
                "development": robustness.equity(self.dev, j),
                "validation": robustness.equity(self.later, j),
            }
        return out

    def monte_carlo(self, i):
        m, a = self.spec["monte_carlo"], self.spec["account"]
        rows = self.dev.rows([i])
        near = self.dev.neighbours(i)
        return montecarlo.run(
            rows.net[0], rows.cost[0], delayed=self.dev.variant(delay=1).rows([i]).net[0].astype(float),
            neighbours=self.dev.rows(near).net.astype(float) if len(near) else None, seed=self.spec["seed"],
            capital=a["capital"], ruin=a["ruin"], target=a["target"], **m)  # fmt: skip

    def regime_report(self, i):
        market, start = self.dev.market(i)
        model = regimes.Regimes().fit(market, len(market))
        labels = model.label(market).iloc[start:]
        x = self.dev.rows([i])
        booked = x.net[0] if x.booked is None else x.booked[0]
        out = {"development": regimes.report(labels, booked, x.entered[0]), "limits": model.limits,
               "hmm": {"mean": model.hmm.mean, "sd": np.sqrt(model.hmm.var), "transition": model.hmm.move},
               "change_points": [str(d)[:10] for d in market["date"].iloc[model.alarms]][-60:]}  # fmt: skip
        # Same frozen model on the later period, with the earlier bars as history.
        both, _ = self.joined.market(i)
        labels = model.label(both).iloc[-len(self.later.dates) :]
        y = self.later.rows([i])
        booked = y.net[0] if y.booked is None else y.booked[0]
        out["validation"] = regimes.report(labels, booked, y.entered[0])
        enough = [r for r in out["development"] if r["trades"] >= 20 and r["regime"] != "sin historia"]
        out["working_share"] = (
            float(np.mean([r["verdict"] == "funciona" for r in enough])) if enough else None
        )
        return out

    def account_study(self, i):
        out = {}
        rules = accounts.Rules(**{**self.spec["account"].get("rules", {}), **self.spec["accounts"]})
        split = len(self.dev.dates)
        dates = np.r_[self.dev.dates, self.later.dates]
        for name, config in (
            ("candidato", None if i is None else self.dev.config(i)),
            ("referencia", REFERENCE),
        ):
            if config is None:
                continue
            path = {}
            for shift, f in ((0, self.dev), (split, self.later)):
                got = accounts.excursions(f.s, f.inst, f.ledger(None, config))
                path |= {k + shift: v for k, v in got.items()}
            out[name] = {"config": config}
            for mode in accounts.MODES:
                r = accounts.Rules(**{**rules.__dict__, "mode": mode})
                out[name][mode] = accounts.simulate(
                    path, dates, r, {"desarrollo": (0, split), "no visto": (split, len(dates))}
                )
        return out

    def frictions(self, i):
        out = {}
        for part, f in (("development", self.dev), ("validation", self.later)):
            trades = f.ledger(i)
            bars = getattr(f, "s", None) or getattr(f, "d", None)  # one-minute bars, when the family has them
            minute = bars is not None
            f_ = execution.Friction(capital=float(self.spec["account"]["capital"]), seed=self.spec["seed"],
                                    margin_rate=0.10 if minute and f.inst.stake is None else 0.5,
                                    borrow_yearly=0.0 if minute else 0.01)  # fmt: skip
            extra = {}
            if minute:
                at = [(t["session"], t["entry_bar"]) for t in trades]
                extra = {"volume": [bars.v[a] for a in at], "spread_range": [(bars.h[a] - bars.l[a]) * bars.tick for a in at],
                         "multiplier": f.inst.multiplier, "integer": f.inst.stake is None}  # fmt: skip
            out[part] = execution.adjust(trades, f_, **extra)
        return out

    def other_instrument(self, i):
        c = self.spec["check"]
        parts = {"development": self.dev.dates, "comparison": self.later.dates}
        spec = {**self.spec, "dataset": c["dataset"], "instrument": c["instrument"],
                "split": {k: [str(d[0]), str(d[-1])] for k, d in parts.items()}}  # fmt: skip
        a, b = vault.development(self.root, spec), vault.validation(self.root, spec, self.store, self.eid)
        return {"dataset": c["dataset"], "note": "comprobación, no decide", "development": robustness.equity(a, i)["metrics"],
                "validation": robustness.equity(b, i)["metrics"]}  # fmt: skip

    def criteria(self, i, e):
        c, spec, check = self.spec["criteria"], self.spec, score.check
        dev, val = e["reports"]["development"]["metrics"], e["reports"]["validation"]["metrics"]
        stat, near = e["statistics"], e["robustness"]["neighbours"]
        double = self.later.variant(costs=2).rows([i]).metrics()["net"][0]
        double_dev = self.dev.variant(costs=2).rows([i]).metrics()["net"][0]
        ratio = lambda m: None if not m["trades"] else (m["gross"] / m["costs"] if m["costs"] else np.inf)  # noqa: E731
        low = lambda *v: None if any(x is None for x in v) else float(min(v))  # noqa: E731
        main, limit = e["monte_carlo"]["scenarios"]["bloques"], self.limit
        gross, both = low(ratio(dev), ratio(val)), low(double, double_dev)
        needed = spec["min_validation_trades"]
        factor = NO_LOSSES if val["profit_factor"] is None and val["net"] > 0 else val["profit_factor"]
        checks = [
            check("PBO", stat["pbo"]["pbo"], f"menos de {c['pbo']:.0%}", stat["pbo"]["pbo"] < c["pbo"]),
            check("Reality Check (p)", stat["reality_check"]["p_value"], f"menos de {c['reality_check_p']}",
                  stat["reality_check"]["p_value"] < c["reality_check_p"]),
            check("Sharpe corregido (DSR)", stat["deflated_sharpe"]["dsr"], f"{c['dsr']} o más",
                  stat["deflated_sharpe"]["dsr"] >= c["dsr"]),
            check("Validación: neto", val["net"], "mayor que $0", val["net"] > 0),
            check("Validación: profit factor", factor, f"{c['profit_factor']} o más",
                  (factor or 0) >= c["profit_factor"]),
            check("Validación: operaciones", val["trades"], f"{needed} o más", val["trades"] >= needed),
            check("Walk-forward: neto", e["walk_forward"]["main"]["net"], "mayor que $0", e["walk_forward"]["main"]["net"] > 0),
            check("Bruto / costo (el peor período)", gross, f"{c['gross_to_cost']} o más", (gross or 0) >= c["gross_to_cost"]),
            check("Neto con costo doble (el peor período)", both, "mayor que $0", (both or 0) > 0),
            check("Vecinas con ganancia", near.get("profitable"), f"{c['neighbours_profitable']:.0%} o más",
                  (near.get("profitable") or 0) >= c["neighbours_profitable"]),
            check("Vecinas: Sharpe mediano / candidato", near.get("median_to_own"), f"{c['neighbours_ratio']} o más",
                  (near.get("median_to_own") or 0) >= c["neighbours_ratio"]),
            check("Años positivos en desarrollo", dev["positive_years"], f"{c['positive_years']:.0%} o más",
                  dev["positive_years"] >= c["positive_years"]),
        ]  # fmt: skip
        if limit is not None:
            checks += [
                check("Validación: caída máxima", val["max_drawdown"], f"${limit:,.0f} o menos", val["max_drawdown"] <= limit),
                check("Monte Carlo: probabilidad de pasar el límite", main["p_drawdown_over_limit"],
                      f"{c['mc_drawdown_probability']:.0%} o menos", main["p_drawdown_over_limit"] <= c["mc_drawdown_probability"]),
            ]  # fmt: skip
        status, reasons = score.verdict(checks)
        return {
            "checks": checks,
            "status": status,
            "reasons": reasons,
            "all_passed": status == "HOLDOUT_PENDING",
        }

    def rate(self, i, e):
        cost2 = next(s for s in e["robustness"]["stress"] if s["case"] == "Costo ×2")
        stat, near = e["statistics"], e["robustness"]["neighbours"]
        main = e["monte_carlo"]["scenarios"]["bloques"]
        return score.score({
            "pbo": stat["pbo"]["pbo"], "rc_p": stat["reality_check"]["p_value"], "dsr": stat["deflated_sharpe"]["dsr"],
            "validation": e["reports"]["validation"]["metrics"], "walk_forward": e["walk_forward"]["main"],
            "max_drawdown": self.limit or self.spec["account"]["ruin"], "mc_drawdown_p95": main["drawdown_p95"],
            "mc_p_loss": main["p_loss"], "neighbours_profitable": near.get("profitable"),
            "neighbours_ratio": near.get("median_to_own"), "regimes_working": e["regimes"]["working_share"],
            "sharpe_base": e["reports"]["development"]["metrics"]["sharpe"], "sharpe_double_cost": cost2["sharpe"],
        })  # fmt: skip

    def open_holdout(self, i):
        f = vault.holdout(self.root, self.spec, self.store, self.eid)
        report = robustness.equity(f, i)
        m, c, check = report["metrics"], self.spec["criteria"], score.check
        ratio = m["gross"] / m["costs"] if m["trades"] and m["costs"] else None
        factor = NO_LOSSES if m["profit_factor"] is None and m["net"] > 0 else m["profit_factor"]
        checks = [
            check("Reserva: neto", m["net"], "mayor que $0", m["net"] > 0),
            check("Reserva: profit factor", factor, f"{c['profit_factor']} o más", (factor or 0) >= c["profit_factor"]),
            check("Reserva: bruto / costo", ratio, f"{c['gross_to_cost']} o más", (ratio or 0) >= c["gross_to_cost"]),
            check("Reserva: caída máxima", m["max_drawdown"], f"${self.max_drawdown:,.0f} o menos", m["max_drawdown"] <= self.max_drawdown),
        ]  # fmt: skip
        return {"report": report, "checks": checks, "seen_before": self.spec["holdout_seen"]}

    # ------------------------------------------------------------ the whole pipeline
    def execute(self) -> str:
        s, eid = self.store, self.eid
        s.update(
            eid,
            run_state="running",
            started=self.row["started"] or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        self.progress("datos", 0.01, status="BACKTESTING")
        self.dev = vault.development(self.root, self.spec)
        s.save(
            eid,
            "manifest",
            {
                "experiment": eid,
                "seed": self.spec["seed"],
                "code_version": self.row["code_version"],
                "dataset": self.spec["dataset"],
                "fingerprint": self.row["fingerprint"],
                "development": [str(self.dev.dates[0]), str(self.dev.dates[-1])],
                "development_days": len(self.dev.dates),
                "specification": self.spec,
            },
        )
        self.scan_info = self.scan()
        if s.load(eid, "búsqueda") is None:
            s.save(eid, "búsqueda", self.scan_info | {
                "profitable": float((self.table["net"] > 0).mean()), "eligible": int(np.isfinite(self.scores()).sum()),
                "best": self._best(), "start": str(self.dev.dates[0]), "end": str(self.dev.dates[-1]), "days": len(self.dev.dates)})  # fmt: skip
        if self.spec["optimizers"] and isinstance(self.dev, OrbFamily):
            self.stage("optimizadores", "OPTIMIZING", 0.16, self.optimizers)
        chosen = s.load(eid, "candidate") or self.choose()
        i = None if chosen is None else chosen["index"]
        if chosen is not None:
            vault.freeze(s, eid, chosen)
            s.update(eid, candidate=i)
            s.event(eid, f"candidato congelado: configuración {i}")
        e = {
            "statistics": self.stage("estadística", "STATISTICAL_VALIDATION", 0.3, lambda: self.statistics(i))
        }
        e["walk_forward"] = self.stage(
            "walk_forward", "WALK_FORWARD_VALIDATION", 0.55, lambda: self.walk_forward(i)
        )
        if i is None:
            self.save_table()
            return self.finish(
                "REJECTED", ["ninguna configuración cumplió el mínimo de operaciones y el límite de caída"]
            )
        self.later = vault.validation(self.root, self.spec, s, eid)
        self.joined = vault.history(self.root, self.spec, s, eid)
        now = "WALK_FORWARD_VALIDATION"
        self.stage("comparación", now, 0.62, lambda: self.comparison(i))
        e["reports"] = self.stage("informes", now, 0.68, lambda: self.candidate_reports(i))
        e["robustness"] = self.stage("robustez", now, 0.72, lambda: robustness.study(self.dev, i))
        e["monte_carlo"] = self.stage("monte_carlo", now, 0.78, lambda: self.monte_carlo(i))
        e["regimes"] = self.stage("regímenes", now, 0.86, lambda: self.regime_report(i))
        self.stage("fricciones", now, 0.88, lambda: self.frictions(i))
        if self.spec["accounts"] is not None and isinstance(self.dev, OrbFamily):
            self.stage("cuentas", now, 0.9, lambda: self.account_study(i))
        if self.spec["check"]:
            self.stage("otro_instrumento", now, 0.93, lambda: self.other_instrument(i))
        verdict = self.stage("criteria", now, 0.95, lambda: self.criteria(i, e))
        rating = self.stage("score", now, 0.96, lambda: self.rate(i, e))
        s.update(eid, score=rating["total"])
        if self.spec["kind"] == "reproducción":
            reasons = verdict["reasons"] or ["es una reproducción histórica: no puede aprobar una estrategia"]
            return self.finish("REJECTED" if verdict["status"] == "REJECTED" else "INCONCLUSIVE", reasons)
        if not verdict["all_passed"]:
            return self.finish(verdict["status"], verdict["reasons"])
        s.update(eid, status="HOLDOUT_PENDING")
        final = self.stage("reserva", "HOLDOUT_PENDING", 0.97, lambda: self.open_holdout(i))
        s.update(eid, status="HOLDOUT_EVALUATED")
        status, reasons = score.verdict(final["checks"])
        return self.finish("PAPER_TRADING_ELIGIBLE" if status == "HOLDOUT_PENDING" else status, reasons)

    def _best(self):
        """Best development row per metric, for the record. Only the registered rule picks the candidate."""
        out = {}
        enough = self.table["trades"] >= max(self.spec["select"]["min_trades"], 1)
        for n in ("net", "sharpe", "profit_factor", "calmar"):
            v = np.where(enough & np.isfinite(self.table[n]), self.table[n], -np.inf)
            i = int(v.argmax())
            out[n] = {
                "config": i,
                **self.dev.config(i),
                **{k: self.table[k][i] for k in ("net", "sharpe", "trades", "max_drawdown", "profit_factor")},
            }
        return out

    def finish(self, status, reasons) -> str:
        from quant_ai.lab.store import now

        self.store.update(self.eid, status=status, reasons=reasons, run_state="done", stage="terminado", progress=1.0,
                          finished=now(), seconds=self.before + self.guard.seconds, peak_mb=peak_mb(), error=None)  # fmt: skip
        self.store.event(self.eid, f"terminado: {status}")
        for p in (self.folder / "parts").glob(
            "*"
        ):  # month sums; rebuilt exactly from the configuration if needed
            p.unlink()
        return status


def run_one(store: Store, eid: str, guard: Guard | None = None) -> str:
    from quant_ai.lab.store import now

    try:
        return Run(store, eid, guard).execute()
    except Cancelled:
        store.update(eid, run_state="cancelled", control=None, finished=now())
        store.event(eid, "cancelado: lo ya calculado se conserva", "warning")
        return "cancelled"
    except Exception as error:
        store.update(eid, run_state="failed", error=f"{type(error).__name__}: {error}"[:500])
        store.event(eid, traceback.format_exc()[-3000:], "error")
        raise


def run_queue(root: Path, *, respect_hours=True, limit: int | None = None) -> list[tuple[str, str]]:
    """Work through the queue, one experiment at a time and one runner per machine."""
    store, out = Store(root), []
    with (Path(root) / "runner.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return out
        for row in store.list():  # a crash leaves "running" or "paused": continue from the checkpoints
            if row["run_state"] in ("running", "paused"):
                store.update(row["id"], run_state="queued")
                store.event(row["id"], "se retoma después de una interrupción", "warning")
        while (limit is None or len(out) < limit) and (eid := store.next_queued()):
            run = Guard(lambda e=eid: store.get(e)["control"],
                        lambda why, e=eid: (store.update(e, run_state="paused" if why else "running"),
                                            store.event(e, why or "continúa")), respect_hours=respect_hours)  # fmt: skip
            run.lower_priority()
            try:
                out.append((eid, run_one(store, eid, run)))
            except Exception:  # noqa: BLE001 - recorded in the registry; the queue goes on
                out.append((eid, "failed"))
    return out


def is_running(root: Path) -> bool:
    path = Path(root) / "runner.lock"
    if not path.exists():
        return False
    with path.open("r") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def start(root: Path) -> bool:
    """Launch the detached runner if none is active."""
    import os
    import subprocess
    import sys

    if is_running(root):
        return False
    env = os.environ | {"VECLIB_MAXIMUM_THREADS": "2", "OMP_NUM_THREADS": "2"}
    log = (Path(root) / "runner.log").open("a")
    subprocess.Popen([sys.executable, "-m", "quant_ai.lab", "--root", str(root), "run"], stdout=log, stderr=log,
                     stdin=subprocess.DEVNULL, start_new_session=True, env=env)  # fmt: skip
    return True


def research_cycle(root: Path, *, max_experiments=5, max_hours=2.0) -> list[str]:
    """Autonomous loop: queue what has not been tried yet with this data and code, within a budget.

    Ideas come from a fixed list (each daily family alone, each preset). Trials of earlier experiments on the same data
    are added to `prior_trials`, so every new attempt makes the next bar higher.
    """
    from quant_ai.lab.daily import FAMILIES
    from quant_ai.lab.data import DataError, dataset_meta
    from quant_ai.lab.presets import FAMILIAS_C, PRESETS, check_spec

    store = Store(root)
    ideas = [dict(s) for s in PRESETS.values()]
    ideas += [
        {**FAMILIAS_C, "name": f"SOLO-{n.upper()}", "title": f"Solo la familia {n}", "only": [n]}
        for n in FAMILIES
    ]
    made, began = [], time.monotonic()
    for idea in ideas:
        done = store.list()
        if len(made) >= max_experiments or (time.monotonic() - began) / 3600 >= max_hours:
            break
        try:
            mark = dataset_meta(root, idea["dataset"])["fingerprint"]
        except DataError:
            continue
        if any(r["name"] == idea["name"] and r["fingerprint"] == mark for r in done):
            continue
        earlier = 0
        for r in done:
            stats = store.load(r["id"], "estadística") if r["dataset"] == idea["dataset"] else None
            earlier += round(stats["dependence"]["correlacion_media"]) if stats else 0
        spec = check_spec(
            {**idea, "prior_trials": idea["prior_trials"] + (earlier if idea["name"] not in PRESETS else 0)}
        )
        made.append(store.create(spec, mark))
        run_queue(root, limit=1)
    return made
