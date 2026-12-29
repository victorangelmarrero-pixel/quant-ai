import numpy as np
import pandas as pd
import pytest

from quant_ai.lab import accounts, daily, execution, montecarlo, regimes, robustness, score, splits
from quant_ai.lab.data import MINUTES, build_sessions, pick_front_contract, read_bars, synthetic_sessions
from quant_ai.lab.families import OrbFamily
from quant_ai.lab.metrics import summary, table
from quant_ai.lab.specs import INSTRUMENTS


# ------------------------------------------------------------ metrics
def test_booked_drives_trade_columns_and_net_drives_drawdown():
    net, booked = [[10, -30, 40, 0]], [[0, 0, 20, 0]]
    m = table(net, [[0, 0, 1, 0]], [[0, 0, 2, 0]], booked=booked)
    assert (
        m["trades"][0] == 1 and m["win_rate"][0] == 1 and m["max_drawdown"][0] == 30 and m["gross"][0] == 22
    )
    s = summary(np.array(net[0]), np.array([0, 0, 1, 0], bool), dates=np.arange("2020-01-01", 4, dtype="datetime64[D]"),
                booked=np.array(booked[0]))  # fmt: skip
    assert s["expected_shortfall"] == 20 and s["longest_losing_streak"] == 0


# ------------------------------------------------------------ splits
@pytest.fixture(scope="module")
def monthly():
    dates = np.arange("2020-01-01", "2022-01-01", dtype="datetime64[D]")
    x = np.random.default_rng(0).normal(0, 10, (30, len(dates)))
    x[7] += 4
    m = splits.Months(dates)
    m.add(m.reduce(x, x != 0))
    return dates, x, m.close()


def test_month_sums_equal_the_full_calculation(monthly):
    dates, x, m = monthly
    months = np.asarray(dates, "datetime64[M]")
    for pick in (range(24), range(5, 14), [3, 4, 9]):
        keep = np.isin(months, m.names[list(pick)])
        got, want = m.window(pick), table(x[:, keep])
        for k in ("net", "sharpe", "max_drawdown", "trades"):
            assert np.allclose(got[k], want[k], rtol=1e-4, atol=1e-3), k


def test_walk_forward_uses_the_past_and_counts_each_day_once(monthly):
    _, x, m = monthly
    w = splits.walk_forward(m, train=6, test=3, step=1, min_trades=0)
    assert [p[1] for p in w["picks"]] == [[k] for k in range(6, 24)]
    assert w["net"] == pytest.approx(sum(m.data["total"][i, k].sum() for i, k in w["picks"]))
    changed = splits.Months.__new__(splits.Months)
    changed.__dict__ = {**m.__dict__, "data": {k: v.copy() for k, v in m.data.items()}}
    changed.data["total"][:, 15:] = -99
    v = splits.walk_forward(changed, train=6, test=3, step=1, min_trades=0)
    assert [p[0] for p in v["picks"][:10]] == [p[0] for p in w["picks"][:10]]
    assert all(row["test"][0] > row["train"][1] for row in w["windows"])


def test_purged_cv_leaves_a_gap(monthly):
    *_, m = monthly
    cv = splits.purged_cv(m, folds=4, embargo=1, min_trades=0)
    assert len(cv["folds"]) == 4 and cv["folds"][0]["config"] == 7


def test_boundaries_are_chronological():
    assert splits.boundaries(1000) == (600, 800)
    with pytest.raises(ValueError):
        splits.boundaries(1000, (0.5, 0.6, -0.1))


# ------------------------------------------------------------ Monte Carlo
def test_path_summary_by_hand():
    y = np.array([[10, -30, 5], [5, 5, 5.0]])
    s = montecarlo.paths_summary(y, capital=100, ruin=20, target=15)
    assert s["p_loss"] == 0.5 and s["worst_drawdown"] == 30 and s["expected_drawdown"] == 15
    assert s["p_ruin"] == 0.5 and s["p_target"] == 0.5 and s["p_drawdown_over_limit"] == 0.5


