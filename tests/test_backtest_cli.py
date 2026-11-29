"""Offline CLI checks on the committed HISTORICAL cache, structure only."""

import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def cache(tmp_path_factory):
    target = tmp_path_factory.mktemp("backtest") / "cache"
    return shutil.copytree(ROOT / "tests" / "fixtures" / "cache", target)


@pytest.mark.parametrize("command", ["run", "validate", "anomalies", "smallaccount"])
def test_cached_cli_structure(command, cache):
    text = subprocess.check_output(
        [
            sys.executable,
            "-m",
            "quant_ai.backtest",
            command,
            "--timeframe",
            "1d",
            "--symbols",
            "SPY",
            "--data-dir",
            str(cache),
            "--as-of",
            "2026-11-27T21:00:00Z",
            "--position-usd",
            "10",
            "--json",
        ],
        cwd=ROOT,
        text=True,
        timeout=50,
    )
    report = json.loads(text)
    assert report["label"] == "HISTORICAL (cached data, survivorship-biased)"
    assert report["survivorship_bias"] == "present (universe = current watchlist; no delisted symbols)"
    data = report["data"][0] if command == "anomalies" else report["data"]["SPY"]
    assert data["start"] < data["end"]
    assert data["bars"] > 0
    if command == "run":
        assert {"ledger", "audit", "trades", "rejections", "metrics"} <= report.keys()
    elif command == "validate":
        assert {"train", "validation", "test", "walk_forward", "benchmarks", "claim"} <= report.keys()
    elif command == "anomalies":
        assert len(report["hypotheses"]) == report["family_size"]
        assert "artefacts" in report
    else:
        assert {row["account_usd"] for row in report["rows"]} == {25, 50, 100, 250, 500, 1000}
        assert {"capital_efficiency", "idle_cash_pct", "pareto_efficient"} <= report["rows"][-1].keys()


def test_backtest_has_no_broker_network_or_llm_imports():
    prohibited = {
        "broker",
        "brokers",
        "execution",
        "requests",
        "robin_stocks",
        "importlib",
        "urllib3",
        "websocket",
        "websockets",
        "httpx",
        "http",
        "urllib",
        "socket",
        "aiohttp",
        "openai",
        "anthropic",
        "ollama",
        "langchain",
        "litellm",
        "providers",
        "yfinance",
        "ccxt",
    }
    package = ROOT / "src" / "quant_ai"
    for source in [package / "config.py", *(package / "backtest").rglob("*.py")]:
        for node in ast.walk(ast.parse(source.read_text())):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or "", *(alias.name for alias in node.names)]
            else:
                continue
            for name in modules:
                assert not (set(name.split(".")) & prohibited), (source, name)


def test_cached_leverage_cli_labels_and_structure(cache):
    args = [
        sys.executable,
        "-m",
        "quant_ai.backtest",
        "leverage",
        "--timeframe",
        "1d",
        "--symbols",
        "SPY",
        "--data-dir",
        str(cache),
        "--as-of",
        "2026-11-27T21:00:00Z",
        "--instrument-type",
        "margin",
        "--profile",
        "aggressive",
        "--max-leverage",
        "2",
        "--position-usd",
        "5,100",
    ]
    report = json.loads(subprocess.check_output([*args, "--json"], cwd=ROOT, text=True, timeout=50))
    assert report["label"] == "HYPOTHETICAL SIMULATION (rules, funding, borrow are UNVERIFIED assumptions)"
    assert report["path_label"] == "HISTORICAL PATH (cached data, survivorship-biased)"
    assert report["claim"] == "NO SUPPORTED PROFITABILITY CLAIM"
    assert report["instruments"]["margin"]["profiles"]["aggressive"]["train_grid"]
    assert {"cash_baseline", "configurations_searched", "anomaly_profitability"} <= report.keys()
    brief = subprocess.check_output(args, cwd=ROOT, text=True, timeout=50)
    assert report["label"] in brief and report["path_label"] in brief and report["claim"] in brief
