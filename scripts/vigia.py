"""Vigila los bots en papel, el dashboard y la batería. Solo lee; nunca toca un bot.

launchd lo corre cada 5 minutos (com.quantai.vigia). Si todo va bien no hace ruido.
Si algo falla varias revisiones seguidas, abre una ventana en la Mac. Si existe
data/vigia/telefono.json ({"tema": "..."}), también avisa al teléfono por ntfy y deja
programado un aviso que solo llega si la Mac deja de renovarlo (apagada, dormida o sin internet).
"""

import json
import os
import re
import subprocess
import sys
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
PAPER = REPO / "data/paper"
NASDAQ = REPO.parent / "nasdaq-vivo"
HOME = REPO / "data/vigia"
NY, AST = ZoneInfo("America/New_York"), ZoneInfo("America/Puerto_Rico")

MAX_LAG = timedelta(hours=2, minutes=10)  # una hora normal ya está anotada mucho antes
MAX_HEARTBEAT = timedelta(minutes=15)  # estos dos laten cada minuto
GAP = timedelta(minutes=12)  # la Mac durmió o estuvo apagada: se empieza a contar de nuevo
REPEAT = timedelta(hours=12)
CHECKS = 3  # revisiones seguidas con la misma falla antes de avisar
SILENCE = "45m"  # el teléfono avisa si la Mac no da señales en este tiempo
PING = timedelta(minutes=14)

BOTS = {  # servicio: (carpeta, nombre, late cada minuto)
    "com.quantai.phase7multi": ("phase7-multi", "Prueba de 28 días", True),
    "com.quantai.phase7-1500": ("phase7-1500", "Prueba de $1,500", True),
    "com.quantai.cryptotrendweek": ("crypto-trend-week", "Promedio de 200 días", False),
    "com.quantai.cryptocalmbreakout": ("crypto-calm-breakout", "Calma y ruptura", False),
}


def read(path):
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}


def when(text):
    return datetime.fromisoformat(text) if text else None


def bot_problem(name, health, state, loaded, beats, now):
    """Texto de la falla de un bot de criptomonedas, o None si va bien."""
    if health.get("status") == "complete":
        return None
    if not loaded:
        return f"{name}: no está encendido."
    beat = when(health.get("heartbeat"))
    if beats and (beat is None or now - beat > MAX_HEARTBEAT):
        return f"{name}: está parado."
    if health.get("status") == "waiting":
        return None
    as_of = when(health.get("as_of") or state.get("as_of"))
    if as_of is None:
        return f"{name}: no ha anotado nada."
    if now - as_of > MAX_LAG:
        return f"{name}: está atrasado. Lo último que anotó es de {local(as_of)}."
    return None


def nasdaq_problem(folder, job, now, session):
    """Falla del bot del Nasdaq. `session` es (abre, cierra) de hoy, o None si no hay bolsa."""
    name = "Zona de ruido (Nasdaq)"
    switch = read(folder / "encendido.json")
    if not switch:
        return None
    if (folder / "datos/DETENIDO.txt").exists():
        return f"{name}: se detuvo solo por seguridad."
    if not job["loaded"]:
        return f"{name}: no está encendido."
    today = now.astimezone(NY).date()
    if today.isoformat() < switch["desde"]:
        return None
    if job["exit"] not in (0, None) and not job["running"]:
        return f"{name}: falló al arrancar."
    if session and session[0] <= now < session[1] - timedelta(minutes=2) and not job["running"]:
        return f"{name}: la bolsa está abierta y no está corriendo."
    try:
        lines = (folder / "datos/registro.jsonl").read_text().splitlines()[-200:]
    except OSError:
        return None
    for line in reversed(lines):
        row = json.loads(line)
        if when(row["hora"]).astimezone(NY).date() == today and row["que"].startswith(
            "AVISO: la bolsa cerró"
        ):
            return f"{name}: la bolsa cerró y quedó una posición abierta."
    return None


def battery_problem(text):
    """(clave, aviso) según la salida de `pmset -g batt`, o None."""
    level = re.search(r"(\d+)%", text)
    if level is None or "'AC Power'" in text:
        return None
    level = int(level[1])
    for limit in (20, 50):
        if level <= limit:
            return f"bateria{limit}", f"La Mac está sin cargador y le queda {level}% de batería. Conéctala."
    return None


def local(moment):
    return moment.astimezone(AST).strftime("%d/%m a las %I:%M %p")


