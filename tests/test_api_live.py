"""Live dashboard API: discovers runs, reads their files, changes nothing."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from quant_ai.api import live, live_replay  # noqa: E402

START = datetime(2026, 12, 22, 15, tzinfo=UTC)


def stamp(hours):
    return (START + timedelta(hours=hours)).isoformat()


def account(version="momentum-1-fixed", capital=100, equity=(), fills=(), trades=(), **extra):
    marks = [{"ts": stamp(0), "equity": capital}]
    marks += [{"ts": stamp(hour), "equity": value} for hour, value in equity]
    return {
        "account_id": f"{version}-{capital}",
        "strategy": version,
        "initial_usd": capital,
        "equity_history": marks,
        "fills": list(fills),
        "closed_trades": list(trades),
        "positions": {},
        "rejections": {},
    } | extra


def write(root, books, heartbeat=None, **extra):
    root.mkdir(parents=True, exist_ok=True)
    state = {
        "start": stamp(0),
        "as_of": stamp(2),
        "configuration": "c",
        "portfolios": books,
        "market": "crypto",
    }
    (root / "state.json").write_text(json.dumps(state | extra))
    (root / "schedule.json").write_text(json.dumps({"start": stamp(0), "market": "crypto"}))
    beat = heartbeat or datetime.now(UTC)
    (root / "health.json").write_text(json.dumps({"status": "running", "heartbeat": beat.isoformat()}))


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "data_dir", lambda: tmp_path)
    config = tmp_path / "live_tests.toml"
    config.write_text('history_visible_until = 2024-07-01\n[[test]]\nid = "named"\nname = "Con nombre"\n')
    monkeypatch.setattr(live, "CONFIG", config)
    monkeypatch.setattr(live, "_cache", {})
    monkeypatch.setattr(live, "_replays", {})
    return tmp_path


@pytest.fixture
def client(home):
    app = FastAPI()
    app.include_router(live.router)
    return TestClient(app)


def listed(client):
    return {row["id"]: row for row in client.get("/api/follow/tests").json()["tests"]}


def test_a_new_folder_appears_alone_and_a_broken_one_does_not_hide_the_others(home, client):
    write(home / "paper/named", [account()])
    write(home / "paper/new-idea", [account()])
    write(home / "paper/broken", [account()])
    (home / "paper/broken/state.json").write_text('{"start": ')
    (home / "paper/notes").mkdir()
    rows = listed(client)
    assert rows["named"]["name"] == "Con nombre"
    assert rows["new-idea"]["name"] == "New idea"
    assert rows["broken"]["status"] == "error"
    assert "notes" not in rows
    assert client.get("/api/follow/tests/broken").status_code == 503


def test_status_comes_from_the_heartbeat_and_the_saved_state(home, client):
    write(home / "paper/on", [account()])
    write(home / "paper/off", [account()], heartbeat=datetime.now(UTC) - timedelta(minutes=6))
    write(home / "paper/stopped", [account()])
    (home / "paper/stopped/health.json").write_text(json.dumps({"status": "blocked", "reason": "x"}))
    future = home / "paper/future"
    future.mkdir()
    start = datetime.now(UTC) + timedelta(days=1)
    (future / "schedule.json").write_text(json.dumps({"start": start.isoformat(), "market": "crypto"}))
    rows = listed(client)
    assert {name: row["status"] for name, row in rows.items()} == {
        "on": "running",
        "off": "silent",
        "stopped": "blocked",
        "future": "scheduled",
    }
    assert rows["future"]["net_usd"] is None
    assert client.get("/api/follow/tests/future").json() == {"accounts": [], "fills": []}
    assert client.get("/api/follow/tests/future/calendar").json()["available"] is False


def test_net_is_after_costs_and_gross_adds_them_back(home, client):
    fill = {"symbol": "BTC/USD", "qty": 1.0, "fill_price": 10.0, "reason": "signal", "cost_usd": 1.0}
    fills = [fill | {"ts": stamp(1), "kind": "open"}, fill | {"ts": stamp(3), "kind": "close"}]
    trade = {"symbol": "BTC/USD", "closed_at": stamp(3), "net_pnl_usd": 4.0}
    write(home / "paper/a", [account(equity=[(1, 99), (2, 90), (3, 104)], fills=fills, trades=[trade])])
    row = client.get("/api/follow/tests/a").json()["accounts"][0]
    assert (row["net_usd"], row["gross_usd"], row["costs_usd"]) == (4, 6, 2)
    assert (row["buys"], row["closed"], row["wins"], row["losses"]) == (1, 1, 1, 0)
    assert row["max_drawdown"] == pytest.approx(0.1)
    assert listed(client)["a"]["net_pct"] == pytest.approx(0.04)


def test_calendar_uses_puerto_rico_days_chains_them_and_filters(home, client):
    # 04:00 UTC is midnight in Puerto Rico: hour 13 closes December 22 and hour 14 opens December 23.
    trade = {"symbol": "BTC/USD", "closed_at": stamp(13), "net_pnl_usd": 10.0}
    write(
        home / "paper/a",
        [
            account(equity=[(1, 105), (13, 110), (14, 99)], trades=[trade]),
            account("validated", 1000, equity=[(1, 1000), (13, 1000), (14, 1000)]),
        ],
    )
    url = "/api/follow/tests/a/calendar"
    days = client.get(url, params={"version": "momentum-1-fixed"}).json()["days"]
    assert [(d["period"], d["closed"]) for d in days] == [("2026-12-22", 1), ("2026-12-23", 0)]
    assert [d["pct"] for d in days] == pytest.approx([0.10, -0.10])
    month = client.get(url, params={"capital": 100}).json()["months"][0]
    assert (month["period"], month["pct"], month["usd"]) == ("2026-12", pytest.approx(-0.01), -1)
    assert client.get(url).json()["months"][0]["pct"] == pytest.approx(-1 / 1100)


def test_history_never_shows_the_reserved_period(home, client):
    assert client.get("/api/follow/history/calendar").json()["available"] is False
    folder = home / "reports/bot-costs-study"
    folder.mkdir(parents=True)
    rows = [("2024-06-30T20:00:00+00:00", -50.0), ("2024-06-30T23:59:59+00:00", 150.0)]
    hidden = [("2024-07-01T00:00:00+00:00", 7777.0), ("2025-03-01T00:00:00+00:00", 7777.0)]
    pd.DataFrame(
        [("binance_us", "momentum-1-fixed", *row) for row in rows + hidden],
        columns=["scenario", "variant", "exit_at", "net_pnl"],
    ).to_csv(folder / "trades.csv", index=False)
    answer = client.get("/api/follow/history/calendar")
    assert "7777" not in answer.text
    assert answer.json()["months"] == [{"period": "2024-06", "pct": 0.01, "usd": 100.0, "closed": 2}]
    live.CONFIG.write_text("")
    assert client.get("/api/follow/history/calendar").json()["available"] is False


def test_prices_skip_a_line_that_is_still_being_written(home, client):
    write(home / "paper/a", [account()])
    quotes = home / "quotes"
    quotes.mkdir()
    (home / "paper/a/schedule.json").write_text(json.dumps({"quote_dir": str(quotes)}))
    row = {"symbol": "BTC/USD", "bid": 1, "ask": 3, "mid": 2, "received_at": datetime.now(UTC).isoformat()}
    text = json.dumps(row) + "\n" + json.dumps(row | {"mid": 9})[:30]
    (quotes / "robinhood-20261222.jsonl").write_text(text)
    (price,) = client.get("/api/follow/tests/a/prices").json()["prices"]
    assert price["mid"] == 2
    assert price["age_seconds"] < 60


def test_reading_changes_no_file(home, client):
    write(home / "paper/a", [account(equity=[(1, 101)])])
    before = {path: path.stat().st_mtime_ns for path in home.rglob("*")}
    for path in ("", "/a", "/a/prices", "/a/calendar"):
        assert client.get(f"/api/follow/tests{path}").status_code == 200
    assert {path: path.stat().st_mtime_ns for path in home.rglob("*")} == before


@pytest.mark.parametrize("name", ["missing", "..", "%2e%2e", "..%2f..%2fetc"])
def test_only_listed_tests_can_be_read(home, client, name):
    write(home / "paper/a", [account()])
    assert client.get(f"/api/follow/tests/{name}/calendar").status_code == 404


def test_reasoning_waits_for_the_replay_and_marks_an_older_hour(home, client, monkeypatch):
    write(home / "paper/a", [account()])
    monkeypatch.setattr(live.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: None})())
    url = "/api/follow/tests/a/reasoning"
    assert client.get(url).json()["state"] == "computing"
    root = home / "paper/a"
    live._replays[root] = {"key": ("c", stamp(2)), "result": {"state": "ready"}, "running": None}
    assert client.get(url).json() == {"state": "ready", "stale": False}
    write(root, [account()], as_of=stamp(3))
    assert client.get(url).json() == {"state": "ready", "stale": True}


def test_a_failed_replay_keeps_the_last_good_hour(home, monkeypatch):
    root = home / "paper/a"

    def fail(*_, **__):
        raise live.subprocess.TimeoutExpired("replay", 1)

    monkeypatch.setattr(live.subprocess, "run", fail)
    live._replay(root, "one")
    assert live._replays[root]["result"]["state"] == "unavailable"
    live._replays[root]["result"] = {"state": "ready"}
    live._replay(root, "two")
    assert live._replays[root] == {
        "key": "two",
        "result": {"state": "ready"},
        "running": None,
        "failed": True,
    }


def test_the_explained_conditions_match_the_real_entry_rules():
    from quant_ai.phase7 import engine

    variants = engine.variants()
    rng, verdicts = np.random.default_rng(7), set()
    ts = pd.date_range("2026-11-01", periods=1200, freq="h", tz="UTC")
    for _ in range(3):
        close = 100 * np.exp(np.cumsum(rng.standard_t(3, len(ts)) * 0.006))
        spread = close * rng.uniform(0.001, 0.01, len(ts))
        bars = pd.DataFrame(
            {"ts": ts, "open": close, "high": close + spread, "low": close - spread, "close": close}
        ).assign(volume=rng.uniform(1, 9, len(ts)))
        markets = [SimpleNamespace(symbol="BTC/USD", bars=bars)]
        # board() raises when an explanation disagrees with the rule the bot runs.
        for cell in live_replay.board(markets, variants, ts[300].to_pydatetime()):
            verdicts |= {row["verdict"] for row in cell["history"]}
    assert "buy" in verdicts


def test_the_daily_trend_run_is_shown_from_its_own_saved_decisions(home, client):
    from quant_ai.data.models import BAR_COLUMNS
    from quant_ai.phase7 import trend200

    root = home / "paper/btc-trend200"
    root.mkdir(parents=True)
    start = pd.Timestamp("2027-01-01", tz="UTC")
    ts = pd.date_range(
        start - pd.Timedelta(days=201), start + pd.Timedelta(days=12), freq="h", inclusive="left"
    )
    day = (ts - start).days
    close = np.select([day < 0, day < 4, day < 7, day < 9], [100.0, 110.0, 80.0, 120.0], 125.0)
    bars = pd.DataFrame({"ts": ts, "open": close, "high": close, "low": close, "close": close, "volume": 1.0})
    bars = bars.reindex(columns=BAR_COLUMNS)
    bars.to_parquet(root / "bars.parquet")

    class Provider:
        def fetch_ohlcv(self, *_):
            raise AssertionError("the bars are already complete")

    schedule = {"market": "btc-trend200", "notional_usd": trend200.NOTIONAL, "stops": trend200.STOPS}
    schedule |= {"cost_bps_per_side": trend200.COSTS, "end": trend200.END.isoformat()}
    schedule |= {"preregistration_sha256": live_hash(trend200.PREREG), "start": start.isoformat()}
    (root / "schedule.json").write_text(json.dumps(schedule))
    saved = trend200.run_once(root, now=start + pd.Timedelta(days=12), provider=Provider())

    url = "/api/follow/tests/btc-trend200"
    rows = {row["version"]: row for row in client.get(url).json()["accounts"]}
    for name, row in rows.items():
        money = saved["summary_if_closed_now"][name]["binance_us"]
        assert row["net_usd"] == pytest.approx(money["net_usd"])
        assert row["gross_usd"] == pytest.approx(money["gross_usd"])
        assert row["costs_usd"] == pytest.approx(money["cost_usd"])
        assert (row["closed"], len(row["open"])) == (1, 1)
    days = client.get(f"{url}/calendar", params={"version": "trend200"}).json()["days"]
    assert sum(row["usd"] for row in days) == pytest.approx(rows["trend200"]["net_usd"])
    reasoning = client.get(f"{url}/reasoning").json()
    assert [cell["verdict"] for cell in reasoning["board"]] == ["hold", "hold"]
    assert {"buy", "sell", "signal", "stay"} <= {row["kind"] for row in reasoning["events"]}
    assert client.get(f"{url}/bars", params={"symbol": "BTC/USD"}).json()["bars"][-1]["close"] == 125
    assert listed(client)["btc-trend200"]["symbols"] == ["BTC/USD"]
    assert listed(client)["btc-trend200"]["missing_closes"] == []
    health = {"status": "healthy", "heartbeat": stamp(0), "missing_daily_closes": ["2027-01-03"]}
    (root / "health.json").write_text(json.dumps(health))
    assert listed(client)["btc-trend200"]["missing_closes"] == ["2027-01-03"]


def live_hash(path):
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_started_run_without_data_says_when_the_first_data_comes(home, client):
    start = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    beat = {"status": "waiting", "heartbeat": datetime.now(UTC).isoformat()}
    midnight = start.replace(hour=0)  # the daily run always starts at 00:00 UTC
    for name, market, begin in (("hourly", "crypto-1500", start), ("daily", "btc-trend200", midnight)):
        root = home / "paper" / name
        root.mkdir(parents=True)
        (root / "schedule.json").write_text(json.dumps({"start": begin.isoformat(), "market": market}))
        (root / "health.json").write_text(json.dumps(beat))
    rows = listed(client)
    assert {rows[name]["status"] for name in ("hourly", "daily")} == {"starting"}
    assert rows["hourly"]["first_data_at"] == (start + timedelta(hours=1)).isoformat()
    assert rows["daily"]["first_data_at"] == (midnight + timedelta(hours=1, minutes=15)).isoformat()
    # The first full day closes at 00:00 UTC of the next day, and the agent acts on it at minute 15.
    assert rows["daily"]["next_decision_at"] == (midnight + timedelta(days=1, minutes=15)).isoformat()
    # Known before the first hour, from the rules each run uses: 0.24% to buy and sell.
    assert rows["hourly"]["cost_bps_per_side"] == rows["daily"]["cost_bps_per_side"] == 12


def test_saved_rejections_keep_their_reason(home, client):
    saved = {"short_not_supported": 15, "no_qualifying_validation_evidence": 1}
    write(home / "paper/run", [account(rejections=saved)])
    row = client.get("/api/follow/tests/run").json()["accounts"][0]
    assert row["rejections"] == {"short_not_supported": 15}


def test_a_study_lists_reasons_and_never_the_reserved_period(home, client, monkeypatch):
    monkeypatch.setattr(live, "REPO", home)
    with live.CONFIG.open("a") as config:
        config.write('[[study]]\nid = "log"\nname = "Log"\npath = "design"\n')
    (home / "design").mkdir()

    def signal(at, exit_at, status, reasons, counted, net):
        times = {
            "signal_at": pd.Timestamp(at, tz="UTC"),
            "hypothetical_exit_at": pd.Timestamp(exit_at, tz="UTC"),
        }
        base = {"family": "momentum", "symbol": "BTC/USD", "reference_close": 1.0, "exit_reason": "stop"}
        return base | times | {"status": status, "reasons": reasons, "counted": counted, "net_bps": net}

    rows = [
        signal("2024-06-01", "2024-06-02", "executed", "", True, 100.0),
        signal("2024-06-03", "2024-06-04", "rejected", "min_order|gap_invalidated", True, -50.0),
        signal("2024-06-03", "2024-06-05", "rejected", "min_order", False, 900.0),
        signal("2024-06-30", "2024-07-01", "rejected", "min_order", True, 777.0),
        signal("2024-07-02", "2024-07-03", "executed", "", True, 777.0),
    ]
    pd.DataFrame(rows).to_parquet(home / "design/signals.parquet")
    data = client.get("/api/follow/studies/log").json()
    assert [group["signals"] for group in data["groups"].values()] == [1, 2]
    assert data["total"] == 3 and data["last"].startswith("2024-06-03")
    # A repeated signal is counted but never averaged.
    assert data["reasons"][0] == {
        "code": "min_order",
        "signals": 2,
        "counted": 1,
        "net_pct": -0.005,
        "won": 0,
    }
    only = client.get("/api/follow/studies/log", params={"reason": "gap_invalidated"}).json()
    assert only["total"] == 1 and only["rows"][0]["reasons"] == ["min_order", "gap_invalidated"]
    assert client.get("/api/follow/studies/other").status_code == 404
