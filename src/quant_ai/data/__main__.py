"""CLI: python -m quant_ai.data update [--days N] [--symbol S] [--force] | status"""

from __future__ import annotations

import argparse
from pathlib import Path

from quant_ai.config import load_settings
from quant_ai.data.models import load_watchlist
from quant_ai.data.providers.ccxt_provider import CcxtProvider
from quant_ai.data.providers.yahoo import YahooProvider
from quant_ai.data.service import DataService
from quant_ai.data.store import MarketStore


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="quant_ai.data")
    ap.add_argument("command", choices=["update", "status"])
    ap.add_argument("--watchlist", default="config/watchlist.toml")
    ap.add_argument("--symbol")
    ap.add_argument("--timeframe", help="only this timeframe, e.g. 1d")
    ap.add_argument("--days", type=int)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    settings = load_settings()
    store = MarketStore(Path(settings.data_dir))
    items = [i for i in load_watchlist(a.watchlist) if a.symbol in (None, i.symbol)]
    if a.command == "status":
        print(
            store.sql(
                "SELECT venue, symbol, timeframe, max(fetched_at) last, "
                "arg_max(status, fetched_at) status, arg_max(total_rows, fetched_at) rows "
                "FROM fetch_log GROUP BY ALL ORDER BY 1,2,3"
            ).to_string(index=False)
        )
        return 0
    providers = {"yahoo": YahooProvider(), "ccxt:kraken": CcxtProvider("kraken")}
    svc = DataService(store, providers, settings.data)
    for item in items:
        for tf in item.timeframes:
            if a.timeframe and tf.value != a.timeframe:
                continue
            r = svc.update(item, tf, lookback_days=a.days, force=a.force)
            print(
                f"{item.symbol:8} {tf.value:4} {r.status:13} new={r.new_rows:<5} "
                f"rej={r.rejected_rows:<3} total={r.total_rows:<5} {r.message}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
