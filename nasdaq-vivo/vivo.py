"""Zona de ruido en Nasdaq (V2, stop de 1%) en vivo con la cuenta PAPER de Alpaca: dinero ficticio.

Reglas en reglas.md. Solo usa la biblioteca estándar de Python 3.11 o más nuevo.
Órdenes: python vivo.py revisar | correr | estado
`correr` no hace nada si no existe encendido.json. launchd lo llama cada 5 minutos; un candado evita dos a la vez.
"""
import fcntl
import json
import math
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

NY, UTC = ZoneInfo("America/New_York"), timezone.utc
TRADE = "https://paper-api.alpaca.markets"  # única dirección para órdenes; nunca la de dinero real
DATA = "https://data.alpaca.markets"
SYMBOL, STAKE, STOP, LOOKBACK = "QQQ", 1500, 0.01, 14
LATE = 60  # una decisión con más de 60 s de atraso se pierde
FLAT_BEFORE = 30  # segundos antes del cierre para salir de todo
HERE = pathlib.Path(__file__).resolve().parent


class Stop(Exception):
    """Condición en la que el programa no debe seguir operando."""


class Http:
    def __init__(self):
        self.head = {"APCA-API-KEY-ID": self._key("key_id"), "APCA-API-SECRET-KEY": self._key("secret")}
        if not self.head["APCA-API-KEY-ID"].startswith("PK"):
            raise Stop("La clave guardada no es de una cuenta Paper")

    @staticmethod
    def _key(account):
        r = subprocess.run(["security", "find-generic-password", "-s", "QuantAI-Alpaca-Paper", "-a", account, "-w"],
                           capture_output=True, text=True, timeout=10)
        if r.returncode or not r.stdout.strip():
            raise Stop("Falta guardar la clave de Alpaca en el llavero")
        return r.stdout.strip()

    def __call__(self, method, url, body=None):
        """Devuelve (código, json). Código 0 = sin respuesta, no se sabe si llegó."""
        if not (url.startswith(TRADE + "/") or (method == "GET" and url.startswith(DATA + "/"))):
            raise Stop("Dirección no permitida")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data, self.head | {"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                return r.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            return e.code, {"error": e.read()[:300].decode("utf-8", "replace")}
        except (OSError, ValueError):
            return 0, None


class Clock:
    now = staticmethod(lambda: datetime.now(UTC))
    sleep = staticmethod(time.sleep)


class Bot:
    def __init__(self, http, clock, folder):
        self.http, self.clock, self.dir = http, clock, pathlib.Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.dir / "estado.json"
        self.state = json.loads(self.state_file.read_text()) if self.state_file.exists() else {
            "posicion": None, "operaciones": [], "decisiones": []}

    # ---------- registro ----------
    def save(self):
        tmp = self.state_file.with_suffix(".tmp")
        self.state["actualizado"] = self.clock.now().isoformat()
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=1))
        tmp.replace(self.state_file)

    def log(self, what, **more):
        with (self.dir / "registro.jsonl").open("a") as f:
            f.write(json.dumps({"hora": self.clock.now().isoformat(), "que": what, **more}, ensure_ascii=False) + "\n")

    # ---------- red ----------
    def get(self, base, path, tries=4, **query):
        url = base + path + ("?" + urllib.parse.urlencode(query) if query else "")
        for k in range(tries):
            code, answer = self.http("GET", url)
            if code == 200:
                return answer
            if code == 404:
                return None
            if code in (401, 403) and base == TRADE:
                raise Stop(f"Alpaca negó {path}: {code}")
            self.clock.sleep(1 + k)
        raise ConnectionError(f"{path}: sin respuesta útil ({code})")

    def bars(self, feed, start, end):
        out, token = [], None
        while start <= end:
            q = dict(timeframe="1Min", start=start.astimezone(UTC).isoformat(), end=end.astimezone(UTC).isoformat(),
                     feed=feed, adjustment="split", limit=10000)
            if token:
                q["page_token"] = token
            a = self.get(DATA, f"/v2/stocks/{SYMBOL}/bars", **q)
            for b in a.get("bars") or []:
                out.append((datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(NY),
                            b["o"], b["h"], b["l"], b["c"], b["v"]))
            token = a.get("next_page_token")
            if not token:
                break
        return out

    # ---------- cuenta ----------
    def account(self):
        a = self.get(TRADE, "/v2/account")
        if not a["account_number"].startswith("PA"):
            raise Stop("La cuenta no es Paper")
        if a.get("status") != "ACTIVE" or a.get("trading_blocked") or a.get("account_blocked"):
            raise Stop("Alpaca tiene la cuenta bloqueada")
        return a

    def shares(self):
        p = self.get(TRADE, f"/v2/positions/{SYMBOL}")
        return int(float(p["qty"])) if p else 0

    def order(self, client_id):
        return self.get(TRADE, "/v2/orders:by_client_order_id", client_order_id=client_id)

    def send(self, client_id, side, qty, **extra):
        """Envía una orden una sola vez: si no hubo respuesta, primero mira si llegó."""
        body = dict(symbol=SYMBOL, side=side, qty=str(qty), type="market", time_in_force="day", client_order_id=client_id) | extra
        for k in range(4):
            found = self.order(client_id) if k else None
            if found:
                return found
            code, answer = self.http("POST", TRADE + "/v2/orders", body)
            if code in (200, 201):
                self.log("orden", id=client_id, lado=side, cantidad=qty, extra=extra)
                return answer
            self.log("orden sin aceptar", id=client_id, codigo=code, respuesta=answer)
            if code in (400, 403, 422):
                if self.order(client_id):
                    continue
                return None
            self.clock.sleep(1)
        return self.order(client_id)

    def wait(self, client_id, done=("filled",), seconds=20):
        o = None
        for _ in range(seconds * 2):
            o = self.order(client_id)
            if o and o["status"] in (*done, "canceled", "rejected", "expired"):
                return o
            self.clock.sleep(0.5)
        return o

    def cancel_all(self):
        """Cancela las órdenes abiertas de QQQ y espera a que ya no existan."""
        for _ in range(20):
            open_ = self.get(TRADE, "/v2/orders", status="open", symbols=SYMBOL, nested="false")
            if not open_:
                return True
            for o in open_:
                self.http("DELETE", f"{TRADE}/v2/orders/{o['id']}")
            self.clock.sleep(0.5)
        return False

    def quote(self):
        q = self.get(DATA, f"/v2/stocks/{SYMBOL}/quotes/latest", feed="iex")["quote"]
        at = datetime.fromisoformat(q["t"][:26].rstrip("Z") + "+00:00")
        fresh = (self.clock.now() - at).total_seconds() <= LATE and q["bp"] > 0 and q["ap"] >= q["bp"]
        return {"compra": q["bp"], "venta": q["ap"], "hora": at.isoformat()} if fresh else None

    # ---------- operaciones ----------
    def exits(self):
        """Órdenes que cerraron (toda o parte de) la posición anotada."""
        p = self.state["posicion"]
        parent = self.get(TRADE, f"/v2/orders/{p['orden']}", nested="true")
        found = list((parent or {}).get("legs") or []) + [self.order(i) for i in p["cierres"]]
        return [o for o in found if o and float(o.get("filled_qty") or 0) > 0]

    def finish(self, orders):
        """Anota la operación terminada con el precio promedio real de salida."""
        p = self.state["posicion"]
        price = sum(float(o["filled_qty"]) * float(o["filled_avg_price"]) for o in orders) / p["cantidad"]
        last = max(orders, key=lambda o: o["filled_at"] or "")
        reason = "stop" if last["type"] == "stop" else p.get("motivo", "señal")
        self.state["operaciones"].append(dict(
            entrada=p["hora"], salida=last["filled_at"], lado=p["lado"], cantidad=p["cantidad"], precio_entrada=p["precio"],
            precio_salida=price, motivo=reason, resultado=p["lado"] * p["cantidad"] * (price - p["precio"]),
            cotizacion_entrada=p["cotizacion"], cotizacion_salida=p.get("cotizacion_salida")))
        self.state["posicion"] = None
        self.save()
        self.log("salida", motivo=reason, precio=price)

    def sync(self):
        """Compara lo anotado con la cuenta y anota lo que cerró un stop. Devuelve las acciones reales.

        Alpaca puede tardar unos segundos en ponerse al día, así que insiste antes de detenerse."""
        for k in range(12):
            if k:
                self.clock.sleep(1)
            have, p = self.shares(), self.state["posicion"]
            if p is None and (pending := self.state.get("pendiente")):
                o = self.order(pending["id"])  # el programa murió entre enviar la entrada y anotarla
                if o and o["status"] not in ("filled", "canceled", "rejected", "expired"):
                    continue
                if o and float(o.get("filled_qty") or 0) > 0:
                    self.adopt(pending, o)
                    continue
                self.state.pop("pendiente")
                self.save()
            if p is None:
                if not have:
                    return 0
                continue
            if have == p["lado"] * p["cantidad"]:
                return have
            orders = self.exits()
            closed = sum(int(float(o["filled_qty"])) for o in orders)
            if have == p["lado"] * (p["cantidad"] - closed):
                if not have:
                    self.finish(orders)
                return have  # cierre parcial: queda `have` por cerrar
        raise Stop(f"La cuenta tiene {have} acciones de {SYMBOL} y no coincide con lo anotado: {p}")

    def adopt(self, pending, o):
        self.state["posicion"] = dict(
            lado=pending["lado"], cantidad=int(float(o["filled_qty"])), precio=float(o["filled_avg_price"]),
            hora=o.get("filled_at") or self.clock.now().isoformat(), orden=o["id"], cotizacion=pending["cotizacion"], cierres=[])
        self.state.pop("pendiente", None)
        self.save()

    def enter(self, side, tag):
        q = self.quote()
        if not q:
            self.log("sin cotización fresca, no entro")
            return
        ref = q["venta"] if side > 0 else q["compra"]
        qty = math.floor(STAKE / ref)
        if qty < 1:
            raise Stop("El precio de una acción supera los $1,500")
        stop = round(ref * (1 - side * STOP), 2)
        self.state["pendiente"] = pending = dict(id=f"zr-{tag}-entra", lado=side, cotizacion=q)
        self.save()
        sent = self.send(pending["id"], "buy" if side > 0 else "sell", qty, order_class="oto",
                         stop_loss={"stop_price": f"{stop:.2f}"})
        o = self.wait(pending["id"]) if sent else None
        if o and o["status"] != "filled" and float(o.get("filled_qty") or 0) > 0:
            self.http("DELETE", f"{TRADE}/v2/orders/{o['id']}")  # llenado parcial: me quedo con lo que hay
            o = self.wait(pending["id"])
        if not o or not float(o.get("filled_qty") or 0):
            self.cancel_all()
            if not self.sync():  # pudo llenarse justo antes de cancelar; sync lo adopta
                self.log("entrada no ejecutada", id=pending["id"])
                return
            self.protect()
            return
        self.adopt(pending, o)
        self.log("entrada", lado=side, precio=o["filled_avg_price"], cantidad=o["filled_qty"], cotizacion=q)
        self.protect()

    def leave(self, tag, reason):
        """Cierra la posición. Primero quita el stop para que no choquen las dos órdenes."""
        if not self.cancel_all():
            raise ConnectionError("no pude cancelar el stop")
        have = self.sync()
        if not have:
            return
        q = self.quote()
        p = self.state["posicion"]
        client_id = f"zr-{tag}-sale{len(p['cierres'])}"
        p["cierres"].append(client_id)
        p["motivo"], p["cotizacion_salida"] = reason, q
        self.save()
        self.send(client_id, "sell" if have > 0 else "buy", abs(have))
        self.wait(client_id)
        if self.sync():
            raise ConnectionError("la salida no se ha completado")

    def protect(self):
        """Toda posición abierta debe tener su stop puesto en Alpaca."""
        have = self.sync()
        if not have:
            return
        for _ in range(10):
            open_ = self.get(TRADE, "/v2/orders", status="open", symbols=SYMBOL, nested="false")
            if any(o["type"] == "stop" and int(float(o["qty"])) - int(float(o.get("filled_qty") or 0)) == abs(have) for o in open_):
                return
            self.clock.sleep(0.5)
        self.cancel_all()
        have = self.sync()
        if not have:
            return
        p = self.state["posicion"]
        client_id = f"{p['orden']}-stop{len(p['cierres'])}"
        p["cierres"].append(client_id)
        self.save()
        price = round(p["precio"] * (1 - p["lado"] * STOP), 2)
        self.log("repongo el stop", precio=price)
        if not self.send(client_id, "sell" if have > 0 else "buy", abs(have), type="stop", stop_price=f"{price:.2f}"):
            self.leave("sinstop", "sin stop")  # sin stop no se queda abierta

    # ---------- señal ----------
    def history(self, today):
        """Ruido de los 14 días anteriores por hora y cierre de ayer, con precios de todas las bolsas."""
        cal = self.get(TRADE, "/v2/calendar", start=(today - timedelta(days=40)).isoformat(), end=(today - timedelta(days=1)).isoformat())
        cal = [(date.fromisoformat(c["date"]), c["open"], c["close"]) for c in cal][-(LOOKBACK + 4):]
        at = lambda d, hm: datetime.fromisoformat(f"{d.isoformat()}T{hm}:00").replace(tzinfo=NY)
        rows = self.bars("sip", at(cal[0][0], cal[0][1]), at(cal[-1][0], cal[-1][2]))
        moves, close = [], None
        for d, op, cl in cal:
            day = [b for b in rows if at(d, op) <= b[0] < at(d, cl)]
            if not day:
                raise ConnectionError(f"faltan los precios de {d}")
            close, m, ok = day[-1][4], {}, True
            for t in decision_times(d, at(d, cl)):
                prev = [b for b in day if b[0] < t]
                if not prev or t - prev[-1][0] > timedelta(minutes=5):
                    ok = False
                    break
                m[t.strftime("%H:%M")] = abs(prev[-1][4] / day[0][1] - 1)
            if ok:
                moves.append(m)
        if len(moves) < LOOKBACK:
            raise ConnectionError("menos de 14 días completos")
        moves = moves[-LOOKBACK:]
        noise = {}
        for hm in {k for m in moves for k in m}:
            v = [m[hm] for m in moves if hm in m]
            noise[hm] = sum(v) / len(v)
        return noise, close

    def signal(self, when, opens, noise, prev_close):
        """Dirección que pide la regla en esta decisión, o None si faltan datos frescos."""
        edge = when - timedelta(minutes=17)
        full = self.bars("sip", opens, edge)
        recent = self.bars("iex", edge + timedelta(minutes=1), when - timedelta(minutes=1))
        if not full or full[0][0] - opens > timedelta(minutes=5):
            return None
        trade = self.get(DATA, f"/v2/stocks/{SYMBOL}/trades/latest", feed="iex")["trade"]
        at = datetime.fromisoformat(trade["t"][:26].rstrip("Z") + "+00:00")
        price = trade["p"]
        if (self.clock.now() - at).total_seconds() > LATE:
            q = self.quote()
            if not q:
                return None
            price = (q["compra"] + q["venta"]) / 2
        # IEX es ~3% del volumen: a sus minutos les doy el volumen promedio del día, no el suyo
        mean_volume = sum(b[5] for b in full) / len(full)
        money = sum((b[2] + b[3] + b[4]) / 3 * b[5] for b in full) + sum((b[2] + b[3] + b[4]) / 3 * mean_volume for b in recent)
        vwap = money / (sum(b[5] for b in full) + mean_volume * len(recent))
        n = noise[when.strftime("%H:%M")]
        hi, lo = max(full[0][1], prev_close) * (1 + n), min(full[0][1], prev_close) * (1 - n)
        want = 1 if price > max(hi, vwap) else -1 if price < min(lo, vwap) else 0
        self.state["decisiones"].append(dict(hora=when.isoformat(), precio=price, alto=hi, bajo=lo, vwap=vwap, pide=want))
        self.save()
        return want

    # ---------- día ----------
    def until(self, target, guard=True):
        """Espera hasta `target`; mientras tanto anota si el stop se ejecutó y lo repone si falta."""
        while (left := (target - self.clock.now()).total_seconds()) > 0:
            self.clock.sleep(min(left, 20))
            if guard and left > 25 and self.state["posicion"]:
                try:
                    self.protect()
                except ConnectionError as e:
                    self.log("sin conexión", detalle=str(e))

    def day(self, first):
        today = self.clock.now().astimezone(NY).date()
        if today < first:
            return "todavía no empieza"
        cal = self.get(TRADE, "/v2/calendar", start=today.isoformat(), end=today.isoformat())
        if not cal or cal[0]["date"] != today.isoformat():
            return "hoy no abre la bolsa"
        opens, closes = (datetime.fromisoformat(f"{today}T{cal[0][k]}:00").replace(tzinfo=NY) for k in ("open", "close"))
        now = self.clock.now()
        if now < opens - timedelta(minutes=20) or now >= closes - timedelta(seconds=5):
            return "bolsa cerrada"
        self.account()
        self.until(opens + timedelta(seconds=5), guard=False)
        self.sync()
        p = self.state["posicion"]
        if p and datetime.fromisoformat(p["hora"].replace("Z", "+00:00")).astimezone(NY).date() < today:
            self.log("AVISO: quedó abierta de ayer, la cierro")
            self.leave(f"{today:%Y%m%d}-ayer", "quedó abierta")
        self.protect()
        noise, prev_close = self.history(today)
        for t in decision_times(today, closes):
            tag = t.strftime("%Y%m%d-%H%M")
            self.until(t + timedelta(seconds=2))
            if self.clock.now() > t + timedelta(seconds=LATE):
                if t.isoformat() not in [d["hora"] for d in self.state["decisiones"][-20:]]:
                    self.log("decisión perdida", decision=tag)
                continue
            try:
                self.decide(t, tag, opens, noise, prev_close)
            except ConnectionError as e:
                self.log("falló la decisión", decision=tag, detalle=str(e))
                self.recover()
        self.until(closes - timedelta(seconds=FLAT_BEFORE))
        for k in range(10):
            if self.clock.now() >= closes - timedelta(seconds=1):
                break
            try:
                self.leave(f"{today:%Y%m%d}-cierre{k}", "cierre")
                break
            except ConnectionError as e:
                self.log("reintento el cierre", detalle=str(e))
        try:
            left = self.sync()
        except ConnectionError:
            left = "desconocido"
        if left:
            self.log("AVISO: la bolsa cerró con posición abierta", acciones=left)
        self.log("fin del día")
        return "día terminado"

    def decide(self, t, tag, opens, noise, prev_close):
        if self.order(f"zr-{tag}-entra"):  # reinicio dentro de la misma decisión: ya entró
            self.recover()
            return
        want = self.signal(t, opens, noise, prev_close)
        if want is None:
            self.log("sin datos frescos, no decido", decision=tag)
            return
        self.sync()
        p = self.state["posicion"]
        have = p["lado"] if p else 0
        if have == want:
            return
        if have:
            self.leave(tag, "señal")
        if want and (self.clock.now() - t).total_seconds() <= LATE:
            self.enter(want, tag)

    def recover(self):
        """Después de una falla: anota lo que pasó y vuelve a poner el stop."""
        try:
            self.sync()
            self.protect()
        except ConnectionError as e:
            self.log("sigue sin conexión", detalle=str(e))


