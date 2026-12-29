"""Order state machine: persist first, send once, and ask before believing.

Everything that would be needed after a crash is in SQLite before the exchange hears about it. While the fate of any
order is unknown, no new exposure is allowed. Protective stops are never cancelled by the daily lock.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from quant_ai.hyper.exchange import Disconnected, ExchangeError, RateLimited, SimExchange
from quant_ai.hyper.rules import SIZE_DECIMALS, Costs, Limits, account_equity, size_position, valid_size

DAY = 86_400_000
MOVES = {
    "CREATED": {"RISK_VALIDATED", "REJECTED"},
    "RISK_VALIDATED": {"SUBMISSION_PENDING", "REJECTED", "CANCELLED"},
    "SUBMISSION_PENDING": {"SUBMITTED", "ACKNOWLEDGMENT_UNKNOWN", "REJECTED", "CANCELLED"},
    "SUBMITTED": {"PARTIALLY_FILLED", "FILLED", "CANCEL_PENDING", "CANCELLED", "REJECTED", "RECONCILIATION_REQUIRED"},
    "ACKNOWLEDGMENT_UNKNOWN": {"SUBMITTED", "PARTIALLY_FILLED", "FILLED", "CANCELLED", "RECONCILIATION_REQUIRED"},
    "PARTIALLY_FILLED": {"FILLED", "CANCEL_PENDING", "CANCELLED", "PROTECTION_PENDING", "RECONCILIATION_REQUIRED"},
    "FILLED": {"PROTECTION_PENDING", "CLOSED", "RECONCILIATION_REQUIRED"},
    "PROTECTION_PENDING": {"PROTECTED", "CLOSED", "RECONCILIATION_REQUIRED"},
    "PROTECTED": {"PROTECTION_PENDING", "CLOSED", "RECONCILIATION_REQUIRED"},
    "CANCEL_PENDING": {"CANCELLED", "PARTIALLY_FILLED", "FILLED", "RECONCILIATION_REQUIRED"},
    "RECONCILIATION_REQUIRED": {"SUBMITTED", "PARTIALLY_FILLED", "FILLED", "PROTECTION_PENDING", "CANCELLED", "CLOSED"},
    "CANCELLED": set(), "REJECTED": set(), "CLOSED": set(),
}  # fmt: skip
UNSURE = ("SUBMISSION_PENDING", "ACKNOWLEDGMENT_UNKNOWN", "CANCEL_PENDING", "RECONCILIATION_REQUIRED")
WAITING = ("CREATED", "RISK_VALIDATED", "SUBMISSION_PENDING", "SUBMITTED", "ACKNOWLEDGMENT_UNKNOWN", "CANCEL_PENDING")
HOLDING = ("PARTIALLY_FILLED", "FILLED", "PROTECTION_PENDING", "PROTECTED")
SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (cloid TEXT PRIMARY KEY, trade TEXT NOT NULL, coin TEXT NOT NULL, role TEXT NOT NULL,
  way INTEGER NOT NULL, quantity REAL NOT NULL, price REAL, kind TEXT NOT NULL, state TEXT NOT NULL, filled REAL NOT NULL DEFAULT 0,
  risk REAL NOT NULL DEFAULT 0, stop REAL, created INTEGER NOT NULL, note TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_entry_per_signal ON orders(trade) WHERE role='entry';
CREATE TABLE IF NOT EXISTS fills (id TEXT PRIMARY KEY, cloid TEXT NOT NULL, trade TEXT NOT NULL, coin TEXT NOT NULL, way INTEGER NOT NULL,
  quantity REAL NOT NULL, price REAL NOT NULL, fee REAL NOT NULL, slip_cost REAL NOT NULL, time INTEGER NOT NULL, opening INTEGER NOT NULL,
  kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS funding (coin TEXT NOT NULL, time INTEGER NOT NULL, trade TEXT NOT NULL, amount REAL NOT NULL, rate REAL NOT NULL,
  PRIMARY KEY (coin, time));
CREATE TABLE IF NOT EXISTS flags (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time INTEGER NOT NULL, level TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kills (day INTEGER PRIMARY KEY, time INTEGER NOT NULL, equity REAL NOT NULL, day_start REAL NOT NULL, worst REAL NOT NULL,
  prevented INTEGER NOT NULL DEFAULT 0, open TEXT NOT NULL);
"""


class CorruptState(Exception):
    pass


