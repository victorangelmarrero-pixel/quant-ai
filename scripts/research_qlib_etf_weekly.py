"""Run the single preregistered Alpha158 ETF study in the isolated Qlib environment."""

import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
import qlib
from qlib.contrib.data.loader import Alpha158DL
from qlib.data import D

from quant_ai.research.qlib_weekly import (
    PRIMARY_COST,
    SENSITIVITY_COST,
    STARTING_CASH,
    SYMBOLS,
    annual_fit_masks,
    eligible_rows,
    simulate,
    top_three,
    total_return_labels,
    weekly_decisions,
)

ROOT = Path(__file__).resolve().parents[1]
PROVIDER = ROOT / "data/qlib/yahoo-20261129T223957Z"
REPORTS = ROOT / "data/reports/qlib-etf-weekly"
PREREG = ROOT / "docs/qlib_etf_weekly_preregistration.md"
SNAPSHOT_SHA256 = "28b08afa69b9f1d5006f3b1fb559161e8143d746fba5571876b71cf30e5a91a9"
TRAIN_START = "2001-01-01"
WINDOWS = {"validation": ("2015-01-01", "2020-12-31"), "final_test": ("2021-01-01", "2026-11-27")}
PARAMETERS = {
    "objective": "mse",
    "verbosity": -1,
    "colsample_bytree": 0.8879,
    "learning_rate": 0.2,
    "subsample": 0.8789,
    "lambda_l1": 205.6999,
    "lambda_l2": 580.9768,
    "max_depth": 8,
    "num_leaves": 210,
    "num_threads": 20,
}
MAX_ROUNDS = 1_000
EARLY_STOPPING = 50


def load_inputs():
    if qlib.__version__ != "0.9.7" or lgb.__version__ != "4.7.0":
        raise ValueError("Use the pinned .venv-qlib environment")
    meta = json.loads((PROVIDER / "conversion.json").read_bytes())
    companion = PROVIDER / "bars.parquet"
    if (
        meta["snapshot_manifest_sha256"] != SNAPSHOT_SHA256
        or meta["bars_sha256"] != hashlib.sha256(companion.read_bytes()).hexdigest()
        or tuple(meta["symbols"]) != SYMBOLS
    ):
        raise ValueError("Converted input provenance differs from the fixed snapshot")
    bars = pd.read_parquet(companion)
    if len(bars) != meta["rows"]:
        raise ValueError("Converted input row count differs from provenance")
    panels = [
        bars.pivot(index="date", columns="symbol", values=field).reindex(columns=SYMBOLS)
        for field in ("open", "close", "dividend")
    ]
    if len(panels[0]) != meta["sessions"] or panels[0].index[-1] != pd.Timestamp(WINDOWS["final_test"][1]):
        raise ValueError("Unexpected converted calendar")
    return panels, meta


def load_features():
    qlib.init(provider_uri=str(PROVIDER), region="us", kernels=1, expression_cache=None, dataset_cache=None)
    expressions, names = Alpha158DL.get_feature_config()
    if len(names) != 158 or names.count("VWAP0") != 1:
        raise ValueError("Pinned Alpha158 feature config differs from the preregistration")
    features = [
        (expression, name) for expression, name in zip(expressions, names, strict=True) if name != "VWAP0"
    ]
    expressions, names = zip(*features, strict=True)
    frame = D.features(
        list(SYMBOLS),
        list(expressions),
        start_time=TRAIN_START,
        end_time=WINDOWS["final_test"][1],
        freq="day",
    )
    frame.columns = list(names)
    return frame.swaplevel().sort_index().replace([np.inf, -np.inf], np.nan)


def fit_predictions(features, opens, dividends, eligible, decisions):
    signals = features.index.get_level_values("datetime")
    labels = total_return_labels(opens, dividends).stack().reindex(features.index)
    complete = eligible.stack().reindex(features.index).fillna(False).astype(bool) & labels.notna()
    ends = pd.Series(opens.index, index=opens.index).shift(-6)
    label_ends = pd.DatetimeIndex(ends.reindex(signals))
    model = None
    fits = []
    predictions = []
    for decision in decisions:
        if model is None or decision.year != fits[-1]["year"]:
            train_mask, early_mask = annual_fit_masks(signals, label_ends, decision)
            train = train_mask & complete.to_numpy()
            early = early_mask & complete.to_numpy()
            if not train.any() or not early.any():
                raise ValueError(f"Empty fit segment at {decision.date()}")
            model = lgb.train(
                PARAMETERS,
                lgb.Dataset(features.loc[train].to_numpy(), label=labels.loc[train].to_numpy()),
                num_boost_round=MAX_ROUNDS,
                valid_sets=[lgb.Dataset(features.loc[early].to_numpy(), label=labels.loc[early].to_numpy())],
                valid_names=["early_stop"],
                callbacks=[lgb.early_stopping(EARLY_STOPPING, verbose=False)],
            )
            fit = {
                "year": decision.year,
                "cutoff": decision.date().isoformat(),
                "training_rows": int(train.sum()),
                "early_stopping_rows": int(early.sum()),
                "training_last_label_end": label_ends[train].max().date().isoformat(),
                "early_stopping_last_label_end": label_ends[early].max().date().isoformat(),
                "best_iteration": model.best_iteration,
            }
            fits.append(fit)
            print(
                f"Fitted {decision.year}: {fit['training_rows']:,} rows, {model.best_iteration} rounds",
                flush=True,
            )
        rows = features.loc[decision]
        rows = rows.loc[eligible.loc[decision].reindex(rows.index, fill_value=False)]
        if rows.empty or rows.isna().all(axis=1).any():
            raise ValueError(f"Missing Alpha158 marks on {decision.date()}")
        forecast = model.predict(rows.to_numpy(), num_iteration=model.best_iteration)
        if not np.isfinite(forecast).all():
            raise ValueError(f"Non-finite predictions on {decision.date()}")
        predictions.extend(
            {"date": decision, "symbol": symbol, "prediction": value}
            for symbol, value in zip(rows.index, forecast, strict=True)
        )
    return pd.DataFrame(predictions), fits


