"""Local research debate and a veto-only adapter for deterministic candidates."""

from __future__ import annotations

import fcntl
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Literal

from .client import MODELS, Chat, Unavailable, canonical, decode, validate
from .provenance import DEFAULT_ROOT, check_cutoff
from .tasks import (
    FEATURES,
    FUNDAMENTAL_INSTRUCTION,
    HEADLINE_INSTRUCTION,
    INTERPRETATION,
    SENTIMENT,
    SIGNAL_INSTRUCTION,
    _array,
    _enum,
    _metrics,
    _object,
    _public_text,
    _request,
)

if TYPE_CHECKING:
    from quant_ai.risk.engine import RiskEngine
    from quant_ai.risk.models import OrderProposal, PortfolioState, RiskDecision

MACRO_FEATURES = {"effr", "cot_net_positioning"}
DEFAULT_MODEL = MODELS[1]
JUDGE_MODELS = MODELS[1:]
CACHE_TTL = timedelta(hours=24)
CACHE_VERSION = 1
CONFIDENCE = _enum("low", "medium", "high")
TEXT = {"type": "string", "minLength": 1, "maxLength": 360}
EVIDENCE = _array({"type": "string", "minLength": 1, "maxLength": 40}, 6)
ARGUMENT = _object(argument=TEXT, confidence=CONFIDENCE, evidence_keys=EVIDENCE)
DEBATE_ROLES = {
    "bull": "Make the initial Bull case for retaining the deterministic candidate.",
    "bear": "Make the Bear case for suppressing the candidate. Directly rebut the Bull's argument.",
    "bull_rebuttal": "Give the Bull's single rebuttal. Directly address the Bear's argument.",
    "judge": "Judge the debate using the original evidence. Select support or no_trade. "
    "Summarize the disagreement and give an uncertainty category. "
    "For invalidation give a numeric feature key and direction label only. "
    "Use an empty invalidation array if there are no numeric features. "
    "Never specify a threshold, price, or order change.",
}
ANALYST_SCHEMAS = {
    "technical": _object(
        interpretation=INTERPRETATION["properties"]["interpretation"], confidence=CONFIDENCE
    ),
    "sentiment": _object(label=SENTIMENT["properties"]["label"], confidence=CONFIDENCE),
    "fundamental": _object(
        interpretation=INTERPRETATION["properties"]["interpretation"], confidence=CONFIDENCE
    ),
}


@dataclass(frozen=True)
class DebateResult:
    symbol: str
    as_of: datetime
    analysts: dict
    rounds: dict
    judge: dict | None = None
    final: Literal["support", "no_trade"] = "no_trade"
    reasons: tuple[str, ...] = ()
    provenance: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class DebateApplication:
    decision: Literal["no_trade", "approved", "reduced"]
    reasons: tuple[str, ...]
    risk_decision: RiskDecision | None = None
    invalidation_stop: float | None = None


@dataclass(frozen=True)
class _Stage:
    role: str
    model: str
    request: Chat
    evidence: frozenset[str] = frozenset()

    def accept(self, value, _raw):
        keys = value.get("evidence_keys", ())
        return (
            len(keys) == len(set(keys))
            and set(keys) <= self.evidence
            and all(item["feature"] in self.evidence for item in value.get("invalidation", ()))
        )

    def validate(self, value):
        validate(value, self.request.schema)
        if not self.accept(value, None):
            raise ValueError("invalid evidence references")


def _inputs(symbol, features, macro_features, headlines, fundamental, as_of, sources, judge_model):
    if type(symbol) is not str or not re.fullmatch(r"[A-Z][A-Z0-9./-]{0,14}", symbol):
        raise ValueError("invalid symbol")
    if judge_model not in JUDGE_MODELS:
        raise ValueError("unsupported judge model")
    check_cutoff(as_of, sources)
    if headlines is not None and (type(headlines) not in {list, tuple} or len(headlines) > 8):
        raise ValueError("expected up to eight public headlines")

    def numeric(values, allowlist):
        return {} if values is None or (type(values) is dict and not values) else _metrics(values, allowlist)

    numeric_features = numeric(features, FEATURES) | numeric(macro_features, MACRO_FEATURES)
    news = {f"headline_{i}": _public_text(text) for i, text in enumerate(headlines or (), 1)}
    fundamentals = {} if fundamental is None else {"fundamental_text": _public_text(fundamental)}
    evidence = numeric_features | news | fundamentals
    if len(canonical(evidence)) > 3500:
        raise ValueError("debate evidence exceeds prompt budget")
    return numeric_features, news, fundamentals


def _analysts(numeric, news, fundamentals):
    return (
        ("technical", SIGNAL_INSTRUCTION, numeric, "missing_features"),
        (
            "sentiment",
            HEADLINE_INSTRUCTION.format(subject="the supplied headlines'"),
            news,
            "missing_headlines",
        ),
        ("fundamental", FUNDAMENTAL_INSTRUCTION, fundamentals, "missing_fundamental_text"),
    )


