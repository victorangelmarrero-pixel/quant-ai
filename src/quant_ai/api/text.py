"""Plain-language translations of engine reason codes. Original codes are always preserved."""

REASONS = {
    "unvalidated_edge": "No strategy has proven a positive edge after costs, so no trade is allowed.",
    "unallocated_capital": "The allocator had no capital left to give this idea after higher-ranked ones.",
    "abnormal_spread_proxy": "The estimated trading spread looked abnormally wide, so costs could swallow the edge.",
    "spread_proxy_unavailable": "Not enough price history to estimate trading costs reliably.",
    "short_not_supported": "Short selling is not assumed to be available for a small retail account.",
    "gap_invalidated": "A price gap jumped past the planned stop or target, invalidating the setup.",
    "invalid_bracket": "The stop or target levels were not valid for the entry price.",
    "insufficient_sample": "Too few completed trades to trust the statistics.",
    "min_order": "The order was smaller than the minimum tradable size.",
    "cost_exceeds_edge": "Expected trading costs were larger than the expected profit.",
    "stale_data": "Market data was too old to act on safely.",
    "kill_switch": "The kill switch is engaged, so all new risk is blocked.",
    "daily_loss_limit": "The daily loss limit was reached, so trading stopped for the day.",
    "drawdown_halt": "The account drawdown limit was reached, so trading halted.",
    "risk_journal_unavailable": "The risk log could not be written, so the engine failed closed.",
    "instrument_unavailable": "The instrument or product is not available under the assumed account rules.",
    "insufficient_cash": "Not enough cash for this order.",
    "position_already_open": "A position in this asset is already open.",
    "below_min_order": "The order is below the $1 minimum.",
    "leverage_not_enabled_in_paper_v1": "Leverage is switched off in paper trading version 1.",
    "data_stale": "The latest price is stale, so orders are blocked.",
    "data_unavailable": "No usable price is available, so orders are blocked.",
    "invalid_price": "The reference price is not valid.",
    "stop_must_be_below_entry": "A long position's stop-loss must sit below the entry price.",
    "target_must_be_above_entry": "A long position's take-profit must sit above the entry price.",
    "invalid_side": "The order side is not valid.",
    "stale_or_incomplete_data": "The latest market data was old or had gaps, so the engine would not act on it.",
    "opposite_higher_timeframe": "The longer-term trend points the opposite way, so this setup was skipped.",
    "edge_consumed_by_costs": "Expected trading costs would eat the whole expected profit.",
    "no_positive_shrunk_edge": "After allowing for uncertainty, the expected edge is not positive.",
    "uncertainty_consumes_edge": "The uncertainty in the estimate is larger than the expected edge.",
    "nonpositive_validated_net_edge": "The validated edge after costs is zero or negative.",
    "validated_edge_evidence_required": "A trade needs validated evidence of a positive edge, which does not exist yet.",
    "insufficient_liquidity": "The asset does not trade enough volume for this order size.",
    "quality_gate_failed": "The price data failed its quality checks.",
    "duplicate_order": "The same order was already submitted for this bar.",
    "max_open_positions": "The profile's limit on open positions was reached.",
    "max_trades_per_day": "The profile's daily trade limit was reached.",
    "position_or_trade_limit": "A position-size or trade-count limit was reached.",
    "total_loss_limit": "The total loss limit was reached, so new trades are blocked.",
    "kill_switch_engaged": "The kill switch is engaged, so all new risk is blocked.",
    "shorts_disabled": "Short selling is switched off.",
    "shorts_not_supported_for_instrument_model": "Short selling is not supported for this kind of instrument.",
    "leverage_simulation_off": "Leverage research is switched off, so only 1x positions are allowed.",
    "instrument_not_eligible_for_asset_class": "This instrument type is not allowed for this asset under the assumed rules.",
    "exposure_cap": "The portfolio exposure limit would be exceeded.",
    "cluster_exposure": "Too much money would be tied to assets that move together.",
    "asset_exposure": "Too much money would be tied to a single asset.",
    "cost_or_stop_budget": "Costs or the stop distance exceeded the risk budget for this trade.",
    "invalid_atr_stop": "A sensible volatility-based stop could not be computed.",
    "missing_series": "Required price history was missing.",
    "risk_check_error": "The risk check hit an internal error, so it failed closed.",
    "risk_journal_integrity": "The risk log failed its integrity check, so the engine failed closed.",
    "risk_journal_reconciliation_required": "The risk log needs reconciliation before approving anything.",
    "nonfinite_calculation": "A calculation produced an invalid number, so the engine failed closed.",
    "invalid_input_or_state": "The request or account state was invalid, so the engine failed closed.",
    "min_order_usd": "The order was below the minimum order size.",
    "conflicting_evidence": "Evidence for and against the trade conflicted.",
    "ambiguous_edge_evidence": "The edge evidence was ambiguous.",
}


def explain(code: str) -> str:
    c = (code or "").strip()
    if c in REASONS:
        return REASONS[c]
    if c.startswith("kill_switch_"):
        return REASONS["kill_switch"]
    return c.replace("_", " ").capitalize() if c else ""


def explain_all(codes: str | list[str] | None) -> list[dict]:
    if not codes:
        return []
    items = [x.strip() for x in codes.split(",")] if isinstance(codes, str) else list(codes)
    return [{"code": c, "text": explain(c)} for c in items if c]
