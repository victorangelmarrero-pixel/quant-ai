"""Paper tests calculated once a week somewhere else, from one result file copied to this Mac.

The file holds the trades and the 30-minute candles of the measured period. Everything is checked again here, so a
wrong file shows as an error instead of as a result. Nothing is written.
"""

import json
import math
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("America/Puerto_Rico")
UPDATES = (5, 14, 23)  # Saturday, 2:23 PM in Puerto Rico
GRACE = timedelta(hours=12)  # the copy may arrive later the same day
CENT = 0.005


def _update(now, back):
    """The last weekly update before now, or the next one."""
    weekday, hour, minute = UPDATES
    moment = now.astimezone(ZONE).replace(hour=hour, minute=minute, second=0, microsecond=0)
    moment += timedelta(days=(weekday - moment.weekday()) % 7)
    if moment <= now:
        moment += timedelta(days=7)
    return moment - timedelta(days=7) if back else moment


def _day(value):
    return datetime.combine(value, datetime.min.time(), ZONE)


def read(path, entry):
    """The checked result, or None before the first measured session."""
    if not path.is_file():
        return None
    raw = json.loads(path.read_bytes())
    if raw["version"] != 1:
        raise ValueError("unknown result version")
    if raw["sesiones"] == 0:
        return None
    stake, last_exit, trades = entry["stake_usd"], None, []
    for row in raw["operaciones"]:
        opened, closed = (datetime.fromisoformat(row[key]) for key in ("entrada", "salida"))
        side, paid, got = row["lado"], row["precio_entrada"], row["precio_salida"]
        gross = stake * side * (got / paid - 1)
        if side not in (1, -1) or closed < opened or opened.date() != closed.date():
            raise ValueError("a trade has a wrong side or stays overnight")
        if last_exit and opened < last_exit:
            raise ValueError("two trades overlap")
        if not entry["start"] <= opened.date() <= entry["end"]:
            raise ValueError("a trade is outside the measured period")
        if abs(gross - row["bruto"]) > CENT or abs(row["bruto"] - row["costo"] - row["neto"]) > CENT or row["costo"] < 0:
            raise ValueError("a trade does not add up")
        last_exit = closed
        trades.append(
            {
                "opened_at": opened.astimezone(UTC).isoformat(),
                "closed_at": closed.astimezone(UTC).isoformat(),
                "side": "long" if side == 1 else "short",
                "entry": paid,
                "exit": got,
                "reason": row["motivo"],
                "gross_usd": row["bruto"],
                "cost_usd": row["costo"],
                "net_usd": row["neto"],
            }
        )
    bars = [
        dict(zip(("time", "open", "high", "low", "close", "volume"), (_ms(bar[0]), *map(float, bar[1:])), strict=True))
        for bar in raw["velas_30m"]
    ]
    if any(a["time"] >= b["time"] for a, b in zip(bars, bars[1:], strict=False)):
        raise ValueError("candles are out of order")
    if not all(math.isfinite(value) for bar in bars for value in bar.values()):
        raise ValueError("a candle has no price")
    return {
        "updated_at": datetime.fromisoformat(raw["actualizado"]).astimezone(UTC).isoformat(),
        "last_bar": datetime.fromisoformat(raw["ultima_vela"]).astimezone(UTC).isoformat(),
        "sessions": raw["sesiones"],
        "discarded": raw["dias_descartados"],
        "trades": trades,
        "bars": bars,
    }


def _ms(value):
    return int(datetime.fromisoformat(value).timestamp() * 1000)


def summary(result, stake):
    nets = [trade["net_usd"] for trade in result["trades"]]
    wins, losses = [n for n in nets if n > 0], [n for n in nets if n <= 0]
    balance = peak = drop = 0.0
    for net in nets:
        balance += net
        peak = max(peak, balance)
        drop = max(drop, peak - balance)
    return {
        "net_usd": sum(nets),
        "net_pct": sum(nets) / stake,
        "gross_usd": sum(trade["gross_usd"] for trade in result["trades"]),
        "costs_usd": sum(trade["cost_usd"] for trade in result["trades"]),
        "closed": len(nets),
        "win_rate": len(wins) / len(nets) if nets else None,
        "avg_win": sum(wins) / len(wins) if wins else None,
        "avg_loss": sum(losses) / len(losses) if losses else None,
        "max_drop_usd": drop,
    }


def status(entry, result, now):
    """One line of the test list, without its figures."""
    start, end = _day(entry["start"]), _day(entry["end"]) + timedelta(days=1)
    first = _update(start, back=False)
    due = max(_update(now, back=True), first)
    final = _update(end, back=False)
    updated = datetime.fromisoformat(result["updated_at"]) if result else None
    if updated and updated >= end:
        name = "complete"
    elif now > min(due, final) + GRACE and (updated is None or updated < min(due, final) - GRACE):
        name = "silent"
    elif result:
        name = "running"
    else:
        name = "scheduled" if now < start else "starting"
    upcoming = None if name == "complete" else max(_update(now, back=False), first)
    return {
        "status": name,
        "ended": name == "complete",
        "start": start.isoformat(),
        "end": (end - timedelta(seconds=1)).isoformat(),
        "as_of": result["last_bar"] if result else None,
        "updated_at": result["updated_at"] if result else None,
        "next_update_at": upcoming.isoformat() if upcoming and upcoming <= final else None,
    }


def fills(result, stake):
    """Each trade as the two marks the chart and the calendar read. Only the exit carries the result."""
    rows = []
    for n, trade in enumerate(result["trades"]):
        long = trade["side"] == "long"
        common = {"symbol": "QQQ", "version": "noise", "capital": stake, "qty": stake / trade["entry"]}
        rows.append(
            common
            | {"id": f"{n}-in", "ts": trade["opened_at"], "side": "buy" if long else "sell", "price": trade["entry"]}
            | {"cost_usd": 0.0, "reason": "noise_long" if long else "noise_short", "net_pnl_usd": None}
        )
        rows.append(
            common
            | {"id": f"{n}-out", "ts": trade["closed_at"], "side": "sell" if long else "buy", "price": trade["exit"]}
            | {"cost_usd": trade["cost_usd"], "reason": f"noise_{trade['reason']}", "net_pnl_usd": trade["net_usd"]}
        )
    return rows
