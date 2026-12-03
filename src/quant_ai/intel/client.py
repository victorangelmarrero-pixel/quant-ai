"""Bounded, local-only Ollama transport and strict JSON validation."""

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

MODELS = ("qwen3.5:2b", "qwen3.5:4b", "qwen3.5:9b")
DEFAULT_TIMEOUT = 15
MAX_RESPONSE = 256 * 1024
JSON_TYPES = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "boolean": (bool,),
    "number": (int, float),
    "integer": (int,),
}
SCHEMA_KEYS = {
    "object": {"properties", "required", "additionalProperties"},
    "array": {"items", "minItems", "maxItems"},
    "string": {"minLength", "maxLength"},
    "boolean": set(),
    "number": {"minimum", "maximum"},
    "integer": {"minimum", "maximum"},
}


@dataclass(frozen=True)
class Unavailable:
    reason: str
    uncertain: bool = False
    raw: str | None = None


@dataclass(frozen=True)
class Chat:
    system: str
    prompt: str
    schema: dict
    num_ctx: int = 2048
    num_predict: int = 256

    def body(self):
        if (
            type(self.num_ctx) is not int
            or not 256 <= self.num_ctx <= 4096
            or type(self.num_predict) is not int
            or not 1 <= self.num_predict <= min(512, self.num_ctx // 2)
            or not self.system
            or len(self.system.encode()) + len(self.prompt.encode()) > 12_000
        ):
            raise ValueError("invalid prompt or generation limits")
        _check_schema(self.schema)
        if self.schema["type"] != "object":
            raise ValueError("chat requires an object schema")
        return {
            "messages": [
                {"role": "system", "content": self.system},
                {"role": "user", "content": self.prompt},
            ],
            "format": self.schema,
            "think": False,
            "stream": False,
            "keep_alive": "15s",
            "options": {"temperature": 0, "num_ctx": self.num_ctx, "num_predict": self.num_predict},
        }

    def prompt_hash(self):
        return hashlib.sha256(canonical(self.body()).encode()).hexdigest()


@dataclass(frozen=True)
class Answer:
    raw: str
    value: dict
    latency: float


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def decode(value):
    def object_pairs(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON key")
        return obj

    def finite_float(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError("nonfinite JSON number")
        return value

    return json.loads(
        value, object_pairs_hook=object_pairs, parse_constant=finite_float, parse_float=finite_float
    )


def _check_schema(schema):
    kind = schema["type"]
    if not schema.keys() <= {"type", "enum"} | SCHEMA_KEYS[kind]:
        raise ValueError("unsupported schema constraint")
    if kind == "object":
        properties, required = schema["properties"], schema["required"]
        if (
            schema["additionalProperties"] is not False
            or type(required) is not list
            or not (set(required) <= properties.keys())
        ):
            raise ValueError("expected a closed object schema")
        for field in properties.values():
            _check_schema(field)
    elif kind == "array":
        if type(schema["maxItems"]) is not int:
            raise ValueError("expected a bounded array schema")
        _check_schema(schema["items"])


def validate(value, schema):
    """Check the closed subset of JSON Schema used by the task definitions."""
    kind = schema["type"]
    if type(value) not in JSON_TYPES[kind]:
        raise ValueError("incorrect JSON type")
    if "enum" in schema and not any(type(value) is type(x) and value == x for x in schema["enum"]):
        raise ValueError("value outside enum")
    if kind == "object":
        properties = schema["properties"]
        if not set(schema["required"]) <= value.keys() <= properties.keys():
            raise ValueError("unexpected or missing object fields")
        for key, item in value.items():
            validate(item, properties[key])
    elif kind == "array":
        if not schema.get("minItems", 0) <= len(value) <= schema["maxItems"]:
            raise ValueError("array length outside limits")
        for item in value:
            validate(item, schema["items"])
    elif kind == "string":
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", MAX_RESPONSE):
            raise ValueError("string length outside limits")
        value.encode("utf-8")
    elif kind in {"number", "integer"}:
        if (type(value) is float and not math.isfinite(value)) or not (
            schema.get("minimum", -math.inf) <= value <= schema.get("maximum", math.inf)
        ):
            raise ValueError("number outside limits")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http(port, path, body, timeout):
    if path not in {"/api/chat", "/api/generate", "/api/tags", "/api/ps"} or not 1 <= port <= 65535:
        raise ValueError("invalid local endpoint")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    payload = canonical(body).encode() if body is not None else None
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", payload, {"Content-Type": "application/json"}
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            output = response.read(MAX_RESPONSE + 1)
            if len(output) > MAX_RESPONSE:
                return {"error": "response_too_large", "uncertain": True}
            return {"response": output.decode("utf-8")}
    except urllib.error.HTTPError:
        return {"error": "http_error"}
    except (OSError, UnicodeError):
        return {"error": "transport_failure", "uncertain": True}


class Client:
    def __init__(self, *, timeout=DEFAULT_TIMEOUT, _port=11434):
        self.timeout = timeout
        self._port = _port

    def _request(self, path, body=None, cancel=None):
        if cancel is not None and cancel.is_set():
            return Unavailable("cancelled")
        process = None
        try:
            if not 0 < self.timeout <= 60:
                return Unavailable("invalid_timeout")
            payload = canonical([self._port, path, body, self.timeout]).encode()
            deadline = time.monotonic() + self.timeout
            process = subprocess.Popen(
                [sys.executable, "-I", str(Path(__file__).resolve())],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            while True:
                if cancel is not None and cancel.is_set():
                    return Unavailable("cancelled", uncertain=True)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return Unavailable("timeout", uncertain=True)
                try:
                    output, _ = process.communicate(payload, timeout=min(0.1, remaining))
                    break
                except subprocess.TimeoutExpired:
                    payload = None
            reply = decode(output)
            if "error" in reply:
                return Unavailable(reply["error"], reply.get("uncertain", False))
            return decode(reply["response"])
        except Exception:
            return Unavailable("invalid_response", uncertain=process is not None)
        finally:
            if process is not None and process.poll() is None:
                try:
                    process.kill()
                    process.communicate()
                except OSError:
                    pass

    def models(self, *, running=False, cancel=None):
        reply = self._request("/api/ps" if running else "/api/tags", cancel=cancel)
        if isinstance(reply, Unavailable):
            return reply
        try:
            models = {}
            for row in reply["models"]:
                name, digest = row["name"], row["digest"]
                if (
                    not isinstance(name, str)
                    or name in models
                    or not re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", digest)
                ):
                    raise ValueError
                models[name] = digest.removeprefix("sha256:")
            return models
        except (KeyError, TypeError, ValueError):
            return Unavailable("invalid_model_list")

    def unload(self, model, cancel=None):
        if model not in MODELS:
            return Unavailable("unsupported_model")
        reply = self._request("/api/generate", {"model": model, "keep_alive": 0, "prompt": ""}, cancel=cancel)
        if isinstance(reply, Unavailable):
            return reply
        if not isinstance(reply, dict) or reply.get("done") is not True:
            return Unavailable("unload_unconfirmed")
        return None

    def chat(self, model, request, *, cancel=None, retry=True):
        """Return a validated answer or a structured failure. The scheduler meters each attempt."""
        uncertain = False
        for _ in range(2 if retry else 1):
            answer = self._chat_once(model, request, cancel)
            if isinstance(answer, Answer):
                return Unavailable("earlier_request_unconfirmed", True, answer.raw) if uncertain else answer
            uncertain |= answer.uncertain
            if answer.reason in {"cancelled", "invalid_request", "unsupported_model"}:
                break
        return Unavailable(answer.reason, uncertain, answer.raw)

    def _chat_once(self, model, request, cancel):
        raw = None
        try:
            if model not in MODELS:
                return Unavailable("unsupported_model")
            try:
                body = request.body()
            except (AttributeError, ValueError, TypeError, KeyError, RecursionError):
                return Unavailable("invalid_request")
            started = time.monotonic()
            reply = self._request("/api/chat", body | {"model": model}, cancel)
            if isinstance(reply, Unavailable):
                return reply
            raw = reply["message"]["content"]
            if not isinstance(raw, str):
                raw = None
                raise ValueError
            if reply.get("done") is not True or reply.get("done_reason") == "length":
                return Unavailable("incomplete_output", raw=raw)
            value = decode(raw)
            validate(value, request.schema)
            if type(value) is not dict:
                raise ValueError
            return Answer(raw, value, time.monotonic() - started)
        except Exception:
            return Unavailable("invalid_output", raw=raw)


if __name__ == "__main__":
    # Lower the priority of this helper only. The invoking process stays unchanged.
    try:
        os.nice(10)
    except OSError:
        print(canonical({"error": "low_priority_unavailable"}))
    else:
        print(canonical(_http(*decode(sys.stdin.buffer.read()))))
