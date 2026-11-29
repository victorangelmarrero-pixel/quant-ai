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
        "# Yahoo snapshot validation",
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
    validate = commands.add_parser("validate", help="report coverage and quality of a Yahoo snapshot")
    validate.add_argument("--snapshot", type=Path, required=True)
    validate.add_argument("--universe", type=Path, required=True)
    validate.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    try:
        if args.command == "snapshot":
            manifest = create_snapshot(args.source, args.venue, args.out)
            print(f"Copied {len(manifest['files'])} Parquet files to {args.out}")
        elif args.command == "verify":
            manifest = verify_snapshot(args.snapshot)
            print(f"Verified {len(manifest['files'])} Parquet files in {args.snapshot}")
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
