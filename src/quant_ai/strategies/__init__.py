from quant_ai.strategies.base import Classification, Signal, Strategy
from quant_ai.strategies.mean_reversion import MeanReversion, MeanReversionParams
from quant_ai.strategies.momentum import Momentum, MomentumParams
from quant_ai.strategies.trend import TrendFollowing, TrendParams


def default_strategies() -> list[Strategy]:
    return [TrendFollowing(), MeanReversion(), Momentum()]


__all__ = [
    "Classification",
    "MeanReversion",
    "MeanReversionParams",
    "Momentum",
    "MomentumParams",
    "Signal",
    "Strategy",
    "TrendFollowing",
    "TrendParams",
    "default_strategies",
]
