"""Run the closed list in docs/position_size_preregistration.md. Design period only."""

from __future__ import annotations

import argparse
import json

import pandas as pd
import shadow_candidates as sc
import shadow_log as sl

from quant_ai.phase7 import engine

PREREG = sl.ROOT / "docs/position_size_preregistration.md"
OUT = sl.ROOT / "data/reports/position-size-study"
HALF = pd.Timestamp("2020-01-01", tz="UTC")
WEEK, SIXTY_DAYS = 168, 60 * 24
ALL_ALLOWED = 1e12  # The percentage cap decides the size.


def fixed(usd):
    return {"position_usd": usd, "cap_pct": 100 * usd / sl.CAPITAL}


def share(pct):
    return {"position_usd": ALL_ALLOWED, "cap_pct": pct}


def risk(pct):
    return {"position_usd": None, "risk_pct": pct, "cap_pct": 30}


# name: (sizing, longest hold in hours, stop multiple)
VERSIONS = {
    "T4": (fixed(1500), WEEK, 1), "F2000": (fixed(2000), WEEK, 1), "F3000": (fixed(3000), WEEK, 1),
    "E15": (share(15), WEEK, 1), "E30": (share(30), WEEK, 1),
    "V05": (risk(0.5), WEEK, 1), "V10": (risk(1.0), WEEK, 1),
    "L1500": (fixed(1500), SIXTY_DAYS, 1), "L3000": (fixed(3000), SIXTY_DAYS, 1),
    "LW1500": (fixed(1500), SIXTY_DAYS, 4), "LW3000": (fixed(3000), SIXTY_DAYS, 4),
}


def growth(equity):
    """Compound yearly growth, worst drop in percent, and one divided by the other."""
    years = (equity.index[-1] - equity.index[0]) / pd.Timedelta(days=365.25)
    yearly = 100 * ((equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1)
    drop = float(100 * (1 - equity / equity.cummax()).max())
    return {"yearly_pct": float(yearly), "drop_pct": drop, "ratio": float(yearly / drop) if drop else None}


def equity_marks(result, start):
    """Every mark, also the ones inside the hour, so no drop is hidden."""
    return pd.Series([float(sl.CAPITAL), *(m.equity for m in result.risk_marks)],
                     pd.DatetimeIndex([start, *(m.at for m in result.risk_marks)]))


def periods(equity):
    # The second half starts from the last value of the first one.
    return {"all": growth(equity), "to_2019": growth(equity[equity.index < HALF]),
            "from_2020": growth(equity[equity.index >= HALF])}


def basket_equity(markets, start):
    closes = pd.concat([m.bars.set_index("ts").close.rename(m.symbol) for m in markets], axis=1)
    moves = closes.pct_change(fill_method=None).loc[start:].mean(axis=1).fillna(0)
    return sl.CAPITAL * (1 + moves).cumprod()


def failures(row, base):
    checks = {
        "halted": not row["halted"],
        "yearly": row["periods"]["all"]["yearly_pct"] > base["periods"]["all"]["yearly_pct"],
        "trades": row["trades"] >= 30,
        "cost": row["cost_to_gross"] is not None and row["cost_to_gross"] <= 0.5,
        "loss_smaller_than_win": -row["avg_loss"] < row["avg_win"],
        "market": row["net"] > row["same_money_in_market"],
    }
    checks |= {f"ratio_{key}": (row["periods"][key]["ratio"] or 0) > (base["periods"][key]["ratio"] or 0)
               for key in base["periods"]}
    return [name for name, passed in checks.items() if not passed]


def verdict(fails):
    if not fails:
        return "improves"
    return "more risk only" if all(f.startswith("ratio_") for f in fails) else "fails"


def saved(name, start, cutoff):
    path = OUT / "parts" / name
    done = path.with_suffix(".done")
    if not done.exists():
        sizing, hold, stop = VERSIONS[name]
        markets = sc.markets_for(start, cutoff, clean=True)
        base = {v.name: v.strategy for v in engine.variants()}["trend_following-1-fixed"]
        result = sc.run_strategy(sc.Modified(base, stop, None, True), hold, markets, start, cutoff, **sizing)
        row, trades = sc.summarize(name, 1, result, markets, start, cutoff)
        equity = equity_marks(result, start)
        hours = (trades.exit_at - trades.entry_at) / sl.HOUR
        row |= {
            "periods": periods(equity), "min_cash": float(min(m.cash for m in result.risk_marks)),
            "avg_size": float(trades.notional.mean()), "max_size": float(trades.notional.max()),
            "avg_hours": float(hours.mean()), "over_50_days": int((hours > 50 * 24).sum()),
            "net_over_50_days": float(trades.net[hours > 50 * 24].sum()),
            "reasons": trades.reason.value_counts().to_dict(),
        }
        if name == "T4":
            row["basket"] = periods(basket_equity(markets, start))
        trades.to_parquet(f"{path}.parquet")
        done.write_text(json.dumps(row))
        print("finished", name, pd.Timestamp.now(), flush=True)
    return json.loads(done.read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", choices=VERSIONS, help="Run just these and save them")
    args = parser.parse_args()
    (OUT / "parts").mkdir(parents=True, exist_ok=True)
    start, cutoff = sl.START, sl.cutoff_for(sl.DESIGN_END)
    rows = [saved(name, start, cutoff) for name in args.only or VERSIONS]
    if args.only:
        return
    for row in rows[1:]:
        row["fails"] = failures(row, rows[0])
        row["verdict"] = verdict(row["fails"])
    (OUT / "result.json").write_text(json.dumps({"prereg_sha256": sl.digest(PREREG), "rows": rows}, indent=2))
    flat = pd.DataFrame([row | {f"{key}_{m}": value for key, p in row["periods"].items()
                                for m, value in p.items()} for row in rows])
    skip = ["periods", "basket", "yearly_net", "multiplier"]
    print(flat.drop(columns=skip).round(2).T.to_string())
    print("basket", json.dumps(rows[0]["basket"]))


if __name__ == "__main__":
    main()
