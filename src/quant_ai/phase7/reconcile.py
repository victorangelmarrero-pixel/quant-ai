"""Independently rebuild the paper ledger using the journal as the source."""

import json
from dataclasses import dataclass, field
from math import isclose, isfinite


def _compare(errors, path, expected, actual):
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(expected.keys() | actual.keys()):
            if key not in actual:
                errors.append(f"{path}.{key}: missing")
            elif key not in expected:
                errors.append(f"{path}.{key}: unexpected")
            else:
                _compare(errors, f"{path}.{key}", expected[key], actual[key])
        return
    if isinstance(expected, list) and isinstance(actual, list):
        _compare(errors, f"{path}.count", len(expected), len(actual))
        for index, (left, right) in enumerate(zip(expected, actual, strict=False)):
            _compare(errors, f"{path}[{index}]", left, right)
        return
    if type(expected) in {int, float} and type(actual) in {int, float}:
        equal = isclose(expected, actual, rel_tol=1e-12, abs_tol=1e-9)
    else:
        equal = type(expected) is type(actual) and expected == actual
    if not equal:
        errors.append(f"{path}: expected {expected!r}, found {actual!r}")


def _select(row, fields):
    if not isinstance(row, dict):
        return row
    return {key: row[key] for key in fields if key in row}


POSITION_FIELDS = (
    "side",
    "qty",
    "avg_price",
    "opened_at",
    "margin_usd",
    "leverage",
    "entry_cost_usd",
    "financing_usd",
    "last_price",
)
FILL_FIELDS = ("symbol", "kind", "ts", "qty", "fill_price", "cost_usd", "notional_usd", "quote_source")
TRADE_FIELDS = (
    "symbol",
    "side",
    "qty",
    "opened_at",
    "closed_at",
    "entry_price",
    "exit_price",
    "close_reason",
    "gross_pnl_usd",
    "net_pnl_usd",
)


def _snapshot_fields(snapshot):
    result = _select(snapshot, ("cash", "positions", "equity", "gross_pnl_usd", "net_pnl_usd"))
    if isinstance(result, dict) and isinstance(result.get("positions"), dict):
        result["positions"] = {
            symbol: _select(position, POSITION_FIELDS) for symbol, position in result["positions"].items()
        }
    return result


def _number(row, key):
    value = row[key]
    if type(value) not in {int, float} or not isfinite(value):
        raise ValueError(f"{key} must be finite")
    return value


