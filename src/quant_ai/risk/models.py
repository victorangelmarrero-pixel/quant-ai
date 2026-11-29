"""Immutable inputs for offline risk decisions."""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from quant_ai.anomaly.base import QualityGate
from quant_ai.data.models import AssetClass, Timeframe


class EvidenceStatus(StrEnum):
    UNVALIDATED = "UNVALIDATED"
    VALIDATED = "VALIDATED"


class Style(StrEnum):
    DAY = "day_trading"
    SWING = "swing"
    MOMENTUM = "momentum"
    REVERSION = "mean_reversion"
    ANOMALY = "anomaly"


class RiskInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class EdgeEvidence(RiskInput):
    train_end: AwareDatetime
    strategy_id: str = Field(min_length=1)
    cost_id: str = Field(min_length=1)
    net_per_trade: float
    uncertainty: float = Field(ge=0)
    n: int = Field(ge=1, strict=True)
    source: str = Field(min_length=1)
    symbol: str = Field(min_length=1)
    timeframe: Timeframe


class OrderProposal(RiskInput):
    symbol: str = Field(min_length=1)
    asset_class: AssetClass
    timeframe: Timeframe
    strategy_id: str = Field(min_length=1)
    style: Style
    side: Literal[1, -1]
    collateral_usd: float = Field(ge=0)
    leverage: int = Field(ge=1, le=10, strict=True)
    instrument: Literal["spot", "margin", "perp", "leveraged_etf"] = "spot"
    entry_ref: float = Field(gt=0)
    stop: float = Field(gt=0)
    target: float = Field(gt=0)
    data_as_of: AwareDatetime  # start of the completed signal bar
    spread_proxy_bps: float | None = Field(ge=0)
    spread_baseline_bps: float | None = Field(ge=0)
    spread_mad_bps: float | None = Field(default=0, ge=0)
    dollar_volume: float = Field(ge=0)  # last completed bar before the proposed execution
    quality_gate: QualityGate
    sample_size: int = Field(ge=0, strict=True)  # available completed signal bars
    conflicts: int = Field(ge=0, strict=True)
    higher_timeframe_trend: Literal[-1, 0, 1] = 0
    evidence_status: EvidenceStatus = EvidenceStatus.UNVALIDATED
    edge_evidence: EdgeEvidence | None = None
    evidence_trades: int = Field(default=0, ge=0, strict=True)
    assumed_edge_bps: float = Field(default=0, ge=0)
    idempotency_key: str = Field(min_length=1)
    cluster: str = Field(min_length=1)
    holding_bars: int = Field(default=24, ge=1, strict=True)
    share_unit: float = Field(default=1, gt=0)


class PositionExposure(RiskInput):
    symbol: str = Field(min_length=1)
    cluster: str = Field(min_length=1)
    side: Literal[1, -1]
    notional: float = Field(gt=0)
    collateral: float = Field(gt=0)
    marked_value: float


class PortfolioState(RiskInput):
    account_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    version: int = Field(ge=0, strict=True)
    as_of: AwareDatetime
    equity: float = Field(ge=0)
    cash: float = Field(ge=0)
    positions: tuple[PositionExposure, ...] = ()
    realised_pnl_today: float = 0
    unrealised_pnl_today: float = 0
    peak_equity: float = Field(gt=0)
    starting_equity: float = Field(gt=0)
    day_start_equity: float = Field(gt=0)
    trades_today: int = Field(default=0, ge=0, strict=True)
    total_trades: int = Field(default=0, ge=0, strict=True)
    receivables: float = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _accounting(self):
        from math import isclose

        if (
            not isclose(
                self.equity,
                self.cash + self.receivables + sum(p.marked_value for p in self.positions),
                rel_tol=1e-9,
                abs_tol=1e-9,
            )
            or not isclose(
                self.equity,
                self.day_start_equity + self.realised_pnl_today + self.unrealised_pnl_today,
                rel_tol=1e-9,
                abs_tol=1e-9,
            )
            or self.peak_equity + 1e-9 < max(self.equity, self.starting_equity, self.day_start_equity)
            or self.trades_today > self.total_trades
            or len(self.positions) > self.total_trades
        ):
            raise ValueError("inconsistent portfolio accounting")
        return self


class RiskDecision(RiskInput):
    status: Literal["approved", "reduced", "rejected"]
    collateral_usd: float = 0
    leverage: int = 0
    reasons: tuple[str, ...]
    reservation_id: str | None = None
    requested_instrument: str | None = None
    effective_instrument: str | None = None
    rule_provenance: str | None = None
    label: Literal["HYPOTHETICAL"] = "HYPOTHETICAL"


def style_for(strategy_id: str, timeframe: Timeframe) -> Style:
    if strategy_id == "momentum":
        return Style.MOMENTUM
    if strategy_id == "mean_reversion":
        return Style.REVERSION
    return Style.SWING if timeframe in (Timeframe.H4, Timeframe.D1) else Style.DAY


def order_fingerprint(proposal: OrderProposal) -> tuple[str, str, int, str]:
    from datetime import UTC

    bar = datetime.isoformat(proposal.data_as_of.astimezone(UTC))
    return proposal.symbol.upper(), proposal.timeframe.value, proposal.side, bar
