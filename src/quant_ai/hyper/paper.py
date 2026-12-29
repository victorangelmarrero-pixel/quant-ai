"""Paper account on live public prices. Same signals as the replay, same order machine as the fault tests.

    python -m quant_ai.hyper.paper run            # until stopped
    python -m quant_ai.hyper.paper run --minutes 5 --root /tmp/x
The exchange here is `SimExchange`: there is no wallet, no key and no way to send a real order.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from quant_ai.hyper import audit as au
from quant_ai.hyper.client import InfoClient
from quant_ai.hyper.data import ALL, BAR, ROOT, Panel, funding_per_bar, write_json
from quant_ai.hyper.engine import Config, _rank, initial_stop, signal_reasons, tie_break
from quant_ai.hyper.exchange import SimExchange
from quant_ai.hyper.machine import Machine
from quant_ai.hyper.rules import SIZE_DECIMALS, Costs, Limits, check_contract, round_price
from quant_ai.hyper.signals import Features, breakouts
from quant_ai.hyper.stream import Stream

HOUR = 3_600_000
LATE = 10 * 60_000  # a decision older than this would be another trade at another price: it is skipped


def live_panel(client: InfoClient, now: int, funding: dict[str, pd.DataFrame], coins=ALL) -> Panel:
    """Finished candles only. `funding` is a cache of the last days of payments, extended here."""
    frames = {}
    for c in coins:
        rows = [r for r in client.candles(c, "4h", 0, now) if r["t"] + BAR <= now]
        frames[c] = pd.DataFrame([[r["t"], *(float(r[k]) for k in "ohlcv")] for r in rows],
                                 columns=["time", "open", "high", "low", "close", "volume"]).set_index("time")  # fmt: skip
        old = funding.get(c)
        since = int(old["time"].iloc[-1]) + 1 if old is not None and len(old) else now - 3 * 86_400_000
        new = pd.DataFrame([[r["time"], float(r["fundingRate"])] for r in client.funding(c, since, now)], columns=["time", "rate"])
        funding[c] = new if old is None else pd.concat([old, new], ignore_index=True)
    grid = np.arange(min(f.index[0] for f in frames.values()), now // BAR * BAR, BAR)
    m = {k: np.array([frames[c].reindex(grid)[k].to_numpy(float) for c in coins]) for k in ("open", "high", "low", "close", "volume")}
    parts = [funding_per_bar(grid, funding[c], np.ones(len(grid))) for c in coins]
    shape = m["close"].shape
    return Panel(tuple(coins), grid, m["open"], m["high"], m["low"], m["close"], m["volume"], np.full(shape, np.nan),
                 np.array([x[0] for x in parts]), np.array([x[1] for x in parts]), np.array([x[2] >= 4 for x in parts]),
                 np.ones(shape, np.int8))  # fmt: skip


class Paper:
    def __init__(self, root: Path, cfg: Config, *, limits=Limits(), costs=Costs(), max_leverage=None):  # noqa: B008
        if cfg.exit != "trail" or cfg.confirm or cfg.streak != "none" or cfg.max_correlation is not None:
            raise ValueError("el papel solo admite versiones con stop que sigue al precio y sin extras")
        self.root, self.cfg, self.limits, self.costs = Path(root), cfg, limits, costs
        self.x = SimExchange(capital=limits.capital, costs=costs, path=self.root / "exchange.json")
        self.m = Machine(self.root / "bot.sqlite", self.x, limits=limits, costs=costs, max_leverage=max_leverage)
        rules = {"config": cfg.to_dict(), "limits": limits.to_dict(), "costs": costs.__dict__}
        if self.m.get("rules", rules) != rules:
            raise ValueError("las reglas de una prueba empezada no se cambian: usa otra carpeta")
        self.m.set("rules", rules)

    def mark(self, prices: dict[str, float], now: int, books=None):
        """Every price update: stops, daily limit and, when something filled, reconciliation."""
        before = len(self.x.state["fills"])
        self.x.tick(prices, now, books)
        self.m.now = now
        if self.x.state["positions"] or before:
            self.m.check_day(now, self.x.equity())
        else:
            self.m.check_day(now, self.x.state["cash"])
        if len(self.x.state["fills"]) != before or now - self.m.get("last_sync", 0) >= 60_000:
            self.m.sync(now)

    def on_bar(self, f: Features, i: int, now: int, paused=False) -> list[dict]:
        """Decisions with the candle i, already closed. Repeating it for the same candle does nothing."""
        p, cfg = f.p, self.cfg
        stamp = int(p.time[i])
        if self.m.get("last_bar", -1) >= stamp:
            return []
        for coin, q in self.m.positions().items():
            k, s = p.row(coin), 1 if q["size"] > 0 else -1
            since = np.searchsorted(p.time, q["opened"] // BAR * BAR)
            closes = p.close[k, since : i + 1]
            closes = closes[np.isfinite(closes)]
            if len(closes) and np.isfinite(f.atr[k, i]):
                best = max(q["entry"] * s, (closes * s).max()) * s
                level = best - s * cfg.trail_mult * f.atr[k, i]
                if level > 0:
                    self.m.raise_stop(coin, round_price(level, SIZE_DECIMALS[coin], -s))
        side, strength = breakouts(f, cfg.lookback, cfg.buffer)
        masks = signal_reasons(cfg, f, side)
        out, options = [], []
        for k, coin in enumerate(p.coins):
            if coin == "BTC" or not side[k, i]:
                continue
            why = next((n for n, m in masks.items() if m[k, i]), "")
            if why:
                out.append({"coin": coin, "side": int(side[k, i]), "result": why})
            else:
                s = int(side[k, i])
                options.append((-_rank(cfg, f, k, i, s, strength[k, i], []), tie_break(coin, stamp), k, s))
        for _, _, k, s in sorted(options):
            coin, price = p.coins[k], self.x.prices.get(p.coins[k])
            if paused:
                result = "en pausa"
            elif now - (stamp + BAR) > LATE:
                result = "tarde: la vela cerró hace más de 10 minutos"
            elif price is None:
                result = "sin precio"
            else:
                stop = initial_stop(cfg, f, k, i, s, price)
                gap = (price - stop) * s / f.atr[k, i]
                if not np.isfinite(gap) or not 0.25 <= gap <= 8:
                    result = "stop inválido"
                else:
                    result = self.m.enter(coin=coin, side=s, signal=stamp, stop=round_price(stop, SIZE_DECIMALS[coin], -s), now=now,
                                          price_time=self.x.state["time"])  # fmt: skip
            out.append({"coin": coin, "side": s, "result": result})
        for d in out:
            self.m.event("info", "signal", json.dumps(d | {"bar": stamp}, ensure_ascii=False))
        self.m.set("last_bar", stamp)
        return out

    def catch_up(self, coin: str, bars: list[tuple[int, float, float, float, float]]):
        """(time, open, high, low, close) of what happened while this program was off. A real stop would have worked."""
        for t, o, h, low, c in bars:
            stop = next((x for x in self.x.state["orders"].values() if x["coin"] == coin and x["kind"] == "stop" and x["status"] == "open"), None)
            if stop is None:
                return
            down = stop["way"] < 0
            if (o - stop["price"]) * stop["way"] >= 0:
                self.x.tick({coin: o}, t)
            elif (low <= stop["price"]) if down else (h >= stop["price"]):
                self.x.tick({coin: stop["price"]}, t)
            else:
                self.x.tick({coin: c}, t)
        self.m.sync(self.m.now)

    def report(self) -> dict:
        """What the page shows, rebuilt by the auditor from the fills."""
        fills, funding = self.m.ledger()
        held = self.m.positions()
        a = au.audit(capital=self.limits.capital, fills=fills, funding=funding, marks=self.x.prices, final_equity=self.x.equity(),
                     positions=[{"trade": q["trade"], "quantity": abs(q["size"])} for q in held.values()], max_positions=self.limits.positions)  # fmt: skip
        return {"as_of": self.x.state["time"], "start_equity": self.limits.capital, "equity": self.x.equity(), "cash": self.x.state["cash"],
                "positions": held, "prices": self.x.prices, "blocked": self.m.blocked(), "locked": self.m.locked(), "day_start": self.m.get("day_start"),
                "last_bar": self.m.get("last_bar"), "last_sync": self.m.get("last_sync"),
                "audit": {k: v for k, v in a.items() if k != "trades"}, "trades": a["trades"],
                "kills": self.m.rows("SELECT * FROM kills ORDER BY day"),
                "events": self.m.rows("SELECT * FROM events ORDER BY id DESC LIMIT 100")}  # fmt: skip


def control(root: Path) -> dict:
    """What the page asked for: `paused` stops new entries (stops keep working), `stop` ends the program."""
    try:
        return json.loads((Path(root) / "control.json").read_text())
    except (OSError, ValueError):
        return {}


def running(root: Path) -> bool:
    path = Path(root) / "run.lock"
    if not path.exists():
        return False
    with path.open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
    return False


def run(root: Path, cfg: Config, *, minutes: float | None = None, client: InfoClient | None = None, stream: Stream | None = None):
    root.mkdir(parents=True, exist_ok=True)
    lock = (root / "run.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        raise SystemExit("ya hay un programa usando esta cuenta de papel") from e
    client = client or InfoClient()
    markets = client.markets()
    for c in ALL:
        check_contract(c, markets.get(c, {}))
        if markets[c]["sz_decimals"] != SIZE_DECIMALS[c]:
            raise SystemExit(f"{c}: el exchange cambió la precisión; hay que revisar las reglas antes de seguir")
    paper = Paper(root, cfg, max_leverage={c: markets[c]["max_leverage"] for c in ALL})
    stream = stream or Stream(ALL).start()
    cache: dict[str, pd.DataFrame] = {}
    began, now = time.time(), int(time.time() * 1000)
    seen = paper.x.state["time"]
    paper.m.now = now
    if seen and now - seen > 120_000:
        for coin in list(paper.x.state["positions"]):
            rows = client.candles(coin, "1m", seen, now)
            paper.catch_up(coin, [(r["t"], *(float(r[k]) for k in "ohlc")) for r in rows if r["t"] > seen])
        paper.m.event("info", "resume", f"volvió tras {(now - seen) / 60_000:.0f} minutos sin funcionar")
    funded = seen // HOUR or now // HOUR
    next_try = shown = 0
    while minutes is None or time.time() - began < minutes * 60:
        now = int(time.time() * 1000)
        asked = control(root)
        if asked.get("stop"):
            break
        try:
            if time.time() - stream.received > 15:  # quiet socket: ask by the other way
                mids = client.post({"type": "allMids"})
                prices = {c: float(mids[c]) for c in ALL if c in mids}
            else:
                prices = dict(stream.prices)
            paper.mark(prices, now)
            if now // HOUR > funded and now % HOUR > 20_000:
                for coin in list(paper.x.state["positions"]):
                    oracle = client.markets()[coin]["oracle"]
                    opened = paper.m.positions()[coin]["opened"]
                    for r in client.funding(coin, max(opened + 1, funded * HOUR + 60_000), now):
                        paper.x.charge_funding(coin, float(r["fundingRate"]), oracle, r["time"])
                funded = now // HOUR
                paper.m.sync(now)
            due = now // BAR * BAR - BAR
            if paper.m.get("last_bar", -1) < due and now % BAR > 5_000 and now >= next_try:
                next_try = now + 20_000
                p = live_panel(client, now, cache)
                if p.time[-1] == due and np.isfinite(p.close[:, -1]).all():
                    books = {c: client.book(c) for c in ALL if c != "BTC"}
                    paper.mark({c: (b["bids"][0][0] + b["asks"][0][0]) / 2 for c, b in books.items()}, int(time.time() * 1000), books)
                    f = Features(p)
                    paper.on_bar(f, len(p.time) - 1, int(time.time() * 1000), paused=bool(asked.get("paused")))
                    write_json(root / "scanner.json", scanner(f, cfg))
            if now - shown > 10_000:
                shown = now
                write_json(root / "snapshot.json", paper.report())
        except Exception as e:  # noqa: BLE001 - a failed read must not kill the monitor; the stops live in the exchange
            paper.m.event("error", "loop", f"{type(e).__name__}: {e}"[:300])
            time.sleep(5)
        time.sleep(2)
    write_json(root / "snapshot.json", paper.report())
    return paper


def scanner(f: Features, cfg: Config, i: int | None = None) -> dict:
    """State of every coin at the last closed candle."""
    p = f.p
    i = len(p.time) - 1 if i is None else i
    side, _ = breakouts(f, cfg.lookback, cfg.buffer)
    masks = signal_reasons(cfg, f, side)
    top, bottom = f.range(cfg.lookback)
    models = {m: f.btc(m) for m in ("A", "B", "C", "D")}
    d = models.get(cfg.btc, f.btc(cfg.btc))
    turns = np.flatnonzero(np.diff(d[: i + 1]))
    num = lambda v: float(v) if np.isfinite(v) else None  # noqa: E731
    coins = []
    for k, c in enumerate(p.coins):
        if c == "BTC":
            continue
        a, x = f.atr_before[k, i] * cfg.buffer, p.close[k, i]
        up, down = top[k, i] + a, bottom[k, i] - a
        coins.append({"coin": c, "price": num(x), "range_high": num(top[k, i]), "range_low": num(bottom[k, i]), "atr": num(f.atr[k, i]),
                      "buy_above": num(up), "sell_below": num(down), "to_buy": num(up / x - 1), "to_sell": num(down / x - 1),
                      "expansion": num(f.expansion[k, i]), "volume_expansion": num(f.volume_expansion[k, i]), "funding_8h": num(p.rate8h[k, i]),
                      "side": int(side[k, i]), "reason": next((n for n, m in masks.items() if m[k, i]), "") if side[k, i] else ""})  # fmt: skip
    b = p.row("BTC")
    return {"bar": int(p.time[i]), "btc": {"price": num(p.close[b, i]), "direction": int(d[i]), "models": {m: int(v[i]) for m, v in models.items()},
            "since": int(p.time[turns[-1] + 1]) if len(turns) else None}, "coins": coins}  # fmt: skip


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("command", choices=["run"])
    a.add_argument("--minutes", type=float)
    a.add_argument("--root", type=Path, default=ROOT / "paper")
    args = a.parse_args()
    run(args.root, Config(), minutes=args.minutes)
