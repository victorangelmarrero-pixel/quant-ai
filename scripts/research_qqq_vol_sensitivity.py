"""Post-result check, NOT part of the preregistered criteria (docs/qqq_options_preregistration.md).

Real 2026 calls were cheaper than the model. How much do the option results change when the
model's volatility is lowered to match them? Nothing here can make an idea pass.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import research_qqq as study

OUT = study.ROOT / "data/reports/qqq-study"
SCALES = (1.0, 0.9, 0.8, 0.7, 0.6)


def implied(price, spot, strike, years, rate):
    low, high = 0.01, 2.0
    for _ in range(60):
        mid = (low + high) / 2
        if study.call_price(np.array([spot]), np.array([strike]), years, rate, mid)[0] < price:
            low = mid
        else:
            high = mid
    return mid


def main():
    rates = pd.read_csv(OUT / "rates.csv", index_col=0, parse_dates=True)
    shares = pd.read_csv(OUT / "trades_qqq.csv")
    for column in ("entry_at", "exit_at"):
        shares[column] = pd.to_datetime(shares[column], utc=True, format="mixed")
    real = pd.read_csv(OUT / "trades_options_real.csv").drop_duplicates(["part", "entry_at"])
    ratios, table = [], []
    for part in study.PARTS:
        bars = study.load(part)
        calls = study.Calls(bars, rates)
        for row in real[real.part == part].itertuples():
            i = row.entry_bar
            years = (calls.expires[i] - calls.start[i]) / calls.year
            vol = implied(row.entry_price, bars.open.iloc[i], row.strike, years, calls.rate[i])
            ratios.append(vol / calls.vol[i])
        base = calls.vol.copy()
        for scale in SCALES:
            calls.vol = base * scale
            for name in study.OPTION_VARIANTS:
                key = (shares.part == part) & (shares.scenario == "main") & (shares.variant == name)
                for rule in ("mirror", "3to1"):
                    rows = shares[key].reset_index(drop=True)
                    out = study.option_trades(part, bars, calls, rows, rule, "main")
                    study.verify(out)
                    table.append(
                        {"part": part, "exit": rule, "variant": name, "vol_scale": scale} | study.stats(out)
                    )
    print("real / model volatility:", np.round(sorted(ratios), 2), "median", round(np.median(ratios), 3))
    table = pd.DataFrame(table)
    table.to_csv(OUT / "summary_vol_sensitivity.csv", index=False)
    for value in ("net", "profit_factor"):
        print(table.pivot(index=["part", "exit", "variant"], columns="vol_scale", values=value).round(2))
    matched(rates, shares, float(np.median(ratios)))


def matched(rates, shares, scale):
    """Median real volatility: is any gain better than the same calls bought at random times?"""
    table = []
    for part in study.PARTS:
        bars = study.load(part)
        calls = study.Calls(bars, rates)
        calls.vol = calls.vol * scale
        for name in study.OPTION_VARIANTS:
            key = (shares.part == part) & (shares.scenario == "main") & (shares.variant == name)
            for rule in ("mirror", "3to1"):
                rows = shares[key].reset_index(drop=True)
                out = study.option_trades(part, bars, calls, rows, rule, "main")
                chance = study.random_calls(part, bars, calls, out, rule)
                line = {"part": part, "exit": rule, "variant": name} | study.stats(out)
                line |= {"gross_per_trade": out.gross.mean(), "random_per_trade": chance.mean()}
                line |= {
                    "random_p95": np.percentile(chance, 95),
                    "best_year": out.groupby("year").net.sum().max(),
                }
                line["beats_holding"] = line["gross_per_trade"] > line["random_p95"]
                table.append(line | {"passes": study.passes(line)})
    table = pd.DataFrame(table)
    table.to_csv(OUT / "summary_vol_matched.csv", index=False)
    print(f"volatility x {scale:.3f}")
    print(table.round(2).to_string())


if __name__ == "__main__":
    main()
