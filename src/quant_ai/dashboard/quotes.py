"""Optional free, delayed Yahoo quote lookups (read-only GET; no account, no credentials)."""

from __future__ import annotations

from datetime import UTC, datetime


def fetch_quotes(symbols: tuple[str, ...]) -> dict[str, dict]:
    """Return {symbol: {price, as_of}} for symbols Yahoo answered; missing symbols are omitted.

    Yahoo's free quotes are unofficial and delayed; the caller must label them as such. Any
    failure returns what succeeded (possibly nothing) and never raises into the UI.
    """
    out: dict[str, dict] = {}
    try:
        import yfinance as yf
    except Exception:
        return out
    for s in symbols:
        try:
            info = yf.Ticker(s).fast_info
            price = float(info["last_price"])
            if price > 0 and price == price:
                out[s] = {"price": price, "as_of": datetime.now(UTC).isoformat()}
        except Exception:
            continue
    return out