def test_scenarios_are_reproducible_and_bad_ones_are_worse():
    rng = np.random.default_rng(1)
    x = rng.normal(5, 50, 800)
    cost = np.full(800, 3.0)
    how = dict(delayed=x - 2, neighbours=np.stack([x, x - 1]), sims=2000)
    a, b = montecarlo.run(x, cost, **how), montecarlo.run(x, cost, **how)
    assert a == b and set(a["scenarios"]) == set(montecarlo.SCENARIOS)
    base = a["scenarios"]["bloques"]
    assert base["mean"] == pytest.approx(x.mean() * 252, rel=0.1)
    for name in (
        "deslizamiento",
        "comisión",
        "poca liquidez",
        "caída repentina",
        "choque correlacionado",
        "retrasos",
    ):
        assert a["scenarios"][name]["mean"] < base["mean"], name
    assert a["scenarios"]["rachas malas"]["drawdown_p95"] > a["scenarios"]["días"]["drawdown_p95"]
    streaks = a["scenarios"]["rachas malas"]
    assert streaks["mean"] == pytest.approx(x.mean() * 252, rel=0.15)
    assert streaks["p95"] - streaks["p05"] > 1.5 * (a["scenarios"]["días"]["p95"] - a["scenarios"]["días"]["p05"])
    assert a["scenarios"]["deslizamiento"]["mean"] == pytest.approx(base["mean"] - 252 * 3, rel=0.12)


def test_shuffle_keeps_the_same_days():
    x = np.arange(100.0)
    y = montecarlo.draw("barajar", np.random.default_rng(0), x, x, 5, 100)
    assert (np.sort(y, 1) == x).all()


# ------------------------------------------------------------ regimes
def market(n=900, seed=2):
    rng = np.random.default_rng(seed)
    calm = (np.arange(n) // 150) % 2 == 0
    r = rng.normal(0.0003, np.where(calm, 0.006, 0.025))
    c = 100 * np.exp(np.cumsum(r))
    o = np.r_[100, c[:-1]]
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.002, "low": np.minimum(o, c) * 0.998, "close": c,
                         "volume": rng.integers(1, 9, n).astype(float)}), calm  # fmt: skip


def test_regime_labels_never_use_the_same_day_or_later():
    f, _ = market()
    model = regimes.Regimes().fit(f, 600)
    want = model.label(f)
    g = f.copy()
    g.iloc[700:] *= 5
    assert model.label(g).iloc[:701].equals(want.iloc[:701])


def test_hmm_finds_the_turbulent_stretches():
    f, calm = market()
    r = np.log(f["close"]).diff().dropna().to_numpy()
    p = regimes.Hmm().fit(r).filter(r)
    assert ((p > 0.5) == ~calm[1:]).mean() > 0.9


def test_change_points_react_to_a_jump_in_volatility():
    x = np.r_[np.ones(200), np.full(50, 30.0)] + np.random.default_rng(0).normal(0, 0.5, 250)
    since, alarms = regimes.change_points(x, 1.0, 3.0)
    assert not [a for a in alarms if a < 200] and 200 <= alarms[0] < 205 and len(since) == 250


# ------------------------------------------------------------ accounts
def day(up, down, net):
    return np.array([*up, net], float), np.array([*down, net], float), float(net)


def test_account_passes_fails_and_waits():
    r = accounts.Rules()
    got = accounts.attempt({0: day([1600], [-50], 1500), 1: day([1600], [0], 1500)}, 0, 5, r)
    assert got["status"] == "aprobada" and got["profit"] == 3000 and got["sessions"] == 2
    got = accounts.attempt({0: day([0], [-2100], 100)}, 0, 5, r)
    assert (got["status"], got["reason"]) == ("fallada", "pérdida máxima")
    assert accounts.attempt({0: day([0], [-10], 100)}, 0, 5, r)["status"] == "pendiente"


