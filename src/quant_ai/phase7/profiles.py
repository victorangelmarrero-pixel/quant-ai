"""Market-specific Phase 7 simulation policy."""

from dataclasses import dataclass, replace
from functools import lru_cache

import pandas as pd

from quant_ai.backtest.costs import AssetCosts, CostModel
from quant_ai.data.models import AssetClass, Timeframe, load_watchlist
from quant_ai.phase7.journal import DEFAULT_ANCHORS, DEFAULT_ROOT, PROJECT_DATA

EQUITY_ROOT = PROJECT_DATA / "paper/phase7-equity"
EQUITY_ANCHORS = DEFAULT_ANCHORS.with_name("anchors-equity")
EQUITY_JOURNAL = "journal-equity"
EQUITY_DELAY = pd.Timedelta(minutes=20)
MULTI_ROOT = PROJECT_DATA / "paper/phase7-multi"
MULTI_FEED = PROJECT_DATA / "paper/phase7-multi-feed"
CRYPTO_1500_ROOT = PROJECT_DATA / "paper/phase7-1500"
CRYPTO_1500_FEED = PROJECT_DATA / "paper/phase7-1500-feed"
CATCH_UP_PATHS = {
    "crypto-multi": (MULTI_ROOT, MULTI_FEED),
    "crypto-1500": (CRYPTO_1500_ROOT, CRYPTO_1500_FEED),
}


@dataclass(frozen=True)
class MarketProfile:
    name: str
    universe: tuple[tuple[str, AssetClass], ...]
    costs: CostModel
    cost_version: str
    flags: tuple[str, ...]
    session_based: bool = False
    fractional: bool = True
    duration: pd.Timedelta = pd.Timedelta(days=7)
    catch_up: bool = False
    capitals: tuple[int, ...] | None = None
    live_quotes: bool = True
    net_gain_over_loss: bool = False
    # Abnormal-spread screen reference. None means the modelled spread.
    spread_reference_bps: float | None = None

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
CRYPTO_MULTI = replace(
    CRYPTO,
    name="crypto-multi",
    universe=tuple(
        (f"{coin}/USD", AssetClass.CRYPTO)
        for coin in ("BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "LINK", "LTC")
    ),
    duration=pd.Timedelta(days=28),
    catch_up=True,
)
# Fee read from the official page on 2026-12-22. Spread and slippage are assumptions.
EXCHANGE_COST_VERSION = "binance-us-spot-2026-12-22-v1"
EXCHANGE_COST_UNCONFIRMED = "EXCHANGE_COST_UNCONFIRMED"
CRYPTO_1500 = replace(
    CRYPTO_MULTI,
    name="crypto-1500",
    # LTC/USD cost about 100 bps round trip for $1,500 in the Binance.US book.
    universe=tuple(row for row in CRYPTO_MULTI.universe if row[0] != "LTC/USD"),
    capitals=(10_000,),
    live_quotes=False,
    net_gain_over_loss=True,
    # Same screen as crypto-multi: the proxy comes from noisy hourly ranges, not the venue's book.
    spread_reference_bps=2 * CRYPTO.costs.crypto.half_spread_bps,
    costs=CostModel(crypto=AssetCosts(fee_bps=2, half_spread_bps=5, slippage_bps=5)),
    cost_version=EXCHANGE_COST_VERSION,
    flags=("SPREAD_SLIPPAGE_ASSUMED",),
)


def multi_paths(args, profile=CRYPTO_MULTI):
    """Resolve catch-up run defaults before any path is opened for writes."""
    root, feed = CATCH_UP_PATHS[profile.name]
    args.root = (getattr(args, "root", None) or root).expanduser().resolve()
    args.journal_dir = (getattr(args, "journal_dir", None) or args.root / "journal").expanduser().resolve()
    args.anchors_dir = (getattr(args, "anchors_dir", None) or args.root / "anchors").expanduser().resolve()
    paths = [args.root, args.journal_dir, args.anchors_dir, args.root / "logs", args.root / "quotes"]
    if hasattr(args, "feed"):
        args.feed = (args.feed or feed).expanduser().resolve()
    if getattr(args, "quote_dir", None) is not None:
        if not profile.live_quotes:
            raise ValueError(f"{profile.name} uses the assumed cost model")
        args.quote_dir = args.quote_dir.expanduser().resolve()
        paths.append(args.quote_dir)
    if hasattr(args, "feed"):
        if any(_overlap(args.feed, path.resolve()) for path in paths):
            raise ValueError(f"{profile.name} feed must be separate from worker paths")
        paths.append(args.feed)
    protected = (
        DEFAULT_ROOT,
        EQUITY_ROOT,
        PROJECT_DATA / "paper/phase7-feed",
        PROJECT_DATA / "paper/phase7-equity-feed",
        PROJECT_DATA / "logs",
        PROJECT_DATA / "quotes",
        DEFAULT_ANCHORS,
        EQUITY_ANCHORS,
    )
    other_runs = tuple(path for name, pair in CATCH_UP_PATHS.items() if name != profile.name for path in pair)
    for path in paths:
        path = path.resolve()
        if any(_overlap(path, item.expanduser().resolve()) for item in protected):
            raise ValueError(f"{profile.name} paths must be separate from legacy crypto and equity paths")
        if any(_overlap(path, item.resolve()) for item in other_runs):
            raise ValueError(f"{profile.name} paths must be separate from other catch-up runs")


def _overlap(left, right):
    # Default macOS volumes may treat differently cased paths as identical.
    a, b = (tuple(part.casefold() for part in path.parts) for path in (left, right))
    return a[: len(b)] == b or b[: len(a)] == a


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
