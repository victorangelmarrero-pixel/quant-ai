"""Offline Claude transport, accounting, and debate integration tests."""

import fcntl
import json
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from quant_ai.intel import claude_api as claude
from quant_ai.intel.client import Chat, Unavailable, canonical, decode
from quant_ai.intel.debate import Debate
from quant_ai.intel.provenance import Provenance, Source

NOW = datetime(2025, 1, 31, 23, 30, tzinfo=UTC)
SOURCES = (Source("synthetic-bars", NOW, NOW),)
KEY = "fake-test-credential-27"
SCHEMA = {
    "type": "object",
    "required": ["text"],
    "additionalProperties": False,
    "properties": {"text": {"type": "string", "minLength": 2, "maxLength": 12}},
}
REQUEST = Chat("System with café", "A public prompt", SCHEMA)
RAW = '{"text":"good"}'
TOKENS = dict(input_tokens=7, cache_creation_input_tokens=11, cache_read_input_tokens=13, output_tokens=17)
COST = (7 + 11 + 13) * 4 + 17 * 20


class SDKError(Exception):
    def __init__(self, status=None):
        super().__init__(f"Exception body contains {KEY}")
        self.status_code = status


ERRORS = (
    ("AuthenticationError", 401, "ai_auth_failed"),
    ("PermissionDeniedError", 403, "ai_permission_denied"),
    ("BadRequestError", 400, "ai_bad_request"),
    ("PaymentRequiredError", 402, "ai_billing_error"),
    ("NotFoundError", 404, "ai_not_found"),
    ("ConflictError", 409, "ai_conflict"),
    ("UnprocessableEntityError", 422, "ai_unprocessable_entity"),
    ("RateLimitError", 429, "ai_rate_limited"),
    ("OverloadedError", None, "ai_overloaded"),
    ("InternalServerError", 529, "ai_overloaded"),
    ("InternalServerError", 503, "ai_server_error"),
    ("APITimeoutError", None, "ai_timeout"),
    ("APIConnectionError", None, "ai_connection_error"),
    ("APIResponseValidationError", None, "ai_response_validation_failed"),
    ("APIStatusError", 418, "ai_http_error"),
    ("APIError", None, "ai_api_error"),
    ("RuntimeError", None, claude.FAILURE),
)


def response(raw=RAW, *, stop="end_turn", model=claude.MODEL, response_id="msg_1", tokens=TOKENS):
    return SimpleNamespace(
        id=response_id,
        model=model,
        stop_reason=stop,
        usage=SimpleNamespace(**tokens),
        content=[
            SimpleNamespace(type="text", text='{"text":"first"}'),
            SimpleNamespace(type="thinking"),
            SimpleNamespace(type="text", text=raw),
        ],
    )


@pytest.fixture
def fake_sdk(monkeypatch):
    sdk = ModuleType("anthropic")
    calls, clients, queue = [], [], []
    for name, *_ in ERRORS:
        if name != "RuntimeError":
            setattr(sdk, name, type(name, (SDKError,), {}))

    class Anthropic:
        def __init__(self, **kwargs):
            clients.append(kwargs)
            self.messages = SimpleNamespace(create=self.create)

        def create(self, **kwargs):
            calls.append(kwargs)
            assert queue, "unexpected Claude call"
            item = queue.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item(kwargs) if callable(item) else item

        def close(self):
            pass

    sdk.Anthropic = Anthropic
    monkeypatch.setitem(sys.modules, "anthropic", sdk)
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", " " + KEY + "\n")
    return SimpleNamespace(module=sdk, calls=calls, clients=clients, queue=queue)


def run(directory, request=REQUEST, accept=lambda value, raw: True, clock=lambda: NOW, **kwargs):
    return claude.ClaudeScheduler(directory, clock=clock).run(
        "ignored-local-model",
        request,
        as_of=kwargs.pop("as_of", NOW),
        sources=SOURCES,
        accept=accept,
        **kwargs,
    )


def audited(directory):
    path = Provenance(directory).path
    return [decode(line) for line in path.read_bytes().splitlines()]


def worst(request):
    schema = claude._sent_schema(request.schema)
    schema_json = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return (len((request.system + request.prompt + schema_json).encode()) + 1000) * 4 + 4000 * 20


def assert_no_secret(directory):
    assert all(KEY.encode() not in path.read_bytes() for path in Path(directory).rglob("*") if path.is_file())


