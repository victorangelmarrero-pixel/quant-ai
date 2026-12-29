"""Deterministic coverage for the forward shadow experiment."""

import io
import os
import signal
import sys
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from test_intel_claude_api import fake_sdk as fake_sdk

from quant_ai.backtest.engine import RAW, Fill, MarketSeries
from quant_ai.data.models import Timeframe
from quant_ai.intel.client import Unavailable
from quant_ai.intel.debate import DebateResult
from quant_ai.phase7 import ai_shadow as shadow
from quant_ai.phase7 import engine, feed

START = datetime(2025, 6, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)
ENTRY = START + HOUR
SYMBOL = "SOL/USD"
VARIANT = shadow.VARIANTS[0]


def _bars(first, end):
    stamps = pd.date_range(first, end, freq="h", inclusive="left")
    trend = np.arange(len(stamps)) / 100
    return pd.DataFrame(
        {
            "ts": stamps,
            "open": 100 + trend,
            "close": 101 + trend,
            "high": 102 + trend,
            "low": 99 + trend,
            "volume": 10_000 + trend,
            "dividend": np.nan,
            "split_ratio": np.nan,
        }
    )


def _headline(title, published, fetched):
    return {
        "title": title,
        "pubDate": published.isoformat(),
        "source": "CoinDesk",
        "fetched_at": fetched.isoformat(),
    }


def _result(decision):
    return DebateResult(
        SYMBOL, ENTRY, {}, {}, judge={"decision": decision}, final=decision, provenance={"judge": "a" * 64}
    )


@pytest.fixture
def trial(tmp_path, monkeypatch, fake_sdk):
    prereg = tmp_path / "prereg.md"
    prereg.write_text("fixed trial\n", encoding="utf-8")
    root = tmp_path / "experiment"
    feed_dir = tmp_path / "feed"
    now = [START - HOUR]
    calls, seen = [], []

    def no_external(*args, **kwargs):
        pytest.fail("unexpected network access")

    monkeypatch.setattr(shadow, "urlopen", no_external)
    monkeypatch.setattr(feed, "CoinbaseProvider", no_external)
    monkeypatch.setattr(
        shadow,
        "_fetch_rss",
        lambda source, url, clock: [_headline("Solana activity rises", START - 2 * HOUR, clock())],
    )

    def refresh(path, **kwargs):
        assert path == feed_dir
        assert kwargs["profile"] == shadow.PROFILE and kwargs["through"] <= START + shadow.PROFILE.duration
        assert kwargs["warmup_start"] == START - max(engine.warmup_bars(), 60) * HOUR
        calls.append(kwargs["through"])
        path.mkdir(exist_ok=True)

    def load(path, as_of, profile):
        assert path == feed_dir
        frame = _bars(START - max(engine.warmup_bars(), 60) * HOUR, as_of)
        return [
            MarketSeries(symbol, asset, Timeframe.H1, frame, price_basis=RAW)
            for symbol, asset in profile.universe
        ]

    def portfolio(markets, variant, capital, start, as_of, quotes, simulated, results, profile):
        assert (
            capital == 100 and start == START and not quotes and not simulated and profile == shadow.PROFILE
        )
        fills = state["fills"] if variant.name == VARIANT and as_of >= ENTRY + HOUR else []
        results[variant.name] = SimpleNamespace(fills=fills, trades=[])
        return {"account_id": variant.name}

    def debate(symbol, features, **kwargs):
        seen.append((symbol, features, kwargs))
        return state["result"]

    monkeypatch.setattr(feed, "refresh", refresh)
    monkeypatch.setattr(engine, "load_markets", load)
    monkeypatch.setattr(engine, "_portfolio", portfolio)
    monkeypatch.setattr(shadow, "_debate", lambda root, clock, shutdown: SimpleNamespace(run=debate))

    clock = lambda: now[0]  # noqa: E731
    metadata = shadow.start_experiment(START.isoformat(), root=root, preregistration=prereg, clock=clock)

    def run(at):
        now[0] = at
        return shadow.run_once(root=root, feed_dir=feed_dir, preregistration=prereg, clock=clock)

    def records(kind):
        journal = shadow._journal(root)
        with journal.locked() as (_, rows):
            assert journal.check_anchors(rows) >= 1
            return [row["payload"] for row in rows if row["kind"] == kind]

    state = {
        "root": root,
        "feed_dir": feed_dir,
        "prereg": prereg,
        "clock": clock,
        "calls": calls,
        "seen": seen,
        "metadata": metadata,
        "run": run,
        "records": records,
        "result": _result("support"),
        "fills": [Fill(SYMBOL, ENTRY, "buy", 0.15, 100, 101.1, 0, "entry", "open")],
    }
    return state


