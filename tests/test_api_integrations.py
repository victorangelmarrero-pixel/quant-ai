"""Read-only terminal integrations using real on-disk formats and stubbed host probes."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from quant_ai.api import integrations as api  # noqa: E402
from quant_ai.api.app import app  # noqa: E402
from quant_ai.data import external  # noqa: E402
from quant_ai.intel import scheduler  # noqa: E402
from quant_ai.intel.client import Unavailable  # noqa: E402

NOW = datetime(2026, 12, 3, 17, 1, tzinfo=UTC)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def get_integrations():
    response = TestClient(app).get("/api/integrations")
    assert response.status_code == 200
    return response.json()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANT_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("QUANT_AI_OPENBB_VENV", str(tmp_path / ".venv-openbb"))
    monkeypatch.setenv("QUANT_AI_SKILLS_DIR", str(tmp_path / "skills"))
    monkeypatch.delenv("QUANT_AI_PHASE7_ROOT", raising=False)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    class InventoryOnly:
        def __init__(self, *, timeout):
            assert 0 < timeout <= 2

        def models(self, *, running):
            return {"qwen3.5:2b": "a" * 64} if running else {"qwen3.5:4b": "b" * 64, "qwen3.5:2b": "a" * 64}

    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(api, "Client", InventoryOnly)
    monkeypatch.setattr(scheduler, "power_ok", lambda: True)
    monkeypatch.setattr(scheduler, "free_memory", lambda: 8_000_000_000)
    return tmp_path


def test_openbb_health_reads_metas_and_unresolved_error(workspace):
    root = workspace / "external" / "openbb"
    (workspace / ".venv-openbb").mkdir()
    for name, age, rows in (("effr", timedelta(days=3), 120), ("cpi_us", timedelta(hours=2), 41)):
        fetched = NOW - age
        version = root / name / fetched.isoformat(timespec="microseconds")
        write_json(
            version / "meta.json",
            {
                "dataset": name,
                "provider": external.DATASETS[name].provider,
                "fetched_at": fetched.isoformat(),
                "rows": rows,
            },
        )
        (version / "data.parquet").touch()
    write_json(
        root / "effr" / "error.json",
        {
            "type": "OldError",
            "message": "Superseded error",
            "fetched_at": (NOW - timedelta(days=4)).isoformat(),
        },
    )
    write_json(
        root / "cot_btc" / "error.json",
        {
            "type": "TimeoutError",
            "message": "Provider timed out",
            "fetched_at": NOW.isoformat(),
        },
    )

    before = set(workspace.rglob("*"))
    payload = get_integrations()
    assert set(workspace.rglob("*")) == before
    assert payload["openbb"]["venv_exists"] is True
    datasets = payload["openbb"]["datasets"]
    assert datasets["effr"] == {
        "last_success": (NOW - timedelta(days=3)).isoformat(),
        "age_seconds": 259200.0,
        "stale": True,
        "last_error": None,
        "reliability": "reliable",
        "rows": 120,
    }
    assert datasets["cpi_us"]["stale"] is False
    assert datasets["cpi_us"]["age_seconds"] == 7200
    assert datasets["cboe_vx_curve"]["reliability"] == "unreliable"
    assert datasets["cot_btc"]["last_error"] == "Provider timed out"
    assert payload["errors"] == [
        {
            "source": "OpenBB / cot_btc",
            "timestamp": NOW.isoformat(),
            "reason": "Provider timed out",
            "decision": None,
        }
    ]


def test_debates_newest_first_and_provenance_projects_only_errors(workspace):
    intel = workspace / "intel"
    debates = intel / "debates"
    sample = {
        "symbol": "SPY",
        "as_of": (NOW - timedelta(days=1)).isoformat(),
        "final": "no_trade",
        "reasons": ["judge_no_trade"],
        "analysts": {
            "technical": {"status": "available", "output": {"private": "unused"}},
            "sentiment": {"status": "unavailable", "reason": "no_headlines"},
        },
        "rounds": {"bull": {"argument": "Momentum held."}, "bear": {"argument": "Breadth weakened."}},
        "judge": {"decision": "no_trade", "disagreement": "Momentum versus breadth"},
        "provenance": {"judge": "hash"},
    }
    write_jsonl(
        debates / "2026-12-02.jsonl",
        [sample | {"recorded_at": (NOW - timedelta(days=1, minutes=i)).isoformat()} for i in range(25)],
    )
    write_jsonl(debates / "2026-12-03.jsonl", [sample | {"symbol": "QQQ", "recorded_at": NOW.isoformat()}])

    failures = [
        {
            "recorded_at": (NOW + timedelta(seconds=i)).isoformat(),
            "decision": "task_output_rejected",
            "reason": f"failure {i}",
            "raw_output": "private output",
            "prompt": "private prompt",
            "model": "private model",
        }
        for i in range(25)
    ]
    accepted = [
        {"recorded_at": NOW.isoformat(), "decision": decision}
        for decision in ("report", "advice", "accepted")
    ]
    write_jsonl(intel / "provenance.jsonl", failures + accepted)

    payload = get_integrations()
    rows = payload["debates"]
    assert len(rows) == 20
    assert [row["symbol"] for row in rows[:2]] == ["QQQ", "SPY"]
    assert rows[-1]["recorded_at"] == (NOW - timedelta(days=1, minutes=18)).isoformat()
    assert rows[0] == {
        "symbol": "QQQ",
        "as_of": sample["as_of"],
        "recorded_at": NOW.isoformat(),
        "final": "no_trade",
        "reasons": ["judge_no_trade"],
        "judge": sample["judge"],
        "analysts": {
            "technical": {"status": "available", "reason": None},
            "sentiment": {"status": "unavailable", "reason": "no_headlines"},
        },
        "rounds": {"bull": "Momentum held.", "bear": "Breadth weakened."},
    }
    errors = payload["errors"]
    assert [entry["reason"] for entry in errors] == [f"failure {i}" for i in range(24, 4, -1)]
    assert errors[0] == {
        "source": "Intel provenance",
        "timestamp": failures[-1]["recorded_at"],
        "decision": "task_output_rejected",
        "reason": "failure 24",
    }


def test_latest_qlib_summary_and_skill_frontmatter(workspace):
    runs = workspace / "reports" / "qlib-etf-weekly"
    old = runs / "old" / "summary.json"
    latest = runs / "latest" / "summary.json"
    write_json(old, {"verdict": "fail"})
    os.utime(old, (1, 1))
    write_json(
        latest,
        {
            "timestamp": NOW.isoformat(),
            "verdict": "pass",
            "criteria": {"beats_spy": True, "beats_equal_weight": {"passed": True}},
            "net_returns": {"study": 0.22, "spy": 0.11, "equal_weight": 0.12},
        },
    )
    (runs / "pending").mkdir()
    skill = workspace / "skills" / "hypothesis" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(
        "---\nname: hypothesis\ndescription: >-\n  Review a hypothesis\n  before testing it.\n"
        "---\n# Internal instructions\n"
    )
    payload = get_integrations()
    assert payload["qlib"] == {
        "status": "recorded",
        "run_dir": str(latest.parent),
        "timestamp": NOW.isoformat(),
        "verdict": "pass",
        "criteria": {"beats_spy": True, "beats_equal_weight": {"passed": True}},
        "net_returns": {"study": 0.22, "spy": 0.11, "equal_weight": 0.12},
    }
    assert payload["skills"] == [
        {"name": "hypothesis", "description": "Review a hypothesis before testing it."}
    ]

    write_json(latest, {"criteria": {"beats_spy": False}})
    partial = get_integrations()["qlib"]
    assert partial["status"] == "recorded"
    assert partial["criteria"] == {"beats_spy": False}
    assert partial["net_returns"] == {} and partial["verdict"] is None

    write_json(
        latest,
        {
            "verdict": {"passed": False, "criteria": {"beats_spy": False}},
            "final_test": {"qlib": {"net_return": 0.0}, "SPY": {"net_return": 0.11}},
        },
    )
    nested = get_integrations()["qlib"]
    assert nested["criteria"] == {"beats_spy": False}
    assert nested["net_returns"] == {"study": 0.0, "spy": 0.11}


def test_ollama_inventory_and_scheduler_gates(workspace, monkeypatch):
    health = workspace / "relocated-worker" / "health.json"
    monkeypatch.setenv("QUANT_AI_PHASE7_ROOT", str(health.parent))
    ready = {
        "heartbeat": NOW.isoformat(),
        "status": "healthy",
        "simulated_clock": False,
        "as_of": NOW.replace(minute=0).isoformat(),
    }
    write_json(health, ready)
    ollama = get_integrations()["ollama"]
    assert ollama["installed"] == {"models": ["qwen3.5:2b", "qwen3.5:4b"], "error": None}
    assert ollama["loaded"] == {"models": ["qwen3.5:2b"], "error": None}
    assert ollama["worker"]["passed"] is True
    assert ollama["power"]["passed"] is True
    assert ollama["free_memory_bytes"] == 8_000_000_000
    assert [(row["passed"], row["required_bytes"]) for row in ollama["memory"].values()] == [
        (True, 6_500_000_000),
        (True, 8_000_000_000),
        (False, 11_600_000_000),
    ]

    write_json(health, ready | {"heartbeat": (NOW - timedelta(seconds=61)).isoformat()})
    monkeypatch.setattr(scheduler, "power_ok", lambda: False)
    ollama = get_integrations()["ollama"]
    assert ollama["worker"] == {"passed": False, "reason": "Paper-worker heartbeat is older than 60 seconds."}
    assert ollama["power"]["passed"] is False


def test_missing_artifacts_and_unreachable_ollama(workspace, monkeypatch):
    class Offline:
        def __init__(self, *, timeout):
            pass

        def models(self, *, running):
            if running:
                raise OSError("connection refused")
            return Unavailable("transport_failure", raw="private raw response")

    monkeypatch.setattr(api, "Client", Offline)

    def fail_probe():
        raise OSError("probe unavailable")

    monkeypatch.setattr(scheduler, "free_memory", fail_probe)
    monkeypatch.setattr(scheduler, "power_ok", fail_probe)
    payload = get_integrations()
    assert list(workspace.iterdir()) == []
    assert payload["openbb"]["venv_exists"] is False
    assert all(row["last_success"] is None for row in payload["openbb"]["datasets"].values())
    assert payload["debates"] == payload["skills"] == payload["errors"] == []
    assert payload["qlib"] == {"status": "not_run"}
    ollama = payload["ollama"]
    assert ollama["installed"] == {"models": [], "error": "transport_failure"}
    assert ollama["loaded"] == {"models": [], "error": "connection refused"}
    assert ollama["worker"] == {"passed": False, "reason": "No paper-worker health file exists."}
    assert ollama["free_memory_bytes"] is None
    assert not ollama["power"]["passed"]
    assert all(
        not row["passed"] and "probe unavailable" in row["reason"] for row in ollama["memory"].values()
    )


def test_unreadable_artifacts_are_reported_without_losing_readable_rows(workspace, monkeypatch):
    intel = workspace / "intel"
    denied = intel / "debates" / "2026-12-03.jsonl"
    write_jsonl(denied, [{"symbol": "HIDDEN"}])
    good = denied.with_name("2026-12-02.jsonl")
    write_jsonl(good, [{"symbol": "SPY", "recorded_at": NOW.isoformat()}])
    with good.open("ab") as stream:
        stream.write(b'{"raw":"incomplete')
    summary = workspace / "reports" / "qlib-etf-weekly" / "run" / "summary.json"
    summary.mkdir(parents=True)
    real_open = Path.open

    def permission_denied(path, *args, **kwargs):
        if path == denied:
            raise PermissionError("permission denied")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", permission_denied)
    payload = get_integrations()
    assert [row["symbol"] for row in payload["debates"]] == ["SPY"]
    assert payload["qlib"]["status"] == "unavailable"
    errors = [entry["reason"] for entry in payload["errors"]]
    assert "Cannot read 2026-12-03.jsonl (PermissionError)." in errors
    assert "Invalid record in 2026-12-02.jsonl, line 2." in errors
    assert "Cannot read summary.json (IsADirectoryError)." in errors
