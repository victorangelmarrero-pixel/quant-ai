"""Typed, immutable configuration with safe defaults.

Defaults: research mode, zero external AI budget, no leverage, execution off.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import MappingProxyType
from typing import Literal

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
        "6h": 3600,
        "1d": 21600,
    }
    # Default history to request on first download (kept small on purpose), in days.
    default_lookback_days: dict[str, int] = {
        "1m": 2,
        "5m": 5,
        "15m": 10,
        "1h": 30,
        "4h": 30,
        "6h": 30,
        "1d": 90,
    }
    alpaca_data_enabled: bool = False
    min_interval_s: dict[str, float] = {
        "yahoo": 1.0,
        "ccxt": 0.5,
        "coinbase": 0.2,
        "alpaca": 0.3,
    }  # per provider family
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


LeverageInstrument = Literal["spot", "margin", "perp", "leveraged_etf"]
UNVERIFIED_LEVERAGE = (
    "UNVERIFIED pending Phase 7 broker verification (Robinhood eligibility, Puerto Rico, "
    "minimum collateral, order sizes, API)"
)


class InstrumentRules(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    instrument_type: LeverageInstrument
    max_leverage: int = Field(1, ge=1, le=10, strict=True)
    initial_margin_rate: float = Field(1, gt=0, le=1)
    maintenance_margin_rate: float = Field(0, ge=0, lt=1)
    borrow_rate_annual: float = Field(0, ge=0)
    funding_interval_hours: int = Field(8, ge=1, strict=True)
    funding_bps: float = Field(0, gt=-10_000, lt=10_000)
    taker_fee_bps: float = Field(0, ge=0, lt=10_000)
    maker_fee_bps: float = Field(0, ge=0, lt=10_000)
    liquidation_fee_bps: float = Field(0, ge=0, lt=10_000)
    shorts_allowed: bool = False
    etf_expense_ratio: float = Field(0, ge=0, lt=1)
    etf_financing_drag_annual: float = Field(0, ge=0, lt=1)
    min_collateral_usd: float = Field(1, gt=0)
    min_order_usd: float = Field(1, gt=0)

    @model_validator(mode="after")
    def _coherent(self):
        if self.maintenance_margin_rate >= self.initial_margin_rate:
            raise ValueError("maintenance margin must be below initial margin")
        if self.instrument_type == "spot" and self.max_leverage != 1:
            raise ValueError("spot is limited to 1x")
        if self.instrument_type != "perp" and self.shorts_allowed:
            raise ValueError("shorts are available only in hypothetical perp rules")
        if self.instrument_type in {"margin", "perp"} and self.max_leverage * self.initial_margin_rate > 1:
            raise ValueError("maximum multiplier exceeds initial margin")
        return self


INSTRUMENT_RULES = MappingProxyType(
    {
        "spot": InstrumentRules(instrument_type="spot"),
        "margin": InstrumentRules(
            instrument_type="margin",
            max_leverage=2,
            initial_margin_rate=0.5,
            maintenance_margin_rate=0.30,
            borrow_rate_annual=0.12,
            liquidation_fee_bps=25,
            min_collateral_usd=5,
        ),
        "perp": InstrumentRules(
            instrument_type="perp",
            max_leverage=10,
            initial_margin_rate=0.10,
            maintenance_margin_rate=0.045,
            funding_bps=1,
            taker_fee_bps=10,
            maker_fee_bps=5,
            liquidation_fee_bps=50,
            shorts_allowed=True,
            min_collateral_usd=5,
            min_order_usd=5,
        ),
        "leveraged_etf": InstrumentRules(
            instrument_type="leveraged_etf",
            max_leverage=3,
            etf_expense_ratio=0.01,
            etf_financing_drag_annual=0.06,
        ),
    }
)


class LeverageProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    max_leverage: int = Field(ge=1, le=10, strict=True)
    max_ruin: float = Field(ge=0, le=1)
    max_drawdown: float = Field(gt=0, le=1)
    allocation_pct: float = Field(gt=0, le=100)
    reserve_pct: float = Field(ge=0, lt=100)


class LeverageConfig(BaseModel):
    """Research controls. Constructing settings cannot enable live leverage."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    leverage_simulation_enabled: bool = False
    max_simulated_leverage: int = Field(1, ge=1, le=10, strict=True)
    live_leverage_allowed: Literal[False] = False
    simulate_shorts: bool = False
    stop_to_liquidation_buffer: float = Field(0.5, gt=0, le=1)
    ruin_floor: float = Field(0.10, gt=0, lt=1)
    ruin_horizon_bars: int = Field(120, ge=2, strict=True)
    bootstrap_block_bars: int = Field(8, ge=1, strict=True)
    bootstrap_samples: int = Field(199, ge=1, strict=True)
    conservative: LeverageProfile = LeverageProfile(
        max_leverage=2,
        max_ruin=0.01,
        max_drawdown=0.15,
        allocation_pct=25,
        reserve_pct=20,
    )
    balanced: LeverageProfile = LeverageProfile(
        max_leverage=4,
        max_ruin=0.05,
        max_drawdown=0.30,
        allocation_pct=50,
        reserve_pct=10,
    )
    aggressive: LeverageProfile = LeverageProfile(
        max_leverage=10,
        max_ruin=0.20,
        max_drawdown=0.60,
        allocation_pct=100,
        reserve_pct=0,
    )

    @model_validator(mode="after")
    def _research_only(self):
        if not self.leverage_simulation_enabled and (
            self.max_simulated_leverage != 1 or self.simulate_shorts
        ):
            raise ValueError("enable leverage simulation explicitly")
        if self.bootstrap_block_bars > self.ruin_horizon_bars:
            raise ValueError("bootstrap block must fit the ruin horizon")
        profiles = (self.conservative, self.balanced, self.aggressive)
        for a, b in zip(profiles, profiles[1:], strict=False):
            if (
                a.max_leverage > b.max_leverage
                or a.max_ruin > b.max_ruin
                or a.max_drawdown > b.max_drawdown
                or a.allocation_pct > b.allocation_pct
                or a.reserve_pct < b.reserve_pct
            ):
                raise ValueError("leverage profiles must be nested")
        return self


