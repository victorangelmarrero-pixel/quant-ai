"""Cached fixture CLI and offline import boundaries."""

import ast
import json
import shutil
import subprocess
import sys

from test_backtest_cli import ROOT

from quant_ai.backtest import HISTORICAL, NO_CLAIM


def test_phase5_cli_uses_cached_fixture_and_labels(tmp_path):
    cache = shutil.copytree(ROOT / "tests/fixtures/cache", tmp_path / "cache")
    cutoff = ["--as-of", "2026-11-27T18:00:00Z"]
    args = ["--data-dir", str(cache), *cutoff, "--json"]
    plan_cli = [sys.executable, "-m", "quant_ai.portfolio", "plan", "--capital", "100", *args]
    report = json.loads(subprocess.check_output(plan_cli, cwd=ROOT, text=True, timeout=60))
    assert report["label"] == "HYPOTHETICAL" and report["data_label"] == HISTORICAL
    assert report["claim"] == NO_CLAIM and report["cash_weight"] == 1
    assert "spread" in report and "portfolio_stress" in report
    for row in report["opportunities"]:
        assert row["evidence"] == "UNVALIDATED" and row["risk"]["status"] == "rejected"
    assert (cache / "risk.duckdb").exists() == bool(report["opportunities"])
    adaptive = json.loads(
        subprocess.check_output(
            [sys.executable, "-m", "quant_ai.backtest", "adaptive-exits", "--symbols", "SPY", *args],
            cwd=ROOT,
            text=True,
            timeout=60,
        )
    )
    assert adaptive["label"] == HISTORICAL and "HYPOTHETICAL" in adaptive["study"]
    assert adaptive["claim"] == NO_CLAIM and "fixed" in adaptive["grid"]


def test_no_broker_network_llm_or_manual_controls_in_research_modules():
    banned = {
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
    for package in ("risk", "portfolio", "backtest"):
        for path in (ROOT / "src/quant_ai" / package).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or "", *(alias.name for alias in node.names)]
                else:
                    continue
                assert not any(banned.intersection(name.split(".")) for name in names), path
                assert "quant_ai.risk.__main__" not in names, path
