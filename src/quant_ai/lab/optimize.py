"""Search methods over a finite Space. All share one objective, one cache and one evaluation budget."""

from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np

from quant_ai.lab.metrics import pareto_front
from quant_ai.lab.space import Space


class Budget(Exception):
    pass


class Objective:
    """Caches scores by configuration. `attempts` counts requests, `unique` counts real evaluations."""

    def __init__(self, space: Space, score: Callable[[np.ndarray], np.ndarray], limit: int | None = None):
        self.space, self._score, self.limit = space, score, limit
        self.cache: dict[int, np.ndarray] = {}
        self.attempts, self.order = 0, []

    @property
    def unique(self) -> int:
        return len(self.cache)

    @property
    def full(self) -> bool:
        return self.limit is not None and self.unique >= self.limit

    def __call__(self, ids) -> np.ndarray:
        ids = [int(i) for i in ids]
        self.attempts += len(ids)
        new = [i for i in dict.fromkeys(ids) if i not in self.cache]
        if self.limit is not None:
            new = new[: self.limit - self.unique]
        if new:
            for i, value in zip(new, np.asarray(self._score(np.array(new))), strict=True):
                self.cache[i] = value
                self.order.append(i)
        missing = (
            np.full_like(np.asarray(next(iter(self.cache.values()))), -np.inf, dtype=float)
            if self.cache
            else -np.inf
        )
        return np.array([self.cache.get(i, missing) for i in ids], float)

    def best(self) -> tuple[int, float]:
        """Highest score, ties to the lowest ID."""
        i = min(self.cache, key=lambda k: (-float(self.cache[k]), k))
        return i, float(self.cache[i])


def _result(method, f: Objective, started, **extra):
    i, value = f.best()
    curve, top = [], -np.inf
    for n, k in enumerate(f.order, 1):
        if float(f.cache[k]) > top:
            top = float(f.cache[k])
            curve.append([n, top if np.isfinite(top) else None])
    return {"method": method, "best": i, "fitness": value if np.isfinite(value) else None, "attempts": f.attempts,
            "unique": f.unique, "possible": f.space.size, "seconds": time.perf_counter() - started, "curve": curve,
            "global_optimum_verified": f.unique >= len(f.space.valid_indices()) if method == "exhaustiva" else False,
            **extra}  # fmt: skip


def _random_valid(space: Space, rng, count: int, avoid=()) -> list[int]:
    out, seen = [], set(avoid)
    for _ in range(200 if count > 0 else 0):
        for i in rng.integers(0, space.size, max(4 * count, 16)):
            i = int(i)
            if i not in seen and space.valid(i):
                seen.add(i)
                out.append(i)
                if len(out) == count:
                    return out
    return out


def random_search(f: Objective, *, seed=0, batch=256, **_) -> dict:
    started, rng = time.perf_counter(), np.random.default_rng(seed)
    while not f.full:
        ids = _random_valid(f.space, rng, min(batch, f.limit - f.unique), f.cache)
        if not ids:
            break
        f(ids)
    return _result("aleatoria", f, started, seed=seed)


def exhaustive(f: Objective, *, batch=5000, **_) -> dict:
    started = time.perf_counter()
    ids = f.space.valid_indices()
    for k in range(0, len(ids), batch):
        f(ids[k : k + batch])
    return _result("exhaustiva", f, started)


