"""Contract rules and sizing, shared by the replay, the paper account and the synthetic exchange."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

MIN_NOTIONAL = 10.0  # dollars; Hyperliquid rejects smaller orders (minTradeNtlRejected)
SIZE_DECIMALS = {"BTC": 5, "ETH": 4, "SOL": 2, "XRP": 0, "DOGE": 0, "HYPE": 2, "AVAX": 2, "LINK": 1, "SUI": 1}
MAX_LEVERAGE = {"BTC": 40, "ETH": 25, "SOL": 20, "XRP": 20, "DOGE": 10, "HYPE": 10, "AVAX": 10, "LINK": 10, "SUI": 10}


@dataclass(frozen=True)
class Costs:
    fee: float = 0.00045  # taker, tier 0: https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees
    slip: float = 0.0003  # half spread plus slippage of a market order
    stop_slip: float = 0.0008
    funding: bool = True

    def times(self, k: float) -> Costs:
        return Costs(self.fee * k, self.slip * k, self.stop_slip * k, self.funding)


@dataclass(frozen=True)
class Limits:
    capital: float = 10_000.0
    risk: float = 0.01
    positions: int = 3
    open_risk: float = 0.03
    gross: float = 3.0
    net: float = 3.0
    per_asset: float = 1.5
    leverage: float = 5.0
    margin: float = 0.6
    daily_loss: float = 0.03

    def to_dict(self):
        return asdict(self)


def round_size(quantity: float, decimals: int) -> float:
    """Down, never up. The tiny allowance keeps 0.3 from becoming 0.2 through binary rounding."""
    unit = 10**decimals
    return math.floor(quantity * unit * (1 + 1e-12)) / unit


def valid_size(quantity: float, decimals: int) -> bool:
    return quantity > 0 and math.isfinite(quantity) and abs(quantity * 10**decimals - round(quantity * 10**decimals)) < 1e-6


def round_price(price: float, size_decimals: int, toward: int = 0) -> float:
    """Five significant figures and at most 6 - szDecimals decimals. Whole prices are always valid.

    `toward` +1 rounds up and -1 rounds down.
    """
    if price <= 0 or not math.isfinite(price):
        raise ValueError(f"precio inválido: {price}")
    if price >= 100_000:
        digits = 0
    else:
        digits = min(max(4 - math.floor(math.log10(price)), 0), 6 - size_decimals)
    unit = 10**digits
    how = math.ceil if toward > 0 else math.floor if toward < 0 else round
    return how(round(price * unit, 9)) / unit


def size_position(*, equity: float, entry: float, stop: float, decimals: int, max_leverage: float, costs: Costs,
                  limits: Limits, open_risk=0.0, gross=0.0, net=0.0, margin=0.0, side=1, risk_scale=1.0):  # fmt: skip
    """Quantity, planned risk and the reason when there is none.

    Every limit can only shrink the order. A size below the exchange minimum is skipped, not rounded up.
    """
    distance = abs(entry - stop)
    if equity <= 0 or distance <= 0 or (entry - stop) * side <= 0:
        return 0.0, 0.0, "stop inválido"
    per_unit = distance + entry * (costs.fee + costs.slip) + stop * (costs.fee + costs.stop_slip)
    budget = min(equity * limits.risk * min(risk_scale, 1.0), equity * limits.open_risk - open_risk)
    if budget <= 0:
        return 0.0, 0.0, "sin riesgo disponible"
    leverage = min(limits.leverage, max_leverage)
    room = min(limits.per_asset * equity, limits.gross * equity - gross, limits.net * equity - side * net,
               (limits.margin * equity - margin) * leverage)  # fmt: skip
    if room <= 0:
        return 0.0, 0.0, "sin espacio de exposición o margen"
    q = round_size(min(budget / per_unit, room / entry), decimals)
    if q * entry < MIN_NOTIONAL:
        return 0.0, 0.0, "menor que el mínimo del exchange"
    return q, q * per_unit, ""


# ---------------------------------------------------------------- account
class AccountError(ValueError):
    pass


def account_equity(state: dict) -> float:
    """Tradable equity for the account modes this module understands. Anything else is an error, never zero.

    Standard: `clearinghouseState.marginSummary.accountValue`. Unified: the USDC balance of the spot state plus open
    results, because the documentation says the perpetual state "is not meaningful" there.
    https://hyperliquid.gitbook.io/hyperliquid-docs/trading/account-abstraction-modes
    """
    mode = state.get("mode")
    if state.get("collateral") != "USDC":
        raise AccountError(f"garantía no admitida: {state.get('collateral')!r}. Solo USDC.")
    if state.get("position_mode", "one-way") != "one-way":
        raise AccountError("el modo de posiciones debe ser una sola dirección por moneda")
    if mode == "standard":
        value, where = state.get("marginSummary", {}).get("accountValue"), "marginSummary.accountValue"
    elif mode == "unified":
        value, where = state.get("spot", {}).get("USDC", {}).get("total"), "spot.USDC.total"
        if value is not None:
            if "unrealized" not in state:
                raise AccountError("cuenta unificada sin el resultado abierto: el capital quedaría incompleto")
            value = float(value) + float(state["unrealized"])
    else:
        raise AccountError(f"tipo de cuenta no admitido: {mode!r}. Se admiten standard y unified.")
    if value is None:
        raise AccountError(f"falta el campo {where} de una cuenta {mode}")
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise AccountError(f"el campo {where} no es un capital válido: {value}")
    return value


def check_contract(coin: str, market: dict) -> dict:
    """Specifications as the exchange lists them now. A missing one stops the session."""
    for k in ("sz_decimals", "max_leverage"):
        if not isinstance(market.get(k), int) or market[k] < 0:
            raise AccountError(f"{coin}: falta la especificación {k}")
    if market.get("delisted"):
        raise AccountError(f"{coin}: el contrato fue retirado")
    return market
