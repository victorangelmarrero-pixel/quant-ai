import json
import subprocess
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pandas as pd
import pytest

from quant_ai.data import external
from quant_ai.data.__main__ import main

FETCHED = datetime(2026, 10, 1, 15, tzinfo=UTC)


def fake_fetch(fetched=FETCHED, *, dates=None, values=(1,), extra_meta=None):
    def run(name, out, timeout):
        assert timeout > 0
        spec = external.DATASETS[name]
        observations = dates if dates is not None else [fetched] * len(values)
        timestamps = pd.to_datetime(observations, utc=True)
        if spec.kind == "series":
            timestamps = timestamps.normalize()
        frame = pd.DataFrame({"as_of": timestamps, "value": values})
        if spec.kind == "snapshot":
            frame["expiration"] = "2026-12-25"
        frame.to_parquet(out / "data.parquet", index=False)
        meta = {
            "dataset": name,
            "provider": spec.provider,
            "fetched_at": fetched.isoformat(),
            "rows": len(frame),
            "first_as_of": timestamps.min().isoformat(),
            "last_as_of": timestamps.max().isoformat(),
            "openbb_versions": {"openbb-core": "2.0.1"},
        }
        (out / "meta.json").write_text(json.dumps(meta | (extra_meta or {})), encoding="utf-8")

    return run


def test_refresh_writes_version_and_skips_inside_ttl_unless_forced(tmp_path):
    name = "effr"
    runner = Mock(wraps=fake_fetch())
    assert external.refresh(name, root=tmp_path, now=FETCHED, runner=runner, timeout=30)
    assert runner.call_args.args[2] == 30
    (version,) = (tmp_path / name).iterdir()
    assert pd.read_parquet(version / "data.parquet")["value"].tolist() == [1]
    meta = json.loads((version / "meta.json").read_text())
    assert meta == {
        "dataset": name,
        "provider": "federal_reserve",
        "fetched_at": FETCHED.isoformat(),
        "rows": 1,
        "first_as_of": "2026-10-01T00:00:00+00:00",
        "last_as_of": "2026-10-01T00:00:00+00:00",
        "openbb_versions": {"openbb-core": "2.0.1"},
    }
    later = FETCHED + timedelta(hours=1)
    assert external.refresh(name, root=tmp_path, now=later, runner=runner)
    assert runner.call_count == 1
    forced = Mock(wraps=fake_fetch(later))
    assert external.refresh(name, root=tmp_path, now=later, runner=forced, force=True)
    forced.assert_called_once()
    assert len(list((tmp_path / name).iterdir())) == 2
    expires = later + external.DATASETS[name].ttl
    assert external.refresh(name, root=tmp_path, now=expires, runner=fake_fetch(expires))
    assert len(list((tmp_path / name).iterdir())) == 3


def test_failed_refresh_preserves_last_good_and_reports_staleness(tmp_path):
    name = "deribit_btc_curve"
    assert external.refresh(name, root=tmp_path, now=FETCHED, runner=fake_fetch())
    expires = FETCHED + external.DATASETS[name].ttl * 2
    assert not external.health(root=tmp_path, now=expires)[name]["stale"]
    later = expires + timedelta(seconds=1)

    def fail(name, out, timeout):
        (out / "data.parquet").write_text("partial write", encoding="utf-8")
        raise RuntimeError("provider unavailable")

    assert not external.refresh(name, root=tmp_path, now=later, runner=fail)
    row = external.health(root=tmp_path, now=later)[name]
    assert row == {
        "last_success": FETCHED,
        "age": later - FETCHED,
        "stale": True,
        "last_error": "provider unavailable",
        "reliability": "reliable",
        "rows": 1,
    }
    assert external.load_point_in_time(name, later, root=tmp_path)["value"].tolist() == [1]
    error = json.loads((tmp_path / name / "error.json").read_text())
    assert error == {
        "type": "RuntimeError",
        "message": "provider unavailable",
        "fetched_at": later.isoformat(),
    }
    recovery = later + timedelta(seconds=1)
    assert external.refresh(name, root=tmp_path, now=recovery, runner=fake_fetch(recovery))
    assert external.health(root=tmp_path, now=recovery)[name]["last_error"] is None


@pytest.mark.parametrize(
    ("name", "dates", "release"),
    [
        ("cot_btc", ["2026-09-15", "2026-09-22"], "2026-09-25T21:30:00Z"),
        ("effr", ["2026-09-21", "2026-09-22"], "2026-09-23T18:00:00Z"),
        ("cpi_us", ["2026-06-01", "2026-07-01"], "2026-08-30T00:00:00Z"),
    ],
)
def test_series_filters_unreleased_observations(tmp_path, name, dates, release):
    runner = fake_fetch(dates=dates, values=[1, 2])
    assert external.refresh(name, root=tmp_path, now=FETCHED, runner=runner)
    cutoff = pd.Timestamp(release)
    before = external.load_point_in_time(name, cutoff - timedelta(seconds=1), root=tmp_path)
    released = external.load_point_in_time(name, cutoff, root=tmp_path)
    assert before["value"].tolist() == [1]
    assert released["value"].tolist() == [1, 2]
    assert released.iloc[-1]["available_at"] == cutoff


