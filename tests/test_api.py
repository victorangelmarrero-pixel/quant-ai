"""Local API tests: served by a real uvicorn thread on a free port, tmp data dir, no network, no broker."""

import asyncio
import errno
import hashlib
import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime

import pandas as pd
import pytest

pytest.importorskip("fastapi")
uvicorn = pytest.importorskip("uvicorn")

from test_dashboard import make_account_results, make_eval_results  # noqa: E402

from quant_ai.api import app as api_app  # noqa: E402
from quant_ai.api.text import REASONS, explain, explain_all  # noqa: E402
from quant_ai.dashboard import paper  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANT_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        api_app,
        "fetch_quotes",
        lambda syms: {s: {"price": 100.0, "as_of": datetime.now(UTC).isoformat()} for s in syms},
    )
    api_app._cache.clear()
    try:
        port = free_port()
    except OSError as exc:
        if exc.errno not in {errno.EACCES, errno.EPERM}:
            raise
        yield None, tmp_path
        return
    srv = uvicorn.Server(uvicorn.Config(api_app.app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", tmp_path
    srv.should_exit = True
    t.join(timeout=5)


def call(base, path, method="GET", body=None, headers=None):
    if base is None:
        return asyncio.run(_asgi_call(path, method, body, headers))
    req = urllib.request.Request(
        base + path, method=method, data=json.dumps(body).encode() if body is not None else None
    )
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


async def _asgi_call(path, method, body, headers, *, raw=False):
    """Exercise the same ASGI routes when the test sandbox denies localhost bind."""
    url = urllib.parse.urlsplit(path)
    request_headers = {"host": "localhost", "content-type": "application/json"}
    request_headers.update({key.lower(): value for key, value in (headers or {}).items()})
    scope = {
        "type": "http",
        "method": method,
        "path": urllib.parse.unquote(url.path),
        "query_string": url.query.encode(),
        "scheme": "http",
        "http_version": "1.1",
        "headers": [(key.encode(), value.encode()) for key, value in request_headers.items()],
        "asgi": {"version": "3.0", "spec_version": "2.4"},
    }
    status = 0
    response = bytearray()
    pending = True

    async def receive():
        nonlocal pending
        if pending:
            pending = False
            return {"type": "http.request", "body": json.dumps(body).encode() if body is not None else b""}
        await asyncio.Future()

    async def send(message):
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            response.extend(message.get("body", b""))

    await api_app.app(scope, receive, send)
    return status, bytes(response) if raw else json.loads(response or b"null")


LOCAL = {"X-Quant-Local": "1"}


# ---------------------------------------------------------------- text
def test_every_reason_code_is_translated_and_codes_survive():
    assert all(v.strip() and v != k for k, v in REASONS.items())
    assert explain("unvalidated_edge").startswith("No strategy")
    assert explain("kill_switch_engaged").lower().startswith("the kill switch")
    assert explain("some_new_code") == "Some new code"  # readable fallback, never blank
    out = explain_all("short_not_supported, data_stale")
    assert [o["code"] for o in out] == ["short_not_supported", "data_stale"]
    assert explain_all(None) == [] and explain_all("") == []


# ---------------------------------------------------------------- safety
def test_live_is_disabled_and_no_live_or_broker_routes_exist(server):
    base, _ = server
    code, st = call(base, "/api/status")
    assert code == 200 and st["live_enabled"] is False and st["modes"]["live"] is False
    paths = " ".join(getattr(r, "path", "") for r in api_app.app.routes).lower()
    for banned in ("live", "broker", "robinhood", "withdraw", "transfer"):
        assert banned not in paths.replace("/api/status", ""), banned


def test_rejects_foreign_host_and_missing_local_header(server):
    base, _ = server
    assert call(base, "/api/status", headers={"Host": "evil.example"})[0] == 403
    assert call(base, "/api/paper/create", "POST", {})[0] == 403  # no X-Quant-Local
    assert call(base, "/api/paper/create", "POST", {}, LOCAL)[0] == 200


# ---------------------------------------------------------------- paper account via API
def test_paper_flow_orders_refusals_and_deposits(server):
    base, root = server
    assert call(base, "/api/paper")[1] == {"exists": False}
    assert call(base, "/api/paper/create", "POST", {"initial": 100}, LOCAL)[0] == 200
    assert call(base, "/api/paper/create", "POST", {"initial": 100}, LOCAL)[0] == 409  # no silent overwrite
    # no snapshot in tmp dir, but a (faked) quote exists -> fresh enough; shorts and leverage still refused
    code, body = call(
        base,
        "/api/paper/order",
        "POST",
        {"symbol": "SPY", "side": "short", "notional_usd": 10, "price": 100},
        LOCAL,
    )
    assert code == 422 and body["ok"] is False
    assert {r["code"] for r in body["reasons"]} >= {"short_not_supported"}
    assert all(r["text"] for r in body["reasons"])
    code, body = call(
        base,
        "/api/paper/order",
        "POST",
        {"symbol": "SPY", "side": "long", "notional_usd": 10, "price": 100, "leverage": 5},
        LOCAL,
    )
    assert code == 422 and "leverage_not_enabled_in_paper_v1" in {r["code"] for r in body["reasons"]}
    code, body = call(
        base,
        "/api/paper/order",
        "POST",
        {"symbol": "SPY", "side": "long", "notional_usd": 10, "price": 100, "stop": 97, "target": 106},
        LOCAL,
    )
    assert code == 200 and body["ok"] and body["positions"][0]["symbol"] == "SPY"
    assert body["mark"]["cash"] == pytest.approx(90.0)
    # deposits are not profit
    code, body = call(base, "/api/paper/deposit", "POST", {"amount": 100}, LOCAL)
    assert code == 200 and body["mark"]["deposited"] == 200.0
    assert body["mark"]["net_trading_pnl"] == pytest.approx(body["mark"]["equity"] - 200.0)
    assert call(base, "/api/paper/deposit", "POST", {"amount": -5}, LOCAL)[0] == 422
    code, body = call(base, "/api/paper/close", "POST", {"symbol": "SPY"}, LOCAL)
    assert code == 200 and body["closed_trades"][0]["close_reason"] == "manual_close"
    saved = paper.load(root)
    assert saved["positions"] == {} and len(saved["closed_trades"]) == 1
    # rejected orders were logged with a readable activity line and the original code kept
    code, state = call(base, "/api/paper")
    assert any("order refused" in a["detail"] for a in state["activity"])
    assert any(o["status"] == "rejected" and o["reasons"] for o in state["orders"])


def test_order_blocked_when_kill_switch_engaged_or_no_account(server, monkeypatch):
    base, _ = server
    assert (
        call(
            base,
            "/api/paper/order",
            "POST",
            {"symbol": "SPY", "side": "long", "notional_usd": 10, "price": 100},
            LOCAL,
        )[0]
        == 404
    )
    call(base, "/api/paper/create", "POST", {"initial": 100}, LOCAL)
    monkeypatch.setattr(
        api_app.sources, "kill_switch_status", lambda root=None: {"state": "ENGAGED", "detail": "test"}
    )
    code, body = call(
        base,
        "/api/paper/order",
        "POST",
        {"symbol": "SPY", "side": "long", "notional_usd": 10, "price": 100},
        LOCAL,
    )
    assert code == 422 and "kill_switch_engaged" in {r["code"] for r in body["reasons"]}


# ---------------------------------------------------------------- research endpoints
@pytest.fixture
def research(server):
    base, root = server
    for name, payload in (("acct-full", make_account_results()), ("eval-full", make_eval_results())):
        d = root / "reports" / name
        d.mkdir(parents=True)
        (d / "results.json").write_text(json.dumps(payload))
    return base, root


def test_unavailable_research_is_reported_not_zeroed(server):
    base, _ = server
    assert call(base, "/api/research/account")[1] == {"available": False}
    assert call(base, "/api/research/strategies")[1]["available"] is False
    assert call(base, "/api/research/grid")[1] == {"available": False}
    assert call(base, "/api/decisions")[1]["items"] == []


def test_research_account_passes_through_values_and_translates_rejections(research):
    base, _ = research
    code, r = call(base, "/api/research/account?window=final_test")
    assert code == 200 and r["available"] and r["claim"] == "NO SUPPORTED PROFITABILITY CLAIM"
    arm = r["profiles"]["balanced"]["risk_gated"]
    assert arm["ending_equity"] == 100.0 and arm["cash_only"] is True and arm["kind"] == "validated_gated"
    assert arm["rejections"][0]["code"] == "unvalidated_edge" and arm["rejections"][0]["text"].startswith(
        "No strategy"
    )
    assert arm["curve"][0] == ["2026-02-02", 100.0]
    assert r["benchmarks"]["SPY_buy_and_hold"]["ending_equity"] == 103.0
    # no snapshot in the fixture dir: total-return proxy must be absent, never invented
    assert r["spy_total_return"] is None
    assert "price" in r["spy_price_label"].lower()


def test_strategies_endpoint_computes_excess_vs_spy_only_when_benchmark_exists(research):
    base, root = research
    payload = make_eval_results()
    payload["benchmarks"] = {
        "swing/ordinary": {"spy": {"net_return": 0.40}, "equal_weight_basket": {"net_return": 0.5}}
    }
    (root / "reports" / "eval-full" / "results.json").write_text(json.dumps(payload))
    api_app._cache.clear()
    _, r = call(base, "/api/research/strategies")
    row = r["strategies"][0]
    assert row["spy_return"] == 0.40 and row["excess_vs_spy"] == pytest.approx(0.01 - 0.40)
    payload["benchmarks"] = {}
    (root / "reports" / "eval-full" / "results.json").write_text(json.dumps(payload))
    _, r = call(base, "/api/research/strategies")
    assert r["strategies"][0]["excess_vs_spy"] is None


def test_spy_total_return_includes_dividends_and_labels_method(monkeypatch):
    ts = pd.bdate_range("2026-01-05", periods=5, tz="America/New_York") + pd.Timedelta(hours=10)
    df = pd.DataFrame({"ts": ts.tz_convert("UTC"), "close": [100.0] * 5, "dividend": [0, 0, 2.0, 0, 0]})
    monkeypatch.setattr(api_app, "bars_for", lambda *a, **k: (df, "fake"))
    out = api_app.spy_total_return("2026-01-05", "2026-01-09")
    assert out["price_only_end"] == pytest.approx(100.0)
    assert out["total_return_end"] == pytest.approx(102.0)
    assert out["dividends_paid"] == 1 and "dividends" in out["method"]
    monkeypatch.setattr(api_app, "bars_for", lambda *a, **k: (df.drop(columns="dividend"), "fake"))
    assert api_app.spy_total_return("2026-01-05", "2026-01-09") is None  # no dividend data -> no TR claim


def test_system_and_risk_endpoints_report_unavailable_honestly(server):
    base, _ = server
    _, s = call(base, "/api/system")
    assert s["acquisition"] == [] and s["snapshot"] is None and s["coverage"] == []
    assert s["readiness"]["live_enabled"] is False and s["readiness"]["validated_edge"] is False
    _, rk = call(base, "/api/risk")
    assert rk["kill_switch"]["state"] == "unavailable" and rk["live_enabled"] is False
    assert set(rk["profiles"]) == {"conservative", "balanced", "aggressive"}
    assert "debt" in rk["negative_balance_rule"]


def test_phase7_endpoints_report_empty_and_are_read_only(server):
    base, _ = server
    for path in ("portfolios", "benchmarks", "quotes", "health"):
        endpoint = "/api/phase7/" + path
        assert call(base, endpoint)[1]["available"] is False
        assert call(base, endpoint, "POST", {}, LOCAL)[0] == 405
    assert call(base, "/api/phase7/portfolios/missing")[0] == 404


def test_phase7_endpoints_use_committed_rehearsal_and_matched_report(server, monkeypatch):
    from quant_ai.phase7.engine import write_json
    from quant_ai.phase7.quotes import BidAsk, collect

    base, data = server
    root = data / "rehearsal"
    monkeypatch.setenv("QUANT_AI_PHASE7_ROOT", str(root))
    start = "2025-06-01T00:00:00+00:00"
    end = "2025-06-01T02:00:00+00:00"
    book = {
        "account_id": "fixture-100",
        "strategy": "fixture",
        "initial_usd": 100,
        "equity_history": [{"equity": 100, "ts": start}, {"equity": 110, "ts": end}],
        "fills": [{"reason": "target", "quote_source": "ROBINHOOD"}],
        "closed_trades": [{}],
        "rejections": {},
    }
    checkpoint = {"as_of": end, "simulated_clock": True, "portfolios": [book]}
    write_json(root / "state.json", checkpoint)
    write_json(root / "health.json", {"status": "healthy", "heartbeat": end, "simulated_clock": True})
    report = {
        "checkpoint_sha256": hashlib.sha256((root / "state.json").read_bytes()).hexdigest(),
        "benchmark_method": "completed prices",
        "start": start,
        "end": end,
        "benchmarks": {"cash": {"net_return": 0.0}, "SPY_total_return": {"net_return": 0.03}},
        "portfolios": {"fixture-100": {"excess_returns": {"cash": 0.10}}},
    }
    write_json(root / "report.json", report)

    class Fake:
        def best_bid_ask(self, _):
            return {"BTC/USD": BidAsk(99.0, 101.0)}

    collect(Fake(), ("BTC/USD",), data / "quotes", lambda *_: None)
    listed = call(base, "/api/phase7/portfolios")[1]
    assert listed["label"] == "SIMULATED REHEARSAL"
    (portfolio,) = listed["portfolios"]
    assert portfolio["capital"] == 100 and portfolio["trades"] == 1
    assert portfolio["classification"] == "EXPERIMENTAL" and portfolio["status"] == "healthy"
    assert portfolio["equity"] == 110 and portfolio["net_return"] == pytest.approx(0.10)
    assert portfolio["max_drawdown"] == 0
    detail = call(base, "/api/phase7/portfolios/fixture-100")[1]
    assert detail["equity_curve"] == book["equity_history"] and detail["ledger"] == book["fills"]
    assert call(base, "/api/phase7/health")[1]["heartbeat"] == end
    assert call(base, "/api/phase7/quotes")[1]["quotes"][0]["symbol"] == "BTC/USD"
    assert call(base, "/api/phase7/benchmarks")[1]["portfolios"]["fixture-100"]["cash"] == 0.10
    write_json(root / "state.json", checkpoint | {"as_of": "2025-06-01T03:00:00+00:00"})
    assert call(base, "/api/phase7/benchmarks")[1] == {"available": False}
