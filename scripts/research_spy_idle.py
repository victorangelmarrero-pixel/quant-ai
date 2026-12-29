"""One-time historical review in docs/crypto_spy_idle_preregistration.md. Same code as the paper run.

Uses the T4 trades saved by the design study (without LTC). It never reads crypto prices after June 2024.
"""

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import paper_spy_idle as ps

BEGIN = pd.Timestamp("2015-07-10", tz="UTC")
CUTOFF = pd.Timestamp("2024-07-01", tz="UTC")
COINS = ("BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "LINK")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ps.REPO / "data")
    parser.add_argument("--out", type=Path, default=ps.REPO / "data/reports/spy-idle")
    args = parser.parse_args()
    folder = args.data / "snapshots/coinbase-phase6d/ohlcv/id-636f696e62617365"
    bars = {}
    for coin in COINS:
        frame = pd.read_parquet(folder / f"id-{f'{coin}/USD'.encode().hex()}/1h.parquet",
                                columns=["ts", "open", "close"], filters=[("ts", "<", CUTOFF)])
        bars[f"{coin}/USD"] = frame.set_index("ts").sort_index()
    saved = pd.read_parquet(args.data / "reports/shadow-log/design/parts/T4-x1.parquet")
    saved = saved[saved.symbol.isin(bars)]
    rows = []
    for t in saved.itertuples():
        price = bars[t.symbol].open[t.entry_at]
        rows.append((t.symbol, t.entry_at, t.exit_at, price, t.notional / price, t.costs / 2, t.net))
    spy = ps.download_spy(date(2014, 7, 1), date(2024, 6, 28))
    ps.check_spy(spy)
    books = ps.replay(spy, ps.trades_frame(rows), {s: b.close for s, b in bars.items()}, BEGIN)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "history.json").write_text(json.dumps({"verdict": ps.verdict(books), "portfolios": books}))
    print("verdict", ps.verdict(books))
    yearly = {}
    for book in books:
        days = pd.DataFrame(book["days"])
        equity = days.set_index(pd.to_datetime(days.date)).equity
        year = equity.groupby(equity.index.year).last()
        yearly[book["account_id"]] = year.diff().fillna(year.iloc[0] - ps.CAPITAL).round()
        print(book["account_id"], {k: round(v, 2) for k, v in book["summary"].items()},
              "missed", len(book.get("missed", [])), "buys", len(book.get("buys", [])))
        for t in book.get("trades", []):
            print("  ", t["buy_date"], t["sell_date"], t["reason"], round(t["net"], 2))
    print(pd.DataFrame(yearly))
    close = spy.close.to_numpy()
    print("SPY up over 123 sessions:", np.mean(close[123:] > close[:-123]))


if __name__ == "__main__":
    main()