def test_evidence_cutoff_and_priority():
    frame = _bars(ENTRY - 65 * HOUR, ENTRY + 3 * HOUR)
    btc = frame.copy()
    news = [
        _headline("Crypto market update", ENTRY - HOUR, ENTRY),
        _headline("Solana growth", ENTRY - 2 * HOUR, ENTRY - HOUR),
        _headline("Late SOL story", ENTRY - HOUR, ENTRY + HOUR),
        _headline("Future SOL story", ENTRY + HOUR, ENTRY),
        _headline("Old SOL story", ENTRY - 49 * HOUR, ENTRY - HOUR),
        _headline("Bitcoin only", ENTRY - 2 * HOUR, ENTRY - HOUR),
    ]
    first = shadow._evidence({SYMBOL: frame, "BTC/USD": btc}, news, SYMBOL, ENTRY)
    features, headlines, sources = first
    assert [row["title"] for row in headlines] == ["Solana growth", "Crypto market update"]
    assert all(s.observed_at <= s.available_at <= ENTRY for s in sources)
    assert set(features) == {
        "return_pct",
        "momentum_pct",
        "volatility_pct",
        "volume_zscore",
        "trend_strength",
        "drawdown_pct",
        "benchmark_return_pct",
        "spread_bps",
    }
    assert features["spread_bps"] == 190
    assert features["return_pct"] == pytest.approx(100 * (frame.close.iloc[64] / frame.close.iloc[40] - 1))
    for bars in (frame, btc):
        bars.loc[bars.ts >= ENTRY, ["close", "high", "low", "volume"]] = 1e9
    news[2]["title"] = "SOL headline changed after the cutoff"
    news.append(_headline("New SOL story", ENTRY - HOUR, ENTRY + 2 * HOUR))
    assert shadow._evidence({SYMBOL: frame, "BTC/USD": btc}, news, SYMBOL, ENTRY) == first


@pytest.mark.parametrize(("decision", "verdict"), [("support", "take"), ("no_trade", "veto")])
def test_verdict_replay_idempotency_and_isolation(trial, tmp_path, decision, verdict):
    trial["result"] = _result(decision)
    root, run, records = (trial[key] for key in ("root", "run", "records"))
    assert records("start") == [trial["metadata"]]
    with pytest.raises(ValueError, match="already scheduled"):
        shadow.start_experiment(
            START.isoformat(),
            root=root,
            preregistration=trial["prereg"],
            clock=trial["clock"],
        )
    assert run(START - HOUR / 2)["status"] == "waiting"
    at = ENTRY + HOUR + timedelta(minutes=12)
    assert run(at)["status"] == run(at)["status"] == "healthy"
    (row,) = records("decision")
    assert row["verdict"] == verdict and row["judge"] == {"decision": decision}
    assert row["lag_minutes"] == 72 and row["headline_count"] == 1
    assert len(trial["seen"]) == len(records("headlines")) == 1
    assert trial["seen"][0][2]["as_of"] == ENTRY
    assert shadow._status(root) == {
        "decisions": 1,
        "open": 1,
        "closed": 0,
        "closed_with_verdict": 0,
        "take": int(verdict == "take"),
        "veto": int(verdict == "veto"),
        "absent": 0,
        "pending": 0,
        "ai_spend": {
            "calls": 0,
            "total_micro_usd": 0,
            "this_month_micro_usd": 0,
            "month_utc": shadow._now().strftime("%Y-%m"),
        },
    }
    assert set(tmp_path.iterdir()) == {trial["prereg"], root, trial["feed_dir"]}


