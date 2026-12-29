"""Claude transport, durable spending limits, and stage-level answer reuse."""

import fcntl
import json
import os
import re
import time
from collections import Counter
from copy import deepcopy
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from .client import Unavailable, canonical, decode, validate
from .provenance import Provenance, check_cutoff
from .scheduler import Result

# The preregistration forbids substituting another model.
MODEL = "claude-opus-5-6"
_MODEL_ID = re.compile(rf"{re.escape(MODEL)}(?:-([0-9]{{8}}))?")
EFFORT = "medium"
MAX_TOKENS = 4000
INPUT_PRICE = 4
OUTPUT_PRICE = 20
MONTHLY_CAP_USD = 10
FAILURE = "scheduler_or_provenance_failure"
ACCOUNT_ERRORS = frozenset(
    {
        "ai_key_missing",
        "ai_sdk_missing",
        "ai_auth_failed",
        "ai_permission_denied",
        "ai_billing_error",
        "ai_bad_request",  # The API also answers 400 when a workspace reaches its own spend limit.
        "ai_not_found",
        "unexpected_model",
        "monthly_budget_exhausted",
    }
)
_LEDGER = "claude_spend.jsonl"
_INTENT = "claude_reservation.json"
_LOCK = "claude.lock"
_LIMITS = {
    "minLength": "At least {} characters.",
    "maxLength": "At most {} characters.",
    "minItems": "At least {} items.",
    "maxItems": "At most {} items.",
    "minimum": "At least {}.",
    "maximum": "At most {}.",
}
_USAGE = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def _create_client():
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    key = None
    if directory:
        try:
            key = (Path(directory) / "ai_api_key").read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            pass
    key = key or os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        return Unavailable("ai_key_missing")
    try:
        import anthropic
    except ImportError:
        return Unavailable("ai_sdk_missing")
    return anthropic, anthropic.Anthropic(api_key=key, max_retries=0, timeout=120), key


def readiness():
    """Check local prerequisites without connecting to Claude."""
    try:
        opened = _create_client()
        if isinstance(opened, Unavailable):
            return opened
        opened[1].close()
    except Exception:
        return Unavailable(FAILURE)
    return None


def _sent_schema(schema):
    def strip(node):
        for field in node.get("properties", {}).values():
            strip(field)
        if "items" in node:
            strip(node["items"])
        limits = [
            words.format(node.pop(name))
            for name, words in _LIMITS.items()
            if name in node and (name != "minItems" or node[name] not in (0, 1))
        ]
        if limits:
            node["description"] = " ".join(filter(None, [node.get("description"), *limits]))

    sent = deepcopy(schema)
    strip(sent)
    return sent


def _hash(value):
    return sha256(canonical(value).encode()).hexdigest()


def _month(now):
    return now.astimezone(UTC).strftime("%Y-%m")


def _sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_intent(path, row):
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(_sealed(row))
            stream.flush()
            os.fsync(stream.fileno())
            temp.replace(path)
            _sync_directory(path.parent)
        finally:
            temp.unlink(missing_ok=True)


def _sealed(row):
    return canonical(row | {"checksum": _hash(row)}).encode() + b"\n"


def _unseal(line):
    row = decode(line)
    row.pop("checksum")
    if _sealed(row) != line:
        raise ValueError("invalid spending ledger checksum")
    return row


def _append(stream, row):
    stream.write(_sealed(row))
    stream.flush()
    os.fsync(stream.fileno())


def _reservation(row):
    return (
        set(row) == {"kind", "id", "month", "micro_usd"}
        and row["kind"] == "reserve"
        and re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", row["month"])
        and type(row["id"]) is int
        and row["id"] > 0
        and type(row["micro_usd"]) is int
        and row["micro_usd"] > 0
    )


