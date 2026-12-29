"""Funded-account simulator with configurable rules. The rules are examples, not those of any real firm."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from quant_ai.lab.data import Sessions
from quant_ai.lab.specs import Instrument

MODES = ("fija", "sigue al cierre", "sigue en vivo")


@dataclass(frozen=True)
class Rules:
    start: float = 50_000.0
    target: float = 3_000.0
    max_loss: float = 2_000.0
    mode: str = "sigue al cierre"
    daily_loss: float | None = None  # the day stops there; it does not end the account
    contracts: float = 1
    max_contracts: float = 1
    consistency: float | None = None  # the best day may be at most this share of the profit
    min_days: int = 0  # days with a trade
    max_sessions: int | None = None
    fee_once: float = 0.0
    fee_monthly: float = 0.0

    def __post_init__(self):
        if self.mode not in MODES or min(self.target, self.max_loss, self.contracts) <= 0:
            raise ValueError("reglas de cuenta inválidas")
        if self.contracts > self.max_contracts:
            raise ValueError("más contratos de los permitidos")


def excursions(
    s: Sessions, inst: Instrument, trades: list[dict]
) -> dict[int, tuple[np.ndarray, np.ndarray, float]]:
    """Per session: best and worst open result at each minute of the trade (cost included), and the final net.

    The exit minute only shows the exit price, because the rest of that minute happened after leaving.
    """
    out = {}
    for t in trades:
        a, b, side = t["entry_bar"], t["exit_bar"], 1 if t["side"] == "largo" else -1
        i, value = t["session"], t["quantity"] * inst.multiplier
        high, low = s.h[i, a:b] * s.tick, s.l[i, a:b] * s.tick
        good, bad = (high, low) if side > 0 else (low, high)
        # A move past the exit level cannot have been experienced, except for a gap that is already in the exit price.
        up = np.minimum(side * (good - t["entry"]), side * (t["target"] - t["entry"])) * value - t["cost"]
        down = np.maximum(side * (bad - t["entry"]), side * (t["stop"] - t["entry"])) * value - t["cost"]
        out[i] = (np.r_[up, t["net"]], np.r_[down, t["net"]], t["net"])
    return out


def attempt(path: dict, first: int, last: int, rules: Rules) -> dict:
    """One account from session `first`. Inside a minute the high comes before the low, the worse order."""
    r, size = rules, rules.contracts
    balance = peak = worst_drop = 0.0
    traded, best_day, fail = 0, 0.0, None
    k = first
    for k in range(first, last):  # noqa: B007
        if k in path:
            up, down, net = path[k]
            up, down, net = up * size, down * size, net * size
            if r.daily_loss is not None and (down <= -r.daily_loss).any():
                stop = int((down <= -r.daily_loss).argmax())
                up, down = up[: stop + 1], np.r_[down[:stop], -r.daily_loss]
                net = -r.daily_loss
            if r.mode == "sigue en vivo":
                tops = np.maximum(np.maximum.accumulate(balance + up), peak)
                floor = tops - r.max_loss
                peak = float(tops[-1])
            else:
                floor = (peak if r.mode == "sigue al cierre" else 0.0) - r.max_loss
            low = balance + down
            traded += 1
            if (low <= floor).any():
                loss = (
                    np.minimum(floor, low)[int((low <= floor).argmax())]
                    if np.ndim(floor)
                    else min(floor, low.min())
                )
                balance, fail = float(loss), "pérdida máxima"
                break
            balance += float(net)
            best_day = max(best_day, float(net))
            peak = max(peak, balance)
            worst_drop = max(worst_drop, peak - balance)
        reached = balance >= r.target
        even = r.consistency is None or best_day <= r.consistency * max(balance, 1e-9)
        if reached and even and traded >= r.min_days:
            return _account("aprobada", None, first, k, balance, traded, worst_drop, rules)
        if r.max_sessions is not None and k - first + 1 >= r.max_sessions:
            fail = "se acabó el tiempo"
            break
    if fail:
        return _account("fallada", fail, first, k, balance, traded, worst_drop, rules)
    reason = "no llegó a la meta ni al límite"
    return _account("pendiente", reason, first, k, balance, traded, worst_drop, rules)


def _account(status, reason, first, last, balance, traded, drop, r):
    sessions = last - first + 1
    fees = r.fee_once + r.fee_monthly * int(np.ceil(sessions / 21))
    return {"status": status, "reason": reason, "first": first, "last": last, "sessions": sessions, "profit": balance,
            "traded_days": traded, "max_drop": drop, "fees": fees, "profit_after_fees": balance - fees}  # fmt: skip


def simulate(path: dict, dates: np.ndarray, rules: Rules, segments: dict[str, tuple[int, int]]) -> dict:
    """A new account on the first session of each month. Segments never share an account."""
    out = {"rules": asdict(rules), "segments": {}}
    months = np.asarray(dates, "datetime64[M]")
    for name, (a, b) in segments.items():
        starts = [i for i in range(a, b) if i == a or months[i] != months[i - 1]]
        runs = [attempt(path, i, b, rules) for i in starts]
        for x in runs:
            x["start_date"], x["end_date"] = str(dates[x["first"]]), str(dates[x["last"]])
        done = [x for x in runs if x["status"] != "pendiente"]
        passed = [x for x in runs if x["status"] == "aprobada"]
        overlap = sum(x["last"] >= y["first"] for x, y in zip(runs, runs[1:], strict=False))
        alone, free = [], -1
        for x in runs:
            if x["first"] > free:
                alone.append(x)
                free = x["last"]
        settled = [x for x in alone if x["status"] != "pendiente"]
        reasons: dict[str, int] = {}
        for x in runs:
            if x["reason"]:
                reasons[x["reason"]] = reasons.get(x["reason"], 0) + 1
        out["segments"][name] = {
            "accounts": runs, "total": len(runs), "passed": len(passed), "failed": len(done) - len(passed),
            "pending": len(runs) - len(done), "pass_rate_decided": len(passed) / len(done) if done else None,
            "pass_rate_all": len(passed) / len(runs) if runs else None,
            "median_sessions_to_pass": float(np.median([x["sessions"] for x in passed])) if passed else None,
            "fees": sum(x["fees"] for x in runs), "reasons": reasons, "overlapping_windows": overlap,
            "independent": {"total": len(alone), "decided": len(settled),
                            "passed": sum(x["status"] == "aprobada" for x in settled)},
        }  # fmt: skip
    return out