def test_exact_request_and_key_priority(tmp_path, monkeypatch, fake_sdk):
    credentials = tmp_path / "systemd"
    credentials.mkdir()
    (credentials / "ai_api_key").write_text(f"\n{KEY}  ")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(credentials))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ignored-env-key")
    directory = tmp_path / "instance"
    fake_sdk.queue += [response(model=f"{claude.MODEL}-20260506")]
    result = run(directory)
    assert result.output == {"text": "good"} and not result.cached
    assert fake_sdk.clients == [{"api_key": KEY, "max_retries": 0, "timeout": 120}]
    assert fake_sdk.calls == [
        {
            "model": "claude-opus-5-6",
            "max_tokens": 4000,
            "system": REQUEST.system,
            "messages": [{"role": "user", "content": REQUEST.prompt}],
            "output_config": {
                "effort": "medium",
                "format": {
                    "type": "json_schema",
                    "schema": {
                        "type": "object",
                        "required": ["text"],
                        "additionalProperties": False,
                        "properties": {
                            "text": {
                                "type": "string",
                                "description": "At least 2 characters. At most 12 characters.",
                            }
                        },
                    },
                },
            },
        }
    ]
    assert REQUEST.schema["properties"]["text"]["minLength"] == 2
    (row,) = audited(directory)
    assert row["hash"] == result.provenance_hash
    assert row["model"] == f"{claude.MODEL}-20260506" and row["response_id"] == "msg_1"
    assert row["usage"] == TOKENS and row["cost_micro_usd"] == COST
    assert row["raw_output"] == RAW and row["validated_output"] == result.output
    assert row["latency_seconds"] >= 0 and row["prompt_hash"]
    assert claude.usage(directory) == {"calls": 1, "micro_usd": COST, "by_month": {"2025-01": COST}}
    assert_no_secret(directory)
    (credentials / "ai_api_key").write_text("  ")
    assert claude.readiness() is None
    assert fake_sdk.clients[-1]["api_key"] == "ignored-env-key"


def test_nested_schema_constraints():
    original = {
        "type": "object",
        "properties": {
            "minimum": {"type": "number", "minimum": -1, "maximum": 7, "description": "Supply a value."},
            "array": {"type": "array", "minItems": 2, "maxItems": 3, "items": {"type": "string"}},
            "optional": {"type": "array", "minItems": 0, "items": {"type": "string"}},
            "required": {"type": "array", "minItems": 1, "items": {"type": "string"}},
        },
    }
    properties = claude._sent_schema(original)["properties"]
    assert properties == {
        "minimum": {"type": "number", "description": "Supply a value. At least -1. At most 7."},
        "array": {
            "type": "array",
            "description": "At least 2 items. At most 3 items.",
            "items": {"type": "string"},
        },
        "optional": original["properties"]["optional"],
        "required": original["properties"]["required"],
    }
    properties["array"]["items"]["type"] = "integer"
    assert original["properties"]["array"]["items"]["type"] == "string"


@pytest.mark.parametrize("missing", ["ai_key_missing", "ai_sdk_missing"])
def test_missing_prerequisite_and_cutoff(tmp_path, monkeypatch, fake_sdk, missing):
    if missing == "ai_key_missing":
        monkeypatch.delenv("ANTHROPIC_API_KEY")
    else:
        monkeypatch.setitem(sys.modules, "anthropic", None)
    directory = tmp_path / "instance"
    assert run(directory, as_of=NOW - timedelta(seconds=1)) == Unavailable("invalid_source_cutoff")
    assert not directory.exists()
    assert claude.readiness() == run(directory) == Unavailable(missing)
    assert not fake_sdk.clients and not fake_sdk.calls


@pytest.mark.parametrize(
    ("stop", "model", "reason"),
    [
        ("refusal", claude.MODEL, "refusal"),
        ("schema_enforcement_failed", claude.MODEL, "schema_enforcement_failed"),
        ("max_tokens", claude.MODEL, "max_tokens"),
        ("tool_use", claude.MODEL, "unexpected_stop_reason"),
        (None, claude.MODEL, "unexpected_stop_reason"),
        ("end_turn", "another-model", "unexpected_model"),
        ("end_turn", claude.MODEL + "-preview", "unexpected_model"),
        ("end_turn", claude.MODEL + "-20261301", "unexpected_model"),
    ],
)
def test_stop_and_model_errors(tmp_path, fake_sdk, stop, model, reason):
    fake_sdk.queue += [response(stop=stop, model=model)]
    assert run(tmp_path) == Unavailable(reason)
    assert len(fake_sdk.calls) == 1
    assert claude.usage(tmp_path)["micro_usd"] == COST
    assert audited(tmp_path)[0]["reason"] == reason


