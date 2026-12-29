"""Report Coinbase and Kraken price differences for the Phase 7 paper feed."""

import argparse
from pathlib import Path

from quant_ai.phase7.crosscheck import DEFAULT_LOOKBACK_HOURS, run


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--feed", type=Path, default=Path("data/paper/phase7-feed"))
    parser.add_argument("--out", type=Path, default=Path("data/paper/phase7-crosscheck"))
    parser.add_argument("--hours", type=int, default=DEFAULT_LOOKBACK_HOURS)
    args = parser.parse_args(argv)
    if args.hours < 1:
        parser.error("--hours must be positive")

    reports = run(args.feed, args.out, lookback_hours=args.hours)
    for report in reports:
        summary = (
            f"{report['symbol']} {report['status']} "
            f"({report['overlap_count']}/{report['primary_bar_count']} bars overlap, "
            f"{len(report['flagged'])} flags)"
        )
        if "error" in report:
            summary += f" - {report['error']}"
        print(summary)
    if any(report["status"] == "mismatch" for report in reports):
        return 2
    return int(any(report["status"] != "ok" for report in reports))


if __name__ == "__main__":
    raise SystemExit(main())