class _Ledger:
    def __init__(self, directory, stream, *, repair=False):
        self.stream = stream
        self.intent = directory / _INTENT
        self.reservations, self.closed = [], set()
        self.by_month = Counter()
        stream.seek(0)
        offset = 0
        for line in stream:
            if not line.endswith(b"\n"):
                break
            self._apply(_unseal(line))
            offset += len(line)
        else:
            line = b""

        # An intent is durable before the reservation append. Even a one-byte torn
        # reservation can be charged to its original month at its exact worst case.
        try:
            pending = _unseal(self.intent.read_bytes())
        except FileNotFoundError:
            if line or self.reservations:
                raise ValueError("spending ledger has no reservation intent") from None
            return
        if not _reservation(pending):
            raise ValueError("invalid reservation intent")
        identifier = pending["id"]
        count = len(self.reservations)
        if identifier == count + 1:
            recovery = pending | {"kind": "recovered_reservation"}
        elif identifier == count and pending == self.reservations[-1]:
            if identifier in self.closed:
                if line:
                    raise ValueError("unexplained spending ledger tail")
                return
            # A missing settlement also covers a second kill during tail repair.
            recovery = {"kind": "recovered_settlement", "id": identifier}
        else:
            raise ValueError("spending ledger and reservation intent disagree")
        self._apply(recovery)
        if repair:
            # Only discard uncommitted bytes. The recovery itself is a ledger record.
            stream.seek(offset)
            stream.truncate()
            _append(stream, recovery)

    def _apply(self, row):
        kind, identifier = row["kind"], row["id"]
        if type(identifier) is not int:
            raise ValueError("invalid spending ledger id")
        if kind in {"reserve", "recovered_reservation"}:
            reserve = row | {"kind": "reserve"}
            if not _reservation(reserve) or identifier != len(self.reservations) + 1:
                raise ValueError("invalid spending reservation")
            self.reservations.append(reserve)
            self.by_month[row["month"]] += row["micro_usd"]
            return
        if identifier != len(self.reservations) or identifier < 1 or identifier in self.closed:
            raise ValueError("spending settlement has no open reservation")
        if kind == "settle" and set(row) == {"kind", "id", "micro_usd"}:
            cost = row["micro_usd"]
            if type(cost) is not int or cost < 0:
                raise ValueError("invalid spending settlement")
            reserved = self.reservations[-1]
            self.by_month[reserved["month"]] += cost - reserved["micro_usd"]
        elif kind != "recovered_settlement" or set(row) != {"kind", "id"}:
            raise ValueError("invalid spending record")
        self.closed.add(identifier)

    def reserve(self, month, cost):
        row = {"kind": "reserve", "id": len(self.reservations) + 1, "month": month, "micro_usd": cost}
        _write_intent(self.intent, row)
        _append(self.stream, row)
        self._apply(row)
        return row["id"]

    def settle(self, identifier, cost):
        row = {"kind": "settle", "id": identifier, "micro_usd": cost}
        _append(self.stream, row)
        self._apply(row)


def _open(path, *, write=False):
    flags = os.O_NOFOLLOW | (os.O_RDWR | os.O_CREAT | os.O_APPEND if write else os.O_RDONLY)
    return os.fdopen(os.open(path, flags, 0o600), "a+b" if write else "rb")


def usage(directory):
    """Summarize reservations (including unknown charges) without modifying the ledger."""
    directory = Path(directory)
    try:
        lock = _open(directory / _LOCK)
    except FileNotFoundError:
        if (directory / _LEDGER).exists() or (directory / _INTENT).exists():
            raise ValueError("spending ledger lock is missing") from None
        return {"calls": 0, "micro_usd": 0, "by_month": {}}
    with lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        try:
            stream = _open(directory / _LEDGER)
        except FileNotFoundError:
            if (directory / _INTENT).exists():
                raise ValueError("spending ledger is missing") from None
            return {"calls": 0, "micro_usd": 0, "by_month": {}}
        with stream:
            ledger = _Ledger(directory, stream)
    return {
        "calls": len(ledger.reservations),
        "micro_usd": sum(ledger.by_month.values()),
        "by_month": dict(ledger.by_month),
    }


