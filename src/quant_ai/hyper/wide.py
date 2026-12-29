"""Survivorship test: the eight most traded coins of each moment, among every one listed by the end of 2021.

Coins that later collapsed or were removed (LUNA, FTT, SRM...) are inside until the day they stopped trading.
"""

from __future__ import annotations

import re
import sys
from dataclasses import replace

import httpx
import numpy as np

from quant_ai.hyper import study
from quant_ai.hyper.data import LISTING, ROOT, archive_symbols, fetch_archive, load_panel, write_json
from quant_ai.hyper.signals import Features

LAST = "2024-08"
NOT_COINS = {"USDCUSDT", "BTCDOMUSDT", "DEFIUSDT", "BTCSTUSDT", "BUSDUSDT", "TUSDUSDT"}
FOLDER = ROOT / "wide"


def download():
    path = FOLDER / "symbols.json"
    with httpx.Client(timeout=30) as http:
        keep = {}
        for s in archive_symbols(http):
            text = http.get(LISTING, params={"prefix": f"data/futures/um/monthly/klines/{s}/4h/"}).text
            months = sorted(set(re.findall(rf"{s}-4h-(\d{{4}}-\d{{2}})\.zip<", text)))
            if months and months[0] <= "2021-12" and s not in NOT_COINS:
                keep[s] = [max(months[0], "2020-01"), min(months[-1], LAST)]
    write_json(path, keep)
    for n, (s, (a, b)) in enumerate(keep.items(), 1):
        fetch_archive([s], a, b, root=FOLDER)
        print(n, len(keep), s, a, b, flush=True)


def run():
    import json

    symbols = json.loads((FOLDER / "symbols.json").read_text())
    coins = ["BTC", *sorted(s[:-4] for s in symbols if s != "BTCUSDT")]
    p = load_panel(tuple(coins), root=FOLDER, end=study.DEV[1], switch=False)
    f = Features(p)
    volume = f.dollar_volume.copy()
    volume[p.row("BTC")] = np.nan
    volume[f.history < 360] = np.nan
    rank = np.argsort(np.argsort(-np.nan_to_num(volume, nan=-1), axis=0, kind="stable"), axis=0)
    f.dollar_volume = np.where((rank < 8) & np.isfinite(volume), volume, np.nan)
    out = {"symbols": len(coins) - 1, "removed_before_the_end": sorted(s for s, (_, b) in symbols.items() if b < LAST),
           "ever_in_top8": int(np.isfinite(f.dollar_volume[:, p.at(study.DEV[0]) :]).any(1).sum())}  # fmt: skip
    chosen = study.load("pick")
    versions = {"base": study.BASE, "sin filtro de Bitcoin": replace(study.BASE, btc="none")}
    if chosen:
        versions["escogida"] = study.grid_config(chosen["chosen"])
    for name, cfg in versions.items():
        r, a, days, eq = study.evaluate(f, cfg, study.DEV)
        out[name] = study.brief(a, days, eq) | {
            "big_winners": study.big_winners(f, a["trades"], r), "settled_by_removal": [x["trade"] for x in r.fills if x["kind"] == "moneda retirada"],
            "still_open": [q["coin"] for q in r.open_positions]}  # fmt: skip
    study.save("wide", out)


if __name__ == "__main__":
    {"download": download, "run": run}[sys.argv[1]]()