def genetic(
    f: Objective,
    *,
    seed=0,
    population=20,
    elite=4,
    mutation=0.2,
    generations=200,
    patience=25,
    immigrants=4,
    on_generation: Callable[[dict], None] = lambda g: None,
    **_,
) -> dict:
    """Elites survive; two parents drawn from the elites; uniform crossover; each gene mutates with `mutation`.

    After 5 generations without progress the mutation rate grows up to 3x, and random newcomers replace the worst
    children. Stops at `patience` stale generations, the generation limit or the evaluation budget.
    """
    if not 2 <= elite < population or not 0 <= mutation <= 1:
        raise ValueError("invalid genetic settings")
    started, rng, space = time.perf_counter(), np.random.default_rng(seed), f.space
    shape = np.array(space.shape)
    people = _random_valid(space, rng, population)
    parents: list = [None] * len(people)
    births = [[] for _ in people]
    history, best, stale = [], -np.inf, 0
    for generation in range(generations):
        scores = f(people)
        order = sorted(range(len(people)), key=lambda k: (-scores[k], people[k]))
        finite = scores[np.isfinite(scores)]
        top = float(scores[order[0]])
        gain = top - best if np.isfinite(best) and np.isfinite(top) else None
        stale = 0 if top > best else stale + 1
        best = max(best, top)
        genes = space.genes(people)
        diversity = float(
            np.mean([len(np.unique(genes[:, k])) / min(len(people), shape[k]) for k in range(len(shape))])
        )
        rate = mutation * (1 + 2 * min(max(stale - 4, 0) / 10, 1))
        row = {
            "generation": generation, "best": _f(top), "best_config": people[order[0]],
            "mean": _f(finite.mean()) if len(finite) else None, "worst": _f(finite.min()) if len(finite) else None,
            "eligible": int(len(finite)), "diversity": diversity, "mutation_rate": rate,
            "improvement_pct": _f(100 * gain / abs(best)) if gain and best else 0.0, "stale": stale,
            "unique": f.unique, "attempts": f.attempts, "seconds": time.perf_counter() - started,
            "family": [{"config": people[k], "parents": parents[k], "mutated": births[k], "fitness": _f(scores[k])}
                       for k in order],
        }  # fmt: skip
        history.append(row)
        on_generation(row)
        if stale >= patience or f.full or generation == generations - 1:
            break
        elites = list(dict.fromkeys(people[k] for k in order))[:elite]
        children, parents, births = list(elites), [None] * len(elites), [[] for _ in elites]
        fresh = immigrants if stale >= 5 else 0
        tries = 0
        while len(children) < population - fresh and tries < 5000:
            tries += 1
            a, b = (space.genes(int(p)) for p in rng.choice(elites, 2, replace=len(elites) < 2))
            child = np.where(rng.random(len(shape)) < 0.5, a, b)
            hit = rng.random(len(shape)) < rate
            child = np.where(hit, rng.integers(0, shape), child)
            i = int(space.flat(child))
            # Do not spend a slot on a duplicate of this generation; repeats from earlier ones come from the cache.
            if space.valid(i) and i not in children:
                children.append(i)
                parents.append([int(space.flat(a)), int(space.flat(b))])
                births.append([space.names[k] for k in np.flatnonzero(hit)])
        new = _random_valid(space, rng, population - len(children), children)
        children += new
        parents += [None] * len(new)
        births += [["nuevo"] for _ in new]
        people = children
    return _result("genético", f, started, seed=seed, generations=len(history), history=history,
                   stopped="presupuesto" if f.full else "estancamiento" if stale >= patience else "generaciones")  # fmt: skip


def bayesian(f: Objective, *, seed=0, initial=40, batch=8, pool=1500, window=400, **_) -> dict:
    """Gaussian process on scaled grid positions with expected improvement over a random candidate pool.

    Only the best and latest `window` points enter the kernel, so the cost per step stays bounded.
    """
    started, rng, space = time.perf_counter(), np.random.default_rng(seed), f.space
    numeric = np.array([all(isinstance(v, (int, float)) for v in vals) for vals in space.values])

    def encode(ids):
        g = space.genes(ids).astype(float)
        columns = []
        for k, size in enumerate(space.shape):
            if numeric[k]:
                columns.append(g[:, k : k + 1] / max(size - 1, 1))
            else:
                columns.append(0.7 * (g[:, k : k + 1] == np.arange(size)))
        return np.hstack(columns)

    def kernel(a, b):
        d2 = ((a[:, None] - b[None]) ** 2).sum(-1)
        return np.exp(-d2 / (2 * 0.25**2))

    f(_random_valid(space, rng, min(initial, f.limit or initial)))
    while not f.full:
        ids = np.array(f.order)
        y = np.array([float(f.cache[i]) for i in ids])
        good = np.isfinite(y)
        y = np.where(good, y, (y[good].min() if good.any() else 0) - (y[good].std() if good.any() else 1))
        if len(ids) > window:
            keep = np.unique(
                np.r_[np.argsort(-y, kind="stable")[: window // 2], np.arange(len(ids))[-window // 2 :]]
            )
            ids, y = ids[keep], y[keep]
        mean, scale = y.mean(), y.std() or 1.0
        x = encode(ids)
        low = np.linalg.cholesky(kernel(x, x) + 0.02 * np.eye(len(x)))
        alpha = np.linalg.solve(low.T, np.linalg.solve(low, (y - mean) / scale))
        near = space.neighbours(f.best()[0], 2)
        candidates = list(dict.fromkeys([*(int(i) for i in near if int(i) not in f.cache),
                                         *_random_valid(space, rng, pool, f.cache)]))  # fmt: skip
        if not candidates:
            break
        k = kernel(encode(np.array(candidates)), x)
        mu = k @ alpha
        sd = np.sqrt(np.maximum(1 - (np.linalg.solve(low, k.T) ** 2).sum(0), 1e-9))
        z = (mu - (y.max() - mean) / scale - 0.01) / sd
        phi = np.exp(-z * z / 2) / np.sqrt(2 * np.pi)
        cdf = 0.5 * (1 + _erf(z / np.sqrt(2)))
        gain = sd * (z * cdf + phi)
        f(np.array(candidates)[np.argsort(-gain, kind="stable")[:batch]])
    return _result("bayesiana", f, started, seed=seed)


def _erf(x):
    """Abramowitz and Stegun 7.1.26, absolute error below 1.5e-7."""
    t = 1 / (1 + 0.3275911 * np.abs(x))
    poly = t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))))
    return np.sign(x) * (1 - poly * np.exp(-x * x))


