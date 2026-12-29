"""Download the missing 5-minute bars for docs/trigger_entry_preregistration.md. Public data, no key."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from quant_ai.data.models import BAR_COLUMNS, Timeframe
from quant_ai.data.providers.coinbase import CoinbaseProvider

OUT = Path(__file__).resolve().parents[1] / "data/reports/trigger-study/five-minute"
COINS = ("BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "LINK")
START, END = pd.Timestamp("2021-01-01", tz="UTC"), pd.Timestamp("2023-12-01", tz="UTC")


def leave_room_for_live_tests():
    """The live tests use the same address on the hour, at :15, :25 and :45."""
    while (minute := datetime.now(UTC).minute) >= 58 or minute < 4 or minute in (15, 25, 45):
        time.sleep(5)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    provider = CoinbaseProvider(requests_per_second=5, before_request=leave_room_for_live_tests)
    try:
        for coin in COINS:
            for start in pd.date_range(START, END, freq="QS", inclusive="left"):
                path = OUT / f"{coin}-{start:%Y-%m}.parquet"
                if path.exists():
                    continue
                stop = min(start + pd.DateOffset(months=3), END)
                bars = provider.fetch_ohlcv(f"{coin}/USD", Timeframe.M5, start, stop)
                pending = path.with_suffix(".pending")
                bars[list(BAR_COLUMNS)].to_parquet(pending, index=False)
                pending.replace(path)
                print(datetime.now(), path.name, len(bars), flush=True)
    finally:
        provider.close()


if __name__ == "__main__":
    main()