def _analyst_stage(role, instruction, data):
    return _Stage(role, DEFAULT_MODEL, _request(instruction, data, ANALYST_SCHEMAS[role], num_predict=384))


def _round_stage(role, symbol, evidence, numeric, analysts, rounds, judge_model):
    instruction = DEBATE_ROLES[role] + " Cite only supplied evidence keys. Keep text brief and factual."
    schema = ARGUMENT
    model = DEFAULT_MODEL
    if role == "judge":
        model = judge_model
        feature = _enum(*sorted(numeric)) if numeric else {"type": "string", "maxLength": 40}
        schema = _object(
            decision=_enum("support", "no_trade"),
            uncertainty=CONFIDENCE,
            disagreement=TEXT,
            evidence_keys=EVIDENCE,
            invalidation={
                "type": "array",
                "minItems": int(bool(numeric)),
                "maxItems": int(bool(numeric)),
                "items": _object(feature=feature, direction=_enum("above", "below")),
            },
        )
    data = {"symbol": symbol, "evidence": evidence, "analysts": analysts, "earlier_rounds": rounds}
    request = _request(instruction, data, schema, num_predict=384, num_ctx=4096)
    return _Stage(role, model, request, frozenset(evidence))


def _timestamp(value):
    return value.astimezone(UTC).isoformat()


def _hash(value):
    return sha256(canonical(value).encode()).hexdigest()


def _valid_cache_entry(entry, stage):
    if (
        type(entry) is not dict
        or set(entry) != {"output", "provenance"}
        or type(entry["provenance"]) is not str
        or not re.fullmatch(r"[0-9a-f]{64}", entry["provenance"])
    ):
        raise ValueError("invalid cached inference")
    stage.validate(entry["output"])
    return entry