def nondominated_ranks(values: np.ndarray) -> np.ndarray:
    ranks, left, level = np.full(len(values), -1), np.arange(len(values)), 0
    while len(left):
        front = left[pareto_front(values[left])]
        ranks[front] = level
        left, level = np.setdiff1d(left, front), level + 1
    return ranks


def crowding(values: np.ndarray, ranks: np.ndarray) -> np.ndarray:
    out = np.zeros(len(values))
    v = np.where(np.isfinite(values), values, -1e12)
    for level in np.unique(ranks):
        at = np.flatnonzero(ranks == level)
        for k in range(v.shape[1]):
            order = at[np.argsort(v[at, k], kind="stable")]
            span = v[order[-1], k] - v[order[0], k]
            out[order[[0, -1]]] = np.inf
            if span > 0 and len(order) > 2:
                out[order[1:-1]] += (v[order[2:], k] - v[order[:-2], k]) / span
    return out


def nsga2(f: Objective, *, seed=0, population=40, mutation=0.2, generations=500, names=(), **_) -> dict:
    """NSGA-II. The objective returns one row per configuration with every column maximised."""
    started, rng, space = time.perf_counter(), np.random.default_rng(seed), f.space
    shape = np.array(space.shape)
    people = np.array(_random_valid(space, rng, population))
    values = f(people)
    done = 0
    for done in range(1, generations + 1):  # noqa: B007
        if f.full:
            break
        ranks = nondominated_ranks(values)
        room = crowding(values, ranks)
        children, tries = [], 0
        while len(children) < population and tries < 5000:
            tries += 1
            picks = []
            for _ in range(2):
                a, b = rng.integers(0, len(people), 2)
                picks.append(a if (ranks[a], -room[a], people[a]) <= (ranks[b], -room[b], people[b]) else b)
            a, b = space.genes(people[picks])
            child = np.where(rng.random(len(shape)) < 0.5, a, b)
            child = np.where(rng.random(len(shape)) < mutation, rng.integers(0, shape), child)
            i = int(space.flat(child))
            if space.valid(i) and i not in children and i not in people:
                children.append(i)
        if not children:
            break
        pool = np.r_[people, children]
        scores = np.vstack([values, f(children)])
        ranks = nondominated_ranks(scores)
        room = crowding(scores, ranks)
        keep = sorted(range(len(pool)), key=lambda k: (ranks[k], -room[k], pool[k]))[:population]
        people, values = pool[keep], scores[keep]
    ids = np.array(f.order)
    every = np.array([f.cache[i] for i in f.order])
    front = pareto_front(every)
    front = front[np.isfinite(every[front]).all(1)]
    return {"method": "NSGA-II", "seed": seed, "attempts": f.attempts, "unique": f.unique, "possible": space.size,
            "seconds": time.perf_counter() - started, "generations": done, "objectives": list(names),
            "front": [{"config": int(ids[k]), "values": [float(v) for v in every[k]]} for k in front],
            "global_optimum_verified": False}  # fmt: skip


def _f(v):
    v = float(v)
    return v if np.isfinite(v) else None


METHODS = {"genético": genetic, "aleatoria": random_search, "bayesiana": bayesian}
