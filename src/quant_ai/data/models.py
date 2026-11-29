"""Core data types. All timestamps are UTC; a bar's `ts` is its START time."""

from __future__ import annotations

import re
import tomllib
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class Timeframe(StrEnum):
    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    H1 = "1h"
    H4 = "4h"
    H6 = "6h"
    D1 = "1d"

    @property
    def seconds(self) -> int:
        return {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "6h": 21600, "1d": 86400}[
            self.value
        ]


class AssetClass(StrEnum):
    EQUITY = "equity"
    ETF = "etf"
    CRYPTO = "crypto"

    @property
    def is_us_session(self) -> bool:
        return self is not AssetClass.CRYPTO


class DataClass(StrEnum):
    HISTORICAL = "historical"  # old enough that timeliness is irrelevant (> 24h)
    DELAYED = "delayed"  # recent, but provider does not guarantee real-time
    REALTIME = "realtime"  # recent, from a venue's own public feed
    SIMULATED = "simulated"  # synthetic; never produced by providers


# Columns of a stored/normalized series, in order.
BAR_COLUMNS = ["ts", "open", "high", "low", "close", "volume", "dividend", "split_ratio"]
STORED_COLUMNS = [
    *BAR_COLUMNS,
    "venue",
    "symbol",
    "timeframe",
    "data_class",
    "ingested_at",
]


class WatchlistItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: str
    asset_class: AssetClass
    provider: str
    timeframes: list[Timeframe] = Field(min_length=1)
    tags: tuple[str, ...] = ()
    leverage_multiple: int | None = Field(None, ge=2, strict=True)


class Watchlist(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    instrument: list[WatchlistItem]


def load_watchlist(path: Path | str) -> list[WatchlistItem]:
    with open(path, "rb") as fh:
        return Watchlist.model_validate(tomllib.load(fh)).instrument


_PAIR = re.compile(r"[A-Z0-9][A-Z0-9._-]*/[A-Z0-9][A-Z0-9._-]*")


def safe_name(text: str, *, trading_pair: bool = False) -> str:
    """Encode an identifier as one case-insensitive-filesystem-safe path component."""
    if (
        not text
        or text in {".", ".."}
        or "\\" in text
        or "\x00" in text
        or ("/" in text and not (trading_pair and _PAIR.fullmatch(text)))
    ):
        raise ValueError(f"invalid storage identifier: {text!r}")
    return "id-" + text.encode("utf-8").hex()