@pytest.mark.parametrize(
    ("raw", "accept", "reason"),
    [
        ("bad", lambda _value, _raw: True, "invalid_output"),
        ('{"text":"a"}', lambda _value, _raw: True, "schema_validation_failed"),
        (RAW, lambda _value, _raw: False, "task_output_rejected"),
    ],
)
def test_bad_output_retries_once_and_is_never_cached(tmp_path, fake_sdk, raw, accept, reason):
    fake_sdk.queue += [response(raw), response(raw), response()]
    assert run(tmp_path, accept=accept) == Unavailable(reason)
    assert len(fake_sdk.calls) == 2
    assert run(tmp_path).output == {"text": "good"}
    assert len(fake_sdk.calls) == 3
    assert [row["reason"] for row in audited(tmp_path)] == [reason, reason, None]


def test_bad_output_can_recover_and_cache_is_revalidated(tmp_path, fake_sdk):
    fake_sdk.queue += [response("bad"), response(), response('{"text":"different"}')]
    assert run(tmp_path).output == {"text": "good"}
    assert run(tmp_path).cached
    assert run(tmp_path, accept=lambda value, raw: value["text"] == "different").output == {
        "text": "different"
    }
    assert run(tmp_path, accept=lambda value, raw: value["text"] == "different").cached
    assert len(fake_sdk.calls) == 3
    assert [row["cached"] for row in audited(tmp_path)] == [False, False, True, True, False, True]
    assert claude.usage(tmp_path)["micro_usd"] == 3 * COST


@pytest.mark.parametrize(("name", "status", "reason"), ERRORS)
def test_sdk_error_classes(tmp_path, fake_sdk, name, status, reason, caplog):
    error = RuntimeError(KEY) if name == "RuntimeError" else getattr(fake_sdk.module, name)(status)
    fake_sdk.queue += [error]
    result = run(tmp_path)
    assert result == Unavailable(reason) and KEY not in repr(result)
    assert len(fake_sdk.calls) == 1
    (row,) = audited(tmp_path)
    assert row["reason"] == reason and row["usage"] is None
    assert (
        row["cost_micro_usd"]
        == claude.usage(tmp_path)["micro_usd"]
        == (0 if status is not None and 400 <= status < 500 else worst(REQUEST))
    )
    assert_no_secret(tmp_path)
    assert KEY not in caplog.text


def test_no_credential_echo_in_outputs_or_response_ids(tmp_path, fake_sdk):
    raw = '{"text":"' + KEY + '"}'
    escaped = raw.replace("fake", r"\u0066ake")
    fake_sdk.queue += [response(raw, response_id=KEY), response(escaped, response_id=KEY)]
    assert run(tmp_path) == Unavailable("invalid_output")
    assert all(row["raw_output"] is None and row["response_id"] is None for row in audited(tmp_path))
    assert_no_secret(tmp_path)


def test_exact_budget_boundary_and_utc_rollover(tmp_path, fake_sdk):
    request_cost = worst(REQUEST)
    cap = 10_000_000
    with (
        claude._open(tmp_path / claude._LOCK, write=True),
        claude._open(tmp_path / claude._LEDGER, write=True) as stream,
    ):
        claude._Ledger(tmp_path, stream).reserve("2025-01", cap - request_cost)
    timeout = fake_sdk.module.APITimeoutError()
    fake_sdk.queue += [timeout, response()]
    assert run(tmp_path) == Unavailable("ai_timeout")
    assert claude.usage(tmp_path)["micro_usd"] == cap
    assert run(tmp_path) == Unavailable("monthly_budget_exhausted")
    assert len(fake_sdk.calls) == 1
    next_month = datetime(2025, 1, 31, 20, tzinfo=timezone(timedelta(hours=-4)))
    assert run(tmp_path, clock=lambda: next_month).output == {"text": "good"}
    assert claude.usage(tmp_path) == {
        "calls": 3,
        "micro_usd": cap + COST,
        "by_month": {"2025-01": cap, "2025-02": COST},
    }


def test_settlement_uses_the_reservation_month(tmp_path, fake_sdk):
    now = [NOW]

    def cross_midnight(_):
        now[0] += timedelta(hours=1)
        return response(tokens={"input_tokens": 8, "output_tokens": 2})

    fake_sdk.queue += [cross_midnight]
    assert run(tmp_path, clock=lambda: now[0]).output == {"text": "good"}
    assert claude.usage(tmp_path)["by_month"] == {"2025-01": 72}


