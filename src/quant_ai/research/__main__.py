"""Command line for research data snapshots and validation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from quant_ai.research.snapshot import MANIFEST, create_snapshot, verify_snapshot
from quant_ai.research.validation import validate_snapshot


def _markdown(report: dict) -> str:
    lines = [
        f"# {report['venue'].title()} snapshot validation",
        "",
        f"Snapshot created {report['snapshot_created_at']}.",
        "",
        *(
            f"{report[key]}\n"
            for key in (
                "price_basis_note",
                "survivorship_note",
                "calendar_note",
                "diagnostics_note",
                "study_note",
            )
        ),
        "## Earliest usable start",
        "",
        "| Timeframe | Earliest usable start (UTC) | Usable series |",
        "| --- | --- | --- |",
    ]
    for tf, summary in report["timeframes"].items():
        lines.append(
            f"| {tf} | {summary['earliest_usable_start'] or 'None'} | "
            f"{summary['usable_series']}/{summary['total_series']} |"
        )
    lines += [
        "",
        "## Series suitability",
        "",
        "| Symbol | Timeframe | Observed / expected bars | Final test trade capacity | Grade | Reasons |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["series"]:
        symbol = row["symbol"].replace("|", "\\|")
        lines.append(
            f"| {symbol} | {row['timeframe']} | {row['observed_bars']}/{row['expected_bars']} | "
            f"{row['study']['final_test_trade_capacity']} | {row['grade']} | {' '.join(row['reasons'])} |"
        )
    etfs = sorted({row["symbol"] for row in report["series"] if row["etf_note"]})
    if etfs:
        note = next(row["etf_note"] for row in report["series"] if row["etf_note"])
        lines += ["", "## Leveraged and inverse ETFs", "", ", ".join(etfs), "", note]
    lines += ["", "The JSON report contains the per-series diagnostics and event timestamps.", ""]
    return "\n".join(lines)


def _write_report(path: Path, content: str) -> None:
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(content)
            output.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    snapshot = commands.add_parser("snapshot", help="copy a venue's Parquet files")
    snapshot.add_argument("--source", type=Path, required=True)
    snapshot.add_argument("--venue", required=True)
    snapshot.add_argument("--out", type=Path, required=True)
    verify = commands.add_parser("verify", help="check the Parquet inventory and SHA-256 digests")
    verify.add_argument("--snapshot", type=Path, required=True)
    validate = commands.add_parser(
        "validate", help="report coverage and quality of a Yahoo or Coinbase snapshot"
    )
    validate.add_argument("--snapshot", type=Path, required=True)
    validate.add_argument("--universe", type=Path, required=True)
    validate.add_argument("--out", type=Path, required=True)
    evaluation = commands.add_parser("evaluate", help="run the pre-registered offline strategy evaluation")
    evaluation.add_argument("--snapshot", type=Path, required=True)
    evaluation.add_argument("--out", type=Path, required=True)
    evaluation.add_argument("--symbols", nargs="+")
    evaluation.add_argument("--quick", action="store_true")
    account = commands.add_parser("account", help="run the offline $100 account study")
    account.add_argument("--snapshot", type=Path, required=True)
    account.add_argument("--out", type=Path, required=True)
    account.add_argument("--quick", action="store_true")
    account.add_argument("--hypothetical-margin", action="store_true")
    account.add_argument("--spy-snapshot", type=Path)
    account.add_argument("--symbol", help="Run one frozen Coinbase account sizing shard")
    account.add_argument(
        "--resume", action="store_true", help="Checkpoint a Coinbase account study per symbol"
    )
    diagnostic = commands.add_parser("yahoo-diagnostic", help="replay the exposed Yahoo momentum row")
    diagnostic.add_argument("--snapshot", type=Path, required=True)
    diagnostic.add_argument("--prior", type=Path, required=True)
    diagnostic.add_argument("--out", type=Path, required=True)
    diagnostic.add_argument("--quick", action="store_true")
    args = parser.parse_args()

    try:
        if args.command == "snapshot":
            manifest = create_snapshot(args.source, args.venue, args.out)
            print(f"Copied {len(manifest['files'])} Parquet files to {args.out}")
        elif args.command == "verify":
            manifest = verify_snapshot(args.snapshot)
            print(f"Verified {len(manifest['files'])} Parquet files in {args.snapshot}")
        elif args.command == "evaluate":
            from quant_ai.research.evaluate import (
                output_directory,
                protocol_markdown,
                report_markdown,
                results_json,
                run_evaluation,
            )

            out = output_directory(args.snapshot, args.out)
            out.mkdir(parents=True, exist_ok=True)
            from quant_ai.research import phase6d

            venue = json.loads((args.snapshot / MANIFEST).read_text(encoding="utf-8"))["venue"]
            _write_report(
                out / "report.md", protocol_markdown(phase6d.protocol() if venue == "coinbase" else None)
            )
            report = run_evaluation(
                args.snapshot,
                symbols=args.symbols,
                quick=args.quick,
                checkpoint=out / "checkpoint.json" if venue == "coinbase" else None,
            )
            result_json = results_json(report)
            _write_report(out / "report.md", report_markdown(report))
            _write_report(out / "results.json", result_json)
            print(
                f"{report['claim']} | {len(report['strategies'])} strategy cells | "
                f"{report['trial_count']} grid trials | "
                f"{report['anomalies']['family_size']} anomaly hypotheses | "
                f"{report['timings_seconds']['total']:.2f}s | {out}"
            )
        elif args.command == "yahoo-diagnostic":
            from quant_ai.research.evaluate import output_directory, results_json
            from quant_ai.research.yahoo_diagnostic import run

            out = output_directory(args.snapshot, args.out)
            if out.exists():
                raise ValueError("diagnostic output must be a new directory")
            report = run(args.snapshot, args.prior, quick=args.quick)
            out.mkdir(parents=True, exist_ok=False)
            _write_report(out / "results.json", results_json(report))
            print(f"{report['label']} | {report['audit']['completed_trials']} stored null draws | {out}")
        elif args.command == "account":
            from quant_ai.research.account import output_directory, report_markdown, run_account
            from quant_ai.research.evaluate import results_json

            out = output_directory(args.snapshot, args.out, resume=args.resume)
            if args.resume:
                venue = json.loads((args.snapshot / MANIFEST).read_text(encoding="utf-8"))["venue"]
                if venue != "coinbase":
                    raise ValueError("--resume is supported for Coinbase account sizing")
                out.mkdir(parents=True, exist_ok=True)
            report = run_account(
                args.snapshot,
                quick=args.quick,
                hypothetical_margin=args.hypothetical_margin,
                spy_snapshot=args.spy_snapshot,
                symbol=args.symbol,
                checkpoint=out / "checkpoint.json" if args.resume else None,
            )
            out.mkdir(parents=True, exist_ok=args.resume)
            result_json = results_json(report)
            _write_report(out / "report.md", report_markdown(report))
            _write_report(out / "results.json", result_json)
            if report.get("venue") == "coinbase":
                decisions = [cell["decision"] for cell in report["grid"].values() if "decision" in cell]
                cash = sum(decision["cash_only"] for decision in decisions)
                print(
                    f"{report['claim']} | {report['grid_trial_count']} spot configurations | "
                    f"{cash}/{len(decisions)} symbols held cash | "
                    f"{report['timings_seconds']['total']:.2f}s | {out}"
                )
            else:
                cash = sum(
                    profile["final_test"]["risk_gated"]["cash_only"]
                    for profile in report["profiles"].values()
                )
                hypothetical_trades = sum(
                    branch["trades"]
                    for profile in report["profiles"].values()
                    for name, branch in profile["final_test"].items()
                    if name.startswith("forced_participation")
                )
                print(
                    f"{report['claim']} | {report['grid_trial_count']} grid configurations | "
                    f"{cash}/{len(report['profiles'])} final-test profiles held cash | "
                    f"{hypothetical_trades} hypothetical final-test closed trades across scenarios | "
                    f"{report['timings_seconds']['total']:.2f}s | {out}"
                )
        else:
            if args.out.suffix != ".json" or args.out.name.casefold() == MANIFEST:
                raise ValueError("validation output must be a .json path distinct from the snapshot manifest")
            report = validate_snapshot(args.snapshot, args.universe)
            markdown = args.out.with_suffix(".md")
            _write_report(args.out, json.dumps(report, indent=2, allow_nan=False) + "\n")
            _write_report(markdown, _markdown(report))
            print(f"Wrote {args.out} and {markdown}")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    main()
