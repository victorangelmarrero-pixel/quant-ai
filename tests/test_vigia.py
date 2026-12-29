import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

spec = importlib.util.spec_from_file_location("vigia", Path(__file__).parents[1] / "scripts/vigia.py")
vigia = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vigia)

NOW = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


def ago(minutes):
    return (NOW - minutes * MIN).isoformat()


def bot(health, state=None, loaded=True, beats=True):
    return vigia.bot_problem("Bot", health, state or {}, loaded, beats, NOW)


def test_bot_states():
    ok = {"status": "healthy", "heartbeat": ago(1), "as_of": ago(60)}
    assert bot(ok) is None
    assert bot(ok | {"status": "complete", "as_of": ago(9999)}, loaded=False) is None
    assert "no está encendido" in bot(ok, loaded=False)
    assert "parado" in bot(ok | {"heartbeat": ago(16)})
    assert "atrasado" in bot(ok | {"as_of": ago(131)})
    assert "no ha anotado" in bot({"status": "blocked", "heartbeat": ago(1)})
    # Un bot de cada hora que falla una vez se juzga por lo último que anotó.
    blocked = {"status": "blocked", "heartbeat": ago(40)}
    assert bot(blocked, {"as_of": ago(100)}, beats=False) is None
    assert "atrasado" in bot(blocked, {"as_of": ago(200)}, beats=False)
    assert "parado" in bot({})


def test_nasdaq(tmp_path):
    job = {"loaded": True, "running": False, "exit": 0}
    session = (NOW - 30 * MIN, NOW + 360 * MIN)

    def check(now=NOW, session=session, **change):
        return vigia.nasdaq_problem(tmp_path, job | change, now, session)

    assert check() is None  # apagado a propósito
    (tmp_path / "datos").mkdir()
    (tmp_path / "encendido.json").write_text('{"desde": "2026-12-28"}')
    assert "no está corriendo" in check()
    assert check(running=True) is None
    assert check(session=None) is None
    assert check(now=NOW - timedelta(days=3)) is None
    assert "no está encendido" in check(loaded=False)
    assert "falló" in check(exit=1, session=None)
    row = {"hora": NOW.isoformat(), "que": "AVISO: la bolsa cerró con posición abierta"}
    (tmp_path / "datos/registro.jsonl").write_text(json.dumps(row) + "\n")
    assert "posición abierta" in check(session=None)
    (tmp_path / "datos/DETENIDO.txt").write_text("x")
    assert "se detuvo" in check()


def test_battery():
    text = "Now drawing from '{}'\n -InternalBattery-0 (id=1)\t{}%; discharging; present: true"
    assert vigia.battery_problem(text.format("AC Power", 5)) is None
    assert vigia.battery_problem(text.format("Battery Power", 51)) is None
    assert vigia.battery_problem(text.format("Battery Power", 50))[0] == "bateria50"
    assert vigia.battery_problem(text.format("Battery Power", 9))[0] == "bateria20"
    assert vigia.battery_problem("") is None


def run(state, problems, minutes, boot="a"):
    return vigia.step(state, problems, NOW + minutes * MIN, boot)


def test_alert_after_three_checks_once_and_recovery():
    state, bad = {}, {"x": "X falló"}
    sent = []
    for k in range(6):
        state, alerts, good = run(state, bad, 5 * k)
        sent.append(len(alerts))
        assert not good
    assert sent == [0, 0, 1, 0, 0, 0]
    state, alerts, good = run(state, {}, 30)
    assert not alerts and "Ya se arregló" in good[0]
    assert run(state, {}, 35)[1:] == ([], [])


def test_repeats_after_twelve_hours():
    state = {}
    total = sum(len(run_result[1]) for run_result in _long(state, 13 * 12))
    assert total == 2


def _long(state, checks):
    for k in range(checks):
        result = run(state, {"x": "X"}, 5 * k)
        state = result[0]
        yield result


def test_waking_up_restarts_the_count():
    state = run(run({}, {"x": "X"}, 0)[0], {"x": "X"}, 5)[0]
    state, alerts, _ = run(state, {"x": "X"}, 300)  # la Mac durmió casi 5 horas
    assert not alerts
    assert run(state, {}, 305)[1:] == ([], [])


def test_battery_alerts_at_once_and_quietly_clears():
    state, alerts, _ = run({}, {"bateria50": "50%"}, 0)
    assert alerts == ["50%"]
    state, alerts, good = run(state, {"bateria20": "20%"}, 5)
    assert alerts == ["20%"] and not good
    assert run(state, {}, 10)[1:] == ([], [])


def test_reboot_is_confirmed_once_everything_is_back():
    state = run({}, {}, 0)[0]
    state, alerts, good = run(state, {"x": "X"}, 60, "b")
    assert not alerts and not good
    state, _, good = run(state, {}, 65, "b")
    assert good == ["La Mac se reinició y todo volvió solo."]
    assert run(state, {}, 70, "b")[2] == []


def test_no_phone_without_a_topic(tmp_path, monkeypatch):
    monkeypatch.setattr(vigia, "HOME", tmp_path)
    monkeypatch.setattr(vigia.urllib.request, "urlopen", lambda *a, **k: 1 / 0)
    assert vigia.phone("", "hola") is False