@dataclass
class Account:
    initial: float
    start: str
    cash: float = field(init=False)
    entries: dict = field(default_factory=dict)
    trades: list = field(default_factory=list)
    fills: list = field(default_factory=list)
    history: list = field(init=False)
    last_snapshot: dict = field(init=False)

    def __post_init__(self):
        self.cash = self.initial
        self.history = [{"ts": self.start, "equity": self.initial, "deposited": self.initial}]
        self.last_snapshot = self.snapshot({})

    def snapshot(self, marks):
        positions = {
            symbol: {
                "side": "long",
                "qty": buy["quantity"],
                "avg_price": buy["simulated_price"],
                "opened_at": buy["fill_ts"],
                "last_price": marks[symbol],
                "leverage": 1,
                "margin_usd": buy["quantity"] * buy["simulated_price"],
                "entry_cost_usd": buy["cost_usd"],
                "financing_usd": buy["carry"],
            }
            for symbol, buy in self.entries.items()
        }
        return {
            "cash": self.cash,
            "positions": positions,
            "equity": self.cash + sum(row["qty"] * row["last_price"] for row in positions.values()),
            "gross_pnl_usd": sum(trade["gross_pnl_usd"] for trade in self.trades),
            "net_pnl_usd": sum(trade["net_pnl_usd"] for trade in self.trades),
        }

    def fill(self, row, errors, label):
        symbol = row["asset"]
        quantity, observed, price = (
            _number(row, name)
            for name in (
                "quantity",
                "observed_price",
                "simulated_price",
            )
        )
        fee, spread, slippage, funding, borrow = (
            _number(row, name)
            for name in ("fee_usd", "spread_usd", "slippage_usd", "funding_usd", "borrow_usd")
        )
        if (
            row["direction"] != "long"
            or row["leverage"] != 1
            or row["status"] != "filled"
            or min(quantity, observed, price) <= 0
            or min(fee, spread, slippage, borrow) < 0
        ):
            raise ValueError("unsupported paper fill")
        carry = funding + borrow
        costs = quantity * abs(price - observed) + fee
        _compare(errors, f"{label}.cost_usd", costs, row["cost_usd"])
        _compare(errors, f"{label}.total_execution_cost", costs, spread + slippage + fee)
        _compare(errors, f"{label}.notional_usd", quantity * observed, row["notional_usd"])
        _compare(errors, f"{label}.balance_before", self.cash, row["balance_before"])
        if row["side"] == "buy":
            if symbol in self.entries:
                raise ValueError(f"overlapping entry for {symbol}")
            self.cash -= quantity * price + fee + carry
            if -1e-10 <= self.cash < 0:
                self.cash = 0.0
            if self.cash < 0:
                errors.append(f"{label}: buy overdraws cash by {-self.cash}")
            self.entries[symbol] = row | {"cost_usd": costs, "carry": carry}
            kind = "open"
        elif row["side"] == "sell":
            entry = self.entries.get(symbol)
            if (
                not entry
                or entry["quantity"] != quantity
                or entry["fill_id"] != row["entry_fill_id"]
                or entry["trade_id"] != row["trade_id"]
            ):
                raise ValueError(f"exit does not match a full open lot for {symbol}")
            del self.entries[symbol]
            self.cash += quantity * price - fee - carry
            gross = quantity * (observed - entry["observed_price"])
            net = (
                quantity * (price - entry["simulated_price"])
                - fee
                - entry["fee_usd"]
                - carry
                - entry["carry"]
            )
            for key, value in (("gross_pnl_usd", gross), ("net_pnl_usd", net)):
                _compare(errors, f"{label}.{key}", value, row[key])
            self.trades.append(
                {
                    "symbol": symbol,
                    "side": "long",
                    "qty": quantity,
                    "opened_at": entry["fill_ts"],
                    "closed_at": row["fill_ts"],
                    "entry_price": entry["simulated_price"],
                    "exit_price": price,
                    "close_reason": row["reason"],
                    "gross_pnl_usd": gross,
                    "net_pnl_usd": net,
                }
            )
            kind = "close"
        else:
            raise ValueError(f"unknown fill side {row['side']!r}")
        _compare(errors, f"{label}.balance_after", self.cash, row["balance_after"])
        self.fills.append(
            {
                "symbol": symbol,
                "kind": kind,
                "ts": row["fill_ts"],
                "qty": quantity,
                "fill_price": price,
                "cost_usd": costs,
                "notional_usd": quantity * observed,
                "quote_source": row["quote_source"],
            }
        )


def _rebuild(records, errors):
    accounts, marks, orders, filled_orders, trade_ids = {}, {}, {}, set(), set()
    for record in records:
        kind, row = record["kind"], record["payload"]
        label = f"journal {kind} {record['event_id']}"
        try:
            if kind == "observation" and row["phase"] == "close":
                price = _number(row["candle"], "close")
                if price <= 0:
                    raise ValueError("invalid close mark")
                marks.setdefault(row["event_at"], {})[row["asset"]] = price
            if kind == "order":
                if row["order_id"] != record["event_id"]:
                    raise ValueError("order id differs from event id")
                orders[record["event_id"]] = row
            if kind == "fill":
                order_id = row["order_id"]
                if row["fill_id"] != record["event_id"] or order_id in filled_orders:
                    raise ValueError("duplicate or inconsistent fill or order id")
                order = orders[order_id]
                _compare(errors, f"{label}.order", order, _select(row, order))
                filled_orders.add(order_id)
                if row["side"] == "buy":
                    if row["trade_id"] in trade_ids:
                        raise ValueError("duplicate trade id")
                    trade_ids.add(row["trade_id"])
                accounts[row["portfolio"]].fill(row, errors, label)
            if kind == "accounting":
                portfolio, stamp = row["portfolio"], row["at"]
                if row["action"] == "opening":
                    initial = _number(row, "initial_cash")
                    if portfolio in accounts or initial <= 0:
                        raise ValueError("invalid or duplicate opening balance")
                    accounts[portfolio] = Account(initial, stamp)
                elif row["action"] == "snapshot":
                    account = accounts[portfolio]
                    if stamp <= account.history[-1]["ts"]:
                        raise ValueError("out-of-order account snapshot")
                    current = account.snapshot(marks[stamp])
                    _compare(
                        errors, f"{label}.before", account.last_snapshot, _snapshot_fields(row["before"])
                    )
                    _compare(errors, f"{label}.after", current, _snapshot_fields(row["after"]))
                    account.last_snapshot = current
                    account.history.append(
                        {"ts": stamp, "equity": current["equity"], "deposited": account.initial}
                    )
                else:
                    raise ValueError("unknown accounting action")
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
            errors.append(f"{label}: {exc}")
    for order_id in sorted(orders.keys() - filled_orders):
        errors.append(f"journal order {order_id}: missing fill")
    if not accounts:
        errors.append("journal: no portfolio opening balances")
    return accounts


