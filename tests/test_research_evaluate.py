"""Offline, synthetic acceptance checks for the evaluation protocol."""

import hashlib
import json
import socket
from pathlib import Path

import numpy as np
import pytest
from conftest import make_bars, utc
from test_research import write_bars

from quant_ai.data.calendar import expected_bar_starts
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.research import evaluate, snapshot


@pytest.fixture
def evaluation_snapshot(tmp_path):
    stamps = expected_bar_starts(AssetClass.ETF, Timeframe.D1, utc(2022, 1, 1), utc(2024, 1, 1))
    bars = make_bars(stamps)
    prices = 100 + np.arange(len(bars)) * 0.045 + 4 * np.sin(np.arange(len(bars)) / 9)
    bars[["open", "close"]] = np.column_stack((prices, prices))
    bars["high"] = prices * 1.006
    bars["low"] = prices * 0.994
    source = tmp_path / "source"
    write_bars(source, [], bars=bars)
    root = tmp_path / "snapshot"
    snapshot.create_snapshot(source, "yahoo", root)
    return root, bars


def test_frozen_selection_ignores_final_test_prices(tmp_path, monkeypatch, evaluation_snapshot):
    root, bars = evaluation_snapshot
    last_development_bar = bars.ts.iloc[len(bars) * 4 // 5 - 1]
    original_selection = evaluate._selection

    def selection(cell, *args, **kwargs):
        assert all(source.market.bars.ts.max() <= last_development_bar for source in cell.series.values())
        return original_selection(cell, *args, **kwargs)

    monkeypatch.setattr(evaluate, "_selection", selection)
    changed = bars.copy()
    changed.loc[len(bars) * 4 // 5 :, ["open", "high", "low", "close"]] *= 1.8
    source = tmp_path / "changed_source"
    write_bars(source, [], bars=changed)
    altered = tmp_path / "altered_snapshot"
    snapshot.create_snapshot(source, "yahoo", altered)
    first = evaluate.run_evaluation(root, quick=True, styles=("swing",))
    second = evaluate.run_evaluation(altered, quick=True, styles=("swing",))
    a, b = first["strategies"][0], second["strategies"][0]
    assert a["selection"] == b["selection"]
    assert a["walk_forward"] == b["walk_forward"]
    assert a["final_test"]["start"] == b["final_test"]["start"]
    assert a["final_test"]["metrics"] != b["final_test"]["metrics"]


def test_quick_cli_schema_trial_count_and_snapshot_read_only(tmp_path, monkeypatch, evaluation_snapshot):
    root, _ = evaluation_snapshot

    def deny(*args, **kwargs):
        pytest.fail("research evaluation tried to use the network")

    monkeypatch.setattr(socket, "socket", deny)
    monkeypatch.chdir(tmp_path)
    from quant_ai.research.__main__ import main

    before = {
        path.relative_to(root): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    }
    out = Path("data/reports/synthetic")
    monkeypatch.setattr(
        "sys.argv", ["research", "evaluate", "--snapshot", str(root), "--out", str(out), "--quick"]
    )
    main()
    report = json.loads((out / "results.json").read_text())
    protocol = json.dumps(report["protocol"], sort_keys=True, separators=(",", ":"), allow_nan=False)
    assert report["protocol_hash"] == hashlib.sha256(protocol.encode()).hexdigest()
    assert report["snapshot_manifest_hash"] == hashlib.sha256(before[Path(snapshot.MANIFEST)][0]).hexdigest()
    assert len(report["code_git_commit"]) == 40
    assert isinstance(report["code_worktree_dirty"], bool)
    assert report["trial_count"] == sum(
        len(row["selection"]["trials"])
        + sum(len(fold["selection"]["trials"]) for fold in row["walk_forward"]["folds"])
        for row in report["strategies"]
    )
    assert report["trial_count"] == report["strategy_family_trial_count"]
    assert report["trial_count"] > 0
    assert report["strategies"][0]["final_test"]["claim"]["verdict"] == "NO SUPPORTED PROFITABILITY CLAIM"
    assert report["anomalies"]["family_size"] == len(report["anomalies"]["hypotheses"])
    assert report["timings_seconds"]["total"] > 0
    markdown = (out / "report.md").read_text()
    assert markdown.index("Pre-registered protocol") < markdown.index("Strategy results")
    assert {path.relative_to(root) for path in root.rglob("*") if path.is_file()} == before.keys()
    for path, (contents, mtime) in before.items():
        assert (root / path).read_bytes() == contents
        assert (root / path).stat().st_mtime_ns == mtime

    monkeypatch.setattr(
        "sys.argv", ["research", "evaluate", "--snapshot", str(root), "--out", str(root), "--quick"]
    )
    with pytest.raises(SystemExit, match="1"):
        main()


def test_anomaly_extra_bar_delay_uses_later_open_and_costs():
    from conftest import synth

    from quant_ai.backtest.anomaly_validation import validate_anomalies
    from quant_ai.backtest.engine import SPLIT_ADJUSTED, MarketSeries

    bars = synth(n=310, seed=7, tf_s=3600)
    bars.loc[204, ["open", "high", "low", "close"]] = [100, 112, 98, 112]
    bars.loc[205, ["open", "high", "low", "close"]] = [110, 116, 109, 115]
    bars.loc[206, ["open", "high", "low", "close"]] = [100, 111, 99, 110]
    source = MarketSeries("TEST", AssetClass.CRYPTO, Timeframe.H1, bars, price_basis=SPLIT_ADJUSTED)
    report = validate_anomalies([source], horizons=(1,), entry_delays=(1, 2), permutations=19)
    targets = [
        row
        for row in report["hypotheses"]
        if row["detector"] == "abnormal_move" and row["direction"] == "continuation_up"
    ]
    assert report["family_size"] == 2 * (4 * 4 + 2 * 2 + 1)
    for row, ratio in zip(targets, [115 / 110, 110 / 100], strict=True):
        delay = row["entry_delay_bars"]
        event = next(o for o in row["independent_outcomes"] if o["event"]["bar_ts"] == bars.ts.iloc[204])
        assert event["entry_at"] == bars.ts.iloc[204 + delay]
        assert event["net_return"] == pytest.approx(ratio - 1 - 0.003 * (1 + ratio))
