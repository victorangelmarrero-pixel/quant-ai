import shutil
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from conftest import T0, set_bar, synth

from quant_ai.anomaly import AnomalyEvent
from quant_ai.anomaly.base import DetectorParams
from quant_ai.data.models import AssetClass, Timeframe, WatchlistItem, load_watchlist
from quant_ai.data.store import MarketStore
from quant_ai.scanner import ScannerConfig, run_scan
from quant_ai.scanner.__main__ import render
from quant_ai.scanner.config import ScoringWeights
from quant_ai.scanner.ranking import build_opportunity
from quant_ai.scanner.scan import load_context
from quant_ai.scanner.state import NEW, ONGOING, SUPPRESSED, ScanState
from quant_ai.strategies import Classification

FIX = Path(__file__).parent / "fixtures" / "cache"
M5 = Timeframe.M5
N = 400
NOW = T0 + timedelta(seconds=300 * N)  # exactly the close of the last synthetic bar


def item(sym="BTC/USD"):
    return WatchlistItem(symbol=sym, asset_class=AssetClass.CRYPTO, provider="ccxt:kraken", timeframes=[M5])


def put(store, sym, df, tf=M5, venue="ccxt:kraken"):
    d = df.copy()
    d["venue"], d["symbol"], d["timeframe"] = venue, sym, tf.value
    d["data_class"], d["ingested_at"] = "realtime", pd.Timestamp(NOW)
    store.upsert(venue, sym, tf, d)


def spiky(seed=1, n=N, move=0.95):
    df = synth(n, seed=seed, vol=0.001, start=T0)
    set_bar(df, n - 1, close=df["close"].iloc[-2] * move, volume=float(df["volume"].median()) * 12)
    return df


@pytest.fixture
def store(tmp_path):
    return MarketStore(tmp_path)


def scan(store, items=None, cfg=None, now=NOW, **kw):
    return run_scan(store, items or [item()], cfg or ScannerConfig(timeframes=[M5]), now=now, **kw)


# ----------------------------------------------------------------------------- end to end
def test_spike_becomes_ranked_candidate_with_evidence(store):
    put(store, "BTC/USD", spiky())
    res = scan(store)
    assert res.opportunities, res.rejected
    top = res.opportunities[0]
    assert top.status == NEW and 0 <= top.score <= 100 and top.age_bars == 0
    assert top.evidence and "heuristic" in top.note.lower() and "not a probability" in top.note.lower()
    assert set(top.components) == set(ScoringWeights().model_dump())
    assert {s.strategy for s in res.series[0].signals} == {"trend_following", "mean_reversion", "momentum"}


def test_second_scan_uses_cache_and_marks_ongoing(store):
    put(store, "BTC/USD", spiky())
    r1, r2 = scan(store), scan(store)
    assert (r1.computed, r1.cached) == (1, 0) and (r2.computed, r2.cached) == (0, 1)
    assert all(o.status == ONGOING for o in r2.opportunities)
    strip = lambda r: [o.model_copy(update={"status": "-"}).model_dump() for o in r.opportunities]  # noqa: E731
    assert strip(r1) == strip(r2)  # cached path equals computed path


def test_config_change_invalidates_cache(store):
    put(store, "BTC/USD", spiky())
    scan(store)
    cfg = ScannerConfig(timeframes=[M5], detectors=DetectorParams(move_z=6.0))
    assert scan(store, cfg=cfg).computed == 1
    assert scan(store, cfg=cfg, force=True).computed == 1


def test_dry_run_writes_no_state(store):
    put(store, "BTC/USD", spiky())
    scan(store, write_state=False)
    assert store.sql("SELECT count(*) n FROM scan_alerts")["n"][0] == 0
    assert store.sql("SELECT count(*) n FROM scan_cache")["n"][0] == 0


def test_scan_makes_no_network_calls(store, monkeypatch):
    put(store, "BTC/USD", spiky())

    def boom(*a, **k):
        raise AssertionError("scanner attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", boom)
    assert scan(store).series


