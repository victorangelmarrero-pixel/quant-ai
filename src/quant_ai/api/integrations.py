"""Read-only integration diagnostics for the local terminal."""

import os
from collections import deque
from datetime import UTC, datetime
from heapq import nlargest
from pathlib import Path

import yaml
from fastapi import APIRouter

from quant_ai.api.phase7 import _root as phase7_root
from quant_ai.dashboard.sources import REPO, data_dir
from quant_ai.data import external
from quant_ai.intel import scheduler
from quant_ai.intel.client import DEFAULT_TIMEOUT, Client, Unavailable, decode

router = APIRouter(prefix="/api")
RECENT = 20


def _object(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return value if isinstance(value, str) else None


def _timestamp(value):
    try:
        return datetime.fromisoformat(value).astimezone(UTC) if _text(value) else None
    except (ValueError, OverflowError):
        return None


def _error(source, *, timestamp=None, decision=None, reason=None):
    return {"source": source, "timestamp": timestamp, "decision": decision, "reason": reason}


def _read_error(errors, source, path, exc):
    errors.append(_error(source, reason=f"Cannot read {path.name} ({type(exc).__name__})."))


def _read_object(path):
    value = decode(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def _children(path, errors, source):
    try:
        return sorted(path.iterdir())
    except FileNotFoundError:
        return []
    except OSError as exc:
        _read_error(errors, source, path, exc)
        return []


def _jsonl(path, errors, source):
    try:
        with path.open("rb") as stream:
            for line_number, line in enumerate(stream, 1):
                try:
                    row = decode(line)
                    if not isinstance(row, dict) or not line.endswith(b"\n"):
                        raise ValueError("expected a complete record")
                except (ValueError, RecursionError):
                    errors.append(
                        _error(source, reason=f"Invalid record in {path.name}, line {line_number}.")
                    )
                    continue
                yield row
    except FileNotFoundError:
        pass
    except OSError as exc:
        _read_error(errors, source, path, exc)


def _openbb(root, venv, now, errors):
    # health() ignores unreadable metadata; surface these read failures independently.
    timestamps = {}
    for name in external.DATASETS:
        directory = root / name
        source = f"OpenBB / {name}"
        for version in _children(directory, errors, source):
            if version.name.startswith("."):
                continue
            try:
                if (version / "data.parquet").is_file():
                    _read_object(version / "meta.json")
            except (OSError, ValueError, RecursionError) as exc:
                _read_error(errors, source, version / "meta.json", exc)

        error_path = directory / "error.json"
        try:
            timestamps[name] = _timestamp(_read_object(error_path).get("fetched_at"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, RecursionError) as exc:
            _read_error(errors, source, error_path, exc)

    try:
        datasets = external.health(root=root, now=now)
    except (OSError, ValueError, RecursionError) as exc:
        _read_error(errors, "OpenBB", root, exc)
        datasets = {}

    for name, row in datasets.items():
        age = row["age"]
        row["age_seconds"] = age.total_seconds() if age is not None else None
        del row["age"]
        if row["last_error"]:
            errors.append(
                _error(f"OpenBB / {name}", timestamp=timestamps.get(name), reason=row["last_error"])
            )
    try:
        venv_exists = venv.is_dir()
    except OSError as exc:
        _read_error(errors, "OpenBB", venv, exc)
        venv_exists = None
    return {"venv_exists": venv_exists, "datasets": datasets}


def _gate(passed, reason):
    return {"passed": passed, "reason": reason}


def _model_list(client, *, running):
    try:
        result = client.models(running=running)
    except Exception as exc:
        return {"models": [], "error": str(exc) or type(exc).__name__}
    if isinstance(result, Unavailable):
        return {"models": [], "error": result.reason}
    return {"models": sorted(result), "error": None}


def _ollama(health, now):
    client = Client(timeout=1)
    try:
        blocked = scheduler.worker_block_reason(health, now, DEFAULT_TIMEOUT + 1)
        worker = _gate(
            blocked is None,
            blocked or "Worker health and time before the next tick meet the scheduler requirements.",
        )
    except FileNotFoundError:
        worker = _gate(False, "No paper-worker health file exists.")
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
        worker = _gate(False, f"Cannot read paper-worker health ({type(exc).__name__}).")

    try:
        free = scheduler.free_memory()
        memory_error = None
    except Exception as exc:
        free = None
        memory_error = f"Strictly free memory probe failed ({exc})."

    try:
        power_ok = scheduler.power_ok()
        power = _gate(
            power_ok,
            "AC power or battery above 20%." if power_ok else "Battery is low or power status is unknown.",
        )
    except Exception as exc:
        power = _gate(False, f"Power probe failed ({exc}).")

    memory = {}
    for model, resident_bytes in scheduler.RESIDENT_BYTES.items():
        required = resident_bytes + scheduler.HEADROOM
        passed = free is not None and free >= required
        reason = memory_error or (
            "Enough strictly free memory." if passed else "Insufficient strictly free memory."
        )
        memory[model] = _gate(passed, reason) | {"required_bytes": required}
    return {
        "installed": _model_list(client, running=False),
        "loaded": _model_list(client, running=True),
        "worker": worker,
        "power": power,
        "free_memory_bytes": free,
        "memory": memory,
    }


def _debates(directory, errors):
    def records():
        for path in _children(directory, errors, "Debates"):
            if path.suffix == ".jsonl":
                yield from _jsonl(path, errors, "Debates")

    def sort_key(item):
        index, row = item
        stamp = _timestamp(row.get("recorded_at")) or _timestamp(row.get("as_of"))
        return stamp or datetime.min.replace(tzinfo=UTC), index

    debates = []
    for _, row in nlargest(RECENT, enumerate(records()), key=sort_key):
        judge = _object(row.get("judge"))
        analysts = _object(row.get("analysts"))
        rounds = _object(row.get("rounds"))
        reasons = row.get("reasons")
        debates.append(
            {
                "symbol": _text(row.get("symbol")),
                "as_of": _timestamp(row.get("as_of")),
                "recorded_at": _timestamp(row.get("recorded_at")),
                "final": _text(row.get("final")),
                "reasons": [r for r in reasons if _text(r)] if isinstance(reasons, list) else [],
                "judge": {key: _text(judge.get(key)) for key in ("decision", "disagreement")}
                if judge
                else None,
                "analysts": {
                    role: {key: _text(report.get(key)) for key in ("status", "reason")}
                    for role, report in analysts.items()
                    if isinstance(report, dict)
                },
                "rounds": {
                    role: _text(_object(rounds[role]).get("argument"))
                    for role in ("bull", "bear", "bull_rebuttal")
                    if role in rounds
                },
            }
        )
    return debates


def _provenance(path, errors):
    recent = deque(maxlen=RECENT)
    for row in _jsonl(path, errors, "Intel provenance"):
        decision = _text(row.get("decision"))
        reason = _text(row.get("reason"))
        # The scheduler writes "report" or "advice" for accepted responses.
        if decision in {"accepted", "report", "advice"} or (decision is None and reason is None):
            continue
        recent.append(
            _error(
                "Intel provenance",
                timestamp=_timestamp(row.get("recorded_at")),
                decision=decision,
                reason=reason,
            )
        )
    errors.extend(reversed(recent))


def _qlib(root, errors):
    summaries = []
    for directory in _children(root, errors, "Qlib"):
        path = directory / "summary.json"
        try:
            summaries.append((path.stat().st_mtime, path))
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as exc:
            _read_error(errors, "Qlib", path, exc)
    if not summaries:
        return {"status": "unavailable" if any(e["source"] == "Qlib" for e in errors) else "not_run"}

    mtime, path = max(summaries)
    run = {"run_dir": str(path.parent), "timestamp": datetime.fromtimestamp(mtime, UTC)}
    try:
        summary = _read_object(path)
    except (OSError, ValueError, RecursionError) as exc:
        _read_error(errors, "Qlib", path, exc)
        return {"status": "unavailable", **run}

    verdict = summary.get("verdict")
    criteria = _object(summary.get("criteria")) or _object(_object(verdict).get("criteria"))
    returns = _object(summary.get("net_returns"))
    final = _object(summary.get("final_test"))
    net_returns = {}
    for label, aliases in {
        "study": ("study", "qlib", "strategy"),
        "spy": ("spy", "SPY", "spy_buy_and_hold"),
        "equal_weight": ("equal_weight", "equal_weight_weekly"),
    }.items():
        for key in aliases:
            value = returns.get(key, _object(final.get(key)).get("net_return"))
            if type(value) in (int, float):
                net_returns[label] = value
                break

    return {
        "status": "recorded",
        **run,
        "timestamp": _timestamp(summary.get("timestamp")) or run["timestamp"],
        "verdict": verdict,
        "criteria": criteria,
        "net_returns": net_returns,
    }


def _skills(root, errors):
    skills = []
    for directory in _children(root, errors, "Research skills"):
        path = directory / "SKILL.md"
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
            if not lines or lines[0].strip() != "---":
                raise ValueError("missing frontmatter")
            end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() in {"---", "..."})
            info = _object(yaml.safe_load("\n".join(lines[1:end])))
            name, description = _text(info.get("name")), _text(info.get("description"))
            if not name or not description:
                raise ValueError("missing skill name or description")
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, ValueError, StopIteration, yaml.YAMLError, RecursionError) as exc:
            _read_error(errors, "Research skills", path, exc)
            continue
        skills.append({"name": name, "description": description})
    return skills


@router.get("/integrations")
def integrations():
    root = data_dir()
    now = datetime.now(UTC)
    errors = []
    openbb = _openbb(
        root / "external" / "openbb",
        Path(os.getenv("QUANT_AI_OPENBB_VENV", REPO / ".venv-openbb")),
        now,
        errors,
    )
    debates = _debates(root / "intel" / "debates", errors)
    qlib = _qlib(root / "reports" / "qlib-etf-weekly", errors)
    _provenance(root / "intel" / "provenance.jsonl", errors)
    skills = _skills(Path(os.getenv("QUANT_AI_SKILLS_DIR", REPO / ".claude" / "skills")), errors)
    ollama = _ollama(phase7_root() / "health.json", now)
    errors.sort(key=lambda error: error["timestamp"] or datetime.min.replace(tzinfo=UTC), reverse=True)
    return {
        "openbb": openbb,
        "ollama": ollama,
        "debates": debates,
        "qlib": qlib,
        "errors": errors,
        "skills": skills,
    }