def _project_rows(book, key, fields):
    rows = book.get(key)
    return [_select(row, fields) for row in rows] if isinstance(rows, list) else rows


def _compare_book(errors, label, identifier, account, book):
    if not isinstance(book, dict):
        errors.append(f"{label}: invalid portfolio")
        return
    expected = {
        "account_id": identifier,
        "initial_usd": account.initial,
        "created_at": account.start,
        "cash": account.cash,
        "positions": account.last_snapshot["positions"],
        "contributions": [],
        "equity_history": account.history,
        "fills": account.fills,
        "closed_trades": account.trades,
    }
    actual = _select(book, expected)
    if isinstance(actual.get("positions"), dict):
        actual["positions"] = {
            symbol: _select(position, POSITION_FIELDS) for symbol, position in actual["positions"].items()
        }
    actual["fills"] = _project_rows(book, "fills", FILL_FIELDS)
    actual["closed_trades"] = _project_rows(book, "closed_trades", TRADE_FIELDS)
    _compare(errors, label, expected, actual)


def _load_json(path, errors):
    try:
        value = json.loads(path.read_bytes())
        if not isinstance(value, dict):
            raise ValueError("expected an object")
        return value
    except (OSError, ValueError) as exc:
        errors.append(f"{path.name}: {exc}")
        return {}


def reconcile(root, journal, *, wait=True):
    errors = []
    with journal.locked(wait=wait) as (_, records):
        journal.check_anchors(records)
        accounts = _rebuild(records, errors)
        state = _load_json(root / "state.json", errors)
        checkpoint = state.get("journal")
        if not isinstance(checkpoint, dict) or checkpoint.get("pending") is not False:
            errors.append("state.json: no completed journal commit")
        else:
            try:
                if journal.checkpoint_suffix(records, checkpoint):
                    raise ValueError("journal truncated after a completed checkpoint")
            except (KeyError, TypeError, ValueError) as exc:
                errors.append(f"state.json journal checkpoint: {exc}")
        books = {}
        if not isinstance(state.get("portfolios"), list):
            errors.append("state.json: missing portfolio list")
        else:
            for book in state["portfolios"]:
                identifier = book.get("account_id") if isinstance(book, dict) else None
                if not isinstance(identifier, str) or identifier in books:
                    errors.append(f"state.json: invalid or duplicate portfolio id {identifier!r}")
                else:
                    books[identifier] = book
        mirrors = {path.stem: path for path in (root / "portfolios").glob("*.json")}
        for identifier, account in sorted(accounts.items()):
            _compare(
                errors, f"state.json.as_of ({identifier})", account.history[-1]["ts"], state.get("as_of")
            )
            _compare(errors, f"state.json.start ({identifier})", account.start, state.get("start"))
            if identifier in books:
                _compare_book(errors, f"state.json:{identifier}", identifier, account, books[identifier])
            else:
                errors.append(f"state.json: missing portfolio {identifier}")
            if identifier in mirrors:
                path = mirrors[identifier]
                _compare_book(
                    errors, f"portfolios/{path.name}", identifier, account, _load_json(path, errors)
                )
            else:
                errors.append(f"portfolios/: missing portfolio {identifier}")
        for identifier in sorted(books.keys() - accounts.keys()):
            errors.append(f"state.json: unexpected portfolio {identifier}")
        for identifier in sorted(mirrors.keys() - accounts.keys()):
            errors.append(f"portfolios/: unexpected portfolio {identifier}")
    return len(accounts), errors
