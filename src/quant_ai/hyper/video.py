"""What the video's author reported. Only for comparing afterwards: nothing in the strategy imports this file."""

from __future__ import annotations

REPORTED = {
    "url": "https://www.youtube.com/watch?v=WfZUOaGfNv8", "period": "diciembre de 2025 a diciembre de 2026", "start": 10_000, "final": 12_532,
    "return": 0.2532, "bitcoin": -0.446, "trades": 80, "wins": 24, "wins_reported_by_the_bot": 23, "win_rate": 0.30, "longest_losing": 21,
    "max_drawdown": 0.23, "max_drawdown_dollars": 2_817, "kills": 12, "top_5": 4_316, "other_trades": -1_784, "largest_win": 1_348,
    "largest_share": 0.533, "funding_included": False, "safety_tests": 29,
}  # fmt: skip


def compare(a: dict, b: dict) -> list[dict]:
    """Rows of reported against measured (A: no funding, like the video; B: with real funding)."""
    def top(d, n):
        return d["concentration"]["sums"][f"top_{n}"]

    rows = [("Capital final", "final", lambda d: d["summary"]["final"]), ("Ganancia", "return", lambda d: d["summary"]["return"]),
            ("Bitcoin en el mismo año", "bitcoin", lambda d: d["btc"][-1] / 10_000 - 1), ("Operaciones", "trades", lambda d: d["summary"]["trades"]),
            ("Ganadoras", "wins", lambda d: d["summary"]["wins"]), ("Aciertos", "win_rate", lambda d: d["summary"]["win_rate"]),
            ("Pérdidas seguidas, máximo", "longest_losing", lambda d: d["streaks"]["longest_losing"]),
            ("Caída máxima", "max_drawdown", lambda d: d["summary"]["max_drawdown"]),
            ("Caída máxima en dólares", "max_drawdown_dollars", lambda d: d["summary"]["max_drawdown_dollars"]),
            ("Días que se activó el límite diario", "kills", lambda d: len(d["kills"])),
            ("Las 5 mejores juntas", "top_5", lambda d: top(d, 5)), ("El resto junto", "other_trades", lambda d: d["concentration"]["net"] - top(d, 5)),
            ("La mejor operación", "largest_win", lambda d: d["concentration"]["largest_win"])]  # fmt: skip
    return [{"name": n, "key": k, "video": REPORTED[k], "a": f(a), "b": f(b)} for n, k, f in rows]
