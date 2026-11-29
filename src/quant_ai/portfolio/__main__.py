"""Plan offline from cached data. All allocations are hypothetical decisions."""

import argparse
import json
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path

import pandas as pd

from quant_ai.config import LeverageConfig, PortfolioConfig, load_settings
from quant_ai.data.models import load_watchlist
from quant_ai.data.store import MarketStore
from quant_ai.portfolio.planner import build_plan
from quant_ai.risk import RiskEngine, Style
from quant_ai.risk.assumptions import SCENARIOS


def _key_values(entries):
    result = {}
    for entry in entries:
        name, equals, value = entry.partition("=")
        if not equals or not name or not value or name in result:
            raise ValueError("overrides require unique FIELD=VALUE entries")
        result[name] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan"])
    parser.add_argument("--capital", type=float, default=100)
    parser.add_argument("--profile", choices=["conservative", "balanced", "aggressive"], default="aggressive")
    parser.add_argument("--assume-edge-bps", action="append", metavar="STYLE=BPS", default=[])
    parser.add_argument("--as-of", help="ISO 8601 cutoff. Dates and timestamps without offsets use UTC.")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--watchlist", type=Path, default=Path("config/watchlist.toml"))
    parser.add_argument("--instrument", choices=["spot", "margin", "perp"], default="spot")
    parser.add_argument("--max-leverage", type=int, default=1)
    parser.add_argument("--scenario", choices=SCENARIOS, default="baseline")
    parser.add_argument("--risk-limit", action="append", default=[], metavar="FIELD=VALUE")
    parser.add_argument("--participation", action="append", default=[], metavar="TIMEFRAME=CAP")
    parser.add_argument("--min-order", type=float)
    parser.add_argument("--kelly-fraction", type=float)
    parser.add_argument("--edge-prior-strength", type=float)
    parser.add_argument("--uncertainty-penalty", type=float)
    parser.add_argument("--correlation-shrinkage", type=float)
    parser.add_argument("--max-cost-to-reward", type=float)
    parser.add_argument("--stress-draws", type=int)
    parser.add_argument("--stress-source-bars", type=int)
    parser.add_argument("--whole-lots", action="store_true")
    parser.add_argument("--simulate-shorts", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        settings = load_settings()
        data_dir = args.data_dir or settings.data_dir
        as_of = pd.to_datetime(args.as_of, utc=True) if args.as_of else datetime.now(UTC)
        if pd.isna(as_of):
            raise ValueError("invalid cutoff")
        edges = {}
        for assumption in args.assume_edge_bps:
            name, separator, bps = assumption.partition("=")
            style = Style(name)
            if not separator or style in edges or not isfinite(float(bps)) or float(bps) < 0:
                raise ValueError("assumptions require unique STYLE=BPS with nonnegative finite bps")
            edges[style] = float(bps)
        if (args.instrument == "spot") != (args.max_leverage == 1):
            raise ValueError("provide an explicit max leverage above 1 for a margin or perp scenario")
        leverage = LeverageConfig(
            leverage_simulation_enabled=args.max_leverage > 1,
            max_simulated_leverage=args.max_leverage,
            simulate_shorts=args.simulate_shorts,
        )
        config = PortfolioConfig(profile=args.profile)
        overrides = SCENARIOS[args.scenario] | {"scenario": args.scenario}
        if args.risk_limit:
            limits = config.limits.model_dump()
            updates = _key_values(args.risk_limit)
            if not updates.keys() <= limits.keys():
                raise ValueError("unknown or immutable risk limit")
            overrides["research_limits"] = limits | {
                key: (int(value) if type(limits[key]) is int else float(value))
                for key, value in updates.items()
            }
        overrides["participation_by_timeframe"] = tuple(
            (key, float(value)) for key, value in _key_values(args.participation).items()
        )
        for name in (
            "kelly_fraction",
            "edge_prior_strength",
            "uncertainty_penalty",
            "correlation_shrinkage",
            "max_cost_to_reward",
            "stress_draws",
            "stress_source_bars",
        ):
            if getattr(args, name) is not None:
                overrides[name] = getattr(args, name)
        if args.min_order is not None:
            overrides["min_order_usd"] = args.min_order
        if args.whole_lots:
            overrides["fractional_assumed"] = False
        engine = RiskEngine(
            data_dir,
            config=PortfolioConfig.model_validate(config.model_dump() | overrides),
            mode=settings.mode,
            leverage=leverage,
        )
        report = build_plan(
            MarketStore(data_dir, read_only=True),
            load_watchlist(args.watchlist),
            engine,
            args.capital,
            as_of,
            edges,
            leverage=leverage,
            instrument=args.instrument,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(report, default=str, allow_nan=False))
        return
    print(f"{report['label']} | {report['data_label']} | {report['profile']} | {report['as_of']}")
    print(report["claim"])
    print("Assumptions " + json.dumps(report["assumptions"], allow_nan=False))
    print(report["spread"])
    print(f"{'Asset':<10} {'Bar':<4} {'Style':<16} {'Evidence':<12} {'Weight':>7}  Risk decision")
    for row in report["opportunities"]:
        risk = row["risk"]
        print(
            f"{row['symbol']:<10} {row['timeframe']:<4} {row['style']:<16} {row['evidence']:<12} "
            f"{row['weight']:>7.1%}  {risk['status']} ({', '.join(risk['reasons'])})"
        )
    print(f"CASH {report['cash_weight']:.1%} (USD {report['cash_usd_before_costs']:.2f} before costs)")
    print(f"Stress {report['portfolio_stress']['status']}")


if __name__ == "__main__":
    main()
