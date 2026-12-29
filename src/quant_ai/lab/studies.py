"""Studies that sit on top of a finished IFVG experiment: filters, features, and the error of the estimated profile."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from quant_ai.lab import confluence, daily, vault
from quant_ai.lab.flow import bars, mbo, profile
from quant_ai.lab.ifvg import DAY, OPEN
from quant_ai.lab.store import Store, clean


def folder(root: Path) -> Path:
    path = root / "studies"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save(root: Path, name: str, result: dict) -> Path:
    path = folder(root) / f"{name}.json"
    path.write_text(json.dumps(clean(result), ensure_ascii=False, allow_nan=False))
    return path


def load(root: Path, name: str):
    path = folder(root) / f"{name}.json"
    return json.loads(path.read_text()) if path.exists() else None


def confluence_study(root: Path, eid: str, panel="ETF-1d") -> dict:
    """Filters and ablation on the reference rule, on development and validation days. Never reads the holdout."""
    store = Store(root)
    spec = store.get(eid)["spec"]
    split = len(vault.development(root, spec).dates)
    f = vault.history(root, spec, store, eid)
    p = daily.load_panel(root, panel)
    close = {s: p.c[p.symbols.index(s)] for s in ("SPY", "TLT")}
    x = confluence.trades_with_context(f, confluence.other_markets(p.dates, close, f.dates))
    dev, later = x[x["day"] < split].reset_index(drop=True), x[x["day"] >= split].reset_index(drop=True)
    out = {
        "experiment": eid, "side": f.side, "config": f.reference, "periods": {
            "development": [str(f.dates[0]), str(f.dates[split - 1])], "validation": [str(f.dates[split]), str(f.dates[-1])]},
        "sessions": {"development": split, "validation": len(f.dates) - split,
                     "development_without_trade": split - dev["day"].nunique(), "validation_without_trade": len(f.dates) - split - later["day"].nunique()},
        "filters": confluence.filters(dev, later, (split, len(f.dates) - split)), "ablation": confluence.ablation(dev, later),
        "profile": "estimado con velas de 1 minuto",
    }  # fmt: skip
    save(root, f"confluencia-{f.side}", out)
    return out


def profile_error(root: Path) -> dict:
    """Estimated profile from candles against the real one, on every day with real trades."""
    rows = []
    for meta in mbo.list_days(root):
        d = mbo.load_day(root, meta["name"])
        b = bars.build(d["trades"], d["start"], until=d["start"] + 390 * 60 * 10**9)
        real = profile.from_bars(b).describe()
        guess = profile.estimated(b.h, b.l, b.volume).describe()
        width = real["high"] - real["low"]
        rows.append({"day": meta["day"], "range_ticks": width, "real_shape": real["shape"], "estimated_shape": guess["shape"],
                     **{f"{k}_error": (guess[k] - real[k]) for k in ("poc", "val", "vah")},
                     **{f"{k}_error_share": abs(guess[k] - real[k]) / width for k in ("poc", "val", "vah")}})  # fmt: skip
    out = {"days": rows, "tick": 0.25}
    save(root, "perfil-estimado", out)
    return out


def candles_match(root: Path, dataset="NQ-24h") -> list[dict]:
    """One-minute candles rebuilt from real trades against the purchased candles, on the days we have both."""
    from quant_ai.lab.ifvg import load_days

    days, out = load_days(root, dataset), []
    for meta in mbo.list_days(root):
        at = np.flatnonzero(days.dates == np.datetime64(meta["day"]))
        if not len(at):
            continue
        d = mbo.load_day(root, meta["name"])
        b = bars.build(d["trades"], d["start"], until=d["start"] + 390 * 60 * 10**9)
        s = slice(OPEN, min(OPEN + 390, DAY))
        same = (
            {k: float((getattr(b, k) == getattr(days, k)[at[0], s]).mean()) for k in "ohlc"}
            if len(b) == 390
            else {}
        )
        out.append({"day": meta["day"], "minutes": len(b), **same,
                    "volume": float((b.volume == days.v[at[0], s]).mean()) if len(b) == 390 else None})  # fmt: skip
    return out