class Machine:
    def __init__(self, path: Path, exchange: SimExchange, *, limits=Limits(), costs=Costs(), protect_timeout=60_000,  # noqa: B008
                 stale_after=120_000, max_leverage=None):  # fmt: skip
        self.path, self.x, self.limits, self.costs = Path(path), exchange, limits, costs
        self.protect_timeout, self.stale_after, self.max_leverage = protect_timeout, stale_after, max_leverage or {}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.now = 0
        self.rebuilt = False
        try:
            self._open()
        except (sqlite3.DatabaseError, CorruptState):
            # Keep the damaged file for study, start a new one and take the truth from the exchange.
            self.db.close()
            n = 1
            while (aside := self.path.with_suffix(f".damaged-{n}")).exists():
                n += 1
            self.path.rename(aside)
            for tail in ("-wal", "-shm"):
                Path(str(self.path) + tail).unlink(missing_ok=True)
            self._open()
            self.rebuilt = True
            self.set("entries_off", "la base local estaba dañada; hace falta reconciliar")
            self.event("error", "corrupt", f"base dañada guardada como {aside.name}")

    def _open(self):
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        if self.db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise CorruptState
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)

    # ------------------------------------------------------------ small helpers
    def rows(self, sql: str, *v) -> list[dict]:
        return [dict(r) for r in self.db.execute(sql, v)]

    def get(self, name: str, default=None):
        r = self.rows("SELECT value FROM flags WHERE name=?", name)
        return json.loads(r[0]["value"]) if r else default

    def set(self, name: str, value):
        self.db.execute("INSERT INTO flags VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (name, json.dumps(value)))

    def event(self, level: str, kind: str, text: str):
        self.db.execute("INSERT INTO events (time,level,kind,text) VALUES (?,?,?,?)", (self.now, level, kind, text))

    def order(self, cloid: str) -> dict:
        return self.rows("SELECT * FROM orders WHERE cloid=?", cloid)[0]

    def move(self, cloid: str, state: str, note: str | None = None):
        old = self.order(cloid)["state"]
        if old == state:
            return
        if state not in MOVES[old]:
            raise ValueError(f"cambio de estado imposible: {old} a {state}")
        self.db.execute("UPDATE orders SET state=?, note=COALESCE(?,note) WHERE cloid=?", (state, note, cloid))

    @staticmethod
    def identifier(trade: str, role: str, n=0) -> str:
        """The same intention always gives the same identifier (128 bits, the format Hyperliquid uses)."""
        return "0x" + hashlib.sha256(f"{trade}|{role}|{n}".encode()).hexdigest()[:32]

    # ------------------------------------------------------------ what we hold, from our own fills
    def positions(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for r in self.rows("SELECT trade, coin, SUM(way*quantity) size, SUM(CASE WHEN opening THEN quantity*price END) paid,"
                           "SUM(CASE WHEN opening THEN quantity END) bought, MIN(time) opened FROM fills GROUP BY trade"):  # fmt: skip
            if abs(r["size"]) > 1e-9:
                e = self.rows("SELECT * FROM orders WHERE trade=? AND role='entry'", r["trade"])
                out[r["coin"]] = {"trade": r["trade"], "size": round(r["size"], 10), "entry": r["paid"] / r["bought"], "opened": r["opened"],
                                  "stop": e[0]["stop"] if e else None, "cloid": e[0]["cloid"] if e else None}  # fmt: skip
        return out

    def unsure(self) -> list[dict]:
        return self.rows(f"SELECT * FROM orders WHERE state IN ({','.join('?' * len(UNSURE))})", *UNSURE)

    def blocked(self) -> str:
        """Why no new exposure is allowed now, or an empty string."""
        if self.get("entries_off"):
            return self.get("entries_off")
        if self.locked():
            return "límite diario activo"
        if self.unsure():
            return "hay una orden sin confirmar"
        if self.get("mismatch"):
            return "las posiciones no coinciden con el exchange"
        return ""

    # ------------------------------------------------------------ entries
    def enter(self, *, coin: str, side: int, signal: int, stop: float, now: int, price_time: int, price: float | None = None) -> str:
        """Returns the order state, or the rejection reason. One signal can create one entry, for ever."""
        self.now = now
        trade = f"{coin}-{signal}"
        cloid = self.identifier(trade, "entry")
        if self.rows("SELECT 1 FROM orders WHERE cloid=?", cloid):
            return self._refuse(coin, "señal repetida")
        if why := self.blocked():
            if self.locked():
                self.db.execute("UPDATE kills SET prevented=prevented+1 WHERE day=?", (now // DAY,))
            return self._refuse(coin, why)
        if now - price_time > self.stale_after:
            return self._refuse(coin, "precio viejo")
        held = self.positions()
        waiting = [o for o in self.rows("SELECT * FROM orders WHERE role='entry'") if o["state"] in WAITING]
        if coin in held or any(o["coin"] == coin for o in waiting):
            return self._refuse(coin, "ya hay posición u orden en esa moneda")
        if len(held) + len(waiting) >= self.limits.positions:
            return self._refuse(coin, "máximo de posiciones")
        try:
            equity = account_equity(self.x.account())
        except Disconnected:
            return self._refuse(coin, "sin conexión para leer la cuenta")
        entry = self.x.prices.get(coin)
        if entry is None:
            return self._refuse(coin, "sin precio")
        lev = lambda c: min(self.limits.leverage, self.max_leverage.get(c, 5))  # noqa: E731
        dollars = {c: q["size"] * self.x.prices[c] for c, q in held.items()}
        # Orders that have not filled yet already use their share of the risk and of the exposure.
        dollars |= {o["coin"]: o["way"] * o["quantity"] * (o["price"] or self.x.prices[o["coin"]]) for o in waiting}
        used = sum(max((q["entry"] - (q["stop"] or 0)) * (1 if q["size"] > 0 else -1), 0) * abs(q["size"]) for q in held.values())
        used += sum(o["risk"] for o in waiting)
        quantity, risk, why = size_position(
            equity=equity, entry=price or entry, stop=stop, decimals=SIZE_DECIMALS.get(coin, 3), max_leverage=self.max_leverage.get(coin, 5),
            costs=self.costs, limits=self.limits, open_risk=used, gross=sum(map(abs, dollars.values())), net=sum(dollars.values()),
            margin=sum(abs(d) / lev(c) for c, d in dollars.items()), side=side)  # fmt: skip
        if why:
            return self._refuse(coin, why)
        # The intention and its risk are on disk before anything is sent. If this write fails, nothing is sent.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute("INSERT INTO orders (cloid,trade,coin,role,way,quantity,price,kind,state,risk,stop,created) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (cloid, trade, coin, "entry", side, quantity, price, "limit" if price else "market", "CREATED", risk, stop, now))  # fmt: skip
            self.move(cloid, "RISK_VALIDATED")
            self.move(cloid, "SUBMISSION_PENDING")
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self._send(cloid)
        self.sync(now)
        return self.order(cloid)["state"]

    def _refuse(self, coin: str, why: str) -> str:
        self.event("info", "rejected", f"{coin}: {why}")
        return why

    def _send(self, cloid: str):
        """Exactly one attempt. Silence means unknown, and unknown is resolved by asking, never by sending again."""
        o = self.order(cloid)
        try:
            self.x.submit({k: o[k] for k in ("cloid", "coin", "way", "quantity", "price", "kind")} | {"reduce_only": o["role"] != "entry"})
        except Disconnected:
            self.move(cloid, "ACKNOWLEDGMENT_UNKNOWN", "sin respuesta")
            self.event("warning", "unknown", f"{o['coin']} {o['role']}: sin respuesta del exchange")
        except RateLimited:
            self.move(cloid, "REJECTED", "límite de peticiones")
        except ExchangeError as e:
            self.move(cloid, "REJECTED", str(e))
            self.event("warning", "exchange_rejected", f"{o['coin']} {o['role']}: {e}")
        else:
            self.move(cloid, "SUBMITTED")

    # ------------------------------------------------------------ reconciliation
    def sync(self, now: int) -> bool:
        """Compare with the exchange and repair. Safe to repeat. False when the exchange cannot be read."""
        self.now = now
        try:
            for o in self.unsure():
                self._resolve(o)
            self._take_fills()
            self._advance()
            self._compare()
            self._protect()
        except (Disconnected, RateLimited):
            self.event("warning", "offline", "no se pudo leer el exchange; se intentará luego")
            return False
        self.set("last_sync", now)
        return True

    def _resolve(self, o: dict):
        real = self.x.query(o["cloid"])
        if o["state"] == "SUBMISSION_PENDING":  # crashed between writing and sending, or between sending and hearing
            self.move(o["cloid"], "ACKNOWLEDGMENT_UNKNOWN")
        if real is None:
            # It never arrived. The signal is spent: a late entry would be a different trade.
            self.move(o["cloid"], "CANCELLED", "el exchange nunca la recibió")
            self.event("info", "recovered", f"{o['coin']} {o['role']}: nunca llegó, no se repite")
        elif real["status"] == "open":
            if o["state"] == "CANCEL_PENDING":
                self.x.cancel(o["cloid"])
                self.move(o["cloid"], "CANCELLED")
            else:
                self.move(o["cloid"], "SUBMITTED")
        elif real["filled"] > 0:
            self.move(o["cloid"], "FILLED" if real["status"] == "filled" else "PARTIALLY_FILLED")
            self.event("info", "recovered", f"{o['coin']} {o['role']}: sí se ejecutó; recuperada sin duplicarla")
        else:
            self.move(o["cloid"], "CANCELLED")

    def _take_fills(self):
        """Each fill counts once, whatever the order or the number of times it is delivered."""
        known = {o["cloid"]: o for o in self.rows("SELECT * FROM orders")}
        for f in self.x.fills():
            o = known.get(f["cloid"])
            if o is None:
                o = self._adopt(f)
                known[f["cloid"]] = o
            self.db.execute("INSERT OR IGNORE INTO fills VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (f["id"], f["cloid"], o["trade"], f["coin"], f["way"], f["quantity"], f["price"], f["fee"], f["slip_cost"], f["time"],
                             int(o["role"] == "entry"), {"entry": "entrada", "exit": o["note"] or "salida"}.get(o["role"], "stop")))  # fmt: skip
        self.db.execute("UPDATE orders SET filled=(SELECT COALESCE(SUM(quantity),0) FROM fills WHERE fills.cloid=orders.cloid)")
        for f in self.x.funding():
            owner = self.rows("SELECT trade FROM fills WHERE coin=? AND opening=1 AND time<=? ORDER BY time DESC LIMIT 1", f["coin"], f["time"])
            if owner:
                self.db.execute("INSERT OR IGNORE INTO funding VALUES (?,?,?,?,?)", (f["coin"], f["time"], owner[0]["trade"], f["amount"], f["rate"]))

    def _adopt(self, f: dict) -> dict:
        """A fill of an order this database does not know: only possible after losing the local file."""
        real = self.x.query(f["cloid"])
        held = self.rows("SELECT trade, SUM(way*quantity) s FROM fills WHERE coin=? GROUP BY trade HAVING ABS(s)>1e-9", f["coin"])
        entry = not real["reduce_only"]
        trade = f"{f['coin']}-r{f['time']}-{f['id']}" if entry or not held else held[0]["trade"]
        self.db.execute("INSERT INTO orders (cloid,trade,coin,role,way,quantity,price,kind,state,created,note) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (f["cloid"], trade, f["coin"], "entry" if entry else "stop", f["way"], real["quantity"], real["price"], real["kind"],
                         "RECONCILIATION_REQUIRED", f["time"], "recuperada del exchange"))  # fmt: skip
        self.move(f["cloid"], "FILLED")
        self.event("warning", "adopted", f"{f['coin']}: orden recuperada del exchange")
        return self.order(f["cloid"])

    def _advance(self):
        held = {q["trade"] for q in self.positions().values()}
        for o in self.rows("SELECT * FROM orders WHERE state NOT IN ('CANCELLED','REJECTED','CLOSED')"):
            full = o["filled"] >= o["quantity"] - 1e-9
            if o["state"] in ("SUBMITTED", "PARTIALLY_FILLED") and o["filled"] > 0:
                self.move(o["cloid"], "FILLED" if full else "PARTIALLY_FILLED")
            elif o["state"] == "SUBMITTED":
                real = self.x.query(o["cloid"])
                if real and real["status"] == "canceled":
                    self.move(o["cloid"], "CANCELLED")
            now = self.order(o["cloid"])["state"]
            if o["role"] == "entry" and now in HOLDING and o["trade"] not in held:
                if now == "PARTIALLY_FILLED":
                    self.move(o["cloid"], "PROTECTION_PENDING")
                self.move(o["cloid"], "CLOSED")
            elif o["role"] == "entry" and now in ("PARTIALLY_FILLED", "FILLED") and o["trade"] in held:
                self.move(o["cloid"], "PROTECTION_PENDING")
            elif o["role"] != "entry" and now == "FILLED":
                self.move(o["cloid"], "CLOSED")

    def _compare(self):
        mine = {k: v["size"] for k, v in self.positions().items()}
        real = self.x.positions()
        wrong = sorted(k for k in set(mine) | set(real) if abs(mine.get(k, 0) - real.get(k, 0)) > 1e-9)
        if wrong and wrong != self.get("mismatch"):
            self.event("error", "mismatch", f"no coinciden: {', '.join(wrong)}")
        self.set("mismatch", wrong)
        if self.rebuilt and not wrong:
            self.rebuilt = False
            self.set("entries_off", "")
            self.event("info", "recovered", "base reconstruida desde el exchange y comparada")

    # ------------------------------------------------------------ protection
    def _protect(self):
        """Exactly one reduce-only stop per position, for the whole size. Anything else is repaired and recorded."""
        held, stops = self.positions(), {}
        entries = {o["cloid"] for o in self.rows("SELECT cloid FROM orders WHERE role='entry'")}
        for o in self.x.open_orders():
            if o["cloid"] in entries:
                continue
            if o["coin"] not in held:
                self._violation("orphan", o["coin"], "había un stop sin posición")
                self.x.cancel(o["cloid"])
            else:
                stops.setdefault(o["coin"], []).append(o)
        for coin, q in held.items():
            mine = stops.get(coin, [])
            way = -1 if q["size"] > 0 else 1
            good = [o for o in mine if o["way"] == way and o["reduce_only"] and abs(o["quantity"] - abs(q["size"])) < 1e-9 and o["price"] == q["stop"]]
            if q["stop"] is None:  # after losing the file, the level comes from the stop that rests on the exchange
                known = [o["price"] for o in mine if o["way"] == way]
                level = (max(known) if way < 0 else min(known)) if known else self.x.prices[coin] * (1 + way * 0.05)
                self.db.execute("UPDATE orders SET stop=? WHERE cloid=?", (level, q["cloid"]))
                q["stop"] = level
                good = [o for o in mine if o["price"] == level and abs(o["quantity"] - abs(q["size"])) < 1e-9 and o["reduce_only"]]
            state = self.order(q["cloid"])["state"]
            if not good:
                if state == "PROTECTED":
                    moved = any(o["price"] != q["stop"] and abs(o["quantity"] - abs(q["size"])) < 1e-9 for o in mine)
                    if not moved:
                        self._violation("missing" if not mine else "wrong_quantity", coin, "stop ausente" if not mine else "stop con cantidad incorrecta")
                    self.move(q["cloid"], "PROTECTION_PENDING")
                if not self._place_stop(coin, q, way):
                    since = self.get(f"unprotected:{q['trade']}")
                    if since is None:
                        self.set(f"unprotected:{q['trade']}", self.now)
                    elif self.now - since >= self.protect_timeout:
                        self._emergency(coin, q)
                    continue
            # The new stop is working. Only now the older ones go.
            for o in mine:
                if o is not (good[0] if good else None):
                    if good and state == "PROTECTED":
                        self._violation("duplicate", coin, "había más de un stop")
                    self.x.cancel(o["cloid"])
                    if self.rows("SELECT 1 FROM orders WHERE cloid=? AND state='SUBMITTED'", o["cloid"]):
                        self.move(o["cloid"], "CANCELLED", "reemplazado")
            self.db.execute("DELETE FROM flags WHERE name=?", (f"unprotected:{q['trade']}",))
            if self.order(q["cloid"])["state"] == "PROTECTION_PENDING":
                self.move(q["cloid"], "PROTECTED")

    def _place_stop(self, coin: str, q: dict, way: int) -> bool:
        n = self.rows("SELECT COUNT(*) n FROM orders WHERE trade=? AND role='stop'", q["trade"])[0]["n"]
        return self._reduce(coin, q["trade"], way, abs(q["size"]), "stop", q["stop"], n)

    def _reduce(self, coin, trade, way, quantity, role, price, n, note=None) -> bool:
        if not valid_size(quantity, SIZE_DECIMALS.get(coin, 3)):
            raise ValueError(f"{coin}: cantidad imposible {quantity}")
        cloid = self.identifier(trade, role, n)
        self.db.execute("INSERT INTO orders (cloid,trade,coin,role,way,quantity,price,kind,state,created,note) VALUES (?,?,?,?,?,?,?,?,'SUBMISSION_PENDING',?,?)",
                        (cloid, trade, coin, role, way, quantity, price, "stop" if role == "stop" else "market", self.now, note))  # fmt: skip
        self._send(cloid)
        return self.order(cloid)["state"] == "SUBMITTED"

    def _emergency(self, coin: str, q: dict):
        """No protection within the time limit: stop trading and close that position."""
        self._violation("unprotected", coin, "sin stop dentro del tiempo límite: se cierra la posición")
        self.set("entries_off", f"{coin} quedó sin protección; revisar antes de volver a entrar")
        self.leave(coin, "emergencia", sync=False)

    def _violation(self, kind: str, coin: str, text: str):
        self.event("error", f"safety:{kind}", f"{coin}: {text}")

    # ------------------------------------------------------------ exits
    def leave(self, coin: str, why: str, *, sync=True) -> bool:
        """Risk-reducing, so no lock stops it. The stop stays until the exchange confirms the close."""
        q = self.positions().get(coin)
        if q is None:
            return False
        pending = self.rows("SELECT * FROM orders WHERE trade=? AND role='exit' AND state IN ('SUBMISSION_PENDING','ACKNOWLEDGMENT_UNKNOWN','SUBMITTED')",
                            q["trade"])  # fmt: skip
        if pending:
            return False  # one exit is already on its way; asking twice could open the other side
        n = self.rows("SELECT COUNT(*) n FROM orders WHERE trade=? AND role='exit'", q["trade"])[0]["n"]
        self._reduce(coin, q["trade"], -1 if q["size"] > 0 else 1, abs(q["size"]), "exit", None, n, why)
        return self.sync(self.now) if sync else True

    def raise_stop(self, coin: str, level: float) -> bool:
        """Only in favour of the position. The new stop is placed before the old one is cancelled."""
        q = self.positions().get(coin)
        if q is None or (level - q["stop"]) * (1 if q["size"] > 0 else -1) <= 0:
            return False
        self.db.execute("UPDATE orders SET stop=? WHERE cloid=?", (level, q["cloid"]))
        return self.sync(self.now)

    # ------------------------------------------------------------ daily limit
    def locked(self) -> bool:
        return self.get("lock_day") is not None

    def check_day(self, now: int, equity: float):
        """Call with every mark. The lock survives restarts and ignores recoveries during the same UTC day."""
        self.now, today = now, now // DAY
        if self.get("day") != today:
            if self.locked() and (self.unsure() or self.get("mismatch") or not self.sync(now)):
                return  # a new day does not open the door while something is unresolved
            self.set("day", today)
            self.set("day_start", self.get("last_equity", equity))
            if self.locked():
                self.db.execute("DELETE FROM flags WHERE name='lock_day'")
                self.event("info", "unlock", "día nuevo y cuentas conciliadas: se permiten entradas")
        self.set("last_equity", equity)
        start = self.get("day_start")
        loss = (start - equity) / start
        if self.locked():
            self.db.execute("UPDATE kills SET worst=MAX(worst,?) WHERE day=?", (loss, today))
        elif loss >= self.limits.daily_loss - 1e-12:
            self.set("lock_day", today)
            self.db.execute("INSERT OR IGNORE INTO kills VALUES (?,?,?,?,?,0,?)", (today, now, equity, start, loss, json.dumps(sorted(self.positions()))))
            self.event("warning", "kill", f"pérdida del día {loss:.2%}: no se abren más operaciones hoy")
            self.cancel_entries()

    def cancel_entries(self):
        for o in self.rows("SELECT * FROM orders WHERE role='entry' AND state IN ('SUBMITTED','PARTIALLY_FILLED','PROTECTION_PENDING','PROTECTED')"):
            if o["filled"] >= o["quantity"] - 1e-9:
                continue
            try:
                real = self.x.query(o["cloid"])
                if not real or real["status"] != "open":
                    continue
                if o["state"] == "SUBMITTED":
                    self.move(o["cloid"], "CANCEL_PENDING")
                self.x.cancel(o["cloid"])
                if self.order(o["cloid"])["state"] == "CANCEL_PENDING":
                    self.move(o["cloid"], "CANCELLED", "límite diario")
            except (Disconnected, RateLimited):
                pass  # stays pending and `sync` finishes it

    # ------------------------------------------------------------ for the auditor
    def ledger(self) -> tuple[list[dict], list[dict]]:
        fills = [f | {"opening": bool(f["opening"])} for f in self.rows("SELECT * FROM fills ORDER BY time, id")]
        return fills, self.rows("SELECT * FROM funding ORDER BY time")
