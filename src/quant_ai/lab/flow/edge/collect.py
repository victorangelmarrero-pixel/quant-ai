"""Record public order-book messages with their arrival time. Market data only: no keys, no account, no orders.

Each line is [arrival in local nanoseconds, venue, raw message]. Replay reads the same lines, so a study on a recording
sees exactly what this computer saw and when it saw it.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import re
import time
from pathlib import Path

import httpx
import websockets

from quant_ai.lab.guard import battery_low, hourly_pause

COINS = ("BTC", "ETH", "SOL")
COINBASE, BINANCE = "wss://ws-feed.exchange.coinbase.com", "wss://stream.binance.us:9443/stream?streams="
CLOCKS = {
    "coinbase": ("https://api.exchange.coinbase.com/time", lambda j: float(j["epoch"])),
    "binance.us": ("https://api.binance.us/api/v3/time", lambda j: j["serverTime"] / 1e3),
}


async def _listen(url, hello, venue, put, until):
    while time.time() < until:
        if hourly_pause() or battery_low():
            await asyncio.sleep(5)
            continue
        try:
            async with websockets.connect(url, max_size=None, open_timeout=15) as ws:
                if hello:
                    await ws.send(json.dumps(hello))
                put(venue, json.dumps({"local": "conectado"}))
                while time.time() < until and not hourly_pause():
                    message = await asyncio.wait_for(ws.recv(), 30)
                    put(venue, message)
        except (OSError, TimeoutError, websockets.WebSocketException) as error:
            put(venue, json.dumps({"local": "caída", "error": type(error).__name__}))
            await asyncio.sleep(3)


async def _clocks(put, until, every=5.0):
    """Round trips on a warm connection, and where each server's clock stands against ours."""
    async with httpx.AsyncClient(timeout=10, limits=httpx.Limits(keepalive_expiry=60)) as http:
        while time.time() < until:
            if not hourly_pause():
                for venue, (url, read) in CLOCKS.items():
                    try:
                        a, m = time.time(), time.perf_counter()
                        r = await http.get(url)
                        trip = time.perf_counter() - m
                        put("reloj", json.dumps({"venue": venue, "sent": a, "trip": trip, "server": read(r.json()), "ok": r.status_code == 200}))
                    except (httpx.HTTPError, KeyError, ValueError) as error:
                        put("reloj", json.dumps({"venue": venue, "error": type(error).__name__}))
            await asyncio.sleep(every)


async def _own_clock(put, until, every=120.0):
    """Our clock against Apple's time server, in seconds to add to ours. macOS only; elsewhere it stays unknown."""
    while time.time() < until:
        try:
            p = await asyncio.create_subprocess_exec("sntp", "time.apple.com", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            text = (await asyncio.wait_for(p.communicate(), 20))[0].decode()
            found = re.search(r"([+-]\d+\.\d+) \+/- (\d+\.\d+)", text)
            if found:
                put("reloj", json.dumps({"venue": "ntp", "offset": float(found[1]), "error": float(found[2])}))
        except (OSError, TimeoutError):
            pass
        await asyncio.sleep(every)


async def record(folder: Path, seconds: float, coins=COINS):
    folder.mkdir(parents=True, exist_ok=True)
    path, until = folder / f"{time.strftime('%Y%m%d-%H%M%S')}.jsonl.gz", time.time() + seconds
    with gzip.open(path, "at", compresslevel=3) as f:

        def put(venue, raw):
            f.write(f"[{time.time_ns()},{json.dumps(venue)},{raw if isinstance(raw, str) else raw.decode()}]\n")

        products = [f"{c}-USD" for c in coins]
        hello = {"type": "subscribe", "product_ids": products, "channels": ["level2_batch", "matches"]}
        streams = "/".join(f"{c.lower()}usdt@{k}" for c in coins for k in ("bookTicker", "trade", "depth10@100ms"))
        await asyncio.gather(_listen(COINBASE, hello, "coinbase", put, until), _listen(BINANCE + streams, None, "binance.us", put, until),
                             _clocks(put, until), _own_clock(put, until))  # fmt: skip
    return path


def replay(path: Path):
    """Yield (arrival_ns, venue, message). A recording cut in half by a stop is read up to its last whole line."""
    with gzip.open(path, "rt") as f:
        try:
            for line in f:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    return
        except EOFError:
            return


if __name__ == "__main__":
    import os
    import sys

    from quant_ai.lab.data import lab_root

    try:
        os.nice(10)
    except OSError:
        pass
    print(asyncio.run(record(lab_root() / "edge" / "raw", float(sys.argv[1]))))
