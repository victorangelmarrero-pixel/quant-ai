"""Compare capital and position sizes on one research path."""

from collections import Counter

from quant_ai.backtest import NO_CLAIM, SURVIVORSHIP, SYNTHETIC
from quant_ai.backtest.engine import MarketSeries, run_backtest
from quant_ai.backtest.metrics import summarize
from quant_ai.config import CapitalConfig


def pareto_efficient(rows: list[dict]) -> list[bool]:
    """Maximize net return and minimize drawdown and committed capital."""
    vectors = [(-row["net_return"], row["max_drawdown"], row["average_capital_committed"]) for row in rows]
    eligible = [row.get("feasibility") in {None, "filled", "cash"} for row in rows]
    return [
        feasible
        and not any(
            other != vector and all(x <= y for x, y in zip(other, vector, strict=True))
            for other, other_feasible in zip(vectors, eligible, strict=True)
            if other_feasible
        )
        for vector, feasible in zip(vectors, eligible, strict=True)
    ]


def small_account_study(
    series: list[MarketSeries],
    strategy,
    *,
    capital: CapitalConfig | None = None,
    position_usd: float | None = None,
    as_of=None,
    label=SYNTHETIC,
    ruin_threshold=0.50,
    **options,
) -> dict:
    capital = capital or CapitalConfig()
    if not 0 < ruin_threshold < 1:
        raise ValueError("ruin_threshold must be a fraction of starting equity between zero and one")
    if as_of is not None and as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    markets = series
    rows, span = [], {}
    for amount in capital.account_sizes_usd:
        settings = capital.model_copy(update={"starting_capital_usd": amount})
        rows.append(
            {
                "account_usd": amount,
                "position_usd": None,
                "baseline": "cash/no trade",
                "feasibility": "cash",
                "net_profit_usd": 0.0,
                "net_return": 0.0,
                "max_drawdown": 0.0,
                "trades_taken": 0,
                "trades_closed": 0,
                "trades_rejected": 0,
                "rejections": {},
                "cost_drag": 0.0,
                "cost_drag_usd": 0.0,
                "average_capital_committed": 0.0,
                "capital_efficiency": None,
                "idle_cash_pct": 100.0,
                "halted": False,
                "ruin": False,
                "accessibility": [],
            }
        )
        for size in (position_usd,) if position_usd is not None else capital.position_sizes_usd:
            result = run_backtest(
                markets, strategy, capital=settings, position_usd=size, label=label, as_of=as_of, **options
            )
            span = result.span
            metrics = summarize(result)
            committed = metrics["average_capital_committed"]
            access = []
            for market in markets:
                symbol = market.symbol
                buys = [fill for fill in result.fills if fill.symbol == symbol and fill.side == "buy"]
                rejected = Counter(
                    audit.reason
                    for audit in result.audit
                    if audit.symbol == symbol and audit.action == "reject"
                )
                tested_at_size = any(fill.raw_price * fill.shares >= size - 1e-10 for fill in buys)
                reduced = any(fill.reason == "participation_reduced" for fill in buys)
                access.append(
                    {
                        "symbol": symbol,
                        "strategy": strategy.name,
                        "long_only": True,
                        "unleveraged": True,
                        "fractional_assumed": settings.fractional_assumed,
                        "filled_at_intended_notional": tested_at_size,
                        "liquidity_reduced": reduced,
                        "small_account_accessible": (
                            tested_at_size
                            and not reduced
                            and not any(
                                rejected[reason] for reason in ("participation", "short_not_supported")
                            )
                        ),
                        "rejections": dict(rejected),
                    }
                )
            buys = sum(fill.side == "buy" for fill in result.fills)
            rows.append(
                {
                    "account_usd": amount,
                    "position_usd": size,
                    "baseline": None,
                    "net_profit_usd": metrics["net_profit_usd"],
                    "net_return": metrics["net_return"],
                    "max_drawdown": metrics["max_drawdown"],
                    "trades_taken": buys,
                    "feasibility": "filled" if buys else "infeasible" if result.rejections else "untested",
                    "trades_closed": metrics["trade_count"],
                    "trades_rejected": sum(result.rejections.values()),
                    "rejections": dict(result.rejections),
                    "cost_drag": metrics["cost_drag"],
                    "cost_drag_usd": metrics["cost_drag_usd"],
                    "average_capital_committed": committed,
                    "capital_efficiency": metrics["net_profit_usd"] / committed if committed else None,
                    "idle_cash_pct": metrics["idle_cash_pct"],
                    "halted": result.halted,
                    "ruin": any(row.equity <= amount * ruin_threshold for row in result.risk_marks),
                    "insufficient_sample": metrics["insufficient_sample"],
                    "accessibility": access,
                }
            )
    for row, efficient in zip(rows, pareto_efficient(rows), strict=True):
        row["pareto_efficient"] = efficient
    return {
        "label": label,
        "survivorship_bias": SURVIVORSHIP,
        "claim": NO_CLAIM,
        "data": span,
        "fractional_note": "ASSUMPTION pending Phase 7 broker verification",
        "ruin_equity_fraction": ruin_threshold,
        "capital_efficiency_definition": "net profit per average committed dollar over matched windows",
        "rows": rows,
    }
