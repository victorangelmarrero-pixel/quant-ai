import json
import os
from datetime import timedelta
from pathlib import Path
from subprocess import run
from sys import executable

import pandas as pd
import pytest
from conftest import make_bars, utc

from quant_ai.data.calendar import expected_bar_starts
from quant_ai.data.models import AssetClass, Timeframe
from quant_ai.data.store import MarketStore
from quant_ai.research import snapshot
from quant_ai.research.validation import validate_snapshot


def write_bars(root, stamps, *, tf=Timeframe.D1, symbol="SPY", venue="yahoo", bars=None):
    store = MarketStore(root, read_only=True, initialize_catalog=False)
    path = store.path(venue, symbol, tf)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = make_bars(stamps) if bars is None else bars
    frame.to_parquet(path, index=False)
    return path


def universe_file(tmp_path):
    universe = tmp_path / "universe.toml"
    universe.write_text(
        """
[[instrument]]
symbol = "SPY"
provider = "yahoo"
asset_class = "etf"
timeframes = ["1d", "1h", "5m"]

[[instrument]]
symbol = "SQQQ"
provider = "yahoo"
asset_class = "etf"
timeframes = ["1d"]
tags = ["leveraged", "inverse"]
leverage_multiple = 3

[[instrument]]
symbol = "BTC/USD"
provider = "coinbase"
asset_class = "crypto"
timeframes = ["1d"]
""",
        encoding="utf-8",
    )
    return universe


def test_snapshot_isolates_venue_and_verifies_content(tmp_path):
    source, out = tmp_path / "source", tmp_path / "snap"
    first, last = utc(2026, 11, 25, 14, 30), utc(2026, 11, 27, 14, 30)
    path = write_bars(source, [first, last])
    write_bars(source, [first], venue="coinbase", symbol="BTC/USD")
    catalog = source / "quant.duckdb"
    catalog.write_bytes(b"untouchable catalog")
    (source / "risk.duckdb").write_bytes(b"untouchable risk catalog")
    (path.parent / "ignored.txt").write_text("ignored", encoding="utf-8")

    manifest = snapshot.create_snapshot(source, "yahoo", out)
    assert snapshot.verify_snapshot(out) == manifest
    assert set(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()) == {
        "snapshot_manifest.json",
        path.relative_to(source).as_posix(),
    }
    (info,) = manifest["files"]
    assert info["rows"] == 2
    assert info["min_ts"] == first.isoformat()
    assert info["max_ts"] == last.isoformat()
    assert info["source_mtime_ns"] == path.stat().st_mtime_ns
    assert len(info["sha256"]) == 64
    assert pd.Timestamp(manifest["created_at"]).utcoffset() == timedelta(0)
    assert catalog.read_bytes() == b"untouchable catalog"

    with pytest.raises(FileExistsError):
        snapshot.create_snapshot(source, "yahoo", out)

    path.unlink()
    snapshot.verify_snapshot(out)
    copy = out / info["path"]
    payload = copy.read_bytes()
    copy.write_bytes(bytes([payload[0] ^ 1]) + payload[1:])
    with pytest.raises(ValueError, match="SHA-256"):
        snapshot.verify_snapshot(out)


def test_snapshot_refuses_source_changed_during_copy(tmp_path, monkeypatch):
    source, out = tmp_path / "source", tmp_path / "snap"
    early = utc(2026, 11, 25, 14, 30)
    path = write_bars(source, [early])
    original_copy = snapshot.shutil.copyfile

    def mutate_during_copy(src, dst):
        original_copy(src, dst)
        with path.open("ab") as changed:
            changed.write(b"new bytes")

    monkeypatch.setattr(snapshot.shutil, "copyfile", mutate_during_copy)
    with pytest.raises(ValueError, match="changed"):
        snapshot.create_snapshot(source, "yahoo", out)
    assert not out.exists()