def _error(sdk, exc):
    status = getattr(exc, "status_code", None)
    if status == 529:
        return "ai_overloaded", False
    for name, reason in (
        ("AuthenticationError", "ai_auth_failed"),
        ("PermissionDeniedError", "ai_permission_denied"),
        ("PaymentRequiredError", "ai_billing_error"),
        ("BadRequestError", "ai_bad_request"),
        ("NotFoundError", "ai_not_found"),
        ("ConflictError", "ai_conflict"),
        ("UnprocessableEntityError", "ai_unprocessable_entity"),
        ("RateLimitError", "ai_rate_limited"),
        ("OverloadedError", "ai_overloaded"),
        ("APITimeoutError", "ai_timeout"),
        ("APIConnectionError", "ai_connection_error"),
        ("InternalServerError", "ai_server_error"),
        ("APIResponseValidationError", "ai_response_validation_failed"),
        ("APIStatusError", "ai_http_error"),
        ("APIError", "ai_api_error"),
    ):
        if isinstance(exc, getattr(sdk, name, ())):
            return reason, type(status) is int and 400 <= status < 500
    return FAILURE, False


def _expected_model(model):
    match = _MODEL_ID.fullmatch(model) if isinstance(model, str) else None
    if match is None:
        return False
    if stamp := match[1]:
        try:
            date.fromisoformat(stamp)
        except ValueError:
            return False
    return True


def _response_text(response):
    return next((block.text for block in reversed(response.content) if block.type == "text"), None)


def _usage(response):
    usage = {name: getattr(response.usage, name, None) for name in _USAGE}
    for name in _USAGE[1:3]:
        if usage[name] is None:
            usage[name] = 0
    if any(type(value) is not int or value < 0 for value in usage.values()):
        raise ValueError("invalid Claude usage")
    return usage


def _validate(raw, schema, accept, key):
    try:
        output = decode(raw)
    except (TypeError, ValueError, RecursionError):
        return None, "invalid_output"
    if key in canonical(output):
        return None, FAILURE
    try:
        validate(output, schema)
    except ValueError:
        return None, "schema_validation_failed"
    if not accept(output, raw):
        return output, "task_output_rejected"
    return output, None