def test_series_uses_vintage_available_at_cutoff(tmp_path):
    name = "cpi_us"
    later = FETCHED + timedelta(days=1)
    for when, value in [(FETCHED, 10), (later, 11)]:
        runner = fake_fetch(when, dates=["2026-06-01"], values=[value])
        assert external.refresh(name, root=tmp_path, now=when, runner=runner, force=True)
    assert external.load_point_in_time(name, FETCHED, root=tmp_path)["value"].tolist() == [10]
    assert external.load_point_in_time(name, later, root=tmp_path)["value"].tolist() == [11]


def test_snapshot_uses_fetch_time_instead_of_contract_expiration(tmp_path):
    name = "deribit_eth_curve"
    later = FETCHED + timedelta(hours=2)
    assert external.refresh(name, root=tmp_path, now=FETCHED, runner=fake_fetch(values=[10, 11]))
    assert external.refresh(name, root=tmp_path, now=later, runner=fake_fetch(later, values=[20]))
    assert external.load_point_in_time(name, FETCHED - timedelta(seconds=1), root=tmp_path).empty
    prior = external.load_point_in_time(name, later - timedelta(seconds=1), root=tmp_path)
    current = external.load_point_in_time(name, later, root=tmp_path)
    assert prior["value"].tolist() == [10, 11]
    assert prior["available_at"].eq(FETCHED).all()
    assert current["value"].tolist() == [20]
    assert current["available_at"].eq(later).all()


def test_missing_isolated_interpreter_reports_actionable_error(tmp_path, monkeypatch):
    monkeypatch.setattr(external, "_INTERPRETER", tmp_path / ".venv-openbb/bin/python")
    assert not external.refresh("effr", root=tmp_path, now=FETCHED)
    row = external.health(root=tmp_path, now=FETCHED)["effr"]
    assert "Missing .venv-openbb/bin/python" in row["last_error"]
    assert row["last_success"] is None
    assert row["age"] is None
    assert row["rows"] == 0
    assert row["stale"]


def test_cli_status_reports_provider_failure_and_reliability(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(external, "DEFAULT_ROOT", tmp_path)

    def forbidden(name, out, timeout):
        error = {"type": "OpenBBError", "message": "HTTP 403 Forbidden"}
        (out / "error.json").write_text(json.dumps(error), encoding="utf-8")
        raise subprocess.CalledProcessError(1, ["bridge"])

    assert not external.refresh("cboe_vx_curve", root=tmp_path, now=FETCHED, runner=forbidden)
    assert main(["external", "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status.keys() == external.DATASETS.keys()
    assert status["cboe_vx_curve"]["reliability"] == "unreliable"
    assert status["cboe_vx_curve"]["last_error"] == "HTTP 403 Forbidden"


def test_metadata_and_errors_do_not_store_environment_values(tmp_path, monkeypatch):
    secret = "prov-key-fake-secret-openbb"
    monkeypatch.setenv("OPENBB_TEST_SECRET", secret)
    extra = {"unexpected": secret, "openbb_versions": {"openbb-core": f"2.0.1 {secret}"}}
    name = "deribit_btc_curve"
    assert external.refresh(name, root=tmp_path, now=FETCHED, runner=fake_fetch(extra_meta=extra))

    def fail(name, out, timeout):
        payload = {"type": "OpenBBError", "message": f"HTTP 403 for {secret} " + "x" * 600, "raw": secret}
        (out / "error.json").write_text(json.dumps(payload), encoding="utf-8")
        raise subprocess.CalledProcessError(1, ["bridge"])

    later = FETCHED + timedelta(hours=1)
    assert not external.refresh(name, root=tmp_path, now=later, runner=fail)
    for file in tmp_path.rglob("*.json"):
        assert secret not in file.read_text()
    row = external.health(root=tmp_path, now=later)[name]
    assert row["last_error"].startswith("HTTP 403 for [redacted]")
    assert len(row["last_error"]) == 500


def test_effr_friday_rate_not_available_before_monday():
    """Next-business-day publication: weekends and federal holidays never leak a rate early."""
    import pandas as pd

    from quant_ai.data import external

    got = external.available_at(
        external.DATASETS["effr"], pd.Series(pd.to_datetime(["2026-11-26", "2026-11-27"]))
    )
    # Thanksgiving (Thu 26 Nov 2026) -> Fri 27; Fri 27 -> Mon 30 Nov, never Saturday.
    assert [str(x) for x in got] == ["2026-11-27 18:00:00+00:00", "2026-11-30 18:00:00+00:00"]