def test_snapshot_rechecks_earlier_files_when_only_mtime_changes(tmp_path, monkeypatch):
    source, out = tmp_path / "source", tmp_path / "snap"
    early = utc(2026, 11, 25, 14, 30)
    first = write_bars(source, [early], symbol="AAA")
    second = write_bars(source, [early], symbol="BBB")
    original_copy = snapshot.shutil.copyfile

    def mutate_first_when_copying_second(src, dst):
        original_copy(src, dst)
        if src == second:
            info = first.stat()
            os.utime(first, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))

    monkeypatch.setattr(snapshot.shutil, "copyfile", mutate_first_when_copying_second)
    with pytest.raises(ValueError, match="changed"):
        snapshot.create_snapshot(source, "yahoo", out)
    assert not out.exists()


def test_snapshot_refuses_symlinked_venue_and_unlisted_parquet(tmp_path):
    src, out = tmp_path / "src", tmp_path / "snap"
    path = write_bars(src, [utc(2026, 11, 25, 14, 30)])
    alias = tmp_path / "alias"
    (alias / "ohlcv").mkdir(parents=True)
    (alias / path.parents[1].relative_to(src)).symlink_to(path.parents[1], target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        snapshot.create_snapshot(alias, "yahoo", out)

    snapshot.create_snapshot(src, "yahoo", out)
    write_bars(out, [utc(2026, 11, 25, 14, 30)], symbol="EXTRA")
    with pytest.raises(ValueError, match="inventory"):
        snapshot.verify_snapshot(out)


def test_validate_counts_early_close_and_thanksgiving_at_intraday_timeframes(tmp_path):
    source, out = tmp_path / "source", tmp_path / "snap"
    for tf, regular, shortened in [(Timeframe.H1, 7, 4), (Timeframe.M5, 78, 42)]:
        stamps = [
            utc(2026, 11, day, 14, 30) + timedelta(seconds=tf.seconds * i)
            for day, count in [(25, regular), (27, shortened)]
            for i in range(count)
        ]
        write_bars(source, stamps, tf=tf)
    snapshot.create_snapshot(source, "yahoo", out)
    report = validate_snapshot(out, universe_file(tmp_path))
    by_key = {(row["symbol"], row["timeframe"]): row for row in report["series"]}

    for tf, count in [("1h", 11), ("5m", 120)]:
        row = by_key["SPY", tf]
        assert row["expected_sessions"] == row["observed_sessions"] == 2
        assert row["expected_bars"] == row["observed_bars"] == count
        assert row["missing_bars"] == row["extra_bars"] == 0
        assert row["study"]["history_too_short"] is True
    assert by_key["SPY", "1d"]["grade"] == "insufficient"
    assert "reverse splits" in by_key["SQQQ", "1d"]["etf_note"]
    assert ("BTC/USD", "1d") not in by_key
    assert report["timeframes"]["1h"]["earliest_usable_start"] is None
    assert not (out / "quant.duckdb").exists()


def test_validate_daily_flags_gaps_duplicates_actions_and_bad_bars(tmp_path):
    source, out = tmp_path / "source", tmp_path / "snap"
    # September 11–14 were closed. September 10 and 17 are the only missing sessions.
    days = [7, 7, 11, 18, 19, 20, 21, 24]
    bars = make_bars([utc(2001, 9, day, 13, 30) for day in days])
    for column in ["open", "high", "low", "close"]:
        bars[column] = [100.0, 100.0, 99.0, 200.0, 100.0, 100.0, 100.0, 100.0]
    bars.loc[3, "split_ratio"] = 0.5
    bars.loc[4, "dividend"] = 0.25
    bars.loc[6, "volume"] = 0
    bars.loc[7, ["open", "low"]] = [0, -1]
    bars.loc[7, "high"] = 90
    write_bars(source, [], bars=bars)
    snapshot.create_snapshot(source, "yahoo", out)
    report = validate_snapshot(out, universe_file(tmp_path))
    row = next(r for r in report["series"] if r["symbol"] == "SPY" and r["timeframe"] == "1d")
    assert row["rows"] == 8
    assert row["missing_bars"] == row["longest_gap_bars"] == 2
    assert row["extra_bars"] == row["duplicate_ts"] == 1
    assert row["ohlc_sanity_errors"] == row["zero_price_rows"] == row["negative_price_rows"] == 1
    assert row["zero_volume_share"] == 1 / 8
    assert row["stale_runs"][0]["bars"] == 3
    assert row["split_count"] == row["dividend_count"] == row["reverse_split_count"] == 1
    assert [(r["return"], r["split_ratio"]) for r in row["extreme_returns"]] == [(1.0, 0.5), (-0.5, None)]
    assert row["extreme_returns"][0]["missing_sessions_between"] == 2
    assert row["grade"] == "insufficient"
    assert len(row["reasons"]) > 1


def test_validate_grades_usable_series_and_reports_earliest_start(tmp_path):
    source, out = tmp_path / "source", tmp_path / "snap"
    stamps = expected_bar_starts(AssetClass.ETF, Timeframe.D1, utc(2023, 1, 1), utc(2025, 1, 1))
    clean = make_bars(stamps)
    for column in ["open", "high", "low", "close"]:
        clean[column] = [100 + i / 10 for i in range(len(clean))]
    write_bars(source, [], bars=clean)
    write_bars(source, [], symbol="SQQQ", bars=clean.drop(index=10))
    snapshot.create_snapshot(source, "yahoo", out)

    report = validate_snapshot(out, universe_file(tmp_path))
    by_symbol = {row["symbol"]: row for row in report["series"] if row["timeframe"] == "1d"}
    assert by_symbol["SPY"]["grade"] == "research-ready"
    assert by_symbol["SPY"]["study"]["history_too_short"] is False
    assert by_symbol["SQQQ"]["grade"] == "usable with caveats"
    assert by_symbol["SQQQ"]["missing_bars"] == 1
    assert report["timeframes"]["1d"]["earliest_usable_start"] == stamps[0].isoformat()


def test_cli_writes_reports_and_refuses_to_use_snapshot_catalog(tmp_path):
    source, out = tmp_path / "source", tmp_path / "snap"
    write_bars(source, [utc(2026, 11, 25, 14, 30)])

    def cli(*args):
        return run([executable, "-m", "quant_ai.research", *map(str, args)], capture_output=True, text=True)

    result = cli("snapshot", "--source", source, "--venue", "yahoo", "--out", out)
    assert result.returncode == 0, result.stderr
    result = cli("verify", "--snapshot", out)
    assert result.returncode == 0, result.stderr

    dest = out / "validation.json"
    result = cli("validate", "--snapshot", out, "--universe", universe_file(tmp_path), "--out", dest)
    assert result.returncode == 0, result.stderr
    assert "split-adjusted" in json.loads(dest.read_text())["price_basis_note"]
    assert "insufficient" in dest.with_suffix(".md").read_text()

    (out / "quant.duckdb").symlink_to(Path("/nonexistent/live-catalog"))
    result = cli("validate", "--snapshot", out, "--universe", tmp_path / "universe.toml", "--out", dest)
    assert result.returncode != 0
    assert "catalog" in result.stderr


def test_coinbase_uses_utc_weekends_and_corroborates_gaps(tmp_path):
    source, out = tmp_path / "source", tmp_path / "snap"
    days = [utc(2026, 11, day, 0, 0) for day in [26, 29, 30]]
    write_bars(source, days, venue="coinbase", symbol="BTC/USD")
    hours = [utc(2026, 11, 27, 2, 0)]
    write_bars(source, hours, venue="coinbase", symbol="BTC/USD", tf=Timeframe.H1)
    snapshot.create_snapshot(source, "coinbase", out)
    report = validate_snapshot(out, universe_file(tmp_path))
    daily = next(row for row in report["series"] if row["timeframe"] == "1d")
    assert daily["expected_bars"] == 5
    assert daily["missing_bars"] == 2
    assert daily["gap_evidence"]["confirmed_missing"] == 1
    assert daily["gap_evidence"]["unresolved"] == 1
    assert daily["gap_evidence"]["corroborated_no_trade"] == 0


def test_timing_test_reports_tie_limited_resolution():
    from quant_ai.research.phase6d import timing_scores

    result = timing_scores([1, 0, 1, 0], [0.1, -0.1, 0.2, -0.2], 2)
    assert result["nominal_resolution"] == 0.25
    assert result["p_value"] == result["minimum_achievable_p"] == 0.5
    assert result["adjusted_p_value"] == 1