def test_drawdown_modes_differ():
    path = {0: day([1500], [0], 1000), 1: day([0], [-1100], -1100)}
    status = lambda mode, p=path: accounts.attempt(p, 0, 2, accounts.Rules(mode=mode))["status"]  # noqa: E731
    assert [status(m) for m in accounts.MODES] == ["pendiente", "pendiente", "pendiente"]
    path[1] = day(
        [0], [-1500], -1500
    )  # from the live top of 1,500 the floor is -500: broken only in live mode
    assert [status(m) for m in accounts.MODES] == ["pendiente", "pendiente", "fallada"]
    path[1] = day([0], [-2000], -1900)
    assert [status(m) for m in accounts.MODES] == ["pendiente", "fallada", "fallada"]


def test_daily_limit_consistency_and_time():
    r = accounts.Rules(daily_loss=500, max_sessions=3)
    got = accounts.attempt({0: day([0], [-900], 400)}, 0, 9, r)
    assert got["profit"] == -500 and got["reason"] == "se acabó el tiempo"
    one = {0: day([3000], [0], 3000)}
    assert accounts.attempt(one, 0, 3, accounts.Rules(consistency=0.5))["status"] == "pendiente"
    with pytest.raises(ValueError):
        accounts.Rules(contracts=2)


def test_accounts_start_monthly_and_do_not_cross_segments():
    s = synthetic_sessions(150, seed=3)
    f = OrbFamily(s, INSTRUMENTS["MNQ"])
    q = f.config(4321)
    path = accounts.excursions(s, f.inst, f.ledger(None, q))
    assert all(down.min() <= net <= up.max() + 1e-9 for up, down, net in path.values())
    out = accounts.simulate(path, s.dates, accounts.Rules(), {"a": (0, 80), "b": (80, 150)})
    assert all(x["last"] < 80 for x in out["segments"]["a"]["accounts"])
    a = out["segments"]["a"]
    assert a["passed"] + a["failed"] + a["pending"] == a["total"] and a["independent"]["total"] <= a["total"]


# ------------------------------------------------------------ execution
TRADE = {
    "date": "2020-01-02",
    "exit_date": "2020-01-12",
    "side": "corto",
    "entry": 100.0,
    "quantity": 10.0,
    "net": 50.0,
}


def test_frictions_by_hand():
    f = execution.Friction(reject_probability=0, borrow_yearly=0.365, funding_daily=0.001, capital=10_000)
    got = execution.adjust([TRADE], f)
    assert got["adjusted_net"] == pytest.approx(50 - 10 - 10) and "no calculados" in got["volume"]
    got = execution.adjust(
        [TRADE], execution.Friction(reject_probability=0), volume=[100], spread_range=[2.0]
    )
    assert got["counts"]["parciales"] == 1 and got["adjusted_net"] == pytest.approx(
        25 - 2 * 0.5 * 2 * np.sqrt(0.05) * 5
    )
    assert execution.adjust([TRADE], execution.Friction(reject_probability=1))["executed"] == 0
    assert (
        execution.adjust([TRADE], execution.Friction(reject_probability=0, capital=50))["counts"][
            "sin_margen"
        ]
        == 1
    )
    assert (
        execution.adjust([TRADE], execution.Friction(halted_dates=("2020-01-02",)))["counts"]["detenidas"]
        == 1
    )


# ------------------------------------------------------------ robustness and score
def test_perturbations_stay_near_and_leave_the_grid():
    f = OrbFamily(synthetic_sessions(80), INSTRUMENTS["MNQ"])
    out = robustness.perturbations(f, f.space.index({"range_min": 30, "target_mult": 2.5, "stop_mult": 2.0,
                                                     "exit_time": "14:30", "direction": "ambas"}))  # fmt: skip
    values = {(p["parameter"], p["change"]): p["value"] for p in out}
    assert (
        values[("range_min", 0.1)] == 33
        and values[("stop_mult", -0.2)] == 1.6
        and values[("exit_time", 15)] == "14:45"
    )


