"""HTTP coverage for read-only trade views using isolated, synthetic Phase 7 journals."""

import asyncio
import csv
import io
import json
from urllib.parse import urlencode

import pytest
from test_api import _asgi_call
from test_phase7 import START
from test_phase7_journal import FIRST, SECOND
from test_phase7_journal import paper as worker_journal_fixture

from quant_ai.phase7.journal import GENESIS, Journal, canonical, digest
from quant_ai.phase7.quotes import BidAsk, collect

API = "/api/phase7"
worker_journal = worker_journal_fixture


def request(path, *, raw=False, method="GET", **query):
    suffix = "?" + urlencode(query) if query else ""
    return asyncio.run(_asgi_call(API + path + suffix, method, None, {"X-Quant-Local": "1"}, raw=raw))


def configure(monkeypatch, root, journal):
    monkeypatch.setenv("QUANT_AI_PHASE7_ROOT", str(root))
    monkeypatch.setenv("QUANT_AI_PHASE7_JOURNAL_DIR", str(journal.directory))
    monkeypatch.setenv("QUANT_AI_PHASE7_ANCHORS_DIR", str(journal.anchor_path.parent))


def test_tracker_api_worker_chain(worker_journal, monkeypatch, tmp_path):
    root, journal, step = worker_journal
    configure(monkeypatch, root, journal)
    quotes = tmp_path / "quotes"

    class Quotes:
        def best_bid_ask(self, _):
            return {"BTC/USD": BidAsk(99.99, 100.01)}

    collect(Quotes(), ("BTC/USD",), quotes, lambda *_: None, clock=lambda: START)
    step(FIRST, outcome="stop", quotes=quotes)
    status, open_trade = request("/trades", outcome="open")
    assert status == 200
    (opening,) = open_trade["items"]
    assert opening["net_pnl_usd"] is None and opening["exit_ts"] is None
    assert open_trade["summaries"]["rehearsal"]["win_rate"] is None
    step(SECOND, outcome="stop", quotes=quotes)
    anchor = journal.anchor()
    original = journal.path.read_bytes()

    status, listing = request(
        "/trades", portfolio=opening["portfolio"], capital=100, strategy="fixture", asset="btc/usd",
        start=opening["entry_ts"][:10], end=opening["entry_ts"][:10], direction="long",
        outcome="loss", source="rehearsal", q="stop", limit=1, sort="net_pnl_usd", order="asc",
    )
    assert status == 200
    (loss,) = listing["items"]
    assert loss["trade_id"] == opening["trade_id"]
    assert loss["net_pnl_usd"] < 0 and loss["gross_pnl_usd"] < 0
    assert loss["exit_reason"] == "stop" and loss["source_label"] == "Simulated rehearsal"
    assert listing["summaries"]["forward"]["count"] == 0
    assert listing["summaries"]["rehearsal"]["losses"] == 1
    assert listing["summaries"]["rehearsal"]["cost_usd"] == loss["cost_usd"]
    assert request("/trades", source="forward")[1]["items"] == []
    assert request("/trades", start="2027-01-01", end="2026-01-01")[0] == 422

    status, detail = request(f"/trades/{loss['trade_id']}")
    assert status == 200
    entry, exit_leg = detail["entry"], detail["exit"]
    for leg in (entry, exit_leg):
        for kind in ("observation", "order", "fill", "accounting"):
            assert leg[kind]["kind"] == kind and len(leg[kind]["hash"]) == 64
        assert leg["fill"]["payload"]["observation_id"] == leg["observation"]["event_id"]
    assert entry["signal"]["payload"]["observation_id"] == entry["signal_observation"]["event_id"]
    assert entry["fill"]["payload"]["price_basis"] == "QUOTE_BACKED"
    assert entry["fill"]["payload"]["original_ask"] == 100.01
    assert entry["fill"]["payload"]["original_bid"] == 99.99
    assert entry["fill"]["payload"]["quote_ts"] == opening["entry_ts"]
    assert exit_leg["signal"] is None
    assert exit_leg["fill"]["payload"]["price_basis"] == "ASSUMED"
    assert detail["opening"]["payload"]["initial_cash"] == 100
    assert detail["cost_usd"] == pytest.approx(sum(detail["costs"].values()))
    assert entry["fill"]["payload"]["balance_before"] == 100
    assert exit_leg["fill"]["payload"]["balance_after"] == pytest.approx(100 + loss["net_pnl_usd"])
    assert exit_leg["fill"]["payload"]["config_version"] == entry["fill"]["payload"]["config_version"]
    assert request("/trades/missing")[0] == 404

    status, marked = request(
        "/trades/markers", asset="BTC/USD", portfolio=loss["portfolio"], source="rehearsal",
    )
    assert status == 200
    buy, stop = marked["markers"]
    assert (buy["kind"], buy["timestamp"], buy["price"]) == ("BUY", loss["entry_ts"], loss["entry_price"])
    assert (stop["kind"], stop["side"], stop["timestamp"], stop["price"]) == (
        "stop", "SELL", loss["exit_ts"], loss["exit_price"],
    )
    assert request("/trades/markers", asset="ETH/USD")[1]["markers"] == []

    status, verified = request("/verify")
    assert status == 200
    assert verified["chain"] == {
        "status": "verified", "count": anchor["count"], "head": anchor["head"], "anchors_checked": 1,
    }
    assert verified["reconciliation"] == {"status": "passed", "portfolios": 1, "error_count": 0, "errors": []}
    assert request("/trades", method="POST")[0] == 405
    assert journal.path.read_bytes() == original


