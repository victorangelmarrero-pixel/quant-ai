"""Trading modes and the transition guard.

Live-capable modes can never be entered implicitly: the caller must pass an
explicit, matching confirmation token. Autonomous live trading does not exist.
"""

from __future__ import annotations

from enum import StrEnum


class TradingMode(StrEnum):
    RESEARCH = "research"  # analysis only, no broker access
    PAPER = "paper"  # simulated trading
    READ_ONLY = "read_only"  # authorized broker reads, no orders
    ASSISTED_LIVE = "assisted_live"  # order proposals need human approval each time


LIVE_CAPABLE = frozenset({TradingMode.ASSISTED_LIVE})
CONFIRM_TOKEN = "I-AUTHORIZE-ASSISTED-LIVE"


class ModeTransitionError(Exception):
    pass


def transition(current: TradingMode, target: TradingMode, confirmation: str | None = None) -> TradingMode:
    """Return the new mode, or raise. Fails closed: anything unexpected is rejected."""
    if not isinstance(current, TradingMode):
        raise ModeTransitionError(f"unknown current mode: {current!r}")
    if not isinstance(target, TradingMode):
        raise ModeTransitionError(f"unknown mode: {target!r}")
    if target in LIVE_CAPABLE and target != current and confirmation != CONFIRM_TOKEN:
        raise ModeTransitionError("entering a live-capable mode requires explicit confirmation")
    return target