def test_score_cannot_hide_a_failure_and_gaps_give_no_points():
    s = score.score({"max_drawdown": 100})
    assert s["total"] == 0 and len(s["missing"]) >= 6
    perfect = score.score({
        "pbo": 0, "rc_p": 0, "dsr": 1, "validation": {"sharpe": 3, "max_drawdown": 0}, "max_drawdown": 100, "mc_drawdown_p95": 0,
        "walk_forward": {"net": 1, "profitable_steps": 0.9, "efficiency": 1}, "mc_p_loss": 0, "neighbours_profitable": 1,
        "neighbours_ratio": 1, "regimes_working": 1, "sharpe_base": 1, "sharpe_double_cost": 1})  # fmt: skip
    assert perfect["total"] == 100
    bad, missing, good = (score.check("x", v, "r", v == 1) for v in (0, None, 1))
    assert score.verdict([good, bad, missing])[0] == "REJECTED"
    assert score.verdict([good, missing])[0] == "INCONCLUSIVE"
    assert score.verdict([good])[0] == "HOLDOUT_PENDING"


# ------------------------------------------------------------ importer
def raw(day="2024-01-03", minutes=MINUTES, symbol="NQH4", price=100.0, volume=5):
    ts = pd.date_range(f"{day} 09:30", periods=minutes, freq="min", tz="America/New_York").tz_convert("UTC")
    return pd.DataFrame({"ts_event": ts, "open": price, "high": price + 1, "low": price - 1, "close": price,
                         "volume": volume, "symbol": symbol})  # fmt: skip


def imported(tmp_path, *frames, **k):
    pd.concat(frames).to_csv(tmp_path / "x.csv", index=False)
    return build_sessions(read_bars(tmp_path / "x.csv"), 0.25, **k)


def test_import_handles_duplicates_spreads_gaps_and_dst(tmp_path):
    good, summer = raw(), raw("2024-07-10")
    gap = raw("2024-01-04").drop(index=[20])
    s, r = imported(tmp_path, good, good.iloc[:3], raw(symbol="NQH4-NQM4", price=5), gap, summer)
    assert [str(d) for d in s.dates] == ["2024-01-03", "2024-07-10"] and (s.o[:, 0] == 400).all()
    assert r["velas_duplicadas"] == 3
    assert any(x["fecha"] == "2024-01-04" and "faltan 1" in x["motivo"] for x in r["sesiones_excluidas"])


def test_reserved_days_are_never_imported(tmp_path):
    s, r = imported(tmp_path, raw("2026-11-27", 210), raw("2026-11-30"))
    assert str(s.dates[-1]) == "2026-11-27" and r["filas_reservadas_descartadas"] == MINUTES


def test_naive_times_are_refused(tmp_path):
    f = raw()
    f["ts_event"] = f["ts_event"].dt.tz_localize(None)
    f.to_csv(tmp_path / "n.csv", index=False)
    with pytest.raises(ValueError, match="zona horaria"):
        read_bars(tmp_path / "n.csv")


def test_roll_uses_yesterdays_volume_and_never_goes_back(tmp_path):
    days = ["2024-03-11", "2024-03-12", "2024-03-13", "2024-03-14"]
    old, new = [9, 2, 9, 9], [1, 8, 1, 1]
    frames = [raw(d, symbol="A", volume=v, price=100) for d, v in zip(days, old, strict=True)]
    frames += [raw(d, symbol="B", volume=v, price=200) for d, v in zip(days, new, strict=True)]
    last = raw("2024-03-15", symbol="B", price=200)
    pd.concat([*frames, last]).to_csv(tmp_path / "r.csv", index=False)
    got = pick_front_contract(read_bars(tmp_path / "r.csv"))
    first = got.groupby(got["ts"].dt.date)["contract"].first().tolist()
    assert first == ["A", "A", "B", "B", "B"]


def test_daily_panel_rejects_holes():
    ts = pd.date_range("2020-01-06 14:30", periods=6, freq="D", tz="UTC")
    f = pd.DataFrame({"ts": ts, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0})
    assert len(daily.panel_from_frames({"A": f, "B": f.iloc[2:]}, "2020-01-01")) == 6
    with pytest.raises(ValueError, match="faltan"):
        daily.panel_from_frames({"A": f, "B": f.drop(index=3)}, "2020-01-01")
