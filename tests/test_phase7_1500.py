"""Offline tests for the isolated, hourly-bar-only crypto paper profile."""

import json
import sys
from argparse import Namespace
from dataclasses import replace
from math import inf, nextafter
from threading import Event

import pytest
from test_phase5_risk import FLAT, GOOD, NOW
from test_phase7_journal import FIRST, SECOND, START, ControlledStrategy
from test_phase7_multi import Candles

from quant_ai.backtest.costs import AssetCosts, CostModel
from quant_ai.phase7 import ai_shadow, engine, feed, operations
from quant_ai.phase7.__main__ import CRYPTO_PROFILES, main
from quant_ai.phase7.journal import Journal
from quant_ai.phase7.profiles import (
    CRYPTO,
    CRYPTO_1500,
    CRYPTO_1500_FEED,
    CRYPTO_1500_ROOT,
    CRYPTO_MULTI,
    EQUITY_ROOT,
    EXCHANGE_COST_UNCONFIRMED,
    MULTI_FEED,
    MULTI_ROOT,
    PROJECT_DATA,
    multi_paths,
)
from quant_ai.phase7.reconcile import reconcile
from quant_ai.risk import RiskEngine


def test_configuration_digests():
    start = engine.utc("2026-01-01T00:00:00Z")
    variants = tuple(engine.variants())
    legacy = engine._configuration(start, variants, False, CRYPTO)
    multi = engine._configuration(start, variants, False, CRYPTO_MULTI)
    shadow = engine._configuration(start, ai_shadow._variants(), False, ai_shadow.PROFILE)
    assert legacy == "62c0fe16c5a0ae4c6a2ac79fdb735257776a9ccec847e9d74bcb8f78dfadd474"
    assert multi == "dcffa1d4d0da0e8bb4e5f78fdc7dea1cbe4d4348b73b9faac7c2ee742cacf812"
    assert shadow == "674c63a428016c7da5ce5d8970c29ff080d4585f9acca6464caa169480c562f0"

    profile = CRYPTO_1500
    assert profile.symbols == tuple(s for s in CRYPTO_MULTI.symbols if s != "LTC/USD")
    assert profile.duration == CRYPTO_MULTI.duration
    configured = engine._configuration(start, variants, False, profile)
    assert configured not in {legacy, multi, shadow}
    for update in (
        {"name": "other"},
        {"capitals": (5000,)},
        {"costs": CRYPTO_MULTI.costs},
        {"duration": profile.duration - engine.HOUR},
        {"catch_up": False},
        {"live_quotes": True},
        {"net_gain_over_loss": False},
        {"spread_reference_bps": None},
    ):
        assert engine._configuration(start, variants, False, replace(profile, **update)) != configured


def _args(tmp_path, **overrides):
    return Namespace(
        **(
            dict(
                root=tmp_path / "worker",
                feed=tmp_path / "feed",
                journal_dir=None,
                anchors_dir=None,
                quote_dir=None,
                authorize_paper=True,
                start=START.isoformat(),
                skip_robinhood_probe=False,
            )
            | overrides
        )
    )


