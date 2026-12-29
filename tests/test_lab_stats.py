"""Statistics against hand-computable cases and slow independent implementations."""

from itertools import combinations
from math import e, sqrt
from statistics import NormalDist

import numpy as np
import pytest

from quant_ai.lab import metrics, optimize
from quant_ai.lab.overfit import (
    EULER,
    block_stats,
    deflated_sharpe,
    dependence,
    expected_max_sharpe,
    min_track_record,
    pbo,
    psr,
    reality_check,
    stationary_weights,
)  # fmt: skip
from quant_ai.lab.space import Space


def noise(n=30, days=320, seed=0, edge=0.0):
    x = np.random.default_rng(seed).normal(0, 1, (n, days))
    x[3 % n] += edge
    return x


def test_cscv_has_exactly_12870_combinations_and_matches_a_plain_loop():
    x = noise(12, 333)
    got = pbo(*block_stats([x[:5], x[5:]]), metric="sharpe")
    assert got["combinations"] == 12_870
    edges = np.linspace(0, 333, 17).round().astype(int)
    parts = [np.arange(a, b) for a, b in zip(edges[:-1], edges[1:], strict=True)]
    below, losses = 0, 0
    for pick in combinations(range(16), 8):
        inside = np.concatenate([parts[i] for i in pick])
        outside = np.setdiff1d(np.arange(333), inside)
        a = x[:, inside].mean(1) / x[:, inside].std(1, ddof=1)
        b = x[:, outside].mean(1) / x[:, outside].std(1, ddof=1)
        win = a.argmax()
        rank = 1 + (b < b[win]).sum()
        below += rank / 13 <= 0.5
        losses += b[win] < 0
    assert got["pbo"] == pytest.approx(below / 12_870) and got["probability_of_loss"] == pytest.approx(
        losses / 12_870
    )


def test_pbo_separates_skill_from_noise():
    assert pbo(*block_stats([noise(edge=0.5)]))["pbo"] < 0.01
    assert np.mean([pbo(*block_stats([noise(seed=s)], 8))["pbo"] for s in range(20)]) == pytest.approx(
        0.5, abs=0.15
    )


def test_pbo_ties_share_their_rank():
    same = np.tile(noise(1, 160), (6, 1))
    assert pbo(*block_stats([same]))["median_logit"] == pytest.approx(0)


def test_stationary_bootstrap_has_the_requested_block_length_and_uniform_days():
    w = stationary_weights(200, 4000, 10, np.random.default_rng(0))
    assert (w.sum(0) == 200).all() and w.mean(1) == pytest.approx(np.ones(200), abs=0.2)
    line = np.arange(200)
    wave = np.sin(2 * np.pi * line / 200)[:, None]
    assert ((w * wave).sum(0) / 200).std() > 2 * wave.std() / sqrt(200)  # keeps temporal dependence


def test_reality_check_matches_a_direct_bootstrap():
    x = noise(8, 120, 4)
    got = reality_check(lambda: iter([x[:3], x[3:]]), 120, replications=300, block=5, seed=9)
    w = stationary_weights(120, 300, 5, np.random.default_rng(9))
    centred = x - x.mean(1, keepdims=True)
    null = [max(sqrt(120) * (centred[k] @ w[:, r]) / 120 for k in range(8)) for r in range(300)]
    observed = sqrt(120) * x.mean(1).max()
    assert got["p_value"] == pytest.approx((1 + np.sum(np.array(null) >= observed)) / 301)
    assert got["winner"] == x.mean(1).argmax()


def test_reality_check_size_and_power():
    small = [reality_check(lambda s=s: iter([noise(20, 150, s)]), 150, replications=199, seed=s)["p_value"] < 0.05
             for s in range(60)]  # fmt: skip
    assert np.mean(small) < 0.15
    assert reality_check(lambda: iter([noise(edge=0.4)]), 320, replications=999)["p_value"] < 0.01


def test_deflated_sharpe_formulas():
    n = NormalDist()
    assert psr(0.1, 0, 101) == pytest.approx(n.cdf(0.1 * 10 / sqrt(1 + 0.1**2 / 2)))
    want = 0.5 * ((1 - EULER) * n.inv_cdf(1 - 1 / 100) + EULER * n.inv_cdf(1 - 1 / (100 * e)))
    assert expected_max_sharpe(0.25, 100) == pytest.approx(want)
    simulated = np.random.default_rng(0).normal(0, 0.5, (20_000, 100)).max(1).mean()
    assert expected_max_sharpe(0.25, 100) == pytest.approx(simulated, rel=0.02)
    # The numerical example of the DSR paper: SR 2.5 a year over 1250 days, 100 trials, variance 1/2 a year.
    bar = expected_max_sharpe(0.5 / 250, 100)
    assert bar == pytest.approx(0.1132, abs=5e-4)
    assert psr(2.5 / sqrt(250), bar, 1250, -3, 10) == pytest.approx(0.9004, abs=5e-4)
    days = min_track_record(0.1, 0, 0, 3)
    assert psr(0.1, 0, days) == pytest.approx(0.95)


def test_effective_trials_match_the_dense_correlation_matrix():
    base = noise(6, 200)
    x = np.vstack([base + 0.3 * noise(6, 200, s) for s in range(1, 6)])
    c = np.corrcoef(x)
    got = dependence(iter([x[:7], x[7:]]), 200)
    m = len(x)
    r = (c.sum() - m) / (m * (m - 1))
    assert got["mean_correlation"] == pytest.approx(r, abs=1e-5)
    assert got["participacion"] == pytest.approx(m**2 / (c**2).sum(), rel=1e-4) and got["participacion"] < 8
    assert got["correlacion_media"] == pytest.approx(max(r, 0) + (1 - max(r, 0)) * m, rel=1e-4)
    out = deflated_sharpe(x[0], got)
    assert out["sensitivity"]["todas"]["dsr"] <= out["sensitivity"]["participacion"]["dsr"]