def decision_times(day, closes):
    t = datetime(day.year, day.month, day.day, 10, 0, tzinfo=NY)
    while t < closes and t.hour < 16:
        yield t
        t += timedelta(minutes=30)


def main(command):
    folder = HERE / "datos"
    if command == "estado":
        f = folder / "estado.json"
        print(f.read_text() if f.exists() else "Todavía no hay nada anotado")
        return
    if command == "revisar":
        bot = Bot(Http(), Clock(), folder)
        a = bot.account()
        print(f"Cuenta Paper {a['account_number'][:4]}… activa, ${float(a['equity']):,.2f} ficticios, puede vender en corto: {a.get('shorting_enabled')}")
        print(f"Acciones de {SYMBOL} ahora: {bot.shares()} | cotización fresca: {bool(bot.quote())}")
        return
    if command != "correr":
        sys.exit("Usa revisar, correr o estado")
    switch = HERE / "encendido.json"
    if not switch.exists():
        return
    folder.mkdir(exist_ok=True)
    with (folder / "candado").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        alert = folder / "DETENIDO.txt"
        if alert.exists():
            return
        try:
            Bot(Http(), Clock(), folder).day(date.fromisoformat(json.loads(switch.read_text())["desde"]))
        except Stop as e:
            alert.write_text(f"{datetime.now(UTC).isoformat()} {e}\n")
            raise


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
