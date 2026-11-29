"""Versioned hypothetical carry model for market simulation and risk sizing."""

from datetime import timedelta
from math import ceil

from quant_ai.data.calendar import bar_end, expected_bar_starts

CARRY_MODEL = "elapsed-borrow-utc-funding-v1"
YEAR_SECONDS = 365 * 86400


def borrow_charge(debt, rules, elapsed_seconds):
    return debt * rules.borrow_rate_annual * elapsed_seconds / YEAR_SECONDS


def funding_charge(notional, rules, side):
    return side * notional * rules.funding_bps / 10_000


def planned_carry_fraction(rules, leverage, side, asset, timeframe, start, holding_bars):
    """Plan against elapsed borrowing and an adverse fixed funding scenario."""
    if rules.instrument_type == "margin":
        step = timedelta(seconds=timeframe.seconds)
        if asset.is_us_session:
            horizon = start + max(timedelta(days=7), step * holding_bars * 3)
            clock = expected_bar_starts(asset, timeframe, start, horizon)
            while len(clock) < holding_bars:
                horizon += horizon - start
                clock = expected_bar_starts(asset, timeframe, start, horizon)
            end = bar_end(asset, timeframe, clock[holding_bars - 1])
        else:
            end = start + step * holding_bars
        return borrow_charge(1 - 1 / leverage, rules, (end - start).total_seconds())
    if rules.instrument_type == "perp":
        interval = rules.funding_interval_hours * 3600
        count = ceil(timeframe.seconds * holding_bars / interval)
        return count * max(0, funding_charge(1, rules, side))
    return 0.0
