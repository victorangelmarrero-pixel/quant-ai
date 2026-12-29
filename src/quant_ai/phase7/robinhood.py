"""Authenticated Robinhood Crypto market data with a fixed HTTPS origin."""

import base64
import http.client
import json
import re
import subprocess
import time
from collections import deque
from math import isfinite
from threading import Lock
from urllib.parse import urlencode

HOST = "trading.robinhood.com"
BEST = "/api/v1/crypto/marketdata/best_bid_ask/"
ESTIMATED = "/api/v1/crypto/marketdata/estimated_price/"
PAIRS = "/api/v1/crypto/trading/trading_pairs/"
PATHS = frozenset({BEST, ESTIMATED, PAIRS})
MAX_RESPONSE = 512_000
COOLDOWNS = (60, 5 * 60, 15 * 60, 60 * 60)


class QuoteError(ValueError):
    pass


def _keychain(account):
    try:
        result = subprocess.run(
            ["security", "find-generic-password", "-s", "QuantAI-Robinhood", "-a", account, "-w"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    raise QuoteError("Robinhood Keychain credential unavailable")


def _check_target(target):
    if target.partition("?")[0] not in PATHS or "#" in target or any(ord(char) <= 32 for char in target):
        raise QuoteError("Robinhood market-data route refused")


def _https(target, headers):
    _check_target(target)
    connection = http.client.HTTPSConnection(HOST, timeout=5)
    connection.set_debuglevel(0)
    try:
        connection.request("GET", target, headers=headers)
        with connection.getresponse() as response:
            return response.status, response.read(MAX_RESPONSE + 1) if response.status == 200 else b""
    finally:
        connection.close()


class RateLimit:
    def __init__(self, clock=time.monotonic, sleep=time.sleep):
        self._clock = clock
        self._sleep = sleep
        self._attempts = deque()
        self._lock = Lock()

    def acquire(self):
        with self._lock:
            while self._attempts and len(self._attempts) >= 30:
                remaining = 60 - (self._clock() - self._attempts[0])
                if remaining <= 0:
                    self._attempts.popleft()
                else:
                    self._sleep(remaining)
            self._attempts.append(self._clock())


_RATE = RateLimit()


class Robinhood:
    def __init__(
        self,
        *,
        credential=_keychain,
        transport=_https,
        clock=time.time,
        sleep=time.sleep,
        rate=_RATE,
        monotonic=time.monotonic,
    ):
        self._credential = credential
        self._transport = transport
        self._clock = clock
        self._sleep = sleep
        self._rate = rate
        self._stopped = False
        self._monotonic = monotonic
        self._retry_at = 0
        self._cooldown_level = 0
        self._lock = Lock()

    def _attempt(self, target):
        _check_target(target)
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        except ImportError:
            raise QuoteError("Robinhood signing requires the cryptography package") from None
        try:
            api_key = self._credential("api_key")
            seed = base64.b64decode(self._credential("private_key"), validate=True)
            if not api_key or any(ord(char) < 33 or ord(char) > 126 for char in api_key):
                raise ValueError
            signer = Ed25519PrivateKey.from_private_bytes(seed)
            self._rate.acquire()
            stamp = str(int(self._clock()))
            signature = signer.sign((api_key + stamp + target + "GET").encode())
        except Exception:
            return "setup_failed", b""
        try:
            return self._transport(
                target,
                {
                    "x-api-key": api_key,
                    "x-timestamp": stamp,
                    "x-signature": base64.b64encode(signature).decode("ascii"),
                },
            )
        except Exception:
            return None, b""

    def _request(self, method, path, params, parse):
        if method != "GET" or path not in PATHS:
            raise QuoteError("Robinhood market-data route refused")
        with self._lock:
            if self._stopped:
                raise QuoteError("Robinhood market-data access stopped")
            if self._monotonic() < self._retry_at:
                raise QuoteError("Robinhood market-data cooldown active")
            target = path + "?" + urlencode(params)
            retried_auth = retried_transient = False
            for _ in range(3):
                status, body = self._attempt(target)
                if status == 200:
                    try:
                        rows = json.loads(body)["results"] if len(body) <= MAX_RESPONSE else None
                        if isinstance(rows, list):
                            result = parse(rows)
                            self._retry_at = 0
                            self._cooldown_level = 0
                            return result
                    except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
                        pass
                    finally:
                        body = rows = None
                    raise QuoteError("Robinhood market-data response invalid or incomplete")
                body = None
                if status == 403:
                    self._stopped = True
                    raise QuoteError(f"Robinhood market-data access stopped (HTTP {status})")
                if status == 401 and not retried_auth:
                    retried_auth = True
                    self._sleep(1)
                    continue
                if status in {401, 429}:
                    delay = COOLDOWNS[self._cooldown_level]
                    self._cooldown_level = min(self._cooldown_level + 1, len(COOLDOWNS) - 1)
                    self._retry_at = self._monotonic() + delay
                    raise QuoteError(f"Robinhood market-data cooldown for {delay} seconds (HTTP {status})")
                if status == "setup_failed":
                    raise QuoteError("Robinhood credentials, signing or rate limiter unavailable")
                if status not in {None, 500, 502, 503, 504} or retried_transient:
                    break
                retried_transient = True
                self._sleep(1)
        raise QuoteError("Robinhood market-data request failed")

    @staticmethod
    def _symbols(symbols):
        if (
            not symbols
            or len(symbols) > 20
            or any(not re.fullmatch(r"[A-Z0-9]{1,12}/USD", symbol) for symbol in symbols)
        ):
            raise QuoteError("Invalid market-data symbols")
        return {symbol.replace("/", "-"): symbol for symbol in symbols}

    def best_bid_ask(self, symbols):
        from quant_ai.phase7.quotes import BidAsk

        requested = self._symbols(symbols)

        def parse(rows):
            quotes = {
                requested[row["symbol"]]: BidAsk(
                    float(row["bid_inclusive_of_sell_spread"]), float(row["ask_inclusive_of_buy_spread"])
                )
                for row in rows
            }
            if len(quotes) != len(rows) or len(quotes) != len(requested):
                raise ValueError
            return quotes

        return self._request("GET", BEST, [("symbol", symbol) for symbol in requested], parse)

    def estimated_price(self, symbol, side, quantity):
        requested = self._symbols((symbol,))
        if side not in {"bid", "ask", "both"} or not re.fullmatch(r"(?:[0-9]+)(?:\.[0-9]+)?", str(quantity)):
            raise QuoteError("Invalid estimated-price parameters")
        return self._request(
            "GET",
            ESTIMATED,
            [("symbol", next(iter(requested))), ("side", side), ("quantity", quantity)],
            lambda rows: _market_fields(rows, requested, ("price", "quantity")),
        )

    def trading_pairs(self, symbols):
        requested = self._symbols(symbols)
        return self._request(
            "GET",
            PAIRS,
            [("symbol", symbol) for symbol in requested],
            lambda rows: _market_fields(rows, requested, ("min_order_size", "max_order_size")),
        )


def _market_fields(rows, requested, fields):
    result = []
    for row in rows:
        numeric = {field: float(row[field]) for field in fields}
        if not all(isfinite(value) and value > 0 for value in numeric.values()):
            raise ValueError
        result.append({"symbol": requested[row["symbol"]], **numeric})
    if not result or {row["symbol"] for row in result} != set(requested.values()):
        raise ValueError
    return result
