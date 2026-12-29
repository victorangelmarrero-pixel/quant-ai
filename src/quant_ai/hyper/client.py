"""Read-only client for Hyperliquid's public `info` endpoint. It has no signing code and cannot send an order.

Documentation: https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint
Facts used: only the latest 5000 candles are served; time ranges return pages of 500 funding rows; every IP has a
weight budget of 1200 per minute (candles and metadata cost 20, books 2, plus one unit per 20 or 60 rows).
"""

from __future__ import annotations

import time
from collections import deque

import httpx

URL = "https://api.hyperliquid.xyz/info"
WS_URL = "wss://api.hyperliquid.xyz/ws"
LIGHT = {"l2Book", "allMids"}


class RateLimit:
    """Sliding one-minute budget. `take` waits, so the limit is never crossed by this process."""

    def __init__(self, per_minute=900, clock=time.monotonic, sleep=time.sleep):
        self.limit, self.clock, self.sleep = per_minute, clock, sleep
        self.used: deque[tuple[float, int]] = deque()

    def take(self, weight: int):
        while True:
            now = self.clock()
            while self.used and now - self.used[0][0] >= 60:
                self.used.popleft()
            if not self.used or sum(w for _, w in self.used) + weight <= self.limit:
                self.used.append((now, weight))
                return
            self.sleep(max(60 - (now - self.used[0][0]), 0.05))


class InfoClient:
    def __init__(self, *, http: httpx.Client | None = None, limit: RateLimit | None = None, retries=4, sleep=time.sleep):
        self.http = http or httpx.Client(timeout=20)
        self.limit, self.retries, self.sleep = limit or RateLimit(), retries, sleep

    def post(self, body: dict, extra_weight=0):
        """Reads are safe to repeat. After the last retry the error goes up: a missing answer is never invented."""
        error: Exception | None = None
        for attempt in range(self.retries):
            self.limit.take((2 if body["type"] in LIGHT else 20) + extra_weight)
            try:
                r = self.http.post(URL, json=body)
                if r.status_code == 429 or r.status_code >= 500:
                    error = httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                else:
                    r.raise_for_status()
                    return r.json()
            except httpx.TransportError as e:
                error = e
            self.sleep(2**attempt)
        raise error  # type: ignore[misc]

    def candles(self, coin: str, interval: str, start: int, end: int) -> list[dict]:
        req = {"coin": coin, "interval": interval, "startTime": start, "endTime": end}
        return self.post({"type": "candleSnapshot", "req": req}, extra_weight=84)

    def funding(self, coin: str, start: int, end: int | None = None) -> list[dict]:
        out: list[dict] = []
        while True:
            page = self.post({"type": "fundingHistory", "coin": coin, "startTime": start}
                             | ({"endTime": end} if end else {}), extra_weight=25)  # fmt: skip
            out += page
            if len(page) < 500:
                return out
            start = page[-1]["time"] + 1

    def predicted_funding(self) -> dict[str, float]:
        """Rate per hour that Hyperliquid expects to charge next."""
        rows = self.post({"type": "predictedFundings"})
        return {coin: float(v["fundingRate"]) for coin, venues in rows for name, v in venues if name == "HlPerp" and v}

    def markets(self) -> dict[str, dict]:
        """Precision, leverage, mark, oracle, funding, open interest and volume of every listed perpetual."""
        meta, contexts = self.post({"type": "metaAndAssetCtxs"})
        tables = dict(meta["marginTables"])
        out = {}
        for a, x in zip(meta["universe"], contexts, strict=True):
            num = lambda k, x=x: None if x.get(k) is None else float(x[k])  # noqa: E731
            out[a["name"]] = {
                "sz_decimals": a["szDecimals"], "max_leverage": a["maxLeverage"], "delisted": bool(a.get("isDelisted")),
                "margin_tiers": tables.get(a["marginTableId"], {}).get("marginTiers"),
                "mark": num("markPx"), "oracle": num("oraclePx"), "mid": num("midPx"), "funding_hour": num("funding"),
                "open_interest": num("openInterest"), "volume_24h": num("dayNtlVlm"),
            }  # fmt: skip
        return out

    def book(self, coin: str) -> dict:
        r = self.post({"type": "l2Book", "coin": coin})
        side = lambda k: [(float(q["px"]), float(q["sz"])) for q in r["levels"][k]]  # noqa: E731
        return {"time": r["time"], "bids": side(0), "asks": side(1)}
