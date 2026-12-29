"""Invented prices with a fixed seed. For checking the machinery only: a result on them says nothing about any market."""

from __future__ import annotations

import numpy as np

from quant_ai.hyper.data import ALL, BAR, Panel

KINDS = {"tendencias": 0.0016, "sin rumbo": 0.0, "caída": -0.0012}


def synthetic_panel(kind="tendencias", seed=0, bars=2600) -> Panel:
    rng = np.random.default_rng(seed)
    n, drift = len(ALL), KINDS[kind]
    # Direction holds for about ten days at a time, so there is something to follow in "tendencias".
    blocks = np.repeat(rng.choice([-1, 1, 1], bars // 60 + 1), 60)[:bars] if kind == "tendencias" else np.ones(bars)
    move = drift * blocks + 0.006 * rng.standard_t(4, bars) + 0.007 * rng.standard_t(4, (n, bars))
    close = 100 * np.exp(np.cumsum(move, 1))
    op = np.c_[np.full(n, 100.0), close[:, :-1]]
    wick = np.abs(rng.normal(0, 0.004, (2, n, bars)))
    high, low = np.maximum(op, close) * (1 + wick[0]), np.minimum(op, close) * (1 - wick[1])
    volume = 5e6 / close * rng.lognormal(0, 0.4, (n, bars))
    rate = rng.normal(0.0001, 0.0001, (n, bars))
    start = 1_577_836_800_000
    return Panel(tuple(ALL), start + BAR * np.arange(bars), op, high, low, close, volume, volume / 2, rate / 2, rate,
                 np.ones((n, bars), bool), np.ones((n, bars), np.int8))  # fmt: skip
