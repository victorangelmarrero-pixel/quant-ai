"""Scanner configuration. Every number here is an adjustable assumption, not a tuned result."""

from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from quant_ai.anomaly.base import DetectorParams
from quant_ai.data.models import Timeframe
from quant_ai.strategies import MeanReversionParams, MomentumParams, TrendParams


class ScoringWeights(BaseModel):
    """Relative weights of the heuristic ranking components (normalised internally)."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    magnitude: float = Field(0.25, ge=0)
    trend_alignment: float = Field(0.15, ge=0)
    momentum: float = Field(0.10, ge=0)
    volume: float = Field(0.15, ge=0)
    volatility: float = Field(0.05, ge=0)
    data_quality: float = Field(0.10, ge=0)
    freshness: float = Field(0.10, ge=0)
    costs: float = Field(0.05, ge=0)
    conflicts: float = Field(0.05, ge=0)

    @model_validator(mode="after")
    def _positive_total(self):
        if sum(self.model_dump().values()) <= 0:
            raise ValueError("weights must sum to a positive number")
        return self


class ScannerConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    timeframes: list[Timeframe] = [Timeframe.M5, Timeframe.H1, Timeframe.D1]
    window_bars: dict[str, int] = {
        "1m": 2000,
        "5m": 2400,
        "15m": 1500,
        "1h": 800,
        "4h": 600,
        "6h": 600,
        "1d": 800,
    }
    min_rows: int = Field(150, ge=30)  # fewer completed bars => series is INSUFFICIENT DATA
    expiry_bars: int = Field(12, ge=1)  # a signal stays active this many bars after it is known
    cooldown_bars: int = Field(12, ge=0)  # same-key repeats inside this span are suppressed
    interval_seconds: int = Field(300, ge=30)  # reserved for the future monitor (not used yet)
    pairs: list[tuple[str, str]] = [
        ("SPY", "QQQ"),
        ("NVDA", "QQQ"),
        ("AAPL", "QQQ"),
        ("BTC/USD", "ETH/USD"),
    ]
    benchmarks: dict[str, str] = {
        "QQQ": "SPY",
        "NVDA": "SPY",
        "AAPL": "SPY",
        "ETH/USD": "BTC/USD",
    }
    # ASSUMED round-trip cost (spread + fees) in basis points. Not measured: no quote data yet.
    cost_bps_round_trip: dict[str, float] = {"equity": 5.0, "etf": 3.0, "crypto": 60.0}
    min_score: float = Field(35.0, ge=0, le=100)
    max_conflicts: int = Field(3, ge=1)
    weights: ScoringWeights = ScoringWeights()
    detectors: DetectorParams = DetectorParams()
    trend: TrendParams = TrendParams()
    mean_reversion: MeanReversionParams = MeanReversionParams()
    momentum: MomentumParams = MomentumParams()

    def fingerprint(self) -> str:
        """Hash of everything that affects per-series results (cache invalidation key)."""
        d = self.model_dump(mode="json", exclude={"weights", "min_score", "max_conflicts"})
        return hashlib.sha256(repr(sorted(d.items())).encode()).hexdigest()[:12]


def load_scanner_config(path: Path | str | None = None) -> ScannerConfig:
    if path is None or not Path(path).exists():
        return ScannerConfig()
    with open(path, "rb") as fh:
        return ScannerConfig.model_validate(tomllib.load(fh))