class ProcessKilled(BaseException):
    pass


def test_kill_between_reservation_and_settlement(tmp_path, fake_sdk):
    def interrupted(_):
        assert (tmp_path / claude._LEDGER).read_bytes().endswith(b"\n")
        raise ProcessKilled

    fake_sdk.queue += [interrupted, response()]
    with pytest.raises(ProcessKilled):
        run(tmp_path)
    assert claude.usage(tmp_path)["micro_usd"] == worst(REQUEST)
    assert run(tmp_path).output == {"text": "good"}
    assert claude.usage(tmp_path)["micro_usd"] == worst(REQUEST) + COST


@pytest.mark.parametrize("kind", ["reserve", "settle"])
def test_torn_ledger_repair(tmp_path, fake_sdk, monkeypatch, kind):
    append = claude._append

    def torn(stream, row):
        if row["kind"] == kind:
            stream.write(claude._sealed(row)[:10])
            stream.flush()
            raise ProcessKilled
        append(stream, row)

    fake_sdk.queue += [response()] if kind == "settle" else []
    monkeypatch.setattr(claude, "_append", torn)
    with pytest.raises(ProcessKilled):
        run(tmp_path)
    ledger = tmp_path / claude._LEDGER
    before = ledger.read_bytes()
    assert not before.endswith(b"\n")
    assert claude.usage(tmp_path)["micro_usd"] == worst(REQUEST)
    assert ledger.read_bytes() == before
    monkeypatch.setattr(claude, "_append", append)
    fake_sdk.queue += [response()]
    assert run(tmp_path).output == {"text": "good"}
    assert claude.usage(tmp_path)["micro_usd"] == worst(REQUEST) + COST
    repaired = [decode(line)["kind"] for line in ledger.read_bytes().splitlines()]
    assert ("recovered_reservation" if kind == "reserve" else "recovered_settlement") in repaired


def test_corrupt_ledger_and_busy_fail_closed(tmp_path, fake_sdk):
    with claude._open(tmp_path / claude._LOCK, write=True) as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        assert run(tmp_path) == Unavailable("scheduler_busy")
    ledger = tmp_path / claude._LEDGER
    ledger.write_bytes(b"{broken}\n")
    assert run(tmp_path) == Unavailable(claude.FAILURE)
    assert not fake_sdk.calls
    assert ledger.read_bytes() == b"{broken}\n"


def test_complete_debate_reuses_paid_stages_after_middle_failure(tmp_path, fake_sdk):
    def stage(kwargs):
        schema = kwargs["output_config"]["format"]["schema"]["properties"]
        if "decision" in schema:
            answer = {
                "decision": "no_trade",
                "uncertainty": "medium",
                "disagreement": "Different views.",
                "evidence_keys": ["return_pct"],
                "invalidation": [{"feature": "return_pct", "direction": "above"}],
            }
        elif "argument" in schema:
            answer = {"argument": "Limited evidence.", "confidence": "low", "evidence_keys": ["return_pct"]}
        else:
            answer = {"interpretation": "The return is positive.", "confidence": "low"}
        return response(canonical(answer))

    def debate(at):
        scheduler = claude.ClaudeScheduler(tmp_path, clock=lambda: at)
        return Debate(scheduler, root=tmp_path, clock=lambda: at).run(
            "BTC/USD", {"return_pct": 1.1}, as_of=NOW, sources=SOURCES
        )

    fake_sdk.queue += [stage, stage, fake_sdk.module.APIConnectionError()]
    failed = debate(NOW)
    assert failed.judge is None and failed.reasons == ("round_failed", "bear", "ai_connection_error")
    fake_sdk.queue += [stage, stage, stage]
    result = debate(NOW + timedelta(hours=1))
    assert result.judge["decision"] == result.final == "no_trade"
    assert set(result.provenance) == {"technical", "bull", "bear", "bull_rebuttal", "judge"}
    assert len(fake_sdk.calls) == 6
    rows = audited(tmp_path)
    assert [row["cached"] for row in rows] == [False, False, False, True, True, False, False, False]
    assert {row["hash"] for row in rows if row["decision"] == "accepted"} >= set(result.provenance.values())
    assert all(call["model"] == claude.MODEL for call in fake_sdk.calls)
    assert_no_secret(tmp_path)
