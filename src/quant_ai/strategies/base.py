"""Strategy contract and structured signals.

A strategy is a pure function of COMPLETED bars up to and including bar t. `compute()` is
vectorized and causal (row t depends only on rows <= t); `evaluate()` reads its last row.
Signals describe research hypotheses. The `score`-like fields elsewhere are heuristics, not
calibrated probabilities, and nothing here claims profitability (see Phase 4 validation).
Short signals are research-only: no execution path exists for them.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from enum import StrEnum
from math import isfinite

import pandas as pd
from pydantic import BaseModel, ConfigDict

from quant_ai.data.models import Timeframe

HEURISTIC_NOTE = "Unvalidated research hypothesis; no calibrated probability or expected return is implied."


class Classification(StrEnum):
    LONG_CANDIDATE = "LONG CANDIDATE"
    SHORT_CANDIDATE = "SHORT CANDIDATE"
    WAIT = "WAIT"
    AVOID = "AVOID"
    INSUFFICIENT_DATA = "INSUFFICIENT DATA"


class Signal(BaseModel):
    model_config = ConfigDict(frozen=True)

    strategy: str
    symbol: str
    timeframe: Timeframe
    bar_ts: datetime  # start of the completed bar the signal was computed on
    known_at: datetime  # that bar's close: the earliest moment the signal exists
    classification: Classification
    reference_price: float | None = None  # close of the signal bar (NOT a fill price)
    stop_price: float | None = None
    take_profit: float | None = None
    invalidation: str = ""
    exit_rule: str = ""
    evidence: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    required_data: tuple[str, ...] = ("ohlcv",)
    research_only: bool = False  # True for shorts
    params: dict = {}
    note: str = HEURISTIC_NOTE

    @property
    def bias(self) -> int:
        return {Classification.LONG_CANDIDATE: 1, Classification.SHORT_CANDIDATE: -1}.get(
            self.classification, 0
        )


class Strategy(ABC):
    name: str
    required_data: tuple[str, ...] = ("ohlcv",)
    entry_indicators: tuple[str, ...] = ()
    suitable_regimes: str = ""
    known_limitations: str = ""

    @property
    @abstractmethod
    def warmup_bars(self) -> int: ...

    @abstractmethod
    def compute(self, df: pd.DataFrame) -> pd.DataFrame:
        """Causal features and flags on the same index as df.

        Includes long_entry, short_entry, exit_long, exit_short, avoid,
        stop_dist, tp_dist, atr and close.
        """

    @abstractmethod
    def describe(self, row: pd.Series, side: int) -> list[str]: ...

    exit_text: str = ""
    invalidation_text: str = ""

    def params_dict(self) -> dict:
        return dict(vars(self).get("p").model_dump()) if hasattr(self, "p") else {}

    def evaluate(
        self,
        df: pd.DataFrame,
        symbol: str,
        timeframe: Timeframe,
        known_at: datetime,
        htf_trend: int | None = None,
    ) -> Signal:
        base = dict(
            strategy=self.name,
            symbol=symbol,
            timeframe=timeframe,
            required_data=self.required_data,
            params=self.params_dict(),
        )
        if len(df) < self.warmup_bars:
            return Signal(
                **base,
                bar_ts=df["ts"].iloc[-1].to_pydatetime() if len(df) else known_at,
                known_at=known_at,
                classification=Classification.INSUFFICIENT_DATA,
                evidence=(f"need {self.warmup_bars} completed bars, have {len(df)}",),
            )
        feats = self.compute(df)
        row = feats.iloc[-1]
        bar_ts = df["ts"].iloc[-1].to_pydatetime()
        required = ("close", "atr", *self.entry_indicators)
        missing = [
            name for name in required if name not in row or pd.isna(row[name]) or not isfinite(row[name])
        ]
        if missing or row["close"] <= 0 or bool(row.get("insufficient", False)):
            return Signal(
                **base,
                bar_ts=bar_ts,
                known_at=known_at,
                classification=Classification.INSUFFICIENT_DATA,
                evidence=(
                    (
                        "undefined entry indicators: " + ", ".join(missing)
                        if missing
                        else "invalid or insufficient inputs on the latest bar"
                    ),
                ),
            )
        side = 1 if row["long_entry"] else -1 if row["short_entry"] else 0
        cls = (
            Classification.LONG_CANDIDATE
            if side == 1
            else Classification.SHORT_CANDIDATE
            if side == -1
            else Classification.AVOID
            if row["avoid"]
            else Classification.WAIT
        )
        evidence = tuple(self.describe(row, side))
        conflicts: list[str] = []
        if side and htf_trend is not None and htf_trend == -side:
            conflicts.append("higher-timeframe trend opposes this direction")
        stop = tp = None
        if side:
            c = float(row["close"])
            stop = c - side * float(row["stop_dist"])
            tp = c + side * float(row["tp_dist"])
            low, high = (stop, tp) if side == 1 else (tp, stop)
            if not (isfinite(low) and isfinite(high) and 0 < low < c < high):
                return Signal(
                    **base,
                    bar_ts=bar_ts,
                    known_at=known_at,
                    classification=Classification.INSUFFICIENT_DATA,
                    evidence=("stop and target must be finite, positive, and bracket the entry",),
                )
        return Signal(
            **base,
            bar_ts=bar_ts,
            known_at=known_at,
            classification=cls,
            reference_price=float(row["close"]),
            stop_price=stop,
            take_profit=tp,
            invalidation=self.invalidation_text if side else "",
            exit_rule=self.exit_text if side else "",
            evidence=evidence,
            conflicts=tuple(conflicts),
            research_only=side == -1,
        )