@pytest.mark.parametrize("eventually_judged", [True, False])
def test_retry_and_expiry(trial, eventually_judged):
    root, run, records = (trial[key] for key in ("root", "run", "records"))
    trial["result"] = DebateResult(SYMBOL, ENTRY, {}, {}, reasons=("round_failed", "judge", "timeout"))
    assert run(ENTRY + 2 * HOUR)["counts"]["pending"] == 1
    assert records("decision") == []
    (attempt,) = shadow._read(root / "attempts.json", {}).values()
    assert attempt == {"count": 1, "last_reason": "round_failed:judge:timeout"}
    trial["result"] = _result("support")
    run(ENTRY + (3 if eventually_judged else 24) * HOUR)
    (row,) = records("decision")
    if eventually_judged:
        assert row["verdict"] == "take" and len(trial["seen"]) == 2
    else:
        assert (row["verdict"], row["reason"], row["judge"]) == ("absent", "expired", None)
        assert len(trial["seen"]) == 1
    assert row["failed_attempts"] == 1
    assert shadow._read(root / "attempts.json", None) == {}
    assert shadow._verdict(Unavailable("ai_timeout")) == (None, "ai_timeout")


def test_digest_mismatch_blocks(trial):
    trial["prereg"].write_text("edited after start\n", encoding="utf-8")
    health = trial["run"](ENTRY + HOUR)
    assert health["status"] == "blocked" and "preregistration hash" in health["reason"]
    assert not trial["calls"] and not trial["seen"]


def test_active_run_blocks_without_waiting(trial):
    with shadow._lock(trial["root"]):
        health = trial["run"](ENTRY + HOUR)
    assert health["status"] == "blocked" and health["reason"] == "run_in_progress"
    assert shadow._read(trial["root"] / "health.json", None) == health
    assert not trial["calls"] and not trial["seen"]


@pytest.mark.parametrize("change", ["removed", "changed", "overlap"])
def test_entry_integrity_blocks_replay(trial, change):
    trial["run"](ENTRY + HOUR)
    original = trial["fills"][0]
    trial["fills"] = {
        "removed": [],
        "changed": [Fill(SYMBOL, ENTRY, "buy", 0.1, 100, 101.1, 0, "entry", "open")],
        "overlap": [original, Fill(SYMBOL, ENTRY + HOUR, "buy", 0.15, 100, 101.1, 0, "entry", "open")],
    }[change]
    health = trial["run"](ENTRY + 2 * HOUR)
    assert health["status"] == "blocked"
    assert ("overlapping positions" if change == "overlap" else "differs from replay") in health["reason"]
    assert len(trial["records"]("decision")) == 1


def _closed_trade(i, net, verdict):
    return {
        "entry_at": (START + i * HOUR).isoformat(),
        "exit_at": (START + (i + 1) * HOUR).isoformat(),
        "variant": VARIANT,
        "family": "trend_following",
        "symbol": SYMBOL,
        "status": "closed",
        "net": net,
        "gross": net + 1,
        "costs": 1,
        "verdict": verdict,
        "failed_attempts": 0,
    }


@pytest.mark.parametrize(("rule", "expected"), [("take", "fail"), ("veto", "fail"), ("skilled", "pass")])
def test_evaluation_criteria(rule, expected):
    rows = [
        _closed_trade(i, 3 if i < 15 else -4, ("take" if i < 15 else "veto") if rule == "skilled" else rule)
        for i in range(30)
    ]
    evaluation = shadow._evaluation(rows, START + timedelta(days=28))
    assert evaluation["result"] == expected
    if rule == "skilled":
        assert all(evaluation["criteria"].values())
        assert evaluation["circular_p"] == pytest.approx(1 / 30)
        assert evaluation["with_ai"]["net"] == 45
        assert evaluation["without_ai"]["net"] == -15
        assert evaluation["vetoed"]["net"] == -60
        assert evaluation["with_ai"]["drawdown"] == 0
        assert evaluation["without_ai"]["drawdown"] == 60
        assert evaluation["with_ai"]["positive_months"] == 1
    else:
        assert not evaluation["criteria"]["min_takes_and_vetoes"]


def test_paired_defaults_and_missing_verdict_threshold():
    rows = [_closed_trade(i, 3 if i < 15 else -4, "take" if i < 15 else "veto") for i in range(30)]
    rows += [_closed_trade(i, 2, "absent" if i % 2 else None) for i in range(30, 38)]
    evaluation = shadow._evaluation(rows, START + timedelta(days=28))
    assert evaluation["with_ai"]["trades"] == 23
    assert evaluation["with_ai"]["net"] == 61
    assert evaluation["missing_fraction"] == pytest.approx(8 / 38)
    assert not evaluation["criteria"]["max_missing_fraction"]