# ------------------------------------------------------------------------ data problems
def test_stale_series_is_excluded_not_scanned(store):
    put(store, "BTC/USD", spiky())
    res = scan(store, now=NOW + timedelta(hours=3))
    r = res.series[0]
    assert not r.gate.ok and "stale" in r.gate.reasons and not r.events
    assert not res.opportunities
    assert all(s.classification is Classification.INSUFFICIENT_DATA for s in r.signals)


def test_insufficient_history_is_excluded(store):
    put(store, "BTC/USD", spiky(n=100).iloc[:100])
    r = scan(store).series[0]
    assert not r.gate.ok and any("insufficient_history" in x for x in r.gate.reasons)


def test_forming_candle_is_dropped(store):
    df = spiky()
    last = df.iloc[[-1]].copy()
    last["ts"] = last["ts"] + pd.Timedelta(seconds=300)  # bar starting now: not complete yet
    put(store, "BTC/USD", pd.concat([df, last], ignore_index=True))
    ctx = load_context(store, item(), M5, NOW + timedelta(minutes=2), ScannerConfig())
    assert ctx.df["ts"].iloc[-1] == df["ts"].iloc[-1]  # the forming bar never reaches the detectors


def test_missing_cache_reported(store):
    res = scan(store)
    assert res.missing and not res.series and not res.opportunities


def test_expired_events_are_dropped(store):
    df = synth(N, seed=1, vol=0.001, start=T0)
    set_bar(df, N - 30, close=df["close"].iloc[N - 31] * 0.94)
    put(store, "BTC/USD", df)
    wide = ScannerConfig(timeframes=[M5], detectors=DetectorParams(lookback_bars=60), expiry_bars=12)
    res = scan(store, cfg=wide)
    assert res.expired >= 1
    assert not any(o.age_bars > 12 for o in res.opportunities)
    keep = ScannerConfig(timeframes=[M5], detectors=DetectorParams(lookback_bars=60), expiry_bars=100)
    assert any(o.driver == "abnormal_move" for o in scan(store, cfg=keep, force=True).opportunities)


# --------------------------------------------------------------------- duplicate prevention
def test_alert_registry_new_ongoing_suppressed_new(store):
    st = ScanState(store)
    cool = timedelta(hours=1)
    t = datetime(2026, 6, 1, tzinfo=UTC)
    assert st.register("k", t, t, cool) == NEW
    assert st.register("k", t, t + timedelta(minutes=5), cool) == ONGOING
    assert st.register("k", t + timedelta(minutes=20), t + timedelta(minutes=25), cool) == SUPPRESSED
    assert st.register("k", t + timedelta(hours=2), t + timedelta(hours=2), cool) == NEW
    assert st.register("other", t, t, cool) == NEW  # keys are independent


# -------------------------------------------------------------------------------- ranking
def ev(**kw):
    t = datetime(2026, 6, 1, tzinfo=UTC)
    d = dict(
        detector="abnormal_move",
        kind="price",
        symbol="X",
        timeframe=M5,
        bar_ts=t,
        known_at=t + timedelta(minutes=5),
        value=8.0,
        threshold=4.0,
        move_direction=1,
        bias=1,
    )
    d.update(kw)
    return AnomalyEvent(**d)


FEATS = {
    "close": 100.0,
    "atr": 1.0,
    "trend": 1.0,
    "htf_trend": 1.0,
    "mom": 1.0,
    "rvol": 3.0,
    "vol_ratio": 1.0,
}
ASOF = datetime(2026, 6, 1, 0, 5, tzinfo=UTC)


def build(events, feats=FEATS, cfg=None, quality=1.0, age=0):
    return build_opportunity(
        events, [], feats, quality, AssetClass.CRYPTO, ASOF, NEW, cfg or ScannerConfig(), age_fn=lambda e: age
    )


def test_aligned_evidence_outscores_conflicted_evidence():
    good = build([ev()])
    bad_feats = {**FEATS, "htf_trend": -1.0, "trend": -1.0, "mom": -1.0, "rvol": 0.2}
    bad = build([ev()], feats=bad_feats)
    assert good.score > bad.score
    assert good.components["trend_alignment"] == 1.0 and bad.components["trend_alignment"] == 0.0
    assert any("higher-timeframe" in c for c in bad.conflicts)


