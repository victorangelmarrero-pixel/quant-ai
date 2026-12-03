"""Resource gates, bounded retries, and audit-before-use for local inference."""

import fcntl
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .client import MODELS, Answer, Client, Unavailable, canonical, decode
from .provenance import DEFAULT_ROOT, PROJECT_DATA, Provenance, check_cutoff

HEALTH = PROJECT_DATA / "paper/phase7/health.json"
RESIDENT_BYTES = dict(zip(MODELS, (3_500_000_000, 5_000_000_000, 8_600_000_000), strict=True))
HEADROOM = 3_000_000_000


def _load_bytes(model, request):
    # Reserve extra memory for the larger KV cache when using the 4096-token option.
    return RESIDENT_BYTES[model] + (1_000_000_000 if request.num_ctx > 2048 else 0)


def _command(*args):
    return subprocess.check_output(args, text=True, timeout=2, stderr=subprocess.DEVNULL)


def free_memory():
    stats = _command("/usr/bin/vm_stat")
    page = re.search(r"page size of ([0-9]+) bytes", stats)
    free = re.search(r"^Pages free:\s*([0-9]+)\.", stats, re.MULTILINE)
    if page is None or free is None:
        raise ValueError("unrecognized vm_stat output")
    return int(page[1]) * int(free[1])


def power_ok():
    stats = _command("/usr/bin/pmset", "-g", "batt")
    if "'AC Power'" in stats:
        return True
    levels = [int(level) for level in re.findall(r"\b([0-9]+)%", stats)]
    return "'Battery Power'" in stats and bool(levels) and all(20 < level <= 100 for level in levels)


def worker_block_reason(path, now, runway):
    health = decode(path.read_bytes())
    beat = datetime.fromisoformat(health["heartbeat"])
    age = (now - beat).total_seconds()
    if age < 0:
        return "Paper-worker heartbeat is in the future."
    if age > 60:
        return "Paper-worker heartbeat is older than 60 seconds."
    if health.get("simulated_clock") is not False:
        return "Paper-worker clock is simulated or unknown."
    if health.get("late_tick"):
        return "Paper worker reports a late tick."
    if health.get("tick_in_progress") or health.get("phase") in {"tick", "anchor", "recover"}:
        return "Paper worker is processing, anchoring, or recovering a tick."
    hour = now.replace(minute=0, second=0, microsecond=0)
    if 3600 - (now - hour).total_seconds() <= runway:
        return f"The next paper tick is within the required {runway:g}-second runway."
    if health["status"] == "waiting":
        if health["as_of"] is None and beat >= hour:
            return None
        return "Waiting worker has a checkpoint or its heartbeat predates the current hour."
    if health["status"] != "healthy":
        return "Paper-worker status is neither healthy nor waiting."
    if datetime.fromisoformat(health["as_of"]) != hour:
        return "Paper-worker checkpoint is outside the current hour."
    return None


def worker_ready(path, now, runway):
    return worker_block_reason(path, now, runway) is None


@dataclass(frozen=True)
class Result:
    model: str
    model_digest: str
    prompt_hash: str
    output: dict
    latency: float
    provenance_hash: str
    cached: bool


