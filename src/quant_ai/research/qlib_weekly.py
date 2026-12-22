"""Calendar, total-return labels and cash-only execution for the weekly ETF study."""

from dataclasses import dataclass
from math import isfinite

import pandas as pd

SYMBOLS = tuple("SPY QQQ IWM DIA EFA EEM TLT LQD HYG GLD XLB XLE XLF XLI XLK XLP XLU XLV XLY".split())
STARTING_CASH = 100.0
PRIMARY_COST = 0.00015
SENSITIVITY_COST = 0.001


def weekly_decisions(sessions):
    """The last observed session in each ISO week."""
    sessions = pd.DatetimeIndex(sessions)
    if not sessions.is_monotonic_increasing or sessions.has_duplicates:
        raise ValueError("Expected distinct sessions in chronological order")
    return sessions[~sessions.to_period("W-FRI").duplicated(keep="last")]


def total_return_labels(opens, dividends):
    """Enter at t+1 and exit at t+6, crediting ex-dates t+2 through t+6."""
    return (opens.shift(-6) + dividends.rolling(5, min_periods=5).sum().shift(-6)) / opens.shift(-1) - 1


def eligible_rows(opens):
    prior = opens.notna().cumsum().shift(fill_value=0)
    return opens.notna() & prior.ge(252)


def annual_fit_masks(signal_dates, label_ends, cutoff):
    """Separate the two full early-stopping years and purge crossing training labels."""
    early_start = pd.Timestamp(cutoff.year - 2, 1, 1)
    current_start = pd.Timestamp(cutoff.year, 1, 1)
    complete = label_ends <= cutoff
    train = complete & (signal_dates >= pd.Timestamp("2001-01-01")) & (label_ends < early_start)
    early = complete & (signal_dates >= early_start) & (signal_dates < current_start)
    return train, early


def top_three(scores, cost):
    """Use the configured order for equal scores and the best score for the cash hurdle."""
    ranked = sorted(
        (symbol for symbol in SYMBOLS if symbol in scores and isfinite(scores[symbol])),
        key=scores.__getitem__,
        reverse=True,
    )
    return tuple(ranked[:3]) if ranked and scores[ranked[0]] > 2 * cost else ()


@dataclass
class Lot:
    entered: pd.Timestamp
    price: float
    units: float
    cost: float
    dividends: float = 0.0


@dataclass
class Simulation:
    equity: pd.Series
    fills: list
    trades: list


class Book:
    def __init__(self, cost):
        self.cost = cost
        self.cash = STARTING_CASH
        self.positions = {}
        self.fills = []
        self.trades = []

    @staticmethod
    def price(prices, symbol):
        value = float(prices[symbol])
        if not isfinite(value) or value <= 0:
            raise ValueError(f"Missing or invalid execution/mark price for {symbol} on {prices.name}")
        return value

    def credit_dividends(self, dividends, lots):
        for symbol, units in self.positions.items():
            dividend = float(dividends[symbol])
            if not isfinite(dividend) or dividend < 0:
                raise ValueError(f"Missing or invalid dividend for held {symbol} on {dividends.name}")
            credit = units * dividend
            self.cash += credit
            if symbol in lots:
                lots[symbol].dividends += credit

    def fill(self, prices, symbol, units_delta):
        if units_delta == 0:
            return 0.0
        price = self.price(prices, symbol)
        units = self.positions.get(symbol, 0) + units_delta
        notional = price * units_delta
        cost = abs(notional) * self.cost
        if units < 0 or self.cash - notional - cost < -1e-9:
            raise ValueError("Cash-only portfolio cannot overspend or go short")
        self.cash = max(0.0, self.cash - notional - cost)
        if units == 0:
            self.positions.pop(symbol)
        else:
            self.positions[symbol] = units
        self.fills.append(
            {
                "date": prices.name.date().isoformat(),
                "symbol": symbol,
                "side": "BUY" if units_delta > 0 else "SELL",
                "price": price,
                "units": abs(units_delta),
                "cost": cost,
                "units_after": units,
            }
        )
        return cost

    def value(self, prices):
        return self.cash + sum(units * self.price(prices, symbol) for symbol, units in self.positions.items())

    def rotate(self, prices, target, lots):
        """Sell dropped names first, preserve retained lots, then split available cash."""
        for symbol in tuple(lots):
            if symbol in target:
                continue
            lot = lots.pop(symbol)
            exit_price = self.price(prices, symbol)
            exit_cost = self.fill(prices, symbol, -lot.units)
            entry_notional = lot.units * lot.price
            gross = lot.units * (exit_price - lot.price) + lot.dividends
            self.trades.append(
                {
                    "symbol": symbol,
                    "entry_date": lot.entered.date().isoformat(),
                    "exit_date": prices.name.date().isoformat(),
                    "units": lot.units,
                    "entry_price": lot.price,
                    "exit_price": exit_price,
                    "dividends": lot.dividends,
                    "gross_pnl": gross,
                    "gross_return": gross / entry_notional,
                    "cost": lot.cost + exit_cost,
                    "net_pnl": gross - lot.cost - exit_cost,
                }
            )
        new = tuple(symbol for symbol in target if symbol not in lots)
        if not new or self.cash == 0:
            return
        notional = self.cash / len(new) / (1 + self.cost)
        for symbol in new:
            price = self.price(prices, symbol)
            units = notional / price
            fee = self.fill(prices, symbol, units)
            lots[symbol] = Lot(prices.name, price, units, fee)

    def rebalance(self, prices, target):
        """Equal post-cost dollar weights, solving fees on the actual orders."""
        if not target:
            for symbol, units in tuple(self.positions.items()):
                self.fill(prices, symbol, -units)
            return
        current = {symbol: size * self.price(prices, symbol) for symbol, size in self.positions.items()}
        universe = dict.fromkeys((*current, *target))
        equity = self.cash + sum(current.values())
        lo, hi = 0.0, equity / len(target)
        for _ in range(52):
            middle = (lo + hi) / 2
            turnover = sum(abs((middle if s in target else 0) - current.get(s, 0)) for s in universe)
            if middle * len(target) + turnover * self.cost <= equity:
                lo = middle
            else:
                hi = middle
        deltas = {
            symbol: (lo / self.price(prices, symbol) if symbol in target else 0)
            - self.positions.get(symbol, 0)
            for symbol in universe
        }
        for symbol, delta in sorted(deltas.items(), key=lambda item: item[1]):
            if abs(delta) > 1e-12:
                self.fill(prices, symbol, delta)


def simulate(opens, closes, dividends, targets, cost, *, equal_weight=False):
    """Record daily equity, execute open orders, and liquidate at the window's final close."""
    book = Book(cost)
    lots = {}
    equity = {}
    last = opens.index[-1]
    for session, open_prices in opens.iterrows():
        book.credit_dividends(dividends.loc[session], lots)
        if session in targets:
            if equal_weight:
                book.rebalance(open_prices, targets[session])
            else:
                book.rotate(open_prices, targets[session], lots)
        close_prices = closes.loc[session]
        if session == last:
            if equal_weight:
                book.rebalance(close_prices, ())
            else:
                book.rotate(close_prices, (), lots)
        equity[session] = book.value(close_prices)
    return Simulation(pd.Series(equity, dtype=float), book.fills, book.trades)
