"""Instrument contracts and round-trip cost models. Prices inside the lab are integer ticks."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

import numpy as np


@dataclass(frozen=True)
class Costs:
    """Round-trip cost of one trade, in dollars.

    Either `flat` per contract (historical reproduction) or itemised, never both, so nothing is counted twice:
    commission + spread + slippage, each given per round trip. `rate` is a floor as a fraction of traded value.
    """

    flat: float | None = None
    commission: float = 0.0  # dollars per contract or share
    spread_ticks: float = 0.0
    slippage_ticks: float = 0.0
    rate: float = 0.0

    def __post_init__(self):
        parts = (self.commission, self.spread_ticks, self.slippage_ticks, self.rate)
        if min(parts) < 0 or (self.flat is not None and (self.flat < 0 or any(parts))):
            raise ValueError("costs must be non-negative, and flat cannot be combined with itemised costs")

    def scaled(self, factor: float) -> Costs:
        return Costs(
            None if self.flat is None else self.flat * factor,
            self.commission * factor,
            self.spread_ticks * factor,
            self.slippage_ticks * factor,
            self.rate * factor,
        )


@dataclass(frozen=True)
class Instrument:
    symbol: str
    tick: float
    multiplier: float  # dollars per point per contract (1 for shares)
    costs: Costs
    contracts: float | None = 1.0
    stake: float | None = None  # fixed dollars per trade; replaces `contracts` when set
    note: str = ""

    def __post_init__(self):
        if self.tick <= 0 or self.multiplier <= 0 or (self.contracts is None) == (self.stake is None):
            raise ValueError("set a positive tick and multiplier, and exactly one of contracts or stake")

    def quantity(self, entry_ticks):
        if self.stake is None:
            return np.full(np.shape(entry_ticks), float(self.contracts))
        return self.stake / (np.maximum(entry_ticks, 1) * self.tick * self.multiplier)

    def cost(self, entry_ticks):
        """Dollars for the whole position, entry and exit together."""
        entry_ticks = np.asarray(entry_ticks, float)
        c, quantity = self.costs, self.quantity(entry_ticks)
        if c.flat is not None:
            return quantity * c.flat
        unit = c.commission + (c.spread_ticks + c.slippage_ticks) * self.tick * self.multiplier
        return quantity * np.maximum(unit, c.rate * entry_ticks * self.tick * self.multiplier)

    def with_costs(self, costs: Costs) -> Instrument:
        return replace(self, costs=costs)

    def to_dict(self) -> dict:
        return asdict(self)


def instrument_from_dict(d: dict) -> Instrument:
    return Instrument(**{**d, "costs": Costs(**d["costs"])})


INSTRUMENTS = {
    "NQ": Instrument(
        "NQ", 0.25, 20.0, Costs(flat=14.50), note="Costo total del video, supuesto configurable"
    ),
    "MNQ": Instrument(
        "MNQ", 0.25, 2.0, Costs(flat=2.22), note="Costo total del video, supuesto configurable"
    ),
    # Same assumption as the project's earlier QQQ studies: max(0.02%, 1 cent spread + 1 cent slippage per share).
    "QQQ": Instrument(
        "QQQ",
        0.01,
        1.0,
        Costs(spread_ticks=1, slippage_ticks=1, rate=0.0002),
        contracts=None,
        stake=1500.0,
        note="Fondo que sigue al Nasdaq-100. No es el futuro NQ",
    ),
}
