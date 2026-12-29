"""Simulated exchange: the other side of the paper account and of the fault tests. It cannot reach a real market.

It keeps its own state, apart from the bot's database, so a bot that crashes finds here what really happened.
"""

from __future__ import annotations

import json
import math
from collections import deque
from pathlib import Path

from quant_ai.hyper.rules import MIN_NOTIONAL, SIZE_DECIMALS, Costs, valid_size


class ExchangeError(Exception):
    """The exchange answered no. The order does not exist."""


class RateLimited(ExchangeError):
    pass


class Disconnected(Exception):
    """No answer. The order may or may not exist."""


class SimExchange:
    def __init__(self, *, capital=10_000.0, costs=Costs(), path: Path | None = None, decimals=None):  # noqa: B008
        self.costs, self.path, self.decimals = costs, Path(path) if path else None, decimals or SIZE_DECIMALS
        self.state = {"cash": capital, "orders": {}, "positions": {}, "fills": [], "funding": [], "funded": {}, "time": 0}
        self.prices: dict[str, float] = {}
        self.books: dict[str, dict] = {}
        self.faults: deque[tuple[str, str, object]] = deque()  # (method, fault, value), used once each, in order
        self.online = True
        self.calls: list[str] = []
        if self.path and self.path.exists():
            self.state = json.loads(self.path.read_text())

    # ------------------------------------------------------------ faults
    def fail(self, method: str, fault: str, value=None):
        self.faults.append((method, fault, value))

    def _fault(self, method: str):
        self.calls.append(method)
        if not self.online:
            raise Disconnected(method)
        for x in self.faults:
            if x[0] == method:
                self.faults.remove(x)
                if x[1] == "rate_limit":
                    raise RateLimited("429")
                if x[1] == "before":
                    raise Disconnected(method)
                return x[1], x[2]
        return None, None

    def _save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state))
            tmp.replace(self.path)

    # ------------------------------------------------------------ orders
    def submit(self, order: dict) -> dict:
        """`order`: cloid, coin, way (+1 buy), quantity, kind (market, limit, stop), price, reduce_only."""
        fault, value = self._fault("submit")
        if fault == "reject":
            raise ExchangeError(str(value or "rechazada"))
        o, orders = dict(order), self.state["orders"]
        if o["cloid"] in orders:
            raise ExchangeError("identificador repetido")
        if o["coin"] not in self.prices:
            raise ExchangeError("moneda sin precio")
        if not valid_size(o["quantity"], self.decimals.get(o["coin"], 3)):
            raise ExchangeError("cantidad con precisión inválida")
        if o["quantity"] * self.prices[o["coin"]] < MIN_NOTIONAL and not o["reduce_only"]:
            raise ExchangeError("menor que el mínimo")
        if o["reduce_only"]:
            held = self.state["positions"].get(o["coin"], {}).get("size", 0.0)
            if held * o["way"] >= 0:
                raise ExchangeError("reduce-only sin posición contraria")
        o |= {"status": "open", "filled": 0.0, "time": self.state["time"]}
        orders[o["cloid"]] = o
        if o["kind"] == "market":
            part = float(value) if fault == "partial" else 1.0
            quantity = o["quantity"]
            if part < 1:
                unit = 10 ** self.decimals.get(o["coin"], 3)
                quantity = math.floor(quantity * part * unit) / unit
            self._fill(o, quantity, self._price(o["coin"], o["way"], quantity))
            if fault != "partial":
                o["status"] = "filled"
            elif value != "rest":
                o["status"] = "canceled" if o["filled"] < o["quantity"] else "filled"  # immediate or cancel
        self._save()
        if fault == "after":
            raise Disconnected("submit")
        return {"cloid": o["cloid"], "status": o["status"], "filled": o["filled"]}

    def _price(self, coin: str, way: int, quantity: float) -> float:
        """Walk the real book when there is one. Never better than the assumed cost, so paper is not optimistic."""
        assumed = self.prices[coin] * (1 + way * self.costs.slip)
        book = self.books.get(coin)
        if not book:
            return assumed
        left, paid = quantity, 0.0
        for px, size in book["asks" if way > 0 else "bids"]:
            take = min(left, size)
            left, paid = left - take, paid + take * px
            if left <= 1e-12:
                walked = paid / quantity
                return max(walked, assumed) if way > 0 else min(walked, assumed)
        worst = self.prices[coin] * (1 + way * self.costs.stop_slip * 2)  # deeper than the visible book
        return max(worst, assumed) if way > 0 else min(worst, assumed)

    def _fill(self, o: dict, quantity: float, price: float):
        if o["reduce_only"]:
            quantity = min(quantity, abs(self.state["positions"].get(o["coin"], {}).get("size", 0.0)))
        if quantity <= 0:
            return
        fee = quantity * price * self.costs.fee
        self.state["cash"] += -o["way"] * quantity * price - fee
        o["filled"] = round(o["filled"] + quantity, 10)
        self.state["fills"].append({"id": f"f{len(self.state['fills']) + 1}", "cloid": o["cloid"], "coin": o["coin"], "way": o["way"],
                                    "quantity": quantity, "price": price, "fee": fee, "time": self.state["time"],
                                    "slip_cost": abs(price - self.prices[o["coin"]]) * quantity})  # fmt: skip
        q = self.state["positions"].setdefault(o["coin"], {"size": 0.0})
        q["size"] = round(q["size"] + o["way"] * quantity, 10)
        if q["size"] == 0:
            del self.state["positions"][o["coin"]]
            for x in self.state["orders"].values():  # reduce-only orders die with the position
                if x["coin"] == o["coin"] and x["reduce_only"] and x["status"] == "open" and x is not o:
                    x["status"] = "canceled"

    def cancel(self, cloid: str) -> str:
        fault, _ = self._fault("cancel")
        o = self.state["orders"].get(cloid)
        if o is None:
            raise ExchangeError("orden desconocida")
        if o["status"] == "open":
            o["status"] = "canceled"
        self._save()
        if fault == "after":
            raise Disconnected("cancel")
        return o["status"]

    # ------------------------------------------------------------ reading
    def query(self, cloid: str) -> dict | None:
        """What happened to one order. None means the exchange never saw it."""
        self._fault("query")
        o = self.state["orders"].get(cloid)
        return dict(o) if o else None

    def open_orders(self) -> list[dict]:
        self._fault("open_orders")
        return [dict(o) for o in self.state["orders"].values() if o["status"] == "open"]

    def positions(self) -> dict[str, float]:
        self._fault("positions")
        return {k: v["size"] for k, v in self.state["positions"].items()}

    def fills(self) -> list[dict]:
        fault, _ = self._fault("fills")
        out = [dict(x) for x in self.state["fills"]]
        return out + out[-1:] if fault == "duplicate" else out[::-1] if fault == "reversed" else out

    def funding(self) -> list[dict]:
        return [dict(x) for x in self.state["funding"]]

    def equity(self) -> float:
        return self.state["cash"] + sum(v["size"] * self.prices[k] for k, v in self.state["positions"].items())

    def account(self) -> dict:
        self._fault("account")
        return {"mode": "standard", "collateral": "USDC", "position_mode": "one-way", "marginSummary": {"accountValue": self.equity()}}

    # ------------------------------------------------------------ market
    def tick(self, prices: dict[str, float], time: int, books: dict | None = None):
        """New prices. Resting stops work here, on the exchange's side, even when the bot is down."""
        for k, v in prices.items():
            if not (v > 0 and math.isfinite(v)):
                raise ValueError(f"precio inválido de {k}: {v}")
        self.prices |= prices
        self.books = books or {}
        self.state["time"] = time
        for o in list(self.state["orders"].values()):
            if o["status"] != "open" or o["coin"] not in prices:
                continue
            now, way = prices[o["coin"]], o["way"]
            if o["kind"] == "stop" and (now - o["price"]) * way >= 0:
                # A sell stop fires at or below its price. A gap fills at the worse current price.
                self._fill(o, o["quantity"], now * (1 + way * self.costs.stop_slip))
                o["status"] = "filled"
            elif o["kind"] == "limit" and (now - o["price"]) * way <= 0:
                self._fill(o, o["quantity"] - o["filled"], o["price"])
                o["status"] = "filled"
        self._save()

    def charge_funding(self, coin: str, rate: float, oracle: float, stamp: int):
        """One payment per coin and hour: repeating it does nothing. Positive rate: longs pay shorts."""
        if self.state["funded"].get(coin, -1) >= stamp:
            return
        self.state["funded"][coin] = stamp
        size = self.state["positions"].get(coin, {}).get("size", 0.0)
        if size:
            amount = -size * oracle * rate
            self.state["cash"] += amount
            self.state["funding"].append({"coin": coin, "time": stamp, "amount": amount, "rate": rate})
        self._save()