class Debate:
    """Run public-input research through the shared scheduler and archive the result."""

    def __init__(self, scheduler, *, root=DEFAULT_ROOT, clock=lambda: datetime.now(UTC)):
        self.scheduler = scheduler
        self.root = Path(root)
        self.clock = clock

    def run(
        self,
        symbol,
        features=None,
        *,
        as_of,
        sources,
        headlines=None,
        fundamental=None,
        macro_features=None,
        judge_model=DEFAULT_MODEL,
        cancel=None,
        dry_run=False,
    ):
        try:
            sources = tuple(sources)
            numeric, news, fundamentals = _inputs(
                symbol, features, macro_features, headlines, fundamental, as_of, sources, judge_model
            )
            as_of = as_of.astimezone(UTC)
            evidence = numeric | news | fundamentals
            analysts = _analysts(numeric, news, fundamentals)
            if dry_run:
                return self._plan(symbol, analysts, evidence, numeric, judge_model)
            key = _hash(
                {
                    "version": CACHE_VERSION,
                    "symbol": symbol,
                    "as_of": _timestamp(as_of),
                    "sources": sorted(
                        (s.source_id, _timestamp(s.observed_at), _timestamp(s.available_at)) for s in sources
                    ),
                    "evidence": evidence,
                    "models": [DEFAULT_MODEL, judge_model],
                }
            )
        except (TypeError, ValueError, OverflowError):
            return Unavailable("invalid_debate_inputs")

        def infer(stage):
            if cancel is not None and cancel.is_set():
                return Unavailable("cancelled")
            answer = self.scheduler.run(
                stage.model,
                stage.request,
                as_of=as_of,
                sources=sources,
                accept=stage.accept,
                cancel=cancel,
                downgrade=False,
            )
            if isinstance(answer, Unavailable):
                return answer
            return _valid_cache_entry({"output": answer.output, "provenance": answer.provenance_hash}, stage)

        now = self.clock().astimezone(UTC)
        entries = {}
        cached = False
        try:
            cached_entries = self._read_cache(key, now)
            if cached_entries is not None and (cancel is None or not cancel.is_set()):
                result, used = self._assemble(
                    symbol,
                    as_of,
                    analysts,
                    evidence,
                    numeric,
                    judge_model,
                    lambda stage: _valid_cache_entry(cached_entries[stage.role], stage),
                )
                cached = result.judge is not None and used.keys() == cached_entries.keys()
        except (KeyError, TypeError, ValueError):
            pass
        if not cached:
            result, entries = self._assemble(symbol, as_of, analysts, evidence, numeric, judge_model, infer)
        if cancel is not None and cancel.is_set():
            result = DebateResult(
                symbol,
                as_of,
                result.analysts,
                result.rounds,
                reasons=("cancelled",),
                provenance=result.provenance,
            )
        try:
            self._append(result, self.clock().astimezone(UTC), cached=cached)
        except OSError:
            return Unavailable("debate_archive_unavailable")
        if result.judge is not None and not cached:
            try:
                self._write_cache(key, self.clock().astimezone(UTC), entries)
            except OSError:
                pass  # The completed and archived debate is still usable.
        return result

    @staticmethod
    def _assemble(symbol, as_of, analysts, evidence, numeric, judge_model, infer):
        entries, reports, rounds = {}, {}, {}
        stage_failure = None

        def collect(stage):
            nonlocal stage_failure
            try:
                result = infer(stage)
            except (AttributeError, TypeError, ValueError):
                result = Unavailable("invalid_stage_output")
            if isinstance(result, Unavailable):
                stage_failure = stage.role
                return {"status": "unavailable", "reason": result.reason}
            entries[stage.role] = result
            return {"status": "available", "output": result["output"]}

        for role, instruction, data, reason in analysts:
            reports[role] = (
                collect(_analyst_stage(role, instruction, data))
                if data
                else {"status": "unavailable", "reason": reason}
            )
        judge = None
        reasons = ()
        if stage_failure:
            reasons = ("analyst_failed", stage_failure)
        elif not evidence:
            reasons = ("no_debate_evidence",)
        else:
            for role in DEBATE_ROLES:
                record = collect(_round_stage(role, symbol, evidence, numeric, reports, rounds, judge_model))
                if record["status"] == "unavailable":
                    reasons = ("round_failed", role, record["reason"])
                    break
                if role == "judge":
                    judge = record["output"]
                    reasons = (f"judge_{judge['decision']}",)
                else:
                    rounds[role] = record["output"]
        final = judge["decision"] if judge else "no_trade"
        provenance = {role: entry["provenance"] for role, entry in entries.items()}
        return DebateResult(symbol, as_of, reports, rounds, judge, final, reasons, provenance), entries

    @staticmethod
    def _plan(symbol, analysts, evidence, numeric, judge_model):
        plan, reports, rounds = [], {}, {}

        def add(stage):
            plan.append({"role": stage.role, "model": stage.model, "request": stage.request.body()})

        for role, instruction, data, reason in analysts:
            if data:
                add(_analyst_stage(role, instruction, data))
                reports[role] = f"<validated {role} output>"
            else:
                reports[role] = {"status": "unavailable", "reason": reason}
                plan.append({"role": role, **reports[role]})
        if evidence:
            for role in DEBATE_ROLES:
                add(_round_stage(role, symbol, evidence, numeric, reports, rounds, judge_model))
                rounds[role] = f"<validated {role} output>"
        return {"dry_run": True, "plan": plan}

    def _read_cache(self, key, now):
        path = self.root / "debate_cache" / f"{key}.json"
        try:
            with path.open("rb") as stream:
                payload = stream.read(65_537)
            if len(payload) > 65_536:
                return None
            doc = decode(payload)
            if type(doc) is not dict or set(doc) != {"key", "created_at", "entries"} or doc["key"] != key:
                return None
            age = now - datetime.fromisoformat(doc["created_at"])
            if timedelta(0) <= age < CACHE_TTL and type(doc["entries"]) is dict:
                return doc["entries"]
        except (OSError, TypeError, ValueError, RecursionError):
            pass
        return None

    def _write_cache(self, key, now, entries):
        path = self.root / "debate_cache" / f"{key}.json"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            try:
                stream.write(
                    canonical({"key": key, "created_at": _timestamp(now), "entries": entries}).encode()
                )
                stream.flush()
                os.fsync(stream.fileno())
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)

    def _append(self, result, now, *, cached):
        directory = self.root / "debates"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / f"{now.date().isoformat()}.jsonl"
        row = asdict(result) | {
            "as_of": _timestamp(result.as_of),
            "recorded_at": _timestamp(now),
            "cached": cached,
        }
        fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "ab") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            size = os.fstat(fd).st_size
            if size and os.pread(fd, 1, size - 1) != b"\n":
                raise OSError("partial debate archive row")
            stream.write(canonical(row).encode() + b"\n")
            stream.flush()
            os.fsync(stream.fileno())


def apply_debate(
    candidate: OrderProposal | None,
    debate: DebateResult | Unavailable | None,
    *,
    risk_engine: RiskEngine,
    state: PortfolioState,
    at: datetime,
    preview: bool = True,
) -> DebateApplication:
    if candidate is None:
        return DebateApplication("no_trade", ("no_deterministic_signal",))
    advice = "advice_absent"
    if (
        isinstance(debate, DebateResult)
        and isinstance(debate.judge, dict)
        and debate.judge.get("decision") == debate.final
        and debate.symbol == candidate.symbol.upper()
        and isinstance(at, datetime)
        and at.utcoffset() is not None
        and isinstance(debate.as_of, datetime)
        and debate.as_of.utcoffset() is not None
        and candidate.data_as_of <= debate.as_of <= at
    ):
        if debate.final == "no_trade":
            return DebateApplication("no_trade", ("judge_no_trade",), invalidation_stop=candidate.stop)
        if debate.final == "support":
            advice = "judge_support"
    evaluate = risk_engine.preview if preview else risk_engine.decide
    decision = evaluate(candidate, state, at=at)
    status = "no_trade" if decision.status == "rejected" else decision.status
    return DebateApplication(status, (advice, *decision.reasons), decision, candidate.stop)
