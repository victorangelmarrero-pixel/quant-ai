"""Anomaly-detection contracts: events, parameters, quality gate, per-series context.

All detectors are deterministic, causal (an event at bar t uses only bars <= t) and operate
on COMPLETED bars. Events are research observations, not predictions: `bias` is the direction
of a research hypothesis, never an expected return or probability.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from math import ceil
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from quant_ai import indicators as ind
from quant_ai.data.calendar import NY, bar_end, expected_bar_starts
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.data.validation import ValidationReport

HEURISTIC_NOTE = (
    "Statistical observation under stated thresholds; not a prediction, probability, "
    "or expected return. Multiple-testing control and out-of-sample validation come in Phase 4."
)


class DetectorParams(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    lookback_bars: int = Field(3, ge=1)  # evaluate the most recent N completed bars
    min_data_frac: float = Field(0.8, gt=0, le=1)  # tolerated NaN share inside rolling windows
    robust_window: int = Field(100, ge=20)
    move_z: float = Field(4.0, gt=0)
    flash_window: int = Field(3, ge=1)
    flash_z: float = Field(6.0, gt=0)
    flash_min_drop: float = Field(0.015, gt=0)  # log-return depth, ~1.5%
    volume_window: int = Field(50, ge=10)
    volume_rvol: float = Field(3.0, gt=1)
    volume_z: float = Field(3.0, gt=0)
    tod_sessions: int = Field(20, ge=5)
    dev_window: int = Field(50, ge=10)
    dev_z: float = Field(3.0, gt=0)
    vol_short: int = Field(12, ge=3)
    vol_long: int = Field(100, ge=20)
    vol_ratio: float = Field(2.5, gt=1)
    corr_long: int = Field(100, ge=30)
    corr_short: int = Field(20, ge=10)
    corr_min_long: float = Field(0.6, gt=0, lt=1)
    corr_drop: float = Field(0.4, gt=0)
    corr_z: float = Field(3.0, gt=0)
    rs_window: int = Field(20, ge=5)
    rs_z: float = Field(3.0, gt=0)
    over_horizon: int = Field(6, ge=2)
    over_retrace_min: float = Field(0.4, gt=0, lt=1)
    regime_adx_trend: float = Field(25.0, gt=0)
    regime_adx_range: float = Field(20.0, gt=0)
    regime_confirm: int = Field(3, ge=1)

    def mp(self, n: int) -> int:
        return max(2, ceil(self.min_data_frac * n))


class AnomalyEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    detector: str
    kind: str
    symbol: str  # "A~B" for pair events
    timeframe: Timeframe
    bar_ts: datetime
    known_at: datetime
    value: float
    threshold: float
    move_direction: int = 0  # observed direction of the move (+1/-1/0)
    bias: int = 0  # direction of the research hypothesis (+1/-1/0), not a prediction
    evidence: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    caveats: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    rejected_reason: str | None = None
    params: dict = {}
    note: str = HEURISTIC_NOTE

    @property
    def strength(self) -> float:
        return abs(self.value) / self.threshold if self.threshold else 0.0


class QualityGate(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    quality: float  # 0..1; 0 when the gate fails
    reasons: tuple[str, ...] = ()  # why the gate failed
    warnings: tuple[str, ...] = ()


def assess_quality(report: ValidationReport, min_rows: int) -> QualityGate:
    reasons = [i.code for i in report.errors]
    if report.stale:
        reasons.append("stale")
    if report.rows < min_rows:
        reasons.append(f"insufficient_history({report.rows}<{min_rows})")
    warns = sorted(i.code for i in report.issues if i.severity == "warning" and i.code != "stale")
    if reasons:
        return QualityGate(ok=False, quality=0.0, reasons=tuple(reasons), warnings=tuple(warns))
    return QualityGate(ok=True, quality=max(0.0, 1.0 - 0.15 * len(warns)), warnings=tuple(warns))


def bar_context(df: pd.DataFrame, asset_class: AssetClass, tf: Timeframe) -> pd.DataFrame:
    """Per bar: `contiguous` (the previous expected bar is the previous row) and
    `session_first` (first bar of a US session on intraday timeframes: its return spans the
    overnight gap and is excluded from 1-bar statistics)."""
    n = len(df)
    if n == 0:
        return pd.DataFrame({"contiguous": [], "session_first": []}, dtype=bool)
    exp = expected_bar_starts(
        asset_class, tf, df["ts"].iloc[0].to_pydatetime(), df["ts"].iloc[-1].to_pydatetime()
    )
    pos = exp.get_indexer(pd.DatetimeIndex(df["ts"]))
    contiguous = np.zeros(n, dtype=bool)
    contiguous[1:] = (pos[1:] >= 0) & (pos[:-1] >= 0) & (pos[1:] - pos[:-1] == 1)
    first = np.zeros(n, dtype=bool)
    if asset_class.is_us_session and tf is not Timeframe.D1 and len(exp):
        dates = np.asarray(exp.tz_convert(NY).date)
        exp_first = np.r_[True, dates[1:] != dates[:-1]]
        first = np.where(pos >= 0, exp_first[np.clip(pos, 0, None)], False)
    return pd.DataFrame({"contiguous": contiguous, "session_first": first}, index=df.index)


@dataclass
class SeriesContext:
    """One (symbol, timeframe) series of completed, validated bars plus derived helpers."""

    symbol: str
    timeframe: Timeframe
    asset_class: AssetClass
    df: pd.DataFrame
    gate: QualityGate
    params: DetectorParams = field(default_factory=DetectorParams)
    actions: dict[date, tuple[float | None, float | None]] = field(default_factory=dict)
    _cache: dict = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self.df = self.df.reset_index(drop=True)
        self.bars = bar_context(self.df, self.asset_class, self.timeframe)

    # ---- helpers -------------------------------------------------------------------
    @property
    def tz(self) -> str:
        return "America/New_York" if self.asset_class.is_us_session else "UTC"

    @property
    def intraday_equity(self) -> bool:
        return self.asset_class.is_us_session and self.timeframe is not Timeframe.D1

    def _memo(self, key: str, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    @property
    def close(self) -> pd.Series:
        return self.df["close"].astype(float)

    @property
    def r1(self) -> pd.Series:
        """1-bar log return; NaN where the bar is not a clean consecutive one."""

        def make() -> pd.Series:
            r = ind.log_returns(self.close)
            ok = self.bars["contiguous"] & ~self.bars["session_first"]
            return r.where(ok)

        return self._memo("r1", make)

    @property
    def move_z(self) -> pd.Series:
        p = self.params
        return self._memo(
            "move_z",
            lambda: ind.robust_zscore(self.r1, p.robust_window, p.mp(p.robust_window)),
        )

    @property
    def atr_prior(self) -> pd.Series:
        d = self.df
        return self._memo("atr_prior", lambda: ind.atr(d["high"], d["low"], d["close"], 14).shift(1))

    @property
    def adx(self) -> pd.DataFrame:
        d = self.df
        return self._memo("adx", lambda: ind.adx(d["high"], d["low"], d["close"], 14))

    @property
    def rvol(self) -> pd.Series:
        def make() -> pd.Series:
            if self.intraday_equity:
                return ind.relative_volume_tod(self.df, self.tz, self.params.tod_sessions)
            return ind.relative_volume(self.df["volume"], 20)

        return self._memo("rvol", make)

    def known_at(self, i: int) -> datetime:
        return bar_end(self.asset_class, self.timeframe, self.df["ts"].iloc[i].to_pydatetime())

    def tail_indices(self, mask: pd.Series, strength: pd.Series | None = None) -> list[int]:
        """Triggered rows among the last `lookback_bars`; each consecutive run collapses to
        its strongest bar (latest on ties) so one episode yields one event."""
        n, lb = len(self.df), self.params.lookback_bars
        idx = [i for i in range(max(0, n - lb), n) if bool(mask.iloc[i])]
        runs: list[list[int]] = []
        for i in idx:
            if runs and i == runs[-1][-1] + 1:
                runs[-1].append(i)
            else:
                runs.append([i])
        out = []
        for run in runs:
            if strength is None:
                out.append(run[-1])
            else:
                s = [float(abs(strength.iloc[i])) for i in run]
                out.append(run[max(range(len(run)), key=lambda k: (s[k], k))])
        return out

    def event(self, detector: str, kind: str, i: int, value: float, threshold: float, **kw):
        return AnomalyEvent(
            detector=detector,
            kind=kind,
            symbol=kw.pop("symbol", self.symbol),
            timeframe=self.timeframe,
            bar_ts=self.df["ts"].iloc[i].to_pydatetime(),
            known_at=self.known_at(i),
            value=float(value),
            threshold=float(threshold),
            **kw,
        )

    def session_date(self, i: int) -> date:
        return self.df["ts"].iloc[i].tz_convert(ZoneInfo(self.tz)).date()


class Detector(ABC):
    """Per-series detector."""

    name: str
    required_data: frozenset[str] = frozenset({"ohlcv"})

    @abstractmethod
    def detect(self, ctx: SeriesContext) -> list[AnomalyEvent]: ...


class CrossSeriesDetector(ABC):
    """Detector over several series of the same timeframe (pairs, benchmarks)."""

    name: str
    required_data: frozenset[str] = frozenset({"ohlcv"})

    @abstractmethod
    def detect(self, universe: dict[str, SeriesContext]) -> list[AnomalyEvent]: ...


class DataUnavailableError(Exception):
    pass
