import json
import runpy
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from quant_ai.data.models import Timeframe
from quant_ai.phase7 import crosscheck, engine

SYMBOL, OTHER_SYMBOL = engine.SYMBOLS
NOW = datetime(2026, 12, 2, 12, 15, tzinfo=UTC)
CLI = Path(__file__).resolve().parents[1] / "scripts/crosscheck_prices.py"


@pytest.fixture
def bars():
    ts = pd.date_range("2026-12-02T00:00:00Z", periods=5, freq="h").as_unit("us")
    return pd.DataFrame(
        {
            "ts": ts,
            "open": [100.0, 101.0, 102.0, 103.0, 104.0],
            "high": 106.0,
            "low": 90.0,
            "close": 100.0,
            "volume": 200.0,
            "dividend": float("nan"),
            "split_ratio": float("nan"),
        }
    )


@pytest.fixture
def feed_and_output(tmp_path, bars):
    feed_dir = tmp_path / "feed"
    feed_dir.mkdir()
    for symbol in engine.SYMBOLS:
        bars.to_parquet(feed_dir / f"{symbol.replace('/', '-')}.parquet", index=False)
    return feed_dir, tmp_path / "crosscheck"


class FakeProvider:
    def __init__(self, bars, **responses):
        self.bars = bars
        self.responses = responses
        self.calls = []

    def fetch_ohlcv(self, symbol, tf, start, end):
        self.calls.append((symbol, tf, start, end))
        response = self.responses.get(symbol, self.bars)
        if isinstance(response, Exception):
            raise response
        return response.loc[(response["ts"] >= start) & (response["ts"] < end)]


def test_agreement_aligns_by_timestamp_and_ignores_nonprice_data(bars):
    secondary = bars.iloc[::-1].assign(volume=500.0).reset_index(drop=True)
    report = crosscheck.compare_sources(
        bars, secondary, symbol=SYMBOL, primary_name="Primary", secondary_name="Secondary"
    )

    assert report["symbol"] == SYMBOL
    assert report["status"] == "ok"
    assert report["sources"] == {"primary": "Primary", "secondary": "Secondary"}
    assert report["checked_range"] == {
        "start": bars["ts"].iloc[0].isoformat(),
        "end": bars["ts"].iloc[-1].isoformat(),
    }
    assert report["primary_bar_count"] == report["overlap_count"] == 5
    assert report["missing_in_secondary"] == 0
    assert report["flagged"] == []
    assert all(stats == {"median_bps": 0.0, "max_bps": 0.0} for stats in report["fields"].values())


def test_close_discrepancy_uses_primary_as_denominator(bars):
    secondary = bars.copy()
    secondary.at[2, "close"] = 99.4
    report = crosscheck.compare_sources(bars, secondary, symbol=SYMBOL)

    assert report["status"] == "mismatch"
    assert report["flagged"] == [
        {
            "ts": bars.at[2, "ts"].isoformat(),
            "field": "close",
            "primary": 100.0,
            "secondary": 99.4,
            "diff_bps": pytest.approx(60.0),
        }
    ]
    assert report["fields"]["close"] == {"median_bps": 0.0, "max_bps": pytest.approx(60.0)}


@pytest.mark.parametrize(("bps", "status"), [(200, "ok"), (300, "ok"), (400, "mismatch")])
def test_low_wick_has_its_own_limit(bars, bps, status):
    secondary = bars.copy()
    secondary.at[1, "low"] *= 1 - bps / 10_000
    report = crosscheck.compare_sources(bars, secondary, symbol=SYMBOL)

    assert report["status"] == status
    assert report["fields"]["low"]["max_bps"] == pytest.approx(bps)
    assert [flag["field"] for flag in report["flagged"]] == (["low"] if status == "mismatch" else [])


@pytest.mark.parametrize(
    ("overlap", "status"), [(0, "insufficient_overlap"), (2, "insufficient_overlap"), (4, "ok")]
)
def test_overlap_counts_only_exact_timestamps(bars, overlap, status):
    off_grid = bars.iloc[overlap:].assign(ts=lambda frame: frame["ts"] + pd.Timedelta(minutes=1))
    secondary = pd.concat([bars.iloc[:overlap], off_grid])
    report = crosscheck.compare_sources(bars, secondary, symbol=SYMBOL)

    assert report["status"] == status
    assert report["overlap_count"] == overlap
    assert report["missing_in_secondary"] == 5 - overlap


