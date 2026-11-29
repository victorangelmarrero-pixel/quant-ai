"""Provenance of offline risk restrictions. No broker facts have been verified."""

from quant_ai.backtest.carry import CARRY_MODEL
from quant_ai.config import INSTRUMENT_RULES

BROKER_ASSUMPTION = "BROKER-ASSUMPTION (UNVERIFIED)"
RESEARCH_CHOICE = "RESEARCH-CHOICE"
SAFETY_INVARIANT = "SAFETY-INVARIANT"

INVENTORY = (
    (SAFETY_INVARIANT, "execution disabled, live leverage disabled, research/paper decisions only"),
    (SAFETY_INVARIANT, "fail closed on malformed, stale, incomplete, illiquid or abnormal-spread input"),
    (SAFETY_INVARIANT, "persistent loss switch, reservations, duplicate and chronology protection"),
    (SAFETY_INVARIANT, "cash and fees funded, directional brackets and pre-liquidation stop protection"),
    (
        SAFETY_INVARIANT,
        "adverse-first fills, positive net economics, cash valid, no forced entries",
    ),
    (SAFETY_INVARIANT, "causal per-candidate evidence and no unsupported profitability claims"),
    (RESEARCH_CHOICE, "freshness, dollar volume, participation, spread baseline window, counts and cutoffs"),
    (RESEARCH_CHOICE, "risk limits, NY day, filled entry counting, reserve, leverage and exposure caps"),
    (RESEARCH_CHOICE, "capital, size grid, frequency, position count and drawdown for baseline replay"),
    (BROKER_ASSUMPTION, "fractional units, lot size, minimum notional and collateral"),
    (BROKER_ASSUMPTION, "commission, slippage, spread, fees, asset coverage, margin and synthetic ETF terms"),
    (BROKER_ASSUMPTION, "borrow, funding, maintenance margin and liquidation cost"),
    (RESEARCH_CHOICE, "spot 1x, simulation opt-in, supported research instruments and short scenarios"),
    (
        RESEARCH_CHOICE,
        "liquidation buffer, signal history, sample size, prior, Kelly and uncertainty",
    ),
    (RESEARCH_CHOICE, "ATR stop, holding horizon, conflicts, scanner warmup and eligibility filters"),
    (
        RESEARCH_CHOICE,
        "cost-to-reward fraction, one sleeve per asset, correlation window, overlap, shrinkage",
    ),
    (
        RESEARCH_CHOICE,
        "duplicate window, exit policies, train/test windows, purge, bootstrap horizon, draws",
    ),
)

SCENARIOS = {
    "baseline": {},
    "exploratory": {"min_order_usd": 1.0, "edge_prior_strength": 15.0, "uncertainty_penalty": 0.75},
}


def report_assumptions(config, costs, leverage):
    return {
        "version": "phase5-assumptions-v1",
        "provenance": "Phase 5 independent audit restriction inventory and local research configuration",
        "broker_facts": [],
        "inventory": [{"classification": kind, "restriction": text} for kind, text in INVENTORY],
        "scenario": config.scenario,
        "effective_limits": config.limits.model_dump(),
        "portfolio": config.model_dump(exclude={"conservative", "balanced", "aggressive"}),
        "costs": costs.model_dump(),
        "leverage": leverage.model_dump(),
        "instrument_rules": {name: rules.model_dump() for name, rules in INSTRUMENT_RULES.items()},
        "carry_model": CARRY_MODEL,
        "day_clock": "America/New_York",
    }