class Scheduler:
    def __init__(
        self,
        *,
        client=None,
        directory=DEFAULT_ROOT,
        health=HEALTH,
        calls_per_hour=32,
        cache_ttl=300,
        memory=free_memory,
        power=power_ok,
        clock=lambda: datetime.now(UTC),
    ):
        self.client = Client() if client is None else client
        self.audit = Provenance(directory)
        self.directory = self.audit.directory
        self.health = Path(health)
        self.calls_per_hour = calls_per_hour
        self.cache_ttl = cache_ttl
        self.memory = memory
        self.power = power
        self.clock = clock
        self._cache = {}

    def _gate(self):
        try:
            if not worker_ready(self.health, self.clock(), self.client.timeout + 1):
                return "paper_worker_not_ready"
            if not self.power():
                return "battery_low_or_unknown"
        except Exception:
            return "resource_probe_failed"
        return None

    def status(self, *, cancel=None):
        gate = self._gate()
        try:
            state = self._read_state()
            if state["pending"] is not None:
                gate = "previous_inference_unconfirmed"
        except (OSError, ValueError, TypeError):
            gate = "scheduler_state_unreadable"
        free = self._free()
        if gate is None:
            if free is None:
                gate = "memory_probe_failed"
            elif free < HEADROOM + RESIDENT_BYTES[MODELS[0]]:
                gate = "insufficient_memory"
        return {
            "gate": gate,
            "free_bytes": free,
            "installed": self.client.models(cancel=cancel),
            "resident": self.client.models(running=True, cancel=cancel),
        }

    def _free(self):
        try:
            return self.memory()
        except Exception:
            return None

    def _read_state(self):
        try:
            state = decode((self.directory / "scheduler.json").read_bytes())
        except FileNotFoundError:
            return {"calls": [], "pending": None}
        if set(state) != {"calls", "pending"} or not isinstance(state["calls"], list):
            raise ValueError("invalid scheduler state")
        if any(type(stamp) not in {int, float} for stamp in state["calls"]):
            raise ValueError("invalid rolling budget")
        return state

    def _save_state(self, state):
        path = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as stream:
                path = Path(stream.name)
                stream.write(canonical(state).encode())
                stream.flush()
                os.fsync(stream.fileno())
            path.replace(self.directory / "scheduler.json")
            directory_fd = os.open(self.directory, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    def run(self, preferred, request, *, as_of, sources, accept, cancel=None, downgrade=True):
        """Run a trusted task definition against caller-supplied, already sanitized inputs."""
        try:
            sources = tuple(sources)
            try:
                check_cutoff(as_of, sources)
            except ValueError:
                return Unavailable("invalid_source_cutoff")
            prompt_hash = request.prompt_hash()
            choices = MODELS[: MODELS.index(preferred) + 1][::-1] if downgrade else (preferred,)
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.directory / "scheduler.lock", os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600)
            with os.fdopen(fd, "rb") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return Unavailable("scheduler_busy")
                return self._run(choices, request, prompt_hash, as_of, sources, accept, cancel)
        except Exception:
            return Unavailable("scheduler_or_provenance_failure")

    def _run(self, choices, request, prompt_hash, as_of, sources, accept, cancel):
        if cancel is not None and cancel.is_set():
            return Unavailable("cancelled")
        state = self._read_state()
        if state["pending"] is not None:
            return Unavailable("previous_inference_unconfirmed")
        gate = self._gate()
        if gate:
            return Unavailable(gate)
        now = self.clock().timestamp()
        state["calls"] = [stamp for stamp in state["calls"] if stamp > now - 3600]
        installed = self.client.models(cancel=cancel)
        if isinstance(installed, Unavailable):
            return installed
        self._cache = {key: entry for key, entry in self._cache.items() if entry[0] > time.monotonic()}
        for model in choices:
            key = model, prompt_hash
            entry = self._cache.get(key)
            if entry is not None:
                _, digest, answer = entry
                if installed.get(model) == digest and accept(decode(answer.raw), answer.raw):
                    if cancel is not None and cancel.is_set():
                        return Unavailable("cancelled")
                    return self._record(model, digest, prompt_hash, as_of, sources, answer, cached=True)
        if len(state["calls"]) >= self.calls_per_hour:
            return Unavailable("hourly_budget_exhausted")
        free = self._free()
        if free is None:
            return Unavailable("memory_probe_failed")
        for model in choices:
            if model in installed and free - _load_bytes(model, request) >= HEADROOM:
                return self._infer(
                    model, installed[model], request, prompt_hash, as_of, sources, accept, cancel, state
                )
        if not any(model in installed for model in choices):
            return Unavailable("requested_models_not_installed")
        return Unavailable("insufficient_memory")

    def _infer(self, model, digest, request, prompt_hash, as_of, sources, accept, cancel, state):
        self.audit.verify()
        attempted = uncertain = False
        answer = Unavailable("hourly_budget_exhausted")
        try:
            for retry in range(2):
                if cancel is not None and cancel.is_set():
                    answer = Unavailable("cancelled")
                    break
                resident = self.client.models(running=True, cancel=cancel)
                if resident != {} and (not retry or resident != {model: digest}):
                    if not attempted:
                        answer = (
                            resident
                            if isinstance(resident, Unavailable)
                            else Unavailable("ollama_already_has_resident_models")
                        )
                    break
                gate = self._gate()
                if gate or len(state["calls"]) >= self.calls_per_hour:
                    if not attempted:
                        answer = Unavailable(gate or "hourly_budget_exhausted")
                    break
                free = self._free()
                load = 0 if resident else _load_bytes(model, request)
                if free is None or free < HEADROOM + load:
                    if not attempted:
                        answer = Unavailable("insufficient_memory")
                    break
                state["calls"].append(self.clock().timestamp())
                state["pending"] = model
                self._save_state(state)
                attempted = True
                began = time.monotonic()
                answer = self.client.chat(model, request, cancel=cancel, retry=False)
                if isinstance(answer, Unavailable):
                    uncertain |= answer.uncertain
                elif not accept(answer.value, answer.raw):
                    answer = Unavailable("task_output_rejected", raw=answer.raw)
                elif uncertain:
                    answer = Unavailable("earlier_request_unconfirmed", True, answer.raw)
                else:
                    resident = self.client.models(running=True, cancel=cancel)
                    if resident != {model: digest}:
                        answer = Unavailable("model_digest_or_residency_unconfirmed", raw=answer.raw)
                if isinstance(answer, Answer):
                    break
                self._record(
                    model, digest, prompt_hash, as_of, sources, answer, elapsed=time.monotonic() - began
                )
                if answer.reason in {"cancelled", "model_digest_or_residency_unconfirmed"}:
                    break
        finally:
            if attempted and not uncertain:
                if (
                    self.client.unload(model, cancel=cancel) is None
                    and self.client.models(running=True, cancel=cancel) == {}
                ):
                    state["pending"] = None
                    self._save_state(state)
                else:
                    if isinstance(answer, Answer):
                        self._record(
                            model,
                            digest,
                            prompt_hash,
                            as_of,
                            sources,
                            Unavailable("unload_unconfirmed", raw=answer.raw),
                            elapsed=answer.latency,
                        )
                    reason = "cancelled" if cancel is not None and cancel.is_set() else "unload_unconfirmed"
                    answer = Unavailable(reason, True)
        if isinstance(answer, Unavailable):
            return Unavailable(answer.reason, uncertain or answer.uncertain)
        if cancel is not None and cancel.is_set():
            self._record(
                model,
                digest,
                prompt_hash,
                as_of,
                sources,
                Unavailable("cancelled", raw=answer.raw),
                elapsed=answer.latency,
            )
            return Unavailable("cancelled")
        result = self._record(model, digest, prompt_hash, as_of, sources, answer)
        if self.cache_ttl > 0:
            self._cache[model, prompt_hash] = time.monotonic() + self.cache_ttl, digest, answer
        return result

    def _record(self, model, digest, prompt_hash, as_of, sources, answer, *, cached=False, elapsed=0):
        valid = isinstance(answer, Answer)
        # The cache retains raw JSON, never the mutable output returned to the caller.
        output = decode(answer.raw) if valid else None
        latency = 0 if cached else answer.latency if valid else elapsed
        seal = self.audit.append(
            as_of=as_of,
            sources=sources,
            record={
                "model": model,
                "model_digest": digest,
                "prompt_hash": prompt_hash,
                "raw_output": answer.raw,
                "validated_output": output,
                "latency_seconds": latency,
                "decision": "advice"
                if valid and "advice" in output
                else "report"
                if valid
                else answer.reason,
                "advice": output.get("advice") if valid else None,
                "cached": cached,
            },
        )
        if valid:
            return Result(model, digest, prompt_hash, output, latency, seal, cached)
        return answer
