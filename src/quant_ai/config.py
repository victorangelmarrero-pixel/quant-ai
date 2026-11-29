"""Typed, immutable configuration with safe defaults.

Defaults: research mode, zero external AI budget, no leverage, execution off.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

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


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: TradingMode = TradingMode.RESEARCH
    data_dir: Path = Path("./data")
    ai: AIConfig = AIConfig()
    risk: RiskDefaults = RiskDefaults()


def load_settings(env: dict[str, str] | None = None) -> Settings:
    """Build settings from environment variables. Live-capable modes are refused here;
    they must go through quant_ai.modes.transition with explicit confirmation."""
    env = os.environ if env is None else env
    mode = TradingMode(env.get("QUANT_AI_MODE", "research"))
    if mode == TradingMode.ASSISTED_LIVE:
        raise ValueError("assisted_live cannot be set from the environment")
    return Settings(mode=mode, data_dir=Path(env.get("QUANT_AI_DATA_DIR", "./data")))