def test_invalid_prices_flag_and_serialize_even_with_low_overlap(bars):
    primary = bars.copy()
    primary.at[0, "open"] = float("nan")
    secondary = bars.iloc[:1].copy()
    secondary.at[0, "low"] = 0.0
    secondary.at[0, "close"] = float("inf")
    report = crosscheck.compare_sources(primary, secondary, symbol=SYMBOL)

    assert report["status"] == "mismatch"
    flags = {flag["field"]: flag for flag in report["flagged"]}
    assert set(flags) == {"open", "low", "close"}
    assert flags["open"]["primary"] is None
    assert flags["low"]["secondary"] == 0.0
    assert flags["close"]["secondary"] is None
    assert all(flag["diff_bps"] is None for flag in flags.values())
    assert report["fields"]["open"] == {"median_bps": None, "max_bps": None}
    assert json.loads(json.dumps(report, allow_nan=False)) == report


@pytest.mark.parametrize(("other_close", "overall"), [(100.0, "source_error"), (101.0, "mismatch")])
def test_provider_error_does_not_skip_other_symbol(feed_and_output, bars, caplog, other_close, overall):
    feed_dir, out_dir = feed_and_output
    provider = FakeProvider(
        bars,
        **{SYMBOL: TimeoutError("Kraken unavailable"), OTHER_SYMBOL: bars.assign(close=other_close)},
    )
    reports = crosscheck.run(feed_dir, out_dir, provider=provider, now=NOW)

    assert [report["symbol"] for report in reports] == list(engine.SYMBOLS)
    assert reports[0]["status"] == "source_error"
    assert reports[0]["error"] == "Kraken unavailable"
    assert reports[0]["primary_bar_count"] == 5
    assert reports[1]["status"] == ("mismatch" if overall == "mismatch" else "ok")
    assert [call[0] for call in provider.calls] == list(engine.SYMBOLS)
    assert json.loads((out_dir / "latest.json").read_text())["overall_status"] == overall
    assert any(
        record.levelname == "WARNING" and "Kraken unavailable" in record.getMessage()
        for record in caplog.records
    )


def test_run_appends_records_replaces_latest_and_leaves_feed_unchanged(feed_and_output, bars):
    feed_dir, out_dir = feed_and_output
    feed_before = {path.name: path.read_bytes() for path in feed_dir.iterdir()}
    provider = FakeProvider(bars)
    first = crosscheck.run(feed_dir, out_dir, provider=provider, now=NOW, lookback_hours=3)
    with (out_dir / "latest.json").open() as first_latest:
        later = NOW + pd.Timedelta(minutes=10)
        second = crosscheck.run(feed_dir, out_dir, provider=provider, now=later, lookback_hours=3)
        assert json.load(first_latest)["checked_at"] == NOW.isoformat()

    expected_range = (bars["ts"].iloc[-3], bars["ts"].iloc[-1] + engine.HOUR)
    assert provider.calls == [(symbol, Timeframe.H1, *expected_range) for symbol in engine.SYMBOLS] * 2
    assert all(report["status"] == "ok" and report["overlap_count"] == 3 for report in first + second)
    assert {path.name: path.read_bytes() for path in feed_dir.iterdir()} == feed_before
    log = out_dir / "crosscheck.jsonl"
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    assert [json.loads(line) for line in log.read_text().splitlines()] == first + second
    assert json.loads((out_dir / "latest.json").read_text()) == {
        "checked_at": later.isoformat(),
        "overall_status": "ok",
        "reports": second,
    }


def test_rejects_output_at_feed_directory(feed_and_output, bars):
    feed_dir, alias = feed_and_output
    alias.symlink_to(feed_dir, target_is_directory=True)
    provider = FakeProvider(bars)
    for path in (feed_dir, alias):
        with pytest.raises(ValueError, match="out_dir must differ"):
            crosscheck.run(feed_dir, path, provider=provider, now=NOW)
    assert provider.calls == []
    assert len(list(feed_dir.iterdir())) == 2


@pytest.mark.parametrize(
    ("status", "code"), [("ok", 0), ("insufficient_overlap", 1), ("source_error", 1), ("mismatch", 2)]
)
def test_cli_exit_codes(feed_and_output, bars, monkeypatch, capsys, status, code):
    feed_dir, out_dir = feed_and_output
    responses = {
        "ok": bars,
        "insufficient_overlap": bars.iloc[-1:],
        "source_error": TimeoutError("Kraken unavailable"),
        "mismatch": bars.assign(close=101.0),
    }
    provider = FakeProvider(bars, **{OTHER_SYMBOL: responses[status]})
    monkeypatch.setattr(crosscheck, "CcxtProvider", lambda exchange: provider)
    monkeypatch.setattr(
        sys, "argv", [str(CLI), "--feed", str(feed_dir), "--out", str(out_dir), "--hours", "3"]
    )

    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(CLI), run_name="__main__")

    assert exc.value.code == code
    summary = capsys.readouterr().out.splitlines()
    assert len(summary) == 2
    assert summary[0].startswith(f"{SYMBOL} ok (3/3 bars overlap")
    assert summary[1].startswith(f"{OTHER_SYMBOL} {status} (")
