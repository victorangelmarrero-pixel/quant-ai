"""Detectors that need data we do not collect yet. They exist so the interface is extensible,
but they never emit events and are reported as unavailable. Nothing here claims detection."""

from __future__ import annotations

from quant_ai.anomaly.base import AnomalyEvent, CrossSeriesDetector, SeriesContext


class UnavailableDetector(CrossSeriesDetector):
    def __init__(self, name: str, required: set[str], description: str):
        self.name, self.required_data, self.description = name, frozenset(required), description

    def missing(self, available: frozenset[str]) -> frozenset[str]:
        return self.required_data - available

    def detect(self, universe: dict[str, SeriesContext]) -> list[AnomalyEvent]:
        return []  # never fabricate: no data, no events


UNAVAILABLE_DETECTORS = [
    UnavailableDetector(
        "cross_exchange_arbitrage",
        {"multi_venue_quotes", "fees"},
        "price gaps across venues net of fees and transfer constraints",
    ),
    UnavailableDetector(
        "etf_dislocation", {"etf_nav", "constituent_quotes"}, "ETF price vs NAV / basket value"
    ),
    UnavailableDetector(
        "funding_rate_anomaly", {"funding_rates", "perp_prices"}, "perpetual funding / futures basis outliers"
    ),
    UnavailableDetector(
        "order_book_imbalance", {"order_book_snapshots"}, "bid/ask depth imbalance and spread anomalies"
    ),
    UnavailableDetector(
        "lead_lag",
        {"synchronized_multi_asset_ticks"},
        "statistically stable lead-lag between related markets",
    ),
]