def replay(panels, eligible, predictions, cost):
    opens, closes, dividends = panels
    evaluations = {}
    next_open = pd.Series(opens.index, index=opens.index).shift(-1)
    for name, (start, end) in WINDOWS.items():
        order = {}
        eq_order = {}
        for decision, rows in predictions.groupby("date"):
            execution = next_open.loc[decision]
            if not (pd.Timestamp(start) <= decision < execution <= pd.Timestamp(end)):
                continue
            scores = dict(zip(rows.symbol, rows.prediction, strict=True))
            order[execution] = top_three(scores, cost)
            eq_order[execution] = tuple(symbol for symbol in SYMBOLS if eligible.at[decision, symbol])
        if not order:
            raise ValueError(f"No weekly executable signals in {name}")
        segment = (opens.loc[start:end], closes.loc[start:end], dividends.loc[start:end])
        evaluations[name] = {
            "study": simulate(*segment, order, cost),
            "spy": simulate(*segment, {next(iter(order)): ("SPY",)}, cost),
            "equal_weight": simulate(*segment, eq_order, cost, equal_weight=True),
            "cash": simulate(*segment, {}, cost),
        }
    return evaluations


def metrics(result):
    curve = result.equity
    annual = curve.groupby(curve.index.year).last()
    yearly = annual / annual.shift(fill_value=STARTING_CASH) - 1
    trades = result.trades
    wins = sum(max(0, row["net_pnl"]) for row in trades)
    losses = sum(max(0, -row["net_pnl"]) for row in trades)
    return {
        "net_return": float(curve.iloc[-1] / STARTING_CASH - 1),
        "max_drawdown": float((1 - curve / curve.cummax().clip(lower=STARTING_CASH)).max()),
        "positive_years": int((yearly > 0).sum()),
        "annual_returns": {str(year): float(value) for year, value in yearly.items()},
        "fill_count": len(result.fills),
        "trades": len(trades),
        "profit_factor": wins / losses if losses else None,
        "average_gross_trade_return": float(np.mean([row["gross_return"] for row in trades]))
        if trades
        else None,
    }


def criterion(passed, **values):
    return {"passed": bool(passed), "verdict": "PASS" if passed else "FAIL", **values}


def check_criteria(validation, final):
    study, spy, equal_weight = (final[name] for name in ("study", "spy", "equal_weight"))
    net, spy_net, equal_net = (item["net_return"] for item in (study, spy, equal_weight))
    yearly = {
        year: {
            "study": value,
            "equal_weight": validation["equal_weight"]["annual_returns"][year],
            "passed": value > validation["equal_weight"]["annual_returns"][year],
        }
        for year, value in validation["study"]["annual_returns"].items()
    }
    if set(yearly) != {str(year) for year in range(2015, 2021)}:
        raise ValueError("Expected the six preregistered validation years")
    wins = sum(row["passed"] for row in yearly.values())
    average = study["average_gross_trade_return"]
    hurdle = 4 * PRIMARY_COST
    return {
        "net_beats_spy_and_equal_weight": criterion(
            net > spy_net and net > equal_net,
            study=net,
            spy=spy_net,
            equal_weight=equal_net,
        ),
        "max_drawdown_no_worse_than_spy": criterion(
            study["max_drawdown"] <= spy["max_drawdown"],
            study=study["max_drawdown"],
            spy=spy["max_drawdown"],
        ),
        "validation_beats_equal_weight_at_least_four_years": criterion(
            wins >= 4,
            years_won=wins,
            years_required=4,
            annual=yearly,
        ),
        "average_gross_trade_at_least_twice_round_trip": criterion(
            average is not None and average >= hurdle,
            average_gross_trade_return=average,
            required_return=hurdle,
            completed_trades=study["trades"],
        ),
    }


def verify_lots(trades):
    latest = {}
    for trade in trades:
        symbol, entry, exit_date = (trade[key] for key in ("symbol", "entry_date", "exit_date"))
        if entry >= exit_date or (symbol in latest and latest[symbol] >= entry):
            raise ValueError(f"Unexpected position overlap for {symbol}")
        latest[symbol] = exit_date


