"""Market-specific Phase 7 simulation policy."""

from dataclasses import dataclass
from functools import lru_cache

import pandas as pd

from quant_ai.backtest.costs import AssetCosts, CostModel
from quant_ai.data.models import AssetClass, Timeframe, load_watchlist
from quant_ai.phase7.journal import DEFAULT_ANCHORS, DEFAULT_ROOT, PROJECT_DATA

EQUITY_ROOT = PROJECT_DATA / "paper/phase7-equity"
EQUITY_ANCHORS = DEFAULT_ANCHORS.with_name("anchors-equity")
EQUITY_JOURNAL = "journal-equity"
EQUITY_DELAY = pd.Timedelta(minutes=20)


@dataclass(frozen=True)
class MarketProfile:
    name: str
    universe: tuple[tuple[str, AssetClass], ...]
    costs: CostModel
    cost_version: str
    flags: tuple[str, ...]
    session_based: bool = False
    fractional: bool = True

    @property
    def symbols(self):
        return tuple(symbol for symbol, _ in self.universe)

    def asset_costs(self, symbol):
        return self.costs.for_asset(dict(self.universe)[symbol])


CRYPTO = MarketProfile(
    "crypto",
    (("BTC/USD", AssetClass.CRYPTO), ("ETH/USD", AssetClass.CRYPTO)),
    CostModel(crypto=AssetCosts(half_spread_bps=95, slippage_bps=15, fee_bps=0, commission_usd=0)),
    "robinhood-indicative-spot-v1",
    ("FEE_SCHEDULE_UNVERIFIED",),
)


@lru_cache(maxsize=2)
def equity_profile(fractional=True):
    etfs = ("SPY", "QQQ", "IWM", "DIA")
    stocks = ("AAPL", "MSFT", "NVDA", "AMZN", "TSLA")
    universe = tuple((s, AssetClass.ETF) for s in etfs) + tuple((s, AssetClass.EQUITY) for s in stocks)
    watchlist = {
        row.symbol: row.asset_class
        for row in load_watchlist(PROJECT_DATA.parent / "config/watchlist.toml")
        if row.provider == "yahoo" and Timeframe.H1 in row.timeframes
    }
    if any(watchlist.get(symbol, kind) != kind for symbol, kind in universe):
        raise ValueError("Phase 7 equity universe disagrees with the Yahoo watchlist")
    return MarketProfile(
        "equity",
        tuple((symbol, watchlist.get(symbol, kind)) for symbol, kind in universe),
        CostModel(
            etf=AssetCosts(half_spread_bps=3, slippage_bps=5),
            equity=AssetCosts(half_spread_bps=8, slippage_bps=5),
        ),
        "equity-v1",
        (
            "FRACTIONAL_SHARES_ASSUMPTION" if fractional else "WHOLE_SHARES_ASSUMPTION",
            "FRACTIONAL_ACCESS_UNVERIFIED",
            "SEC_TAF_FEES_IGNORED",
        ),
        session_based=True,
        fractional=fractional,
    )


def equity_paths(args):
    """Resolve the equity defaults and reject paths overlapping the crypto worker."""
    args.root = (args.root or EQUITY_ROOT).resolve()
    args.journal_dir = (args.journal_dir or args.root / EQUITY_JOURNAL).expanduser().resolve()
    args.anchors_dir = (args.anchors_dir or EQUITY_ANCHORS).expanduser().resolve()
    protected = (
        DEFAULT_ROOT,
        DEFAULT_ANCHORS,
        PROJECT_DATA / "paper/phase7-feed",
        PROJECT_DATA / "logs",
        PROJECT_DATA / "quotes",
    )
    paths = [args.root, args.journal_dir, args.anchors_dir]
    if hasattr(args, "feed"):
        paths.append(args.feed)
    for path in paths:
        path = path.resolve()
        parts = {part.casefold() for part in path.parts}
        if ("paper" in parts and {"phase7", "phase7-feed"}.intersection(parts)) or any(
            path.is_relative_to(item.resolve()) or item.resolve().is_relative_to(path) for item in protected
        ):
            raise ValueError("equity and crypto paper paths must be separate")
