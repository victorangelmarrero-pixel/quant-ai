import pytest
from pydantic import ValidationError

from quant_ai.config import Settings, load_settings
from quant_ai.modes import TradingMode


def test_defaults_are_safe():
    s = Settings()
    assert s.mode == TradingMode.RESEARCH
    assert s.ai.external_budget_usd == 0.0
    assert s.ai.auto_external_calls is False
    assert s.risk.leverage_enabled is False
    assert s.risk.execution_enabled is False


def test_env_cannot_enable_live():
    with pytest.raises(ValueError):
        load_settings({"QUANT_AI_MODE": "assisted_live"})


def test_env_paper_mode():
    assert load_settings({"QUANT_AI_MODE": "paper"}).mode == TradingMode.PAPER


def test_settings_immutable_and_strict():
    s = Settings()
    with pytest.raises(ValidationError):
        s.mode = TradingMode.PAPER  # type: ignore[misc]
    with pytest.raises(ValidationError):
        Settings(unknown=1)  # type: ignore[call-arg]


@pytest.mark.parametrize("kwargs", [{"mode": "assisted_live"}, {"risk": {"execution_enabled": True}}])
def test_direct_settings_cannot_enable_live_or_execution(kwargs):
    with pytest.raises(ValidationError, match="execution are unavailable"):
        Settings(**kwargs)
