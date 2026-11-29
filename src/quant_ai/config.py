"""Typed, immutable configuration with safe defaults.

Defaults: research mode, zero external AI budget, no leverage, execution off.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from quant_ai.modes import TradingMode


class AIConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    operating_mode: str = "eco"  # eco | hybrid | deep_research
    external_budget_usd: float = Field(default=0.0, ge=0.0)
    auto_external_calls: bool = False


class RiskDefaults(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    leverage_enabled: bool = False
    execution_enabled: bool = False
    max_risk_per_trade_pct: float = Field(default=1.0, gt=0, le=5.0)
    max_daily_loss_pct: float = Field(default=3.0, gt=0, le=10.0)


class DataConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # Minimum seconds between successful refreshes of a series (cache TTL), per timeframe.
    refresh_seconds: dict[str, int] = {
        "1m": 60,
        "5m": 300,
        "15m": 900,
        "1h": 1800,
        "4h": 3600,
        "1d": 21600,
    }
    # Default history to request on first download (kept small on purpose), in days.
    default_lookback_days: dict[str, int] = {
        "1m": 2,
        "5m": 5,
        "15m": 10,
        "1h": 30,
        "4h": 30,
        "1d": 90,
    }
    min_interval_s: dict[str, float] = {"yahoo": 1.0, "ccxt": 0.5}  # per provider family
    max_attempts: int = Field(default=3, ge=1, le=6)
    backoff_seconds: float = Field(default=1.0, ge=0)
    overlap_bars: int = Field(default=2, ge=1)  # re-fetched bars, to detect restatements
    stale_tolerance_bars: int = Field(default=2, ge=0)
    restatement_tolerance: float = Field(default=1e-4, gt=0)


class CapitalConfig(BaseModel):
    """Small-account defaults. Fractional trading is an ASSUMPTION pending Phase 7 broker verification."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    starting_capital_usd: float = Field(100, gt=0)
    position_sizes_usd: tuple[float, ...] = (5, 10, 15, 20, 25, 50)
    account_sizes_usd: tuple[float, ...] = (25, 50, 100, 250, 500, 1000)
    min_cash_reserve_pct: float = Field(20, ge=0, le=100)
    max_position_pct_of_equity: float = Field(25, gt=0, le=100)
    max_open_positions: int = Field(4, ge=1)
    max_trades_per_day: int = Field(3, ge=1)
    drawdown_halt_pct: float = Field(30, gt=0, le=100)
    leverage_enabled: bool = False
    allow_shorts: bool = False
    fractional_assumed: bool = True
    min_order_usd: float = Field(1.0, gt=0)  # ASSUMPTION
    crypto_min_notional_usd: float = Field(1.0, gt=0)  # ASSUMPTION

    @model_validator(mode="after")
    def _validate_capital(self):
        if self.leverage_enabled or self.allow_shorts:
            raise ValueError("leverage and short selling are unavailable")
        for grid in (self.position_sizes_usd, self.account_sizes_usd):
            if not grid or min(grid) <= 0 or len(set(grid)) != len(grid):
                raise ValueError("capital grids require unique positive amounts")
        return self


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: TradingMode = TradingMode.RESEARCH
    data_dir: Path = Path("./data")
    ai: AIConfig = AIConfig()
    risk: RiskDefaults = RiskDefaults()
    data: DataConfig = DataConfig()
    capital: CapitalConfig = CapitalConfig()

    @model_validator(mode="after")
    def _execution_unavailable(self):
        if self.mode is TradingMode.ASSISTED_LIVE or self.risk.execution_enabled:
            raise ValueError("live mode and execution are unavailable in this codebase")
        return self


def load_settings(env: dict[str, str] | None = None) -> Settings:
    """Build settings from environment variables for the supported non-executing modes."""
    env = os.environ if env is None else env
    mode = TradingMode(env.get("QUANT_AI_MODE", "research"))
    if mode == TradingMode.ASSISTED_LIVE:
        raise ValueError("assisted_live cannot be set from the environment")
    return Settings(mode=mode, data_dir=Path(env.get("QUANT_AI_DATA_DIR", "./data")))