def test_unconfirmed_official_run_leaves_no_files(tmp_path, monkeypatch, capsys):
    args = _args(tmp_path)
    profile = replace(CRYPTO_1500, cost_version="UNCONFIRMED", flags=(EXCHANGE_COST_UNCONFIRMED,))
    with pytest.raises(ValueError, match="crypto-1500 exchange costs are UNCONFIRMED"):
        operations.run(args, profile=profile)
    monkeypatch.setitem(CRYPTO_PROFILES, profile.name, profile)
    monkeypatch.setattr(
        sys,
        "argv",
        ["phase7", "run", "--market", "crypto-1500", "--authorize-paper", "--root", str(args.root)],
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    assert "UNCONFIRMED" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_dry_run_rejects_official_root(monkeypatch, capsys):
    monkeypatch.setattr(
        sys, "argv", ["phase7", "run", "--market", "crypto-1500", "--dry-run", "--start", START.isoformat()]
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    assert "outside the official crypto-1500 experiment" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("profile", "root", "feed_dir", "other_root", "other_feed"),
    [
        (CRYPTO_1500, CRYPTO_1500_ROOT, CRYPTO_1500_FEED, MULTI_ROOT, MULTI_FEED),
        (CRYPTO_MULTI, MULTI_ROOT, MULTI_FEED, CRYPTO_1500_ROOT, CRYPTO_1500_FEED),
    ],
)
def test_paths_are_isolated(tmp_path, profile, root, feed_dir, other_root, other_feed):
    args = _args(tmp_path, root=None, feed=None)
    multi_paths(args, profile)
    assert (args.root, args.feed, args.journal_dir, args.anchors_dir) == (
        root,
        feed_dir,
        root / "journal",
        root / "anchors",
    )
    alias = tmp_path / "alias"
    alias.symlink_to(other_root, target_is_directory=True)
    for path in (
        alias,
        other_root,
        other_feed / "nested",
        other_root.parent,
        PROJECT_DATA / "paper/Phase7-feed",
        EQUITY_ROOT,
        PROJECT_DATA / "paper/phase7-equity-feed",
    ):
        for field in ("root", "feed", "journal_dir", "anchors_dir"):
            with pytest.raises(ValueError, match="must be separate"):
                multi_paths(_args(tmp_path, **{field: path}), profile)


def _unexpected_quote_action(*args, **kwargs):
    pytest.fail("bar-only paper run attempted to access quotes or start a collector")


def test_catch_up_uses_bars_and_reconciles_fees(tmp_path, monkeypatch):
    for module, names in (
        (operations, ("Robinhood", "CoinbaseQuotes", "Thread", "event_quotes", "quote_directory")),
        (engine, ("event_quotes",)),
    ):
        for name in names:
            monkeypatch.setattr(module, name, _unexpected_quote_action)

    args = _args(tmp_path)
    profile = replace(CRYPTO_1500, cost_version="synthetic-confirmed", flags=("SYNTHETIC_COST",))
    monkeypatch.setattr(engine, "CAPITALS", (100,))
    monkeypatch.setattr(engine, "variants", lambda: iter((engine.Variant("fixture", ControlledStrategy()),)))
    monkeypatch.setattr(operations, "_risk_status", lambda: (True, True))
    monkeypatch.setattr(operations, "_dashboard_reachable", lambda: True)
    now = START - engine.HOUR
    monkeypatch.setattr(operations, "_utc_now", lambda: now)

    provider = Candles()
    provider.revised["BTC/USD", FIRST] = {"high": 121.0, "close": 115.0}
    refresh = feed.refresh
    monkeypatch.setattr(feed, "refresh", lambda path, **kwargs: refresh(path, provider=provider, **kwargs))
    engine.write_json(args.root / "kill_switch.json", {"state": "clear"})

    # Schedule at a future hour, then simulate waking after two completed hours.
    stop = Event()
    steps = 0

    def wait(_seconds):
        nonlocal now, steps
        steps += 1
        if steps == 1:
            now = SECOND
        else:
            stop.set()

    monkeypatch.setattr(stop, "wait", wait)
    operations.run(args, stop=stop, profile=profile)

    readiness = operations.readiness(args, now=now, profile=profile)
    assert readiness["ready"]
    assert not {"quote_collector", "robinhood_get"} & readiness["checks"].keys()
    assert not (args.root / "quotes").exists()
    journal = Journal(args.root, args.journal_dir, args.anchors_dir)
    assert reconcile(args.root, journal) == (1, [])

    state = json.loads((args.root / "state.json").read_bytes())
    assert state["as_of"] == SECOND.isoformat()
    assert state["late_hours"] == [FIRST.isoformat()]
    assert all(not event["quotes"] for event in state["quote_inputs"])
    (book,) = state["portfolios"]
    assert book["initial_usd"] == 10_000
    assert book["cost_bps_per_side"] == 12
    opened, closed = book["fills"]
    assert opened["notional_usd"] == pytest.approx(1500)
    with journal.locked() as (_, records):
        assert journal.check_anchors(records) == 2
        fills = [row["payload"] for row in records if row["kind"] == "fill"]
    for book_fill, record, price in zip((opened, closed), fills, (100.1, 119.88), strict=True):
        assert record["price_basis"] == book_fill["price_basis"] == "ASSUMED"
        assert record["simulated_price"] == pytest.approx(price)
        assert record["fee_usd"] == book_fill["fee_usd"] == pytest.approx(15 * price * 0.0002)
    assert book["cash"] == pytest.approx(10_000 + 15 * (119.88 - 100.1) - sum(x["fee_usd"] for x in fills))


def test_net_gate_is_strict_and_uses_merged_cost_before_reserving():
    # Each round trip costs exactly 1/64 of notional. Both net outcomes are 9/64.
    costs = CostModel(crypto=AssetCosts(half_spread_bps=0, slippage_bps=0))
    effective = costs.crypto.model_copy(update={"commission_usd": 8})
    state = FLAT.model_copy(
        update=dict.fromkeys(("equity", "cash", "peak_equity", "starting_equity", "day_start_equity"), 10_000)
    )
    order = GOOD.model_copy(
        update={
            "entry_ref": 128,
            "stop": 112,
            "target": 148,
            "collateral_usd": 1024,
            "dollar_volume": 1_000_000,
            "assumed_edge_bps": 500,
            "spread_proxy_bps": 0,
        }
    )
    default = RiskEngine(None, costs=costs)
    assert default.decide(order, state, at=NOW, effective_cost=effective).status == "approved"

    gated = RiskEngine(None, costs=costs, net_gain_over_loss=True)
    for risk in (gated, gated.fork_experiment()):
        result = risk.decide(order, state, at=NOW, effective_cost=effective)
        assert result.reasons == ("net_loss_exceeds_net_gain",)
        assert result.reservation_id is None
        with risk._journal.transaction() as db:
            assert db.execute("SELECT count(*) FROM risk_reservations").fetchone() == (0,)
        above = order.model_copy(update={"target": nextafter(order.target, inf)})
        approved = risk.decide(above, state, at=NOW, effective_cost=effective)
        assert approved.status == "approved" and approved.collateral_usd == 1024


def test_spread_reference_only_replaces_the_modelled_spread():
    costs = CostModel(crypto=AssetCosts(half_spread_bps=5, slippage_bps=5, fee_bps=2))
    order = GOOD.model_copy(
        update={
            "spread_proxy_bps": 100,
            "spread_baseline_bps": 20,
            "spread_mad_bps": 1,
            "assumed_edge_bps": 500,
        }
    )
    default = RiskEngine(None, costs=costs)
    assert "abnormal_spread_proxy" in default.decide(order, FLAT, at=NOW).reasons
    risk = RiskEngine(None, costs=costs, spread_reference_bps=190)
    for candidate in (risk, risk.fork_experiment()):
        assert "abnormal_spread_proxy" not in candidate.decide(order, FLAT, at=NOW).reasons
        wide = order.model_copy(update={"spread_proxy_bps": 200})
        assert "abnormal_spread_proxy" in candidate.decide(wide, FLAT, at=NOW).reasons
    with pytest.raises(ValueError, match="spread reference"):
        RiskEngine(None, costs=costs, spread_reference_bps=float("nan"))