def step(state, problems, now, boot):
    """Decide qué avisar. Devuelve (estado nuevo, avisos, noticias buenas)."""
    last = when(state.get("last"))
    counts = state.get("counts", {}) if last and now - last <= GAP else {}
    counts = {key: counts.get(key, 0) + 1 for key in problems}
    alerted = dict(state.get("alerted", {}))
    alerts, good = [], []
    for key, text in problems.items():
        needed = 1 if key.startswith("bateria") else CHECKS
        before = when(alerted.get(key))
        if counts[key] >= needed and (before is None or now - before >= REPEAT):
            alerts.append(text)
            alerted[key] = now.isoformat()
    cleared = [key for key in alerted if key not in problems]
    for key in cleared:
        del alerted[key]
    if any(not key.startswith("bateria") for key in cleared) and not alerted:
        good.append("Ya se arregló: todo está corriendo otra vez.")
    seen = state.get("boot", boot)
    if boot != seen and not any(not key.startswith("bateria") for key in problems):
        good.append("La Mac se reinició y todo volvió solo.")
        seen = boot
    return (
        state | {"last": now.isoformat(), "counts": counts, "alerted": alerted, "boot": seen},
        alerts,
        good,
    )


# ---------- lo que mira en la Mac ----------
def output(*command):
    return subprocess.run(command, capture_output=True, text=True, timeout=20).stdout


def job(label):
    text = output("/bin/launchctl", "print", f"gui/{os.getuid()}/{label}")
    code = re.search(r"last exit code = (\d+)", text)
    return {
        "loaded": bool(text),
        "running": "\tstate = running" in text,
        "exit": int(code[1]) if code else None,
    }


def dashboard_ok():
    try:
        with urllib.request.urlopen("http://127.0.0.1:8765/api/phase7/health", timeout=15) as answer:
            return answer.status == 200
    except OSError:
        return False


def session_today(now):
    from quant_ai.data.calendar import session_bounds

    return session_bounds(now.astimezone(NY).date())


def observe(now):
    problems = {}
    for label, (folder, name, beats) in BOTS.items():
        root = PAPER / folder
        health = read(root / "health.json")
        state = {} if health.get("as_of") else read(root / "state.json")
        text = bot_problem(name, health, state, job(label)["loaded"], beats, now)
        if text:
            problems[label] = text
    text = nasdaq_problem(NASDAQ, job("com.quantai.nasdaqvivo"), now, session_today(now))
    if text:
        problems["com.quantai.nasdaqvivo"] = text
    if not dashboard_ok():
        problems["dashboard"] = "El dashboard no responde."
    battery = battery_problem(output("/usr/bin/pmset", "-g", "batt"))
    if battery:
        problems[battery[0]] = battery[1]
    return problems


# ---------- avisos ----------
def window(text):
    script = (
        'on run argv\nbeep 2\ndisplay alert "Quant AI: hay que revisar algo" message (item 1 of argv) '
        'as critical buttons {"Entendido"} giving up after 21600\nend run'
    )
    subprocess.Popen(["/usr/bin/osascript", "-e", script, text], start_new_session=True)


def banner(text):
    script = 'on run argv\ndisplay notification (item 1 of argv) with title "Quant AI"\nend run'
    subprocess.run(["/usr/bin/osascript", "-e", script, text], timeout=20)


def phone(path, text, **headers):
    topic = read(HOME / "telefono.json").get("tema")
    if not topic:
        return False
    request = urllib.request.Request(
        f"https://ntfy.sh/{topic}{path}", data=text.encode(), headers={"Title": "Quant AI"} | headers
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as answer:
            return answer.status == 200
    except OSError as exc:
        print(f"{datetime.now(UTC).isoformat()} teléfono: {type(exc).__name__}", flush=True)
        return False


def main():
    HOME.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    state = read(HOME / "estado.json")
    problems = observe(now)
    boot = output("/usr/sbin/sysctl", "-n", "kern.bootsessionuuid").strip()
    state, alerts, good = step(state, problems, now, boot)
    if alerts:
        window("\n".join(alerts))
        phone("", "\n".join(alerts), Priority="high")
    for text in good:
        banner(text)
        phone("", text)
    pinged = when(state.get("ping"))
    if (pinged is None or now - pinged >= PING) and phone(
        "/mac-callada",
        "La Mac lleva 45 minutos sin dar señales: puede estar apagada, dormida o sin internet. "
        "Los bots no corren mientras tanto.",
        **{"X-Delay": SILENCE, "Priority": "high"},
    ):
        state["ping"] = now.isoformat()
    state["problems"] = problems
    temporary = HOME / "estado.tmp"
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    temporary.replace(HOME / "estado.json")
    if alerts or good:
        print(now.isoformat(), alerts, good, flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["probar"]:
        window("Esto es solo una prueba. Así se verá el aviso si un bot se para.")
        phone("", "Esto es solo una prueba del aviso.")
    else:
        main()
