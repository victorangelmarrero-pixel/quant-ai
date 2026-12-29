"""Live prices over Hyperliquid's public WebSocket, with reconnection. Read only: it subscribes and nothing else."""

from __future__ import annotations

import json
import threading
import time

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from quant_ai.hyper.client import WS_URL


class Stream:
    """Keeps the last mid price of each coin and when it arrived. Whoever reads decides if it is too old."""

    def __init__(self, coins, *, url=WS_URL, connector=connect, silence=30.0):
        self.coins, self.url, self.connector, self.silence = tuple(coins), url, connector, silence
        self.prices: dict[str, float] = {}
        self.received = 0.0
        self.reconnections = 0
        self.stop = threading.Event()

    def start(self) -> Stream:
        threading.Thread(target=self.run, daemon=True).start()
        return self

    def run(self):
        wait = 1.0
        while not self.stop.is_set():
            try:
                with self.connector(self.url, open_timeout=10) as ws:
                    ws.send(json.dumps({"method": "subscribe", "subscription": {"type": "allMids"}}))
                    while not self.stop.is_set():
                        self.handle(ws.recv(timeout=self.silence))
                        wait = 1.0
            except (OSError, TimeoutError, WebSocketException):
                self.reconnections += 1
                self.stop.wait(wait)
                wait = min(wait * 2, 60)

    def handle(self, text: str | bytes):
        try:
            message = json.loads(text)
            if message.get("channel") != "allMids":
                return
            mids = message["data"]["mids"]
            new = {c: float(mids[c]) for c in self.coins if c in mids}
        except (ValueError, KeyError, TypeError, AttributeError):
            return  # a damaged message is dropped; the age of the last good one keeps growing
        if new and all(v > 0 for v in new.values()):
            self.prices |= new
            self.received = time.time()
