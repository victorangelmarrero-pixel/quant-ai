"""Exposed Yahoo momentum diagnostic replay without parameter selection."""

import hashlib
import json

import numpy as np
import pandas as pd

from quant_ai.backtest.validation import _random_benchmark
from quant_ai.data.models import Timeframe
from quant_ai.research import evaluate, phase6d
from quant_ai.research.snapshot import MANIFEST, verify_snapshot


def run(root, prior, *, quick):
    calibration = phase6d.synthetic_calibration()
    manifest = verify_snapshot(root)
    source = json.loads((prior / "results.json").read_bytes())
    digest = hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest()
    if manifest["venue"] != "yahoo" or source["snapshot_manifest_hash"] != digest:
        raise ValueError("the Yahoo diagnostic requires the exact exposed evaluation snapshot")
    # The reported 324-trade result uniquely identifies the ordinary longer-term row.
    original = next(
        row
        for row in source["strategies"]
        if row["cohort"] == "ordinary" and row["style"] == "longer_term" and row["strategy"] == "momentum"
    )
    markets, _, _ = evaluate._market_data(root, manifest)
    style, tf, holds, flat = next(style for style in evaluate.STYLES if style[0] == original["style"])
    series = {symbol: evaluate.PreparedSeries(markets[symbol, tf]) for symbol in original["symbols"]}
    cell = evaluate.Cell(style, "ordinary", Timeframe(tf), series, holds, flat, quick)
    settings = original["selection"]["selected"]
    candidate = next(
        c
        for group in evaluate.CANDIDATES
        for c in group
        if c.name == original["strategy"] and c.params_dict() == settings["params"]
    )
    prepared = evaluate.PreparedStrategy(candidate, cell.series)
    start, end = (pd.Timestamp(original["final_test"][key]) for key in ("start", "end"))
    result, deadlines, options = evaluate._replay(cell, prepared, settings["max_holding_bars"], start, end)
    metrics = evaluate._result_metrics(result)
    prior_metrics = original["final_test"]["metrics"]
    if len(result.trades) != prior_metrics["trade_count"] or not np.isclose(
        metrics["net_return"], prior_metrics["net_return"], rtol=0, atol=1e-10
    ):
        raise ValueError("exposed Yahoo result did not reconcile to the frozen replay")
    original_null = original["random_entry"]
    budget, family = original_null["requested_trials"], original_null["family_size"]
    replay = None
    if not quick:
        replay = _random_benchmark(
            cell.markets,
            prepared,
            result,
            start,
            end,
            seed=original_null["seed"],
            trials=budget,
            capital=evaluate.CAPITAL,
            deadlines=deadlines,
            engine_options=options,
            stop_if_p_exceeds=evaluate.ALPHA / family,
            minimum_trials=evaluate.RANDOM_DESCRIPTIVE_TRIALS,
        )
    attribution = {
        name: phase6d.timing_attribution(result, chosen, family=family, inference=calibration["passed"])
        for name, chosen in {
            "equal_weight": cell.markets,
            "spy_price_only": [markets["SPY", tf]],
        }.items()
    }
    observed = prior_metrics["net_return"]
    exceedances = sum(value >= observed - 1e-12 for value in original_null["net_returns"])
    return {
        "schema_version": 1,
        "label": "EXPOSED YAHOO DIAGNOSTIC / NON-INDEPENDENT",
        "snapshot_manifest_hash": digest,
        "quick": quick,
        "protocol_hash": phase6d.PROTOCOL_HASH,
        "calibration": calibration,
        "start": start,
        "end": end,
        "parameters": settings,
        "observed": metrics,
        "stored_random_entry": original_null,
        "matched_random_replay": replay,
        "attribution": attribution,
        "audit": {
            "completed_trials": len(original_null["net_returns"]),
            "exceedances": exceedances,
            "minimum_possible_p": 1 / (budget + 1),
            "minimum_adjusted_p": family / (budget + 1),
            "fixed_trial_adjusted_lower_bound": family * (1 + exceedances) / (budget + 1),
            "interpretation": "Futility stopped an unconditional replay sequence. "
            "The legacy matched_trials field counts executed draws, without exposure-based rejection.",
        },
    }