class RiskProfile(BaseModel):
    """Research constraint set. Fractions are relative to current equity."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    trade_risk: float = Field(gt=0, le=0.10)
    daily_loss: float = Field(gt=0, le=1)
    drawdown: float = Field(gt=0, le=1)
    total_loss: float = Field(gt=0, le=1)
    max_leverage: int = Field(ge=1, le=10, strict=True)
    allocation: float = Field(gt=0, le=1)
    reserve: float = Field(ge=0, lt=1)
    asset_exposure: float = Field(gt=0, le=10)
    cluster_exposure: float = Field(gt=0, le=10)
    gross_exposure: float = Field(gt=0, le=10)
    net_exposure: float = Field(gt=0, le=10)
    max_positions: int = Field(ge=1, strict=True)
    max_daily_trades: int = Field(ge=1, strict=True)


class PortfolioConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    profile: Literal["conservative", "balanced", "aggressive"] = "aggressive"
    conservative: RiskProfile = RiskProfile(
        trade_risk=0.01,
        daily_loss=0.03,
        drawdown=0.15,
        total_loss=0.20,
        max_leverage=2,
        allocation=0.25,
        reserve=0.20,
        asset_exposure=0.50,
        cluster_exposure=0.65,
        gross_exposure=1.6,
        net_exposure=1.2,
        max_positions=4,
        max_daily_trades=3,
    )
    balanced: RiskProfile = RiskProfile(
        trade_risk=0.025,
        daily_loss=0.075,
        drawdown=0.30,
        total_loss=0.40,
        max_leverage=4,
        allocation=0.5,
        reserve=0.1,
        asset_exposure=2,
        cluster_exposure=2.5,
        gross_exposure=3.6,
        net_exposure=3,
        max_positions=6,
        max_daily_trades=6,
    )
    aggressive: RiskProfile = RiskProfile(
        trade_risk=0.10,
        daily_loss=0.20,
        drawdown=0.50,
        total_loss=0.75,
        max_leverage=10,
        allocation=1,
        reserve=0,
        asset_exposure=10,
        cluster_exposure=10,
        gross_exposure=10,
        net_exposure=10,
        max_positions=10,
        max_daily_trades=12,
    )
    scenario: Literal["baseline", "exploratory"] = "baseline"
    research_limits: RiskProfile | None = None
    edge_prior_strength: float = Field(30, gt=0)
    kelly_fraction: float = Field(0.25, gt=0, le=1)
    uncertainty_penalty: float = Field(1, ge=0)
    correlation_shrinkage: float = Field(10, ge=0)
    participation_by_timeframe: tuple[tuple[str, float], ...] = ()
    max_cost_to_reward: float = Field(0.25, gt=0, le=1)
    stress_draws: int = Field(99, ge=1, strict=True)
    stress_source_bars: int = Field(10_000, ge=120, strict=True)
    correlation_threshold: float = Field(0.7, gt=0, le=1)
    correlation_window: int = Field(60, ge=20, strict=True)
    fractional_assumed: bool = True
    min_order_usd: float = Field(1, gt=0)

    @model_validator(mode="after")
    def _nested(self):
        codes = {"1m", "5m", "15m", "1h", "4h", "6h", "1d"}
        caps = dict(self.participation_by_timeframe)
        if (
            len(caps) != len(self.participation_by_timeframe)
            or not caps.keys() <= codes
            or any(not 0 < cap <= 1 for cap in caps.values())
        ):
            raise ValueError("participation overrides require unique timeframes and caps in (0, 1]")
        for smaller, larger in ((self.conservative, self.balanced), (self.balanced, self.aggressive)):
            for name in RiskProfile.model_fields:
                a, b = getattr(smaller, name), getattr(larger, name)
                if a < b if name == "reserve" else a > b:
                    raise ValueError("risk profiles must be nested")
        return self

    @property
    def limits(self) -> RiskProfile:
        return self.research_limits or getattr(self, self.profile)


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: TradingMode = TradingMode.RESEARCH
    data_dir: Path = Path("./data")
    ai: AIConfig = AIConfig()
    risk: RiskDefaults = RiskDefaults()
    data: DataConfig = DataConfig()
    capital: CapitalConfig = CapitalConfig()
    leverage: LeverageConfig = LeverageConfig()
    portfolio: PortfolioConfig = PortfolioConfig()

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
    return Settings(
        mode=mode,
        data_dir=Path(env.get("QUANT_AI_DATA_DIR", "./data")),
        data=DataConfig(alpaca_data_enabled=env.get("QUANT_AI_ALPACA_DATA_ENABLED") == "1"),
    )