class ClaudeScheduler:
    def __init__(self, directory, *, clock=lambda: datetime.now(UTC), shutdown=None):
        self.audit = Provenance(directory)
        self.directory = self.audit.directory
        self.clock = clock
        self.shutdown = shutdown

    def run(self, preferred, request, *, as_of, sources, accept, cancel=None, downgrade=True):
        try:
            sources = tuple(sources)
            try:
                check_cutoff(as_of, sources)
            except ValueError:
                return Unavailable("invalid_source_cutoff")
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            with _open(self.directory / _LOCK, write=True) as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return Unavailable("scheduler_busy")
                return self._run(request, as_of, sources, accept, cancel)
        except Exception:
            return Unavailable(FAILURE)

    def _run(self, request, as_of, sources, accept, cancel):
        if any(event is not None and event.is_set() for event in (self.shutdown, cancel)):
            return Unavailable("cancelled")
        sent = {
            "model": MODEL,
            "max_tokens": MAX_TOKENS,
            "system": request.system,
            "messages": [{"role": "user", "content": request.prompt}],
            "output_config": {
                "effort": EFFORT,
                "format": {"type": "json_schema", "schema": _sent_schema(request.schema)},
            },
        }
        cache_key = _hash([sent, request.schema])
        record = {
            "model": MODEL,
            "response_id": None,
            "prompt_hash": _hash(sent),
            "cache_key": cache_key,
            "raw_output": None,
            "validated_output": None,
            "usage": None,
            "cost_micro_usd": 0,
            "latency_seconds": 0,
            "cached": False,
        }

        def finish(row, reason):
            row = row | {"decision": "accepted" if reason is None else "unavailable", "reason": reason}
            seal = self.audit.append(as_of=as_of, sources=sources, record=row)
            if reason is not None:
                return Unavailable(reason)
            return Result(
                MODEL,
                row["model"],
                row["prompt_hash"],
                decode(row["raw_output"]),
                row["latency_seconds"],
                seal,
                row["cached"],
            )

        self.audit.verify()
        opened = _create_client()
        if isinstance(opened, Unavailable):
            return opened
        sdk, api, key = opened
        try:
            path = self.directory / _LEDGER
            if (self.directory / _INTENT).exists() and not path.exists():
                return Unavailable(FAILURE)
            with _open(path, write=True) as stream:
                _sync_directory(self.directory)
                ledger = _Ledger(self.directory, stream, repair=True)
                cached = self._cached(cache_key)
                if any(key in value for value in (request.system, request.prompt, canonical(request.schema))):
                    return Unavailable(FAILURE)
                if cached is not None:
                    raw = cached["raw_output"]
                    reason = FAILURE if key in raw or key in (cached["response_id"] or "") else None
                    output = None
                    if reason is None:
                        output, reason = _validate(raw, request.schema, accept, key)
                    hit = record | {"cached": True}
                    if reason != FAILURE:
                        hit.update(
                            model=cached["model"],
                            response_id=cached["response_id"],
                            raw_output=raw,
                            validated_output=output,
                            usage=cached["usage"],
                        )
                    result = finish(hit, reason)
                    if reason is None:
                        return result
                return self._infer(sdk, api, key, sent, request, accept, cancel, ledger, record, finish)
        finally:
            api.close()

    def _cached(self, key):
        # The fsynced provenance row is also the persistent cache entry.
        try:
            stream = self.audit.path.open("rb")
        except FileNotFoundError:
            return None
        latest = None
        with stream:
            for line in stream:
                row = decode(line)
                if row["cache_key"] == key and row["decision"] == "accepted" and not row["cached"]:
                    latest = row
        return latest

    def _infer(self, sdk, api, key, sent, request, accept, cancel, ledger, record, finish):
        schema = sent["output_config"]["format"]["schema"]
        schema_json = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        input_bytes = sum(len(text.encode()) for text in (request.system, request.prompt, schema_json))
        worst = (input_bytes + 1000) * INPUT_PRICE + MAX_TOKENS * OUTPUT_PRICE
        for _ in range(2):
            if any(event is not None and event.is_set() for event in (self.shutdown, cancel)):
                return Unavailable("cancelled")
            month = _month(self.clock())
            if ledger.by_month[month] + worst > MONTHLY_CAP_USD * 1_000_000:
                return Unavailable("monthly_budget_exhausted")
            identifier = ledger.reserve(month, worst)
            started = time.monotonic()
            row = record | {"cost_micro_usd": worst, "reservation_id": identifier}
            retry = False
            try:
                response = api.messages.create(**sent)
            except Exception as exc:
                reason, rejected = _error(sdk, exc)
                if rejected:
                    ledger.settle(identifier, 0)
                    row["cost_micro_usd"] = 0
            else:
                try:
                    tokens = _usage(response)
                    cost = sum(tokens[name] for name in _USAGE[:3]) * INPUT_PRICE
                    cost += tokens["output_tokens"] * OUTPUT_PRICE
                    ledger.settle(identifier, cost)
                    row.update(usage=tokens, cost_micro_usd=cost)
                    model, response_id, raw = response.model, response.id, _response_text(response)
                    if type(response_id) is str and key not in response_id:
                        row["response_id"] = response_id
                    if type(raw) is str and key not in raw:
                        row["raw_output"] = raw
                    if not _expected_model(model):
                        reason = "unexpected_model"
                    else:
                        row["model"] = model
                        reason = response.stop_reason
                        if reason == "end_turn":
                            output, reason = _validate(row["raw_output"], request.schema, accept, key)
                            if reason == FAILURE:
                                row["raw_output"], reason = None, "invalid_output"
                            row["validated_output"] = output
                            retry = reason is not None
                        elif reason not in ("refusal", "schema_enforcement_failed", "max_tokens"):
                            reason = "unexpected_stop_reason"
                except Exception:
                    reason = FAILURE
            row["latency_seconds"] = time.monotonic() - started
            result = finish(row, reason)
            if not retry:
                return result
        return result