def write_report(run, results, predictions, summary):
    for scenario, windows in results.items():
        for window, books in windows.items():
            name = f"{scenario}-{window}"
            pd.DataFrame({leg: result.equity for leg, result in books.items()}).to_csv(
                run / f"{name}-equity.csv"
            )
            pd.DataFrame(
                books["study"].trades,
                columns=[
                    "symbol",
                    "entry_date",
                    "exit_date",
                    "units",
                    "entry_price",
                    "exit_price",
                    "dividends",
                    "gross_pnl",
                    "gross_return",
                    "cost",
                    "net_pnl",
                ],
            ).to_csv(run / f"{name}-trades.csv", index=False)
            pd.DataFrame(
                books["study"].fills,
                columns=[
                    "date",
                    "symbol",
                    "side",
                    "price",
                    "units",
                    "cost",
                    "units_after",
                ],
            ).to_csv(run / f"{name}-fills.csv", index=False)
    predictions.to_parquet(run / "predictions.parquet", index=False)
    lines = [
        "# Qlib Alpha158 weekly ETF study",
        "",
        f"Overall verdict **{summary['verdict']}**.",
        "",
        "| Criterion | Verdict | Observed values |",
        "|---|---|---|",
    ]
    for name, result in summary["criteria"].items():
        values = {key: value for key, value in result.items() if key not in {"passed", "verdict", "annual"}}
        lines.append(f"| {name.replace('_', ' ')} | {result['verdict']} | `{json.dumps(values)}` |")
    lines += [
        "",
        "## Final test",
        "",
        "| Portfolio | Net return | Maximum drawdown | Positive years |",
        "|---|---:|---:|---:|",
        *[
            f"| {leg} | {row['net_return']:.2%} | {row['max_drawdown']:.2%} | {row['positive_years']} |"
            for leg, row in summary["final_test"].items()
        ],
        "",
        "The fixed universe contains current ETFs and is subject to survivorship bias. The 2021–2026 "
        "period has been examined for other strategies. This result is historical research.",
        "",
        "The 10 bp-per-side sensitivity replays the same forecasts. See the CSV ledgers for fills, "
        "executed lots and daily equity. A blank profit factor means that no loss was available for "
        "the denominator. The study lot ledgers passed the no-overlap check.",
        "",
    ]
    (run / "report.md").write_text("\n".join(lines), encoding="utf-8")
    temporary = run / ".summary.json"
    temporary.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(run / "summary.json")


def main():
    started = time.monotonic()
    stamp = datetime.now(UTC)
    if list(REPORTS.glob("*/summary.json")):
        raise SystemExit("The preregistered study already has a completed report.")
    if "## Enmienda 4" not in PREREG.read_text(encoding="utf-8"):
        raise ValueError("Expected the recorded implementation conventions before fitting")
    panels, conversion = load_inputs()
    opens, _, dividends = panels
    eligible = eligible_rows(opens)
    decisions = weekly_decisions(opens.index)
    decisions = decisions[
        (decisions >= pd.Timestamp(WINDOWS["validation"][0])) & (decisions < opens.index[-1])
    ]
    features = load_features()
    print(f"Extracted {features.shape[1]} Alpha158 features over {len(features):,} rows", flush=True)
    predictions, fits = fit_predictions(features, opens, dividends, eligible, decisions)
    results = {
        "primary": replay(panels, eligible, predictions, PRIMARY_COST),
        "sensitivity": replay(panels, eligible, predictions, SENSITIVITY_COST),
    }
    for windows in results.values():
        for books in windows.values():
            verify_lots(books["study"].trades)
    summaries = {
        scenario: {
            window: {leg: metrics(book) for leg, book in books.items()} for window, books in windows.items()
        }
        for scenario, windows in results.items()
    }
    validation = summaries["primary"]["validation"]
    final = summaries["primary"]["final_test"]
    criteria = check_criteria(validation, final)
    elapsed = time.monotonic() - started
    run = REPORTS / stamp.strftime("%Y%m%dT%H%M%SZ")
    run.mkdir(parents=True, exist_ok=False)
    summary = {
        "timestamp": stamp.isoformat(),
        "verdict": "PASS" if all(row["passed"] for row in criteria.values()) else "FAIL",
        "criteria": criteria,
        "net_returns": {leg: row["net_return"] for leg, row in final.items()},
        "validation": validation,
        "final_test": final,
        "sensitivity": summaries["sensitivity"],
        "assumptions": {"primary_cost_per_side": PRIMARY_COST, "sensitivity_cost_per_side": SENSITIVITY_COST},
        "feature_count": int(features.shape[1]),
        "preregistration_sha256": hashlib.sha256(PREREG.read_bytes()).hexdigest(),
        "conversion": conversion,
        "annual_fits": fits,
        "example_completed_trades": results["primary"]["final_test"]["study"].trades[:5],
        "elapsed_seconds": elapsed,
    }
    write_report(run, results, predictions, summary)
    print(f"{summary['verdict']} · {elapsed:.2f} s · {run}")


if __name__ == "__main__":
    main()