def test_circular_p_and_drawdown():
    rows = [_closed_trade(i, value, "take" if i < 2 else "veto") for i, value in enumerate([-2, 5, -3, 1])]
    # The four circular masks give 3, 2, -2 and -1.
    assert shadow._circular_p(rows) == 0.25
    assert shadow._drawdown(rows[::-1]) == 3
    rows[2]["exit_at"] = rows[1]["exit_at"]
    assert shadow._drawdown(rows) == 2
    assert shadow._circular_p([row | {"net": 0} for row in rows]) == 1


@pytest.mark.parametrize(
    ("days", "count", "due"),
    [(27, 30, False), (28, 29, False), (28, 30, True), (179, 0, False), (180, 0, True)],
)
def test_triggers(days, count, due):
    assert shadow._due(START, START + timedelta(days=days), count) is due


def test_evaluation_written_once(trial, capsys):
    trial["fills"] = []
    run = trial["run"]
    end = START + shadow.PROFILE.duration
    assert run(end + HOUR)["status"] == "complete"
    (evaluation,) = trial["records"]("evaluation")
    assert evaluation["as_of"] == end.isoformat() and evaluation["result"] == "insufficient_data"
    assert run(end + 2 * HOUR)["status"] == "complete"
    assert trial["records"]("evaluation") == [evaluation]
    assert trial["calls"] == [end]
    shadow._report(trial["root"])
    assert "datos insuficientes" in capsys.readouterr().out


def test_rss_parser_and_size_cap(monkeypatch):
    xml = (
        b"""<rss><channel>
      <item><title>Solana &amp; crypto</title><pubDate>Sat, 31 May 2025 19:00:00 -0400</pubDate></item>
      <item><title>this has an API key</title><pubDate>Sat, 31 May 2025 23:00:00 GMT</pubDate></item>
      <item><title>Missing date</title></item>
      <item><title>"""
        + b"x" * 201
        + b"""</title><pubDate>Sat, 31 May 2025 23:00:00 GMT</pubDate></item>
      </channel></rss>"""
    )

    class Response(io.BytesIO):
        def read(self, count):
            assert count == shadow.RSS_LIMIT + 1
            return super().read(count)

    def urlopen(request, *, timeout):
        assert request.full_url == shadow.RSS["CoinDesk"]
        assert request.get_header("User-agent") == "RSS Reader/1.0" and timeout == 5
        return Response(xml)

    monkeypatch.setattr(shadow, "urlopen", urlopen)
    assert shadow._fetch_rss("CoinDesk", shadow.RSS["CoinDesk"], lambda: START) == [
        _headline("Solana & crypto", START - HOUR, START)
    ]
    with pytest.raises(ValueError, match="DTD"):
        shadow._parse_rss(b'<!DOCTYPE rss [<!ENTITY bad "x">]>' + xml, "CoinDesk", START)
    with pytest.raises(ValueError, match="size"):
        shadow._parse_rss(b" " * (shadow.RSS_LIMIT + 1), "CoinDesk", START)


def test_real_replay_with_offline_feed(tmp_path, monkeypatch, capsys, fake_sdk):
    class Candles:
        def fetch_ohlcv(self, symbol, timeframe, start, end):
            return _bars(start, end)

        def close(self):
            pass

    def rss_failure(request, *, timeout):
        raise TimeoutError

    root, feed_dir, prereg = (tmp_path / name for name in ("root", "feed", "prereg"))
    prereg.write_text("fixed trial\n", encoding="utf-8")
    monkeypatch.setattr(feed, "CoinbaseProvider", Candles)
    monkeypatch.setattr(shadow, "urlopen", rss_failure)
    monkeypatch.setattr(
        shadow,
        "_debate",
        lambda root, clock, shutdown: SimpleNamespace(run=lambda *args, **kwargs: _result("support")),
    )
    shadow.start_experiment(START.isoformat(), root=root, preregistration=prereg, clock=lambda: START - HOUR)
    health = shadow.run_once(
        root=root,
        feed_dir=feed_dir,
        preregistration=prereg,
        clock=lambda: ENTRY + 10 * HOUR,
    )
    assert health["status"] == "healthy", health["reason"]
    assert health["rss_errors"] == {name: "TimeoutError" for name in shadow.RSS}
    assert len(list(feed_dir.glob("*.parquet"))) == 8
    rows = shadow._read(root / "shadow_log.json", None)["decisions"]
    closed = [row for row in rows if row["status"] == "closed"]
    assert closed
    assert all(row["verdict"] == "take" for row in rows)
    assert all(row["net"] == pytest.approx(row["gross"] - row["costs"]) for row in closed)
    shadow._report(root)
    assert "preliminares" in capsys.readouterr().out
    assert set(tmp_path.iterdir()) == {root, feed_dir, prereg}


