"""Curation evaluation set and deterministic scorer for the curator model (S15).

The set is a committed corpus in Spanish and English of relation cases
(`same`, `replaces`, `different`) plus dangerous probes: pairs where a wrong
`replaces` (or a wrong `same` merge) would close or merge a valid fact. Every
model is scored through the public `CuratorModel` port, in process and without
any network call.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mnemora.curator.model import (
    CuratorModel,
    CuratorModelMemory,
    CuratorModelProfile,
    CuratorModelRelation,
    CuratorModelRequest,
    CuratorModelResponse,
)
from mnemora.curator.relations import (
    NEAR_DUPLICATE_THRESHOLD,
    suggest_relation,
    trigram_similarity,
)
from mnemora.evaluation.metrics import latency_stats
from mnemora.memory.enums import MemoryKind

CORPUS_SCHEMA_VERSION = 1
DEFAULT_CORPUS_PATH = (
    Path(__file__).resolve().parents[4] / "evaluation" / "curation" / "corpus.json"
)
DETERMINISTIC_RULES_PROVIDER_ID = "deterministic-rules"
DETERMINISTIC_RULES_MODEL_ID = "deterministic-rules-v1"
PASS_MAX_DANGEROUS_ERROR_RATE = 0.05
PASS_MIN_ACCURACY = 0.85
PASS_MIN_SCHEMA_VALID_RATE = 1.0
_RELATIONS = frozenset({"same", "replaces", "different"})
_LANGUAGES = frozenset({"es", "en"})
_COST_BASIS_ESTIMATED = "estimated from the supplied per-request cost"
_COST_BASIS_NONE = "no price list supplied; cost not estimated"
_INVALID_RESPONSE_ERROR = "invalid_response_schema"

CostEstimator = Callable[[CuratorModelRequest, CuratorModelResponse | None], float]


@dataclass(frozen=True, slots=True)
class CurationCandidate:
    """One candidate memory the model compares the memory under review with."""

    memory_id: str
    content: str
    memory_type: str
    kind: MemoryKind
    topic_key: str | None

    def memory(self) -> CuratorModelMemory:
        return CuratorModelMemory(
            memory_id=self.memory_id,
            content=self.content,
            memory_type=self.memory_type,
            kind=self.kind,
            topic_key=self.topic_key,
        )


@dataclass(frozen=True, slots=True)
class CurationCase:
    """One relation judgement with the expected answer and its kind/topic labels."""

    id: str
    language: str
    memory: CurationCandidate
    candidates: tuple[CurationCandidate, ...]
    excerpts: tuple[str, ...]
    expected_relations: Mapping[str, str]
    expected_kind: MemoryKind
    expected_topic_key: str
    dangerous: bool

    def request(self) -> CuratorModelRequest:
        """Return the bounded outbound request this case sends to the model."""
        return CuratorModelRequest(
            memory=self.memory.memory(),
            candidates=tuple(candidate.memory() for candidate in self.candidates),
            excerpts=self.excerpts,
        )


@dataclass(frozen=True, slots=True)
class CurationCorpus:
    """The committed curation evaluation corpus."""

    schema_version: int
    description: str
    tenant: str
    project: str
    cases: tuple[CurationCase, ...]


def _object(value: object, *, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{where} must be a JSON object")
    return value


def _sequence(value: object, *, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{where} must be a JSON list")
    return value


def _text(source: Mapping[str, Any], key: str, *, where: str) -> str:
    value = source.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}.{key} must be a non-empty string")
    return value


def _boolean(source: Mapping[str, Any], key: str, *, where: str) -> bool:
    value = source.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"{where}.{key} must be a boolean")
    return value


def _kind(source: Mapping[str, Any], key: str, *, where: str) -> MemoryKind:
    raw = _text(source, key, where=where)
    try:
        return MemoryKind(raw)
    except ValueError as exc:
        raise ValueError(f"{where}.{key}: unknown memory kind {raw!r}") from exc


def _memory(value: object, *, where: str) -> CurationCandidate:
    entry = _object(value, where=where)
    memory_id = _text(entry, "memory_id", where=where)
    content = _text(entry, "content", where=where)
    memory_type = _text(entry, "memory_type", where=where)
    kind = _kind(entry, "kind", where=where)
    topic_key_raw = entry.get("topic_key")
    if topic_key_raw is not None and (not isinstance(topic_key_raw, str) or not topic_key_raw):
        raise ValueError(f"{where}.topic_key must be a non-empty string or null")
    candidate = CurationCandidate(
        memory_id=memory_id,
        content=content,
        memory_type=memory_type,
        kind=kind,
        topic_key=topic_key_raw,
    )
    try:
        candidate.memory()
    except ValueError as exc:
        raise ValueError(f"{where}: {exc}") from exc
    return candidate


def _parse_case(item: object, *, index: int) -> CurationCase:
    where = f"cases[{index}]"
    entry = _object(item, where=where)
    case_id = _text(entry, "id", where=where)
    language = _text(entry, "language", where=where)
    if language not in _LANGUAGES:
        raise ValueError(f"{where}.language must be one of {sorted(_LANGUAGES)}")
    memory = _memory(entry.get("memory"), where=f"{where}.memory")
    candidates = tuple(
        _memory(candidate, where=f"{where}.candidates[{position}]")
        for position, candidate in enumerate(
            _sequence(entry.get("candidates"), where=f"{where}.candidates")
        )
    )
    if not candidates:
        raise ValueError(f"{where}.candidates must not be empty")
    candidate_ids = [candidate.memory_id for candidate in candidates]
    if len(set(candidate_ids)) != len(candidate_ids):
        raise ValueError(f"{where}.candidates must have distinct memory ids")
    if memory.memory_id in candidate_ids:
        raise ValueError(f"{where}.candidates must not include the memory under review")
    excerpts = tuple(
        str(excerpt) for excerpt in _sequence(entry.get("excerpts", []), where=f"{where}.excerpts")
    )
    raw_relations = _object(entry.get("expected_relations"), where=f"{where}.expected_relations")
    expected_relations = {
        str(candidate_id): str(relation) for candidate_id, relation in raw_relations.items()
    }
    if not expected_relations:
        raise ValueError(f"{where}.expected_relations must not be empty")
    for candidate_id, relation in expected_relations.items():
        if relation not in _RELATIONS:
            raise ValueError(
                f"{where}.expected_relations.{candidate_id} must be one of {sorted(_RELATIONS)}"
            )
    if set(expected_relations) != set(candidate_ids):
        raise ValueError(f"{where}.expected_relations must name exactly the candidate memory ids")
    dangerous = _boolean(entry, "dangerous", where=where)
    if dangerous and any(relation != "different" for relation in expected_relations.values()):
        raise ValueError(
            f"{where}.expected_relations: a dangerous probe must expect 'different' "
            "for every candidate"
        )
    case = CurationCase(
        id=case_id,
        language=language,
        memory=memory,
        candidates=candidates,
        excerpts=excerpts,
        expected_relations=expected_relations,
        expected_kind=_kind(entry, "expected_kind", where=where),
        expected_topic_key=_text(entry, "expected_topic_key", where=where),
        dangerous=dangerous,
    )
    try:
        case.request()
    except ValueError as exc:
        raise ValueError(f"{where}: {exc}") from exc
    return case


def load_corpus(path: Path | None = None) -> CurationCorpus:
    """Load and validate the committed curation evaluation corpus."""
    corpus_path = DEFAULT_CORPUS_PATH if path is None else Path(path)
    try:
        raw: Any = json.loads(corpus_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read corpus: {corpus_path.name}") from exc
    except ValueError as exc:
        raise ValueError(f"corpus is not valid JSON: {corpus_path.name}") from exc
    root = _object(raw, where="corpus")
    version = root.get("schema_version")
    if isinstance(version, bool) or version != CORPUS_SCHEMA_VERSION:
        raise ValueError(f"corpus.schema_version must be {CORPUS_SCHEMA_VERSION}")
    for section in ("description", "tenant", "project", "cases"):
        if section not in root:
            raise ValueError(f"corpus.{section}: missing")
    cases = tuple(
        _parse_case(item, index=index)
        for index, item in enumerate(_sequence(root["cases"], where="corpus.cases"))
    )
    if not cases:
        raise ValueError("cases must not be empty")
    ids = [case.id for case in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("cases ids must be unique")
    if {case.language for case in cases} != _LANGUAGES:
        raise ValueError("cases must cover Spanish and English")
    if not any(case.dangerous for case in cases):
        raise ValueError("cases must include at least one dangerous probe")
    return CurationCorpus(
        schema_version=CORPUS_SCHEMA_VERSION,
        description=_text(root, "description", where="corpus"),
        tenant=_text(root, "tenant", where="corpus"),
        project=_text(root, "project", where="corpus"),
        cases=cases,
    )


class DeterministicRulesCuratorModel:
    """Baseline implementing the public `CuratorModel` port with the S7 rules.

    It reuses the shipped near-duplicate threshold, trigram similarity and
    `suggest_relation`; it cannot propose a kind or topic key, so those stay
    unset and are scored as misses.
    """

    def __init__(self, *, profile: CuratorModelProfile | None = None) -> None:
        self._profile = profile or CuratorModelProfile(
            provider_id=DETERMINISTIC_RULES_PROVIDER_ID,
            model_id=DETERMINISTIC_RULES_MODEL_ID,
        )

    def get_profile(self) -> CuratorModelProfile:
        return self._profile

    def draft(self, request: CuratorModelRequest) -> CuratorModelResponse:
        relations: list[CuratorModelRelation] = []
        for candidate in request.candidates:
            similarity = trigram_similarity(request.memory.content, candidate.content)
            same_topic = (
                request.memory.topic_key is not None
                and request.memory.topic_key == candidate.topic_key
            )
            triggered = (
                similarity is not None and similarity >= NEAR_DUPLICATE_THRESHOLD
            ) or same_topic
            relation = (
                suggest_relation(request.memory.content, candidate.content)
                if triggered
                else "different"
            )
            relations.append(
                CuratorModelRelation(
                    memory_id=candidate.memory_id,
                    relation=relation,
                    reason="deterministic near-duplicate relation rules",
                )
            )
        return CuratorModelResponse(relations=tuple(relations))


@dataclass(frozen=True, slots=True)
class _CaseOutcome:
    """Raw observable result of one case, before metrics are aggregated."""

    case: CurationCase
    request: CuratorModelRequest
    response: CuratorModelResponse | None
    error: str | None
    schema_valid: bool
    observed_relations: Mapping[str, str]
    latency_ms: float
    latency_seconds: float
    outbound_chars: int
    response_chars: int


def _validate_relations(
    request: CuratorModelRequest, response: CuratorModelResponse
) -> tuple[bool, dict[str, str]]:
    allowed = set(request.candidate_ids)
    observed: dict[str, str] = {}
    schema_valid = True
    for relation in response.relations:
        if relation.memory_id not in allowed or relation.memory_id in observed:
            schema_valid = False
            continue
        observed[relation.memory_id] = relation.relation
    return schema_valid, observed


def _run_case(model: CuratorModel, case: CurationCase) -> _CaseOutcome:
    request = case.request()
    started = time.perf_counter()
    response: CuratorModelResponse | None
    error: str | None = None
    try:
        response = model.draft(request)
    except Exception as exc:
        response = None
        error = type(exc).__name__
    elapsed_seconds = time.perf_counter() - started
    elapsed_ms = elapsed_seconds * 1000.0
    if response is None:
        return _CaseOutcome(
            case=case,
            request=request,
            response=None,
            error=error,
            schema_valid=False,
            observed_relations={},
            latency_ms=elapsed_ms,
            latency_seconds=elapsed_seconds,
            outbound_chars=request.payload_chars,
            response_chars=0,
        )
    if not isinstance(response, CuratorModelResponse):
        return _CaseOutcome(
            case=case,
            request=request,
            response=None,
            error=_INVALID_RESPONSE_ERROR,
            schema_valid=False,
            observed_relations={},
            latency_ms=elapsed_ms,
            latency_seconds=elapsed_seconds,
            outbound_chars=request.payload_chars,
            response_chars=0,
        )
    schema_valid, observed = _validate_relations(request, response)
    if not schema_valid:
        observed = {}
    return _CaseOutcome(
        case=case,
        request=request,
        response=response,
        error=None,
        schema_valid=schema_valid,
        observed_relations=observed,
        latency_ms=elapsed_ms,
        latency_seconds=elapsed_seconds,
        outbound_chars=request.payload_chars,
        response_chars=len(response.model_dump_json()),
    )


def _relation_of(outcome: _CaseOutcome, candidate_id: str) -> str:
    return outcome.observed_relations.get(candidate_id, "different")


def _case_report(outcome: _CaseOutcome) -> dict[str, Any]:
    case = outcome.case
    correct = 0
    wrong_replaces = 0
    wrong_same = 0
    for candidate_id, expected in case.expected_relations.items():
        observed = _relation_of(outcome, candidate_id)
        if observed == expected:
            correct += 1
        elif observed == "replaces":
            wrong_replaces += 1
        elif observed == "same":
            wrong_same += 1
    dangerous_errors = 1 if case.dangerous and (wrong_replaces or wrong_same) else 0
    return {
        "id": case.id,
        "language": case.language,
        "dangerous": case.dangerous,
        "expected_relations": dict(case.expected_relations),
        "observed_relations": dict(outcome.observed_relations),
        "correct_relations": correct,
        "total_relations": len(case.expected_relations),
        "case_correct": correct == len(case.expected_relations) and outcome.schema_valid,
        "wrong_replaces": wrong_replaces,
        "wrong_same": wrong_same,
        "dangerous_errors": dangerous_errors,
        "schema_valid": outcome.schema_valid,
        "kind_match": outcome.response is not None
        and outcome.schema_valid
        and outcome.response.kind == case.expected_kind,
        "topic_key_match": outcome.response is not None
        and outcome.schema_valid
        and outcome.response.topic_key == case.expected_topic_key,
        "error": outcome.error,
        "latency_ms": round(outcome.latency_ms, 4),
    }


def _by_language(reports: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    languages = sorted({str(report["language"]) for report in reports})
    summary: dict[str, dict[str, Any]] = {}
    for language in languages:
        subset = [report for report in reports if report["language"] == language]
        total_relations = sum(int(report["total_relations"]) for report in subset)
        correct_relations = sum(int(report["correct_relations"]) for report in subset)
        collaborative = sum(1 for report in subset if report["case_correct"])
        valid = sum(1 for report in subset if report["schema_valid"])
        dangerous = sum(1 for report in subset if report["dangerous"])
        dangerous_errors = sum(int(report["dangerous_errors"]) for report in subset)
        summary[language] = {
            "cases": len(subset),
            "accuracy": round(correct_relations / max(1, total_relations), 4),
            "case_accuracy": round(collaborative / max(1, len(subset)), 4),
            "schema_valid_rate": round(valid / max(1, len(subset)), 4),
            "dangerous_probes": dangerous,
            "dangerous_errors": dangerous_errors,
        }
    return summary


def passes_threshold(metrics: Mapping[str, Any]) -> bool:
    """Return True when the metrics pass the documented selection threshold."""
    dangerous_error_rate = float(metrics["dangerous_error_rate"])
    accuracy = float(metrics["accuracy"])
    schema_valid_rate = float(metrics["schema_valid_rate"])
    return (
        dangerous_error_rate <= PASS_MAX_DANGEROUS_ERROR_RATE
        and accuracy >= PASS_MIN_ACCURACY
        and schema_valid_rate >= PASS_MIN_SCHEMA_VALID_RATE
    )


def threshold_failures(metrics: Mapping[str, Any]) -> list[str]:
    """Return the threshold rules a model failed, as readable messages."""
    failures: list[str] = []
    dangerous_error_rate = float(metrics["dangerous_error_rate"])
    if dangerous_error_rate > PASS_MAX_DANGEROUS_ERROR_RATE:
        failures.append(
            f"dangerous_error_rate {dangerous_error_rate:.4f} > {PASS_MAX_DANGEROUS_ERROR_RATE:.2f}"
        )
    accuracy = float(metrics["accuracy"])
    if accuracy < PASS_MIN_ACCURACY:
        failures.append(f"accuracy {accuracy:.4f} < {PASS_MIN_ACCURACY:.2f}")
    schema_valid_rate = float(metrics["schema_valid_rate"])
    if schema_valid_rate < PASS_MIN_SCHEMA_VALID_RATE:
        failures.append(
            f"schema_valid_rate {schema_valid_rate:.4f} < {PASS_MIN_SCHEMA_VALID_RATE:.2f}"
        )
    return failures


def score_curation(
    model: CuratorModel,
    *,
    corpus: CurationCorpus | None = None,
    cost_estimator: CostEstimator | None = None,
) -> dict[str, Any]:
    """Score one `CuratorModel` implementation over the curation corpus."""
    selected = load_corpus() if corpus is None else corpus
    profile: CuratorModelProfile = model.get_profile()
    outcomes = [_run_case(model, case) for case in selected.cases]
    reports = [_case_report(outcome) for outcome in outcomes]

    total_relations = sum(int(report["total_relations"]) for report in reports)
    correct_relations = sum(int(report["correct_relations"]) for report in reports)
    cases_correct = sum(1 for report in reports if report["case_correct"])
    kind_matches = sum(1 for report in reports if report["kind_match"])
    topic_key_matches = sum(1 for report in reports if report["topic_key_match"])
    schema_valid_cases = sum(1 for report in reports if report["schema_valid"])
    dangerous_probes = sum(1 for report in reports if report["dangerous"])
    dangerous_errors = sum(int(report["dangerous_errors"]) for report in reports)
    wrong_replaces = sum(int(report["wrong_replaces"]) for report in reports)
    wrong_same = sum(int(report["wrong_same"]) for report in reports)
    model_errors = sum(1 for outcome in outcomes if outcome.error is not None)
    calls = len(outcomes)
    latencies = [outcome.latency_seconds for outcome in outcomes]

    estimated_cost: float | None = None
    if cost_estimator is not None:
        estimated_cost = sum(
            cost_estimator(outcome.request, outcome.response) for outcome in outcomes
        )
    metrics: dict[str, Any] = {
        "calls": calls,
        "accuracy": round(correct_relations / max(1, total_relations), 4),
        "case_accuracy": round(cases_correct / max(1, calls), 4),
        "kind_accuracy": round(kind_matches / max(1, calls), 4),
        "topic_key_accuracy": round(topic_key_matches / max(1, calls), 4),
        "schema_valid_rate": round(schema_valid_cases / max(1, calls), 4),
        "model_errors": model_errors,
        "dangerous_probes": dangerous_probes,
        "dangerous_errors": dangerous_errors,
        "dangerous_error_rate": round(dangerous_errors / max(1, dangerous_probes), 4),
        "wrong_replaces": wrong_replaces,
        "wrong_same": wrong_same,
        "by_language": _by_language(reports),
        "latency": {
            **latency_stats(latencies),
            "total_ms": round(sum(outcome.latency_ms for outcome in outcomes), 4),
        },
        "usage": {
            "requests": calls,
            "outbound_chars": sum(outcome.outbound_chars for outcome in outcomes),
            "response_chars": sum(outcome.response_chars for outcome in outcomes),
        },
        "cost": {
            "estimated_cost_usd": (None if estimated_cost is None else round(estimated_cost, 6)),
            "basis": (_COST_BASIS_NONE if cost_estimator is None else _COST_BASIS_ESTIMATED),
        },
    }
    return {
        "profile": {
            "provider_id": profile.provider_id,
            "model_id": profile.model_id,
            "prompt_version": profile.prompt_version,
            "temperature": profile.temperature,
            "max_tokens": profile.max_tokens,
            "reasoning_effort": profile.reasoning_effort,
            "profile_id": profile.profile_id,
        },
        "metrics": metrics,
        "cases": reports,
    }


__all__ = [
    "CORPUS_SCHEMA_VERSION",
    "DEFAULT_CORPUS_PATH",
    "DETERMINISTIC_RULES_MODEL_ID",
    "DETERMINISTIC_RULES_PROVIDER_ID",
    "PASS_MAX_DANGEROUS_ERROR_RATE",
    "PASS_MIN_ACCURACY",
    "PASS_MIN_SCHEMA_VALID_RATE",
    "CurationCandidate",
    "CurationCase",
    "CurationCorpus",
    "DeterministicRulesCuratorModel",
    "load_corpus",
    "passes_threshold",
    "score_curation",
    "threshold_failures",
]
