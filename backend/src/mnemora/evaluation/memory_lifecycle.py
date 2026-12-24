"""Memory lifecycle evaluation corpus, cases and defaults baseline (S13).

The corpus lives in the repository `evaluation/` directory and is seeded into
the harness' own isolated database through the public Curator, retrieval,
context and code services. Every measurement is a real value observed on that
database; nothing is tuned or invented by the harness.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from mnemora.config.pip import ProjectProfile
from mnemora.context_engine import (
    ChannelSelection,
    ContextItemKind,
    ContextRequest,
    RrfParams,
)
from mnemora.curator.relations import NEAR_DUPLICATE_THRESHOLD
from mnemora.curator.service import CuratorService
from mnemora.evaluation.isolation import Workspace
from mnemora.evaluation.support import (
    build_code_stack,
    ingest_memory,
    make_settings,
    open_eval_database,
    promote_memory,
    register_and_index_project,
)
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.context_channels import ANCHOR_STALE_MARKER, build_context_engine
from mnemora.infra.sqlite.memory_feedback import SqliteMemoryFeedbackRepository
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.memory.enums import (
    Confidence,
    FeedbackOutcome,
    IngestionChannel,
    MemoryKind,
    MemoryType,
    SourceTrust,
)
from mnemora.memory.feedback import (
    FEEDBACK_RANK_CAP,
    SIGNAL_HALF_LIFE_DAYS,
    feedback_rank_adjustment,
    feedback_signal_weight,
)
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash
from mnemora.retrieval.models import SearchQuery
from mnemora.retrieval.service import RetrievalService
from mnemora.retrieval.session_index import (
    SESSION_INDEX_CHAR_LIMIT,
    SESSION_INDEX_FOOTER,
)

CORPUS_SCHEMA_VERSION = 1
DEFAULT_CORPUS_PATH = (
    Path(__file__).resolve().parents[4] / "evaluation" / "memory_lifecycle" / "corpus.json"
)
EVAL_BUDGET_BYTES = 128 * 1024
ANCHOR_QUERY = "descarga de imagenes externas"
_CONFLICT_LABELS = frozenset({"related", "unrelated"})
_FEEDBACK_OUTCOMES = frozenset({"useful", "dead_end", "corrected"})
_FEEDBACK_CHANNELS: Mapping[str, IngestionChannel] = {
    "human": IngestionChannel.HUMAN,
    "agent": IngestionChannel.AGENT_ADAPTER,
}
DEFAULTS_BASELINE: Mapping[str, float] = {
    "s7_near_duplicate_threshold": NEAR_DUPLICATE_THRESHOLD,
    "s8_session_index_char_limit": SESSION_INDEX_CHAR_LIMIT,
    "t16_feedback_cap": FEEDBACK_RANK_CAP,
    "t16_feedback_half_life_days": SIGNAL_HALF_LIFE_DAYS,
}


@dataclass(frozen=True, slots=True)
class ReplacedVersion:
    """One version of a fact that became true at `valid_from`."""

    label: str
    content: str
    valid_from: datetime


@dataclass(frozen=True, slots=True)
class ReplacedFactCase:
    """A fact whose value changed over time inside one topic."""

    id: str
    project: str
    query: str
    kind: MemoryKind
    topic_key: str
    versions: tuple[ReplacedVersion, ...]


@dataclass(frozen=True, slots=True)
class AsOfQuestion:
    """A dated question that expects the fact true at `as_of`."""

    id: str
    scenario: str
    query: str
    as_of: datetime
    expected: str


@dataclass(frozen=True, slots=True)
class ConflictPair:
    """A judged pair for near-duplicate and conflict detection."""

    id: str
    label: str
    first: str
    second: str
    expected_detection: bool
    expected_suggestion: str | None
    reference_similarity: float | None
    calibration_gap: bool
    calibration_note: str | None


@dataclass(frozen=True, slots=True)
class AnchorFile:
    """One anchored file with its source and the memories linked to it."""

    path: str
    source: str
    memories: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AnchorCorpus:
    """The anchored files project."""

    project: str
    files: tuple[AnchorFile, ...]


@dataclass(frozen=True, slots=True)
class SessionIndexMemory:
    """One memory seeded for the session-index cost measurement."""

    label: str
    kind: MemoryKind
    content: str
    active: bool
    valid_from: datetime | None


@dataclass(frozen=True, slots=True)
class SessionIndexSession:
    """One session that injected the index and looked details up."""

    id: str
    compactions: int
    lookups: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SessionIndexCorpus:
    """The session-index cost corpus."""

    project: str
    memories: tuple[SessionIndexMemory, ...]
    sessions: tuple[SessionIndexSession, ...]


@dataclass(frozen=True, slots=True)
class FeedbackMemory:
    """One memory seeded for the feedback ranking sanity check."""

    label: str
    kind: MemoryKind
    content: str


@dataclass(frozen=True, slots=True)
class FeedbackSignal:
    """One outcome signal recorded for a memory from distinct sessions."""

    label: str
    outcome: FeedbackOutcome
    channel: str
    sessions: int


@dataclass(frozen=True, slots=True)
class FeedbackCorpus:
    """The feedback ranking corpus."""

    project: str
    query: str
    constraint_label: str
    memories: tuple[FeedbackMemory, ...]
    signals: tuple[FeedbackSignal, ...]
    expected_preferred: Mapping[str, bool]
    decay_ages_days: tuple[int, ...]
    decay_outcome: FeedbackOutcome


@dataclass(frozen=True, slots=True)
class MemoryLifecycleCorpus:
    """The whole memory lifecycle evaluation corpus."""

    schema_version: int
    reference_now: datetime
    tenant: str
    replaced_facts: tuple[ReplacedFactCase, ...]
    as_of_questions: tuple[AsOfQuestion, ...]
    conflicts: tuple[ConflictPair, ...]
    anchors: AnchorCorpus
    session_index: SessionIndexCorpus
    feedback: FeedbackCorpus


@dataclass(frozen=True, slots=True)
class _ReferenceClock:
    """Clock pinned to the corpus reference time."""

    reference_now: datetime

    def now(self) -> datetime:
        return self.reference_now

    def __call__(self) -> datetime:
        return self.reference_now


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


def _optional_text(source: Mapping[str, Any], key: str, *, where: str) -> str | None:
    value = source.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{where}.{key} must be a string")
    return value


def _integer(source: Mapping[str, Any], key: str, *, where: str, minimum: int = 0) -> int:
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{where}.{key} must be an integer >= {minimum}")
    return value


def _boolean(source: Mapping[str, Any], key: str, *, where: str) -> bool:
    value = source.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"{where}.{key} must be a boolean")
    return value


def _timestamp(source: Mapping[str, Any], key: str, *, where: str) -> datetime:
    value = datetime.fromisoformat(_text(source, key, where=where))
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _kind(source: Mapping[str, Any], key: str, *, where: str) -> MemoryKind:
    raw = _text(source, key, where=where)
    try:
        return MemoryKind(raw)
    except ValueError as exc:
        raise ValueError(f"{where}.{key}: unknown memory kind {raw!r}") from exc


def _parse_replaced_facts(raw: object) -> tuple[ReplacedFactCase, ...]:
    cases: list[ReplacedFactCase] = []
    for index, item in enumerate(_sequence(raw, where="replaced_facts")):
        where = f"replaced_facts[{index}]"
        entry = _object(item, where=where)
        versions: list[ReplacedVersion] = []
        for position, version in enumerate(
            _sequence(entry.get("versions"), where=f"{where}.versions")
        ):
            version_where = f"{where}.versions[{position}]"
            version_entry = _object(version, where=version_where)
            versions.append(
                ReplacedVersion(
                    label=_text(version_entry, "label", where=version_where),
                    content=_text(version_entry, "content", where=version_where),
                    valid_from=_timestamp(version_entry, "valid_from", where=version_where),
                )
            )
        if len(versions) < 2:
            raise ValueError(f"{where}.versions must have at least two versions")
        starts = [version.valid_from for version in versions]
        if starts != sorted(starts) or len(set(starts)) != len(starts):
            raise ValueError(f"{where}.versions valid_from must be strictly increasing")
        labels = [version.label for version in versions]
        if len(set(labels)) != len(labels):
            raise ValueError(f"{where}.versions labels must be unique")
        cases.append(
            ReplacedFactCase(
                id=_text(entry, "id", where=where),
                project=_text(entry, "project", where=where),
                query=_text(entry, "query", where=where),
                kind=_kind(entry, "kind", where=where),
                topic_key=_text(entry, "topic_key", where=where),
                versions=tuple(versions),
            )
        )
    if not cases:
        raise ValueError("replaced_facts must not be empty")
    return tuple(cases)


def _parse_as_of_questions(raw: object) -> tuple[AsOfQuestion, ...]:
    questions: list[AsOfQuestion] = []
    for index, item in enumerate(_sequence(raw, where="as_of_questions")):
        where = f"as_of_questions[{index}]"
        entry = _object(item, where=where)
        questions.append(
            AsOfQuestion(
                id=_text(entry, "id", where=where),
                scenario=_text(entry, "scenario", where=where),
                query=_text(entry, "query", where=where),
                as_of=_timestamp(entry, "as_of", where=where),
                expected=_text(entry, "expected", where=where),
            )
        )
    if not questions:
        raise ValueError("as_of_questions must not be empty")
    return tuple(questions)


def _parse_conflicts(raw: object) -> tuple[ConflictPair, ...]:
    pairs: list[ConflictPair] = []
    for index, item in enumerate(_sequence(raw, where="conflicts")):
        where = f"conflicts[{index}]"
        entry = _object(item, where=where)
        label = _text(entry, "label", where=where)
        if label not in _CONFLICT_LABELS:
            raise ValueError(f"{where}.label must be one of {sorted(_CONFLICT_LABELS)}")
        suggestion = _optional_text(entry, "expected_suggestion", where=where)
        if suggestion is not None and suggestion not in {"same", "replaces"}:
            raise ValueError(f"{where}.expected_suggestion must be 'same' or 'replaces'")
        similarity_raw = entry.get("reference_similarity")
        similarity: float | None
        if similarity_raw is None:
            similarity = None
        elif isinstance(similarity_raw, bool) or not isinstance(similarity_raw, (int, float)):
            raise ValueError(f"{where}.reference_similarity must be a number or null")
        else:
            similarity = float(similarity_raw)
        pairs.append(
            ConflictPair(
                id=_text(entry, "id", where=where),
                label=label,
                first=_text(entry, "first", where=where),
                second=_text(entry, "second", where=where),
                expected_detection=_boolean(entry, "expected_detection", where=where),
                expected_suggestion=suggestion,
                reference_similarity=similarity,
                calibration_gap=_boolean(entry, "calibration_gap", where=where),
                calibration_note=_optional_text(entry, "calibration_note", where=where),
            )
        )
    if not pairs:
        raise ValueError("conflicts must not be empty")
    return tuple(pairs)


def _parse_anchors(raw: object) -> AnchorCorpus:
    entry = _object(raw, where="anchors")
    files: list[AnchorFile] = []
    for index, item in enumerate(_sequence(entry.get("files"), where="anchors.files")):
        where = f"anchors.files[{index}]"
        file_entry = _object(item, where=where)
        memories = tuple(
            str(text) for text in _sequence(file_entry.get("memories"), where=f"{where}.memories")
        )
        if not memories:
            raise ValueError(f"{where}.memories must not be empty")
        files.append(
            AnchorFile(
                path=_text(file_entry, "path", where=where),
                source=_text(file_entry, "source", where=where),
                memories=memories,
            )
        )
    if not files:
        raise ValueError("anchors.files must not be empty")
    return AnchorCorpus(project=_text(entry, "project", where="anchors"), files=tuple(files))


def _parse_session_index(raw: object) -> SessionIndexCorpus:
    entry = _object(raw, where="session_index")
    memories: list[SessionIndexMemory] = []
    for index, item in enumerate(_sequence(entry.get("memories"), where="session_index.memories")):
        where = f"session_index.memories[{index}]"
        memory = _object(item, where=where)
        valid_from = memory.get("valid_from")
        memories.append(
            SessionIndexMemory(
                label=_text(memory, "label", where=where),
                kind=_kind(memory, "kind", where=where),
                content=_text(memory, "content", where=where),
                active=_boolean(memory, "active", where=where),
                valid_from=(
                    None if valid_from is None else _timestamp(memory, "valid_from", where=where)
                ),
            )
        )
    sessions: list[SessionIndexSession] = []
    for index, item in enumerate(_sequence(entry.get("sessions"), where="session_index.sessions")):
        where = f"session_index.sessions[{index}]"
        session = _object(item, where=where)
        lookups = tuple(
            str(label) for label in _sequence(session.get("lookups"), where=f"{where}.lookups")
        )
        sessions.append(
            SessionIndexSession(
                id=_text(session, "id", where=where),
                compactions=_integer(session, "compactions", where=where),
                lookups=lookups,
            )
        )
    if not memories or not sessions:
        raise ValueError("session_index needs memories and sessions")
    return SessionIndexCorpus(
        project=_text(entry, "project", where="session_index"),
        memories=tuple(memories),
        sessions=tuple(sessions),
    )


def _parse_feedback(raw: object) -> FeedbackCorpus:
    entry = _object(raw, where="feedback")
    memories: list[FeedbackMemory] = []
    for index, item in enumerate(_sequence(entry.get("memories"), where="feedback.memories")):
        where = f"feedback.memories[{index}]"
        memory = _object(item, where=where)
        memories.append(
            FeedbackMemory(
                label=_text(memory, "label", where=where),
                kind=_kind(memory, "kind", where=where),
                content=_text(memory, "content", where=where),
            )
        )
    signals: list[FeedbackSignal] = []
    for index, item in enumerate(_sequence(entry.get("signals"), where="feedback.signals")):
        where = f"feedback.signals[{index}]"
        signal = _object(item, where=where)
        outcome = _text(signal, "outcome", where=where)
        if outcome not in _FEEDBACK_OUTCOMES:
            raise ValueError(f"{where}.outcome must be one of {sorted(_FEEDBACK_OUTCOMES)}")
        channel = _text(signal, "channel", where=where)
        if channel not in _FEEDBACK_CHANNELS:
            raise ValueError(f"{where}.channel must be one of {sorted(_FEEDBACK_CHANNELS)}")
        signals.append(
            FeedbackSignal(
                label=_text(signal, "label", where=where),
                outcome=FeedbackOutcome(outcome),
                channel=channel,
                sessions=_integer(signal, "sessions", where=where, minimum=1),
            )
        )
    raw_expected = _object(entry.get("expected_preferred"), where="feedback.expected_preferred")
    expected_preferred = {
        str(label): _boolean(raw_expected, str(label), where="feedback.expected_preferred")
        for label in raw_expected
    }
    ages: list[int] = []
    for age in _sequence(entry.get("decay_ages_days"), where="feedback.decay_ages_days"):
        if isinstance(age, bool) or not isinstance(age, int) or age < 0:
            raise ValueError("feedback.decay_ages_days entries must be integers >= 0")
        ages.append(age)
    decay_outcome = _text(entry, "decay_outcome", where="feedback")
    if decay_outcome not in _FEEDBACK_OUTCOMES:
        raise ValueError("feedback.decay_outcome must be a known outcome")
    return FeedbackCorpus(
        project=_text(entry, "project", where="feedback"),
        query=_text(entry, "query", where="feedback"),
        constraint_label=_text(entry, "constraint_label", where="feedback"),
        memories=tuple(memories),
        signals=tuple(signals),
        expected_preferred=expected_preferred,
        decay_ages_days=tuple(ages),
        decay_outcome=FeedbackOutcome(decay_outcome),
    )


def load_corpus(path: Path | None = None) -> MemoryLifecycleCorpus:
    """Load and validate the committed memory lifecycle evaluation corpus."""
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
    for section in (
        "reference_now",
        "tenant",
        "replaced_facts",
        "as_of_questions",
        "conflicts",
        "anchors",
        "session_index",
        "feedback",
    ):
        if section not in root:
            raise ValueError(f"corpus.{section}: missing")
    return MemoryLifecycleCorpus(
        schema_version=CORPUS_SCHEMA_VERSION,
        reference_now=_timestamp(root, "reference_now", where="corpus"),
        tenant=_text(root, "tenant", where="corpus"),
        replaced_facts=_parse_replaced_facts(root["replaced_facts"]),
        as_of_questions=_parse_as_of_questions(root["as_of_questions"]),
        conflicts=_parse_conflicts(root["conflicts"]),
        anchors=_parse_anchors(root["anchors"]),
        session_index=_parse_session_index(root["session_index"]),
        feedback=_parse_feedback(root["feedback"]),
    )


def _ingest_request(
    *,
    tenant: str,
    project: str,
    content: str,
    key: str,
    kind: MemoryKind,
    topic_key: str | None,
    valid_from: datetime | None,
    observed_at: datetime,
) -> IngestRequest:
    return IngestRequest(
        tenant_id=tenant,
        project_id=project,
        memory_type=MemoryType.PROJECT_MEMORY,
        content=content,
        content_hash=content_hash(content),
        actor="evaluation",
        session_id="evaluation",
        harness="evaluation",
        event_type="observation",
        confidence=Confidence.HIGH,
        source_type="evaluation",
        artifact_ref=f"evidence:{key}",
        evidence_type="artifact",
        evidence_refs=(f"evidence:{key}",),
        observed_at=observed_at,
        idempotency_key=key,
        kind=kind,
        topic_key=topic_key,
        valid_from=valid_from,
    )


def _seed_project_profile(
    connection: Any,
    *,
    tenant_id: str,
    project_id: str,
) -> ChannelSelection:
    channels = ChannelSelection(lexical=True, semantic=False, code=False)
    SqliteAdvisorProfileRepository(connection).upsert(
        ProjectProfile(
            tenant_id=tenant_id,
            project_id=project_id,
            channels=channels,
            rrf=RrfParams(),
            context_budget_bytes=EVAL_BUDGET_BYTES,
        )
    )
    return channels


def _context_memory_ids(result: Any) -> list[str]:
    ids: list[str] = []
    for kind in (ContextItemKind.MEMORY, ContextItemKind.CONSTRAINT):
        for item in result.package.items_by_section.get(kind, ()):
            if item.provenance.memory_id is not None:
                ids.append(item.provenance.memory_id)
    return ids


def _context_texts(result: Any) -> list[str]:
    texts: list[str] = []
    for kind in (ContextItemKind.MEMORY, ContextItemKind.CONSTRAINT):
        for item in result.package.items_by_section.get(kind, ()):
            texts.append(item.text)
    return texts


def _seed_replaced_facts(
    connection: Any,
    corpus: MemoryLifecycleCorpus,
) -> tuple[dict[tuple[str, str], str], dict[str, list[str]]]:
    reference = _ReferenceClock(corpus.reference_now)
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=reference)
    version_ids: dict[tuple[str, str], str] = {}
    ordered_ids: dict[str, list[str]] = {}
    for case in corpus.replaced_facts:
        first = case.versions[0]
        created = curator.ingest(
            _ingest_request(
                tenant=corpus.tenant,
                project=case.project,
                content=first.content,
                key=f"lifecycle:{case.id}:{first.label}",
                kind=case.kind,
                topic_key=case.topic_key,
                valid_from=first.valid_from,
                observed_at=first.valid_from,
            )
        )
        curator.promote(created.memory_id, actor="evaluation")
        version_ids[(case.id, first.label)] = created.memory_id
        ordered_ids[case.id] = [created.memory_id]
        previous = created.memory_id
        for version in case.versions[1:]:
            superseded = curator.supersede(
                previous,
                _ingest_request(
                    tenant=corpus.tenant,
                    project=case.project,
                    content=version.content,
                    key=f"lifecycle:{case.id}:{version.label}",
                    kind=case.kind,
                    topic_key=case.topic_key,
                    valid_from=version.valid_from,
                    observed_at=version.valid_from,
                ),
                since=version.valid_from,
                reason=f"replaced by {version.label}",
                actor="evaluation",
                idempotency_key=f"lifecycle-supersede:{case.id}:{version.label}",
            )
            version_ids[(case.id, version.label)] = superseded.new_memory_id
            ordered_ids[case.id].append(superseded.new_memory_id)
            previous = superseded.new_memory_id
    return version_ids, ordered_ids


def _evaluate_replaced_facts(
    connection: Any,
    settings: Any,
    corpus: MemoryLifecycleCorpus,
    version_ids: Mapping[tuple[str, str], str],
    ordered_ids: Mapping[str, list[str]],
) -> dict[str, Any]:
    reference = _ReferenceClock(corpus.reference_now)
    retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection, clock=reference))
    channels = {
        case.project: _seed_project_profile(
            connection, tenant_id=corpus.tenant, project_id=case.project
        )
        for case in corpus.replaced_facts
    }
    engine = build_context_engine(connection, settings, clock=reference)
    labels_by_id = {
        memory_id: f"{case.id}:{version.label}"
        for case in corpus.replaced_facts
        for version in case.versions
        for memory_id in (version_ids[(case.id, version.label)],)
    }
    per_case: list[dict[str, Any]] = []
    closed_answers = 0
    for case in corpus.replaced_facts:
        chain = ordered_ids[case.id]
        current_id = chain[-1]
        closed = set(chain[:-1])
        current_label = f"{case.id}:{case.versions[-1].label}"
        results = retrieval.search(
            SearchQuery(
                tenant_id=corpus.tenant,
                project_id=case.project,
                query=case.query,
                limit=10,
            )
        )
        answers = [labels_by_id.get(result.memory_id, result.memory_id) for result in results]
        closed_hits = [result.memory_id for result in results if result.memory_id in closed]
        closed_answers += len(closed_hits)
        build = engine.build_detailed(
            ContextRequest(
                tenant_id=corpus.tenant,
                project_id=case.project,
                query=case.query,
                channels=channels[case.project],
                budget_bytes=EVAL_BUDGET_BYTES,
            )
        )
        context_ids = _context_memory_ids(build)
        context_texts = _context_texts(build)
        previous_content = case.versions[-2].content
        context_labels = [labels_by_id.get(memory_id, memory_id) for memory_id in context_ids]
        per_case.append(
            {
                "id": case.id,
                "answers": answers,
                "current": answers == [current_label],
                "closed_hits": len(closed_hits),
                "context_answers": context_labels,
                "context_current_only": context_ids == [current_id]
                and not any(memory_id in closed for memory_id in context_ids),
                "context_mentions_previous": any(
                    f"(antes: {previous_content})" in text for text in context_texts
                ),
                "returned_to_earlier_fact": case.versions[0].content == case.versions[-1].content,
            }
        )
    current_answers = sum(1 for case in per_case if case["current"])
    return {
        "cases": len(per_case),
        "current_answers": current_answers,
        "closed_answers": closed_answers,
        "per_case": per_case,
    }


def _evaluate_as_of(
    connection: Any,
    corpus: MemoryLifecycleCorpus,
    version_ids: Mapping[tuple[str, str], str],
) -> dict[str, Any]:
    reference = _ReferenceClock(corpus.reference_now)
    retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection, clock=reference))
    cases = {case.id: case for case in corpus.replaced_facts}
    labels_by_id = {
        version_ids[(case.id, version.label)]: f"{case.id}:{version.label}"
        for case in corpus.replaced_facts
        for version in case.versions
    }
    per_question: list[dict[str, Any]] = []
    for question in corpus.as_of_questions:
        case = cases[question.scenario]
        results = retrieval.search(
            SearchQuery(
                tenant_id=corpus.tenant,
                project_id=case.project,
                query=question.query,
                limit=10,
                as_of=question.as_of,
            )
        )
        answers = [labels_by_id.get(result.memory_id, result.memory_id) for result in results]
        if question.as_of < case.versions[1].valid_from:
            position = "before"
        elif (
            question.expected == case.versions[-1].label
            and question.as_of > case.versions[-1].valid_from
        ):
            position = "after"
        else:
            position = "during"
        per_question.append(
            {
                "id": question.id,
                "scenario": question.scenario,
                "position": position,
                "answers": answers,
                "matched": answers == [f"{case.id}:{question.expected}"],
            }
        )
    correct = sum(1 for item in per_question if item["matched"])
    return {
        "questions": len(per_question),
        "correct": correct,
        "per_question": per_question,
    }


def _evaluate_conflicts(
    connection: Any,
    corpus: MemoryLifecycleCorpus,
) -> dict[str, Any]:
    reference = _ReferenceClock(corpus.reference_now)
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=reference)
    per_pair: list[dict[str, Any]] = []
    proposals_created = 0
    for index, pair in enumerate(corpus.conflicts):
        project = f"proj-conflict-{index}"
        first = ingest_memory(
            connection,
            tenant_id=corpus.tenant,
            project_id=project,
            content=pair.first,
            observed_at=reference.reference_now,
            idempotency_key=f"conflict:{pair.id}:first",
        )
        promote_memory(connection, first.memory_id)
        second = ingest_memory(
            connection,
            tenant_id=corpus.tenant,
            project_id=project,
            content=pair.second,
            observed_at=reference.reference_now,
            idempotency_key=f"conflict:{pair.id}:second",
        )
        promote_memory(connection, second.memory_id)
        proposals = curator.detect_relations(tenant_id=corpus.tenant, project_id=project)
        proposals_created += len(proposals)
        matching = [
            proposal
            for proposal in proposals
            if first.memory_id in proposal.summary and second.memory_id in proposal.summary
        ]
        detected = bool(matching)
        suggestion: str | None = None
        if detected:
            operation = matching[0].operations[0]
            suggestion = "replaces" if operation.op == "supersede" else "same"
        per_pair.append(
            {
                "id": pair.id,
                "label": pair.label,
                "detected": detected,
                "expected_detection": pair.expected_detection,
                "suggestion": suggestion,
                "expected_suggestion": pair.expected_suggestion,
                "reference_similarity": pair.reference_similarity,
                "calibration_gap": pair.calibration_gap,
            }
        )
    related = [pair for pair in per_pair if pair["label"] == "related"]
    unrelated = [pair for pair in per_pair if pair["label"] == "unrelated"]
    detected_related = sum(1 for pair in related if pair["detected"])
    false_alerts = sum(1 for pair in unrelated if pair["detected"])
    return {
        "related_total": len(related),
        "unrelated_total": len(unrelated),
        "detected": detected_related + false_alerts,
        "detected_related": detected_related,
        "missed": len(related) - detected_related,
        "false_alerts": false_alerts,
        "proposals_created": proposals_created,
        "per_pair": per_pair,
    }


def _evaluate_anchors(
    connection: Any,
    settings: Any,
    workspace: Workspace,
    corpus: MemoryLifecycleCorpus,
) -> dict[str, Any]:
    reference = _ReferenceClock(corpus.reference_now)
    code_stack = build_code_stack(connection, settings, clock=reference)
    root = workspace.path("lifecycle_anchors")
    for item in corpus.anchors.files:
        target = root / item.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(item.source, encoding="utf-8")
    register_and_index_project(
        code_stack,
        tenant_id=corpus.tenant,
        project_id=corpus.anchors.project,
        root=root,
        clock=reference,
    )
    file_hashes = {
        str(row["relative_path"]): str(row["sha256"])
        for row in connection.execute(
            "SELECT relative_path, sha256 FROM code_files WHERE tenant_id = ? AND project_id = ?",
            (corpus.tenant, corpus.anchors.project),
        ).fetchall()
    }
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=reference)
    owners: dict[str, list[str]] = {}
    for item in corpus.anchors.files:
        digest = file_hashes.get(item.path)
        if digest is None:
            raise ValueError(f"anchored file was not indexed: {item.path}")
        memory_ids: list[str] = []
        for index, content in enumerate(item.memories):
            result = ingest_memory(
                connection,
                tenant_id=corpus.tenant,
                project_id=corpus.anchors.project,
                content=content,
                observed_at=reference.reference_now,
                idempotency_key=f"anchor:{item.path}:{index}",
            )
            promote_memory(connection, result.memory_id)
            curator.add_anchor(result.memory_id, relative_path=item.path, file_sha256=digest)
            memory_ids.append(result.memory_id)
        owners[item.path] = memory_ids
    channels = _seed_project_profile(
        connection, tenant_id=corpus.tenant, project_id=corpus.anchors.project
    )
    engine = build_context_engine(connection, settings, clock=reference)
    per_file: list[dict[str, Any]] = []
    for item in corpus.anchors.files:
        build = engine.build_detailed(
            ContextRequest(
                tenant_id=corpus.tenant,
                project_id=corpus.anchors.project,
                query=ANCHOR_QUERY,
                focus_paths=(item.path,),
                channels=channels,
                budget_bytes=EVAL_BUDGET_BYTES,
            )
        )
        surfaced_ids = set(_context_memory_ids(build))
        stale = sum(1 for text in _context_texts(build) if ANCHOR_STALE_MARKER in text)
        per_file.append(
            {
                "path": item.path,
                "memories": len(owners[item.path]),
                "surfaced": sum(1 for memory_id in owners[item.path] if memory_id in surfaced_ids),
                "stale": stale,
            }
        )
    total_memories = sum(item["memories"] for item in per_file)
    total_surfaced = sum(item["surfaced"] for item in per_file)
    return {
        "files": len(per_file),
        "memories": total_memories,
        "surfaced": total_surfaced,
        "per_file": per_file,
    }


def _evaluate_session_index(
    connection: Any,
    corpus: MemoryLifecycleCorpus,
) -> dict[str, Any]:
    reference = _ReferenceClock(corpus.reference_now)
    source = corpus.session_index
    memory_ids: dict[str, str] = {}
    for item in source.memories:
        result = ingest_memory(
            connection,
            tenant_id=corpus.tenant,
            project_id=source.project,
            content=item.content,
            observed_at=reference.reference_now,
            idempotency_key=f"index:{item.label}",
            kind=item.kind,
            valid_from=item.valid_from,
        )
        if item.active:
            promote_memory(connection, result.memory_id)
        memory_ids[item.label] = result.memory_id
    retrieval = RetrievalService(
        SqliteMemoryRetrievalRepository(connection, clock=reference),
        session_index_enabled=True,
    )
    index = retrieval.session_index(tenant_id=corpus.tenant, project_id=source.project)
    refs_by_label = {
        label: item.ref
        for item in index.items
        for label, memory_id in memory_ids.items()
        if item.memory_id == memory_id
    }
    injections = sum(1 + session.compactions for session in source.sessions)
    lookups = 0
    resolved = 0
    for session in source.sessions:
        for label in session.lookups:
            lookups += 1
            ref = refs_by_label.get(label)
            if ref is None:
                continue
            retrieved = retrieval.get_by_id(ref, tenant_id=corpus.tenant, project_id=source.project)
            if retrieved is not None and retrieved.item.id == memory_ids[label]:
                resolved += 1
    candidates = [item for item in source.memories if not item.active]
    candidates_only_as_count = all(
        candidate.content not in index.text for candidate in candidates
    ) and index.candidate_count == len(candidates)
    label_by_id = {memory_id: label for label, memory_id in memory_ids.items()}
    rendered_labels = [label_by_id.get(item.memory_id, item.memory_id) for item in index.items]
    lines = index.text.splitlines()
    header = lines[0] if lines else ""
    footer_included = bool(lines) and lines[-1] == SESSION_INDEX_FOOTER
    item_lines = lines[1 : len(lines) - 1] if footer_included else lines[1:]
    footer_chars = len(SESSION_INDEX_FOOTER) if footer_included else 0
    characters_by_item = {
        label: len(line) for label, line in zip(rendered_labels, item_lines, strict=False)
    }
    return {
        "char_limit": SESSION_INDEX_CHAR_LIMIT,
        "characters_injected": len(index.text),
        "header": header,
        "characters_by_item": characters_by_item,
        "footer_included": footer_included,
        "footer_characters": footer_chars,
        "items_available": index.current_count,
        "items_rendered": len(index.items),
        "items_dropped": index.current_count - len(index.items),
        "rendered_labels": rendered_labels,
        "injections": injections,
        "detail_lookups": lookups,
        "detail_lookups_resolved": resolved,
        "times_used": injections + resolved,
        "sessions": len(source.sessions),
        "candidate_count": index.candidate_count,
        "candidates_as_count_only": candidates_only_as_count,
    }


def _evaluate_feedback(
    connection: Any,
    corpus: MemoryLifecycleCorpus,
) -> dict[str, Any]:
    reference = _ReferenceClock(corpus.reference_now)
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), clock=reference)
    source = corpus.feedback
    memory_ids: dict[str, str] = {}
    labels_by_id: dict[str, str] = {}
    for item in source.memories:
        result = ingest_memory(
            connection,
            tenant_id=corpus.tenant,
            project_id=source.project,
            content=item.content,
            observed_at=reference.reference_now,
            idempotency_key=f"feedback:{item.label}",
            kind=item.kind,
        )
        promote_memory(connection, result.memory_id)
        memory_ids[item.label] = result.memory_id
        labels_by_id[result.memory_id] = item.label
    for signal in source.signals:
        channel = _FEEDBACK_CHANNELS[signal.channel]
        for position in range(signal.sessions):
            curator.record_feedback(
                memory_ids[signal.label],
                tenant_id=corpus.tenant,
                project_id=source.project,
                session_id=f"{signal.label}-session-{position}",
                outcome=signal.outcome,
                actor="evaluation",
                channel=channel,
            )
    retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection, clock=reference))
    results = retrieval.search(
        SearchQuery(
            tenant_id=corpus.tenant,
            project_id=source.project,
            query=source.query,
            limit=10,
        )
    )
    observed_preferred = {
        label: any(result.preferred and result.memory_id == memory_id for result in results)
        for label, memory_id in memory_ids.items()
    }
    expected_preferred = {
        label: bool(source.expected_preferred.get(label, False)) for label in memory_ids
    }
    first_label = labels_by_id.get(results[0].memory_id) if results else None
    feedback_repository = SqliteMemoryFeedbackRepository(connection)
    saturation_label = next(
        (
            label
            for label, value in observed_preferred.items()
            if value and any(signal.label == label for signal in source.signals)
        ),
        None,
    )
    saturated_adjustment = 0.0
    if saturation_label is not None:
        rows = feedback_repository.list_for_memory(memory_ids[saturation_label])
        saturated_adjustment = feedback_rank_adjustment(rows, reference.reference_now)
    decayed_weights = {
        str(age): feedback_signal_weight(
            source.decay_outcome,
            SourceTrust.USER,
            age=timedelta(days=age),
        )
        for age in source.decay_ages_days
    }
    return {
        "preferred_expected": expected_preferred,
        "preferred_observed": observed_preferred,
        "constraint_first": first_label == source.constraint_label,
        "cap_saturated": saturated_adjustment,
        "half_life_days": SIGNAL_HALF_LIFE_DAYS,
        "decayed_weights": decayed_weights,
        "ranking": {
            labels_by_id.get(result.memory_id, result.memory_id): {
                "preferred": result.preferred,
                "score": round(result.score, 4),
            }
            for result in results
        },
    }


def _defaults_baseline(
    conflicts: Mapping[str, Any],
    index: Mapping[str, Any],
    feedback: Mapping[str, Any],
) -> dict[str, Any]:
    per_pair: list[Mapping[str, Any]] = list(conflicts["per_pair"])
    related_detected = [
        pair["reference_similarity"]
        for pair in per_pair
        if pair["label"] == "related" and pair["detected"] and pair["reference_similarity"]
    ]
    related_missed = [
        pair["reference_similarity"]
        for pair in per_pair
        if pair["label"] == "related"
        and not pair["detected"]
        and pair["reference_similarity"] is not None
    ]
    unrelated_similarities = [
        pair["reference_similarity"]
        for pair in per_pair
        if pair["label"] == "unrelated" and pair["reference_similarity"] is not None
    ]
    decayed: Mapping[str, float] = feedback["decayed_weights"]
    return {
        "s7_near_duplicate_threshold": {
            "configured": DEFAULTS_BASELINE["s7_near_duplicate_threshold"],
            "measured": {
                "lowest_detected_related": min(related_detected) if related_detected else None,
                "highest_missed_related": max(related_missed) if related_missed else None,
                "highest_unrelated": (
                    max(unrelated_similarities) if unrelated_similarities else None
                ),
                "related_detected": conflicts["detected_related"],
                "related_missed": conflicts["missed"],
                "false_alerts": conflicts["false_alerts"],
            },
        },
        "s8_session_index_char_limit": {
            "configured": DEFAULTS_BASELINE["s8_session_index_char_limit"],
            "measured": {
                "characters_injected": index["characters_injected"],
                "items_available": index["items_available"],
                "items_rendered": index["items_rendered"],
                "items_dropped": index["items_dropped"],
                "injections": index["injections"],
                "times_used": index["times_used"],
            },
        },
        "t16_feedback_cap": {
            "configured": DEFAULTS_BASELINE["t16_feedback_cap"],
            "measured": {
                "saturated_adjustment": feedback["cap_saturated"],
            },
        },
        "t16_feedback_half_life_days": {
            "configured": DEFAULTS_BASELINE["t16_feedback_half_life_days"],
            "measured": {
                "weight_day_30": decayed.get("30"),
                "weight_day_90": decayed.get("90"),
            },
        },
    }


def evaluate_memory_lifecycle(workspace: Workspace) -> tuple[dict[str, float], dict[str, Any]]:
    """Evaluate the memory lifecycle corpus cases and the defaults baseline (S13)."""
    corpus = load_corpus()
    database_path = workspace.path("memory_lifecycle.db")
    connection = open_eval_database(database_path, busy_timeout_ms=1000)
    try:
        settings = make_settings(database_path, workspace.root)
        version_ids, ordered_ids = _seed_replaced_facts(connection, corpus)
        replaced = _evaluate_replaced_facts(connection, settings, corpus, version_ids, ordered_ids)
        as_of = _evaluate_as_of(connection, corpus, version_ids)
        conflicts = _evaluate_conflicts(connection, corpus)
        anchors = _evaluate_anchors(connection, settings, workspace, corpus)
        index = _evaluate_session_index(connection, corpus)
        feedback = _evaluate_feedback(connection, corpus)
        defaults = _defaults_baseline(conflicts, index, feedback)
    finally:
        connection.close()

    related_total = max(1, int(conflicts["related_total"]))
    unrelated_total = max(1, int(conflicts["unrelated_total"]))
    matched_preferred = sum(
        1
        for label, expected in feedback["preferred_expected"].items()
        if feedback["preferred_observed"].get(label) is expected
    )
    summary = {
        "replaced_fact_current_share": round(
            replaced["current_answers"] / max(1, int(replaced["cases"])), 4
        ),
        "as_of_accuracy": round(as_of["correct"] / max(1, int(as_of["questions"])), 4),
        "conflict_detection_recall": round(conflicts["detected_related"] / related_total, 4),
        "conflict_specificity": round(1.0 - conflicts["false_alerts"] / unrelated_total, 4),
        "anchor_focus_recall": round(anchors["surfaced"] / max(1, int(anchors["memories"])), 4),
        "feedback_ranking_accuracy": round(
            matched_preferred / max(1, len(feedback["preferred_expected"])), 4
        ),
    }
    details = {
        "corpus_schema_version": corpus.schema_version,
        "reference_now": corpus.reference_now.isoformat(),
        "replaced_facts": replaced,
        "as_of": as_of,
        "conflicts": conflicts,
        "anchors": anchors,
        "session_index": index,
        "feedback": feedback,
        "defaults_baseline": defaults,
    }
    return summary, details


__all__ = [
    "CORPUS_SCHEMA_VERSION",
    "DEFAULTS_BASELINE",
    "DEFAULT_CORPUS_PATH",
    "MemoryLifecycleCorpus",
    "evaluate_memory_lifecycle",
    "load_corpus",
]
