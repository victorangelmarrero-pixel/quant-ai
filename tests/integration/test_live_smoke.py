"""Limited live smoke test (network, free public endpoints). Run: pytest -m live"""

from datetime import UTC, datetime

import pytest

from quant_ai.config import DataConfig
from quant_ai.data.models import AssetClass, Timeframe, WatchlistItem
from quant_ai.data.providers.ccxt_provider import CcxtProvider
from quant_ai.data.providers.yahoo import YahooProvider
from quant_ai.data.service import DataService
from quant_ai.data.store import MarketStore

pytestmark = pytest.mark.live


def _svc(tmp_path):
    prov = {"yahoo": YahooProvider(), "ccxt:kraken": CcxtProvider("kraken")}
    return DataService(MarketStore(tmp_path), prov, DataConfig())


def test_yahoo_spy_daily_and_intraday(tmp_path):
    svc = _svc(tmp_path)
    item = WatchlistItem(
        symbol="SPY", asset_class=AssetClass.ETF, provider="yahoo", timeframes=[Timeframe.D1]
    )
    d = svc.update(item, Timeframe.D1, lookback_days=10)
    assert d.status == "ok" and d.total_rows >= 3 and d.report.ok
    i = svc.update(item, Timeframe.M5, lookback_days=5)
    assert i.status == "ok" and i.total_rows > 100 and i.report.ok
    # Yahoo can omit a few trailing/intra-session bars; they must be reported, never filled.
    assert i.report.missing_bars <= 10, i.report.issues


def test_kraken_btc_hourly(tmp_path):
    item = WatchlistItem(
        symbol="BTC/USD",
        asset_class=AssetClass.CRYPTO,
        provider="ccxt:kraken",
        timeframes=[Timeframe.H1],
    )
    r = _svc(tmp_path).update(item, Timeframe.H1, lookback_days=2)
    assert r.status == "ok", r.message
    assert r.total_rows >= 40 and r.report.ok and not r.report.stale
    assert r.report.missing_bars == 0, r.report.issues
    assert datetime.now(UTC)