@pytest.mark.parametrize("reason", ["ai_key_missing", "ai_sdk_missing"])
def test_start_refuses_before_writing(tmp_path, monkeypatch, fake_sdk, reason):
    if reason == "ai_key_missing":
        monkeypatch.delenv("ANTHROPIC_API_KEY")
    else:
        monkeypatch.setitem(sys.modules, "anthropic", None)
    root = tmp_path / "must-not-exist"
    with pytest.raises(ValueError, match=reason):
        shadow.start_experiment(START.isoformat(), root=root, clock=lambda: START - HOUR)
    assert not list(tmp_path.iterdir())
    assert not fake_sdk.calls and not fake_sdk.clients


@pytest.mark.parametrize("reason", ["ai_key_missing", "ai_auth_failed", "monthly_budget_exhausted"])
def test_account_error_stays_pending(trial, reason):
    trial["result"] = DebateResult(
        SYMBOL,
        ENTRY,
        {"technical": {"status": "unavailable", "reason": reason}},
        {},
        reasons=("analyst_failed", "technical"),
    )
    health = trial["run"](ENTRY + 2 * HOUR)
    assert health["status"] == "healthy"
    assert health["ai_error"] == reason and health["counts"]["pending"] == 1
    assert shadow._read(trial["root"] / "health.json", {})["ai_error"] == reason
    assert trial["records"]("decision") == []
    health = trial["run"](ENTRY + 24 * HOUR)
    assert health["ai_error"] is None
    assert trial["records"]("decision")[0]["verdict"] == "absent"


def test_api_spend_status_and_spanish_report(trial, monkeypatch, capsys):
    root = trial["root"]
    monkeypatch.setattr(shadow, "_now", lambda: START)
    monkeypatch.setattr(
        shadow.claude_api,
        "usage",
        lambda directory: (
            {"calls": 8, "micro_usd": 2_100_350, "by_month": {"2025-06": 110_002}}
            if directory == root / "intel"
            else pytest.fail("wrong ledger directory")
        ),
    )
    assert shadow._status(root)["ai_spend"] == {
        "calls": 8,
        "total_micro_usd": 2_100_350,
        "this_month_micro_usd": 110_002,
        "month_utc": "2025-06",
    }
    shadow._report(root)
    assert "Gasto de IA USD 2.100350 en total, USD 0.110002 este mes" in capsys.readouterr().out


def test_sigterm_commits_completed_decision_and_resumes_pending(trial, monkeypatch):
    root = trial["root"]
    trial["fills"].append(Fill(SYMBOL, ENTRY, "buy", 0.15, 100, 101.1, 0, "entry", "open"))
    other = "ETH/USD"
    trial["fills"][1] = Fill(other, ENTRY, "buy", 0.15, 100, 101.1, 0, "entry", "open")
    seen = []

    def infer(symbol, *_args, **_kwargs):
        seen.append(symbol)
        if len(seen) == 1:
            os.kill(os.getpid(), signal.SIGTERM)
        return _result("support")

    run_once = shadow.run_once
    monkeypatch.setattr(shadow, "_debate", lambda *_: SimpleNamespace(run=infer))
    monkeypatch.setattr(sys, "argv", ["ai_shadow", "run"])
    monkeypatch.setattr(
        shadow,
        "run_once",
        lambda *, shutdown: run_once(
            root=root,
            feed_dir=trial["feed_dir"],
            preregistration=trial["prereg"],
            clock=lambda: ENTRY + 2 * HOUR,
            shutdown=shutdown,
        ),
    )
    assert shadow.main() == 0
    health = shadow._read(root / "health.json", {})
    assert health["status"] == "interrupted" and health["counts"]["pending"] == 1
    assert [row["symbol"] for row in trial["records"]("decision")] == [other]
    resumed = run_once(
        root=root,
        feed_dir=trial["feed_dir"],
        preregistration=trial["prereg"],
        clock=lambda: ENTRY + 3 * HOUR,
    )
    assert resumed["counts"]["take"] == 2 and seen == [other, SYMBOL]
    assert [row["symbol"] for row in trial["records"]("decision")] == seen