def test_metric_table_by_hand():
    x = np.array([[10.0, -5, 0, 20, -10, -10]])
    m = metrics.table(x, x != 0, np.where(x != 0, 1.0, 0))
    assert m["net"][0] == 5 and m["trades"][0] == 5 and m["max_drawdown"][0] == 20
    assert m["profit_factor"][0] == pytest.approx(30 / 25) and m["win_rate"][0] == pytest.approx(0.4)
    assert m["gross"][0] == 10 and m["cost_to_gross"][0] == pytest.approx(0.5)
    assert m["sharpe"][0] == pytest.approx(x.mean() / x.std(ddof=1) * sqrt(252))
    assert np.isnan(metrics.table(np.zeros((1, 5)))["sharpe"][0])


def test_pareto_front_keeps_only_non_dominated_rows():
    f = np.array([[1, 5], [2, 4], [2, 3], [3, 1], [0, 0], [3, 1]])
    assert metrics.pareto_front(f).tolist() == [0, 1, 3, 5]


SPACE = Space(("a", "b", "c"), (tuple(range(20)), tuple(range(20)), ("x", "y", "z")))


def hill(ids):
    g = SPACE.genes(ids)
    return -((g[:, 0] - 13) ** 2) - (g[:, 1] - 6) ** 2 - 5.0 * (g[:, 2] != 1)


@pytest.mark.parametrize("method", ["genético", "aleatoria", "bayesiana"])
def test_optimisers_are_reproducible_and_respect_the_budget(method):
    runs = []
    for _ in range(2):
        f = optimize.Objective(SPACE, hill, 200)
        runs.append(optimize.METHODS[method](f, seed=5))
        assert (
            f.unique <= 200 and len(f.order) == len(set(f.order)) and not runs[-1]["global_optimum_verified"]
        )
    assert runs[0]["best"] == runs[1]["best"] and runs[0]["curve"] == runs[1]["curve"]
    assert runs[0]["fitness"] >= (-2 if method != "aleatoria" else -20)


def test_genetic_defaults_and_history():
    f = optimize.Objective(SPACE, hill)
    got = optimize.genetic(f, seed=1)
    first = got["history"][0]
    assert len(first["family"]) == 20 and first["mutation_rate"] == 0.2
    best = [h["best"] for h in got["history"]]
    assert best == sorted(best)  # elites are never lost
    child = next(p for p in got["history"][1]["family"] if p["parents"])
    elites = {p["config"] for p in first["family"][:4]}
    assert set(child["parents"]) <= elites
    assert max(h["mutation_rate"] for h in got["history"]) > 0.2 and got["attempts"] > got["unique"]


def test_exhaustive_is_the_only_method_that_claims_the_global_optimum():
    f = optimize.Objective(SPACE, hill)
    got = optimize.exhaustive(f)
    assert (
        got["global_optimum_verified"]
        and got["unique"] == 1200
        and got["best"] == SPACE.index(dict(a=13, b=6, c="y"))
    )


def test_nsga2_front_is_not_dominated():
    f = optimize.Objective(SPACE, lambda ids: np.stack([SPACE.genes(ids)[:, 0], -SPACE.genes(ids)[:, 0]
                                                        + SPACE.genes(ids)[:, 1]], 1).astype(float), 300)  # fmt: skip
    got = optimize.nsga2(f, seed=2, names=("p", "q"))
    values = np.array([p["values"] for p in got["front"]])
    assert len(metrics.pareto_front(values)) == len(values) and f.unique <= 300


def test_space_constraints_and_neighbours():
    s = Space(("fast", "slow"), ((5, 10, 20), (10, 20, 40)), lambda c: c["fast"] < c["slow"])
    assert len(s.valid_indices()) == 6 and all(s.valid(int(i)) for i in s.valid_indices())
    i = s.index({"fast": 10, "slow": 20})
    assert {tuple(s.config(int(k)).values()) for k in s.neighbours(i)} == {(5, 20), (10, 40)}


def test_genetic_keeps_twenty_people_every_generation():
    space = Space(("a", "b", "c"), (tuple(range(20)), tuple(range(20)), tuple(range(20))))
    f = optimize.Objective(space, lambda ids: -((space.genes(ids) - 11) ** 2).sum(1).astype(float), 1000)
    r = optimize.genetic(f, seed=1)
    assert all(len(g["family"]) == 20 for g in r["history"]) and r["generations"] > 10
    assert r["attempts"] == 20 * r["generations"] and r["unique"] <= r["attempts"]
    assert r["fitness"] >= -3


def test_two_trades_on_one_day_are_counted_without_breaking_the_report():
    from types import SimpleNamespace

    from quant_ai.lab import robustness
    from quant_ai.lab.metrics import table

    net = np.array([[10.0, 0.0, -5.0, 20.0]])
    count = np.array([[2, 0, 1, 1]], np.int16)
    t = table(net, count)
    assert t["trades"][0] == 4 and t["win_rate"][0] == pytest.approx(2 / 3) and t["avg_loss"][0] == 5
    rows = SimpleNamespace(net=net, entered=count, cost=net * 0, ambiguous=count * 0, booked=None)
    dates = np.array(["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"], "datetime64[D]")
    r = robustness.equity(SimpleNamespace(rows=lambda i: rows, dates=dates), 0)
    assert sum(r["trade_hist"]["counts"]) == 3 and r["trade_hist"]["edges"][0] == -5 and r["exposure"] == 0.75
