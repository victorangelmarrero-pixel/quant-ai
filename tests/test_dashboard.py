"""Dashboard tests: pure maths, isolated paper ledger, read-only sources and page smoke tests."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from quant_ai.dashboard import calc, paper, sources

NOW = datetime(2026, 11, 27, 21, 0, tzinfo=UTC)


# ---------------------------------------------------------------- calc
def test_freshness_never_calls_free_data_realtime():
    end = NOW - timedelta(minutes=30)
    assert calc.classify_freshness(end, NOW, 3600, provider_realtime=False) == "delayed"
    assert (
        calc.classify_freshness(NOW - timedelta(seconds=30), NOW, 60, provider_realtime=True) == "real-time"
    )
    assert calc.classify_freshness(NOW - timedelta(seconds=30), NOW, 60, provider_realtime=False) == "delayed"
    assert calc.classify_freshness(NOW - timedelta(hours=9), NOW, 3600) == "stale"
    assert calc.classify_freshness(None, NOW, 3600) == "unavailable"
    assert calc.classify_freshness(NOW + timedelta(hours=2), NOW, 3600) == "unavailable"  # future timestamp
    assert calc.classify_freshness(NOW - timedelta(days=2), NOW, 3600, market_open=False) == "delayed"
    assert calc.classify_freshness(NOW - timedelta(days=9), NOW, 3600, market_open=False) == "stale"


def test_deposits_are_not_profit():
    idx = [date(2026, 1, 1) + timedelta(days=i) for i in range(4)]
    equity = pd.Series([100.0, 100.0, 200.0, 200.0], index=idx)  # +100 deposit on day 3, no trading gain
    flows = pd.Series({idx[2]: 100.0})
    assert calc.twr(equity, flows) == pytest.approx(0.0)
    assert calc.twr(equity) == pytest.approx(1.0)  # naive return wrongly says +100%
    r = calc.period_returns(equity, "D", flows)
    assert r.abs().max() < 1e-12


def test_twr_compounds_and_removes_flows():
    idx = [date(2026, 1, 1) + timedelta(days=i) for i in range(3)]
    equity = pd.Series([100.0, 110.0, 231.0], index=idx)  # flows are end-of-day: (231-100)/110 = +19.1%
    flows = pd.Series({idx[2]: 100.0})
    assert calc.twr(equity, flows) == pytest.approx(1.1 * (131 / 110) - 1)


def test_period_returns_weekly_monthly_compound_daily():
    idx = pd.bdate_range("2026-01-01", periods=45).date
    equity = pd.Series([100 * 1.01**i for i in range(45)], index=idx)
    m = calc.period_returns(equity, "M")
    assert (1 + m).prod() - 1 == pytest.approx(1.01**44 - 1)
    w = calc.period_returns(equity, "W")
    assert (1 + w).prod() - 1 == pytest.approx(1.01**44 - 1)


def test_xirr_known_values_and_insufficient_data():
    r = calc.xirr([(date(2025, 1, 1), -100.0), (date(2026, 1, 1), 110.0)])
    assert r == pytest.approx(0.10, abs=1e-3)
    assert calc.xirr([(date(2026, 1, 1), -100.0), (date(2026, 1, 10), 105.0)]) is None  # < 30 days
    assert calc.xirr([(date(2025, 1, 1), -100.0)]) is None
    assert calc.xirr([(date(2025, 1, 1), 100.0), (date(2026, 1, 1), 110.0)]) is None  # no sign change


def test_drawdown():
    s = pd.Series([100.0, 120.0, 90.0, 130.0])
    assert calc.max_drawdown(s) == pytest.approx(-0.25)
    assert calc.max_drawdown(pd.Series(dtype=float)) == 0.0


def test_benchmark_curve_reinvests_dividends_and_matches_flows():
    days = pd.bdate_range("2026-01-05", periods=4, tz="America/New_York") + pd.Timedelta(hours=10)
    bars = pd.DataFrame(
        {"ts": days.tz_convert("UTC"), "close": [100.0, 100.0, 100.0, 100.0], "dividend": [0, 0, 1.0, 0]}
    )
    curve = calc.benchmark_curve(bars, 100.0)
    assert curve.iloc[0] == pytest.approx(100.0)
    assert curve.iloc[-1] == pytest.approx(101.0)  # 1% dividend reinvested at a flat price
    curve2 = calc.benchmark_curve(bars, 100.0, [(days[1].date(), 50.0)], reinvest_dividends=False)
    assert curve2.iloc[-1] == pytest.approx(150.0)
    cash = calc.cash_curve(list(curve2.index), 100.0, [(days[1].date(), 50.0)])
    assert cash.iloc[0] == 100.0 and cash.iloc[-1] == 150.0


def test_projection_zero_return_equals_deposits():
    p = calc.hypothetical_projection(100.0, 100.0, 14, 0.0, 1.0)
    assert p["balance"].iloc[-1] == pytest.approx(p["deposited"].iloc[-1])
    assert p["deposited"].iloc[-1] == 100 + 100 * (365 // 14)


# ---------------------------------------------------------------- paper account
def fresh_account(cash=100.0):
    return paper.new_account(cash)


def order(**kw):
    base = dict(symbol="SPY", side="long", notional_usd=10.0, price=100.0, price_ts="t")
    base.update(kw)
    return paper.Order(**base)


def test_live_trading_is_constant_false():
    assert paper.LIVE_ENABLED is False


def test_round_trip_costs_reconcile():
    a = fresh_account()
    paper.submit(a, order(), freshness="delayed", kill_switch="clear")
    assert a["cash"] == pytest.approx(90.0)
    t = paper.close(a, "SPY", 100.0, "manual_close")
    bps = a["cost_bps_per_side"] / 1e4
    expected_net = 10.0 * (1 - bps) / (1 + bps) - 10.0
    assert t["net_pnl_usd"] == pytest.approx(expected_net)
    assert a["cash"] == pytest.approx(100.0 + expected_net)
    m = paper.mark(a, {})
    assert m["equity"] == pytest.approx(100.0 + expected_net)
    assert m["net_trading_pnl"] == pytest.approx(expected_net)


def test_deposit_is_not_trading_pnl():
    a = fresh_account()
    paper.deposit(a, 100.0)
    m = paper.mark(a, {})
    assert m["equity"] == 200.0 and m["deposited"] == 200.0 and m["net_trading_pnl"] == 0.0
    with pytest.raises(paper.PaperError):
        paper.deposit(a, 0)


@pytest.mark.parametrize(
    ("kw", "ctx", "reason"),
    [
        ({"side": "short"}, {}, "short_not_supported"),
        ({"leverage": 5}, {}, "leverage_not_enabled_in_paper_v1"),
        ({"notional_usd": 0.5}, {}, "below_min_order"),
        ({"notional_usd": 500.0}, {}, "insufficient_cash"),
        ({"price": 0.0}, {}, "invalid_price"),
        ({"stop": 120.0}, {}, "stop_must_be_below_entry"),
        ({"target": 90.0}, {}, "target_must_be_above_entry"),
        ({}, {"freshness": "stale"}, "data_stale"),
        ({}, {"freshness": "unavailable"}, "data_unavailable"),
        ({}, {"kill_switch": "ENGAGED"}, "kill_switch_engaged"),
    ],
)
def test_orders_fail_closed_and_are_logged(kw, ctx, reason):
    a = fresh_account()
    args = {"freshness": "delayed", "kill_switch": "clear"} | ctx
    with pytest.raises(paper.PaperError) as e:
        paper.submit(a, order(**kw), **args)
    assert reason in str(e.value)
    assert a["cash"] == 100.0 and not a["positions"]
    assert a["orders"][-1]["status"] == "rejected"


def test_duplicate_position_rejected():
    a = fresh_account()
    paper.submit(a, order(), freshness="delayed", kill_switch="clear")
    with pytest.raises(paper.PaperError, match="position_already_open"):
        paper.submit(a, order(), freshness="delayed", kill_switch="clear")


def test_stop_wins_when_bar_touches_both():
    a = fresh_account()
    paper.submit(a, order(stop=95.0, target=110.0), freshness="delayed", kill_switch="clear")
    assert paper.apply_bar(a, "SPY", high=111.0, low=94.0) == "stop_loss"
    assert a["closed_trades"][-1]["close_reason"] == "stop_loss"
    assert a["closed_trades"][-1]["net_pnl_usd"] < 0


def test_save_load_roundtrip_is_isolated(tmp_path):
    a = fresh_account()
    paper.save(tmp_path, a)
    assert paper.load(tmp_path)["account_id"] == "paper-main"
    assert paper.path_for(tmp_path).parent == tmp_path / "paper"
    assert paper.load(tmp_path, "nope") is None
    assert {p.name for p in tmp_path.iterdir()} == {"paper"}


# ---------------------------------------------------------------- sources are read-only
def make_account_results():
    days = ["2026-02-02", "2026-02-03", "2026-02-04"]
    arm = {
        "daily_equity": dict(zip(days, [100.0, 100.0, 100.0], strict=True)),
        "ending_equity_usd": 100.0,
        "max_drawdown": 0.0,
        "longest_drawdown_sessions": 0,
        "cash_only": True,
        "trades": 0,
        "fills": 0,
        "rejections": {"unvalidated_edge": 3},
        "daily": {"count": 2},
        "weekly": {"count": 0},
        "monthly": {"count": 0},
        "halted": False,
        "label": "HISTORICAL",
        "loss_first_passage": {},
    }
    spy = {"daily_equity": dict(zip(days, [100.0, 101.0, 103.0], strict=True)), "ending_equity_usd": 103.0}
    prof = {"final_test": {"risk_gated": arm}, "walk_forward_oos": {"risk_gated": arm}}
    return {
        "quick": False,
        "claim": "NO SUPPORTED PROFITABILITY CLAIM",
        "profiles": {p: prof for p in ("conservative", "balanced", "aggressive")},
        "benchmarks": {
            "final_test": {"SPY_buy_and_hold": spy},
            "walk_forward_oos": {"SPY_buy_and_hold": spy},
        },
        "grid": {"ordinary": {"selected": [], "trials": []}},
        "grid_trial_count": 0,
        "family_size": 0,
    }


def make_eval_results():
    m = {
        "net_return": 0.01,
        "max_drawdown": 0.02,
        "sharpe": 0.5,
        "sortino": 0.7,
        "win_rate": 0.5,
        "profit_factor": 1.1,
        "trade_count": 12,
        "average_win_usd": 0.5,
        "average_loss_usd": -0.4,
        "costs_usd": 0.1,
        "capital_utilization": 0.1,
        "insufficient_sample": True,
    }
    s = {
        "style": "swing",
        "cohort": "ordinary",
        "timeframe": "1d",
        "strategy": "trend_following",
        "symbols": ["SPY"],
        "final_test": {"metrics": m, "claim": {"verdict": "NO SUPPORTED PROFITABILITY CLAIM"}},
        "sensitivity": [],
        "bootstrap": {},
    }
    return {
        "quick": False,
        "claim": "NO SUPPORTED PROFITABILITY CLAIM",
        "trial_count": 3,
        "strategies": [s],
        "anomalies": {"claim": "x", "family_size": 1},
    }


@pytest.fixture
def data_dir(tmp_path):
    for name, payload in (("acct-full", make_account_results()), ("eval-full", make_eval_results())):
        d = tmp_path / "reports" / name
        d.mkdir(parents=True)
        (d / "results.json").write_text(json.dumps(payload))
    (tmp_path / "reports" / "yahoo-evaluation-running").mkdir()
    (tmp_path / "reports" / "yahoo-evaluation-running" / "report.md").write_text("protocol")
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "series": {
                    "coinbase|BTC/USD|1d": {"status": "complete", "request_count": 5},
                    "coinbase|ETH/USD|1d": {"status": "pending"},
                    "yahoo|SPY|1h": {"status": "error", "request_count": 1, "errors": [{"detail": "x"}]},
                }
            }
        )
    )
    return tmp_path


def digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode() + p.read_bytes())
    return h.hexdigest()


def test_sources_classify_runs_and_never_write(data_dir):
    before = digest(data_dir)
    runs = sources.list_runs(data_dir)
    by = {r["name"]: r for r in runs}
    assert by["acct-full"]["kind"] == "account" and by["acct-full"]["status"] == "complete"
    assert by["eval-full"]["kind"] == "evaluation"
    assert by["yahoo-evaluation-running"]["status"] == "running or incomplete"
    assert sources.latest_run("account", runs=runs)["name"] == "acct-full"
    prog = sources.acquisition_progress(sources.read_manifest(data_dir))
    row = prog[prog.provider == "coinbase"].iloc[0]
    assert (row.complete, row.pending, row.requests) == (1, 1, 5)
    assert sources.kill_switch_status(data_dir)["state"] == "unavailable"
    assert sources.risk_decisions(5, data_dir).empty
    assert digest(data_dir) == before


def test_sources_handle_missing_and_corrupt_files(tmp_path):
    (tmp_path / "reports" / "bad").mkdir(parents=True)
    (tmp_path / "reports" / "bad" / "results.json").write_text("{not json")
    assert sources.list_runs(tmp_path)[0]["status"] == "unreadable"
    assert sources.read_manifest(tmp_path) is None
    assert sources.acquisition_progress(None).empty
    assert sources.list_runs(tmp_path / "missing") == []


def test_dashboard_imports_no_broker_or_network_trading_code():
    root = Path(sources.__file__).parent
    text = "\n".join(p.read_text() for p in root.glob("*.py"))
    for banned in (
        "robin_stocks",
        "robinhood",
        "alpaca",
        "ccxt",
        "create_order",
        "place_order",
        "api_key",
        "password",
    ):
        assert banned not in text.lower().replace("not real money", ""), banned


# ---------------------------------------------------------------- page smoke tests
PAGES = [
    "Overview",
    "Paper Trading",
    "Strategy Lab",
    "Opportunities",
    "Trade History",
    "Capital",
    "Risk Center",
    "System Health",
]
APP = str(Path(sources.__file__).parent / "app.py")


def run_page(monkeypatch, root, mode, page):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("QUANT_AI_DATA_DIR", str(root))
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["mode"], at.session_state["page"] = mode, page
    at.session_state["live_quotes"] = False  # never touch the network in tests
    return at.run()


@pytest.mark.parametrize("page", PAGES)
def test_pages_render_with_fixture_results(monkeypatch, data_dir, page):
    pytest.importorskip("streamlit")
    for mode in ("Backtest", "Paper"):
        at = run_page(monkeypatch, data_dir, mode, page)
        assert not at.exception, (mode, page, [e.value for e in at.exception])


@pytest.mark.parametrize("page", PAGES)
def test_pages_render_with_empty_data_dir(monkeypatch, tmp_path, page):
    pytest.importorskip("streamlit")
    at = run_page(monkeypatch, tmp_path, "Backtest", page)
    assert not at.exception, (page, [e.value for e in at.exception])


def test_live_mode_is_locked_everywhere(monkeypatch, data_dir):
    pytest.importorskip("streamlit")
    for page in ("Overview", "Paper Trading", "Capital"):
        at = run_page(monkeypatch, data_dir, "Live", page)
        assert not at.exception
        assert any("disabled" in m.value.lower() for m in at.markdown)
        assert not at.button  # no actionable controls while live is locked


def test_overview_numbers_match_research_output(monkeypatch, data_dir):
    pytest.importorskip("streamlit")
    at = run_page(monkeypatch, data_dir, "Backtest", "Overview")
    text = " ".join(m.value for m in at.markdown)
    assert "$100.00" in text and "HOLDING CASH" in text  # cash-only run: equity unchanged, no fabricated P&L
    assert "$103.00" in text  # SPY benchmark ending equity from results.json


def test_paper_order_flow_through_ui_state(monkeypatch, tmp_path):
    pytest.importorskip("streamlit")
    paper.save(tmp_path, paper.new_account(100.0))
    at = run_page(monkeypatch, tmp_path, "Paper", "Paper Trading")
    assert not at.exception
    assert paper.load(tmp_path)["positions"] == {}