def test_weights_are_configurable_and_normalised():
    heavy_volume = ScannerConfig(weights=ScoringWeights(volume=10.0))
    low = build([ev()], feats={**FEATS, "rvol": 0.0}, cfg=heavy_volume)
    high = build([ev()], feats={**FEATS, "rvol": 3.0}, cfg=heavy_volume)
    assert high.score - low.score > build([ev()]).score - build([ev()], feats={**FEATS, "rvol": 0.0}).score
    assert 0 <= low.score <= high.score <= 100
    with pytest.raises(ValueError):
        ScoringWeights(
            magnitude=0,
            trend_alignment=0,
            momentum=0,
            volume=0,
            volatility=0,
            data_quality=0,
            freshness=0,
            costs=0,
            conflicts=0,
        )


def test_freshness_quality_and_costs_matter():
    assert build([ev()], age=0).score > build([ev()], age=11).score
    assert build([ev()], quality=1.0).score > build([ev()], quality=0.4).score
    cheap = ScannerConfig(cost_bps_round_trip={"crypto": 1.0})
    dear = ScannerConfig(cost_bps_round_trip={"crypto": 400.0})
    assert build([ev()], cfg=cheap).components["costs"] > build([ev()], cfg=dear).components["costs"]


def test_rejections_for_insufficient_or_contradictory_evidence():
    assert build([ev(rejected_reason="corporate_action:split(2)")]).rejected
    assert build([ev(tags=("possible_bad_print",))]).reject_reasons[0] == "possible bad print"
    many = ev(conflicts=("a", "b", "c"))
    assert build([many]).rejected and any("conflicting" in r for r in build([many]).reject_reasons)
    assert build([ev()], cfg=ScannerConfig(min_score=99.0)).rejected
    assert not build([ev()]).rejected


def test_short_bias_is_research_only():
    assert build([ev(bias=-1, move_direction=-1)]).research_only


# ------------------------------------------------------------- real cached market data
@pytest.fixture
def real_store(tmp_path):
    shutil.copytree(FIX, tmp_path / "data", dirs_exist_ok=True)
    return MarketStore(tmp_path / "data")


REAL_NOW = datetime(2026, 11, 29, 17, 23, tzinfo=UTC)


def real_scan(store, **kw):
    wl = [i for i in load_watchlist("config/watchlist.toml")]
    cfg = ScannerConfig(timeframes=[Timeframe.H1, Timeframe.D1])
    return run_scan(store, wl, cfg, now=REAL_NOW, timeframes=[Timeframe.H1, Timeframe.D1], **kw)


def test_scan_on_real_cached_data(real_store):
    res = real_scan(real_store)
    got = {(r.symbol, r.timeframe.value): r for r in res.series}
    assert set(got) == {(s, "1d") for s in ("SPY", "QQQ", "NVDA", "AAPL")} | {
        ("BTC/USD", "1h"),
        ("ETH/USD", "1h"),
    }
    assert any("SPY 1h" in m for m in res.missing)  # series not in the fixture are reported, not invented
    assert all(r.gate.ok for r in got.values()), {k: r.gate.reasons for k, r in got.items() if not r.gate.ok}
    assert all(len(r.signals) == 3 for r in res.series)
    assert all(0 <= o.score <= 100 for o in res.opportunities + res.rejected if not o.rejected or o.score)
    text = render(res, 10, False)
    assert "NOT probabilities" in text and "zero AI calls" in text and "cross_exchange_arbitrage" in text
    again = real_scan(real_store)
    assert again.cached == len(again.series) and again.computed == 0


def test_real_data_scan_is_deterministic(real_store, tmp_path):
    a = real_scan(real_store, write_state=False)
    b = real_scan(real_store, write_state=False)
    key = lambda r: [(o.symbol, o.timeframe.value, o.driver, o.score) for o in r.opportunities]  # noqa: E731
    assert key(a) == key(b)
