import pytest

from quant_ai.modes import CONFIRM_TOKEN, ModeTransitionError, TradingMode, transition


def test_safe_transitions_allowed():
    assert transition(TradingMode.RESEARCH, TradingMode.PAPER) == TradingMode.PAPER


def test_live_requires_confirmation():
    with pytest.raises(ModeTransitionError):
        transition(TradingMode.PAPER, TradingMode.ASSISTED_LIVE)
    with pytest.raises(ModeTransitionError):
        transition(TradingMode.PAPER, TradingMode.ASSISTED_LIVE, "yes")


def test_live_with_exact_token():
    assert (
        transition(TradingMode.READ_ONLY, TradingMode.ASSISTED_LIVE, CONFIRM_TOKEN)
        == TradingMode.ASSISTED_LIVE
    )


def test_unknown_mode_rejected():
    with pytest.raises(ModeTransitionError):
        transition(TradingMode.RESEARCH, "autonomous")  # type: ignore[arg-type]


def test_raw_current_mode_cannot_bypass_validation():
    with pytest.raises(ModeTransitionError, match="unknown current mode"):
        transition("assisted_live", TradingMode.ASSISTED_LIVE)  # type: ignore[arg-type]