def test_tracker_api_mixed_sources_and_exports(worker_journal, monkeypatch, tmp_path):
    _, worker, step = worker_journal
    step(FIRST, outcome="profit")
    step(SECOND, outcome="profit")
    root = tmp_path / "standalone"
    journal = Journal(root, anchors=tmp_path / "import-anchors")
    configure(monkeypatch, root, journal)
    with worker.locked() as (_, records):
        # Re-key imported trials so even identical portfolios cannot join across sources.
        previous = GENESIS
        imported = []
        for source in ("rehearsal", "forward", "backtest"):
            id_fields = ("trade_id", "order_id", "fill_id", "entry_fill_id", "signal_id", "observation_id")
            for record in records:
                row = record["payload"]
                remapped = {field: digest([source, row[field]]) for field in id_fields if row.get(field)}
                payload = row | remapped | {"source": source}
                body = {
                    "kind": record["kind"], "event_id": digest([source, record["event_id"]]),
                    "payload": payload, "prev_hash": previous,
                }
                previous = digest(body)
                imported.append(body | {"hash": previous})
    journal.directory.mkdir(parents=True)
    journal.path.write_text("".join(canonical(record) + "\n" for record in imported))

    status, result = request("/trades", page=2, limit=1, sort="source", order="asc")
    assert status == 200 and result["total"] == 3
    assert result["items"][0]["source"] == "forward"
    assert {key: value["wins"] for key, value in result["summaries"].items()} == {
        "forward": 1, "rehearsal": 1, "backtest": 1,
    }
    assert result["summaries"]["forward"]["net_pnl_usd"] == result["items"][0]["net_pnl_usd"]
    marks = request("/trades/markers", asset="BTC/USD", source="forward")[1]["markers"]
    assert marks[1]["kind"] == "take-profit"

    status, exported = request("/trades/export", format="json", source="backtest", outcome="win")
    assert status == 200 and len(exported["items"]) == 1
    assert exported["items"][0]["source"] == "backtest"
    assert exported["summaries"]["forward"]["count"] == 0
    status, data = request("/trades/export", raw=True, format="csv", source="rehearsal")
    assert status == 200
    (line,) = csv.DictReader(io.StringIO(data.decode()))
    assert line["source"] == "rehearsal" and line["source_label"] == "Simulated rehearsal"
    assert request("/verify")[1]["reconciliation"]["status"] == "unavailable"

    tampered = journal.path.read_bytes().replace(b'"source":"forward"', b'"source":"backtest"', 1)
    journal.path.write_bytes(tampered)
    assert request("/verify")[1]["chain"]["status"] == "failed"
    for path in ("/trades", "/trades/export", f"/trades/{line['trade_id']}"):
        assert request(path)[0] == 503
    assert request("/trades/markers", asset="BTC/USD")[0] == 503


def test_tracker_api_pending_journal_is_unavailable(worker_journal, monkeypatch):
    root, journal, step = worker_journal
    configure(monkeypatch, root, journal)
    assert request("/trades")[1]["available"] is False
    assert request("/verify")[1]["chain"]["status"] == "unavailable"
    step(FIRST, outcome="stop")
    state_path = root / "state.json"
    state = json.loads(state_path.read_bytes())
    state["journal"]["pending"] = True
    state_path.write_text(json.dumps(state))
    assert request("/trades")[0] == 503
    verification = request("/verify")[1]
    assert verification["chain"]["status"] == "verified"
    assert verification["reconciliation"]["status"] == "failed"
    journal.path.unlink()
    assert request("/verify")[1]["chain"]["status"] == "failed"
    assert request("/trades")[0] == 503
