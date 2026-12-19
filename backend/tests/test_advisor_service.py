"""Service tests for AdvisorService over real SQLite and a scripted builder (S6-S9)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from advisor_support import (
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    TENANT,
    ScriptedContextBuilder,
    alternative,
    cite,
    context_item,
    context_package,
    insert_verdict,
    open_database,
    profile,
    request_for,
)
from mnemora.advisor import (
    AdvisorNotFoundError,
    AdvisorRequest,
    AdvisorValidationError,
    DecisionOutcome,
    DecisionRecord,
    EvidenceStance,
    Impact,
    InvalidVerdictTransitionError,
    ProfileChangedError,
    VerdictEvidenceKind,
    VerdictStatus,
    compute_output_hash,
)
from mnemora.advisor.generator import RuleBasedDictamenGenerator
from mnemora.advisor.service import REASON_MAX_LENGTH, AdvisorService
from mnemora.audit.models import thaw_payload
from mnemora.config.pip import AdvisorMode, ProjectProfile
from mnemora.context_engine import (
    ChannelSelection,
    ContextItemKind,
    ContextPackage,
    ContextRequest,
)
from mnemora.infra.sqlite.advisor_uow import SqliteAdvisorUnitOfWork
from mnemora.infra.sqlite.advisor_verdicts import SqliteAdvisorVerdictEvidenceRepository
from mnemora.infra.sqlite.connection import connect
from mnemora.memory.enums import MemoryState

WAL_TITLE = "Adopt SQLite WAL journaling"


def _package() -> ContextPackage:
    sections = {
        ContextItemKind.CONSTRAINT: (
            context_item(
                ContextItemKind.CONSTRAINT,
                "storage budget is fixed",
                0.9,
                memory_id="memory-10",
            ),
        ),
        ContextItemKind.MEMORY: (
            context_item(ContextItemKind.MEMORY, "use sqlite wal journaling", 1.0),
        ),
        ContextItemKind.EVIDENCE: (
            context_item(
                ContextItemKind.EVIDENCE,
                "avoid sqlite wal journaling under contention",
                0.8,
                memory_id="memory-2",
                version_id=None,
                source_ids=(),
                evidence_ids=("evidence-2",),
            ),
        ),
        ContextItemKind.DECISION: (
            context_item(
                ContextItemKind.DECISION,
                "decision: keep sqlite as the store",
                0.7,
                memory_id="memory-11",
            ),
        ),
    }
    citations = (
        cite("c0", ContextItemKind.CONSTRAINT, "memory-10"),
        cite("c1", ContextItemKind.MEMORY, "memory-1"),
        cite("c2", ContextItemKind.EVIDENCE, "memory-2"),
        cite("c3", ContextItemKind.DECISION, "memory-11"),
    )
    return context_package(sections, citations=citations)


def _service(
    connection: sqlite3.Connection, package: ContextPackage | None = None
) -> tuple[AdvisorService, ScriptedContextBuilder]:
    builder = ScriptedContextBuilder(package if package is not None else _package())
    service = AdvisorService(
        unit_of_work=SqliteAdvisorUnitOfWork(connection),
        context_builder=builder,
        generator=RuleBasedDictamenGenerator(),
    )
    return service, builder


def _db(tmp_path: Path) -> sqlite3.Connection:
    return open_database(tmp_path / "advisor.db")


def _count(connection: sqlite3.Connection, table: str) -> int:
    row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


def test_evaluate_persists_verdict_evidence_and_audit(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    service, _ = _service(connection)
    request = request_for(alternatives=(alternative("a1", WAL_TITLE),))

    result = service.evaluate(request)

    uow = SqliteAdvisorUnitOfWork(connection)
    with uow.transaction() as repos:
        stored = repos.verdicts.get(result.verdict.id, tenant_id=TENANT, project_id=PROJECT)
        events = repos.audit.list_for_project(tenant_id=TENANT, project_id=PROJECT)
    assert stored == result.verdict
    assert stored is not None
    assert stored.status is VerdictStatus.PROPOSED
    assert stored.output_hash == compute_output_hash(stored.dictamen)
    assert [(ref.ref_id, ref.stance) for ref in result.evidence_refs] == [
        ("memory-10", EvidenceStance.CONTEXT),
        ("memory-1", EvidenceStance.SUPPORTS),
        ("memory-2", EvidenceStance.OPPOSES),
        ("memory-11", EvidenceStance.CONTEXT),
    ]
    assert [ref.memory_id for ref in result.evidence_refs] == [
        "memory-10",
        "memory-1",
        "memory-2",
        "memory-11",
    ]
    assert [ref.kind for ref in result.evidence_refs] == [VerdictEvidenceKind.MEMORY] * 4
    stored_refs = SqliteAdvisorVerdictEvidenceRepository(connection).list_for_verdict(
        stored.id, tenant_id=TENANT, project_id=PROJECT
    )
    assert [(ref.kind, ref.ref_id, ref.memory_id, ref.stance) for ref in stored_refs] == [
        (ref.kind, ref.ref_id, ref.memory_id, ref.stance) for ref in result.evidence_refs
    ]
    assert [ref.position for ref in stored_refs] == [0, 1, 2, 3]
    assert [ref.position for ref in result.evidence_refs] == [None, None, None, None]
    assert len(events) == 1
    event = events[0]
    assert event.action == "advisor.evaluate"
    assert event.subject_type == "advisor_verdict"
    assert event.subject_id == stored.id
    assert event.actor == "advisor-service"
    payload = thaw_payload(event.payload)
    assert isinstance(payload, dict)
    assert payload["context_hash"] == stored.context_hash
    assert (
        payload["question_sha256"] == hashlib.sha256(request.question.encode("utf-8")).hexdigest()
    )
    assert payload["question_length"] == len(request.question)
    assert payload["evidence_count"] == 4
    assert payload["alternative_count"] == 1
    assert payload["context_item_count"] == 4
    assert payload["output_hash"] == stored.output_hash
    rendered = json.dumps(payload, sort_keys=True)
    assert "Should the project" not in rendered
    for item_text in (
        "storage budget is fixed",
        "use sqlite wal journaling",
        "avoid sqlite wal journaling under contention",
        "decision: keep sqlite as the store",
    ):
        assert item_text not in rendered


def test_evaluate_builds_context_with_request_scope_and_default_profile(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    service, builder = _service(connection)
    request = request_for(alternatives=(alternative("a1", WAL_TITLE),))

    result = service.evaluate(request)

    assert len(builder.requests) == 1
    context_request = builder.requests[0]
    assert context_request.tenant_id == TENANT
    assert context_request.project_id == PROJECT
    assert context_request.query == request.question
    assert context_request.budget_bytes == 32768
    assert context_request.channels == ChannelSelection()
    assert context_request.state_filter is MemoryState.ACTIVE
    default = ProjectProfile(tenant_id=TENANT, project_id=PROJECT)
    assert result.verdict.pip_version == 1
    assert result.verdict.effective_config == default.model_dump(
        mode="json", exclude={"tenant_id", "project_id", "profile_version"}
    )


def test_two_evaluate_calls_create_two_verdicts_with_same_output_hash(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    service, _ = _service(connection)
    request = request_for(alternatives=(alternative("a1", WAL_TITLE),))

    first = service.evaluate(request)
    second = service.evaluate(request)

    assert first.verdict.id != second.verdict.id
    assert first.verdict.output_hash == second.verdict.output_hash
    assert first.verdict.dictamen == second.verdict.dictamen
    assert _count(connection, "advisor_verdicts") == 2
    assert _count(connection, "advisor_verdict_evidence") == 8
    assert _count(connection, "audit_events") == 2


def test_record_decision_accepts_once_and_second_decision_fails(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    service, _ = _service(connection)
    verdict = service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),))).verdict

    decision = service.record_decision(
        verdict.id,
        DecisionOutcome.ACCEPT,
        "evidence is sufficient",
        "local-user",
        tenant_id=TENANT,
        project_id=PROJECT,
    )

    assert isinstance(decision, DecisionRecord)
    assert decision.outcome is DecisionOutcome.ACCEPT
    assert decision.verdict_id == verdict.id
    assert decision.decided_by == "local-user"
    assert decision.reason == "evidence is sufficient"
    with SqliteAdvisorUnitOfWork(connection).transaction() as repos:
        stored = repos.verdicts.get(verdict.id, tenant_id=TENANT, project_id=PROJECT)
        decisions = repos.decisions.list_for_verdict(
            verdict.id, tenant_id=TENANT, project_id=PROJECT
        )
        events = repos.audit.list_for_project(tenant_id=TENANT, project_id=PROJECT)
    assert stored is not None
    assert stored.status is VerdictStatus.ACCEPTED
    assert decisions == (decision,)
    by_action = {event.action: event for event in events}
    assert set(by_action) == {"advisor.evaluate", "advisor.decision"}
    decision_event = by_action["advisor.decision"]
    assert decision_event.subject_id == verdict.id
    assert decision_event.subject_type == "advisor_verdict"
    assert decision_event.actor == "local-user"
    payload = thaw_payload(decision_event.payload)
    assert isinstance(payload, dict)
    assert payload["outcome"] == "ACCEPT"
    assert payload["decision_id"] == decision.id
    assert payload["reason_length"] == len("evidence is sufficient")
    assert "evidence is sufficient" not in json.dumps(payload, sort_keys=True)

    with pytest.raises(InvalidVerdictTransitionError):
        service.record_decision(
            verdict.id,
            DecisionOutcome.REJECT,
            "late change of mind",
            "local-user",
            tenant_id=TENANT,
            project_id=PROJECT,
        )
    assert _count(connection, "advisor_decisions") == 1


def test_record_decision_reject_transitions_to_rejected(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    service, _ = _service(connection)
    verdict = service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),))).verdict

    decision = service.record_decision(
        verdict.id,
        DecisionOutcome.REJECT,
        "not enough evidence yet",
        "reviewer",
        tenant_id=TENANT,
        project_id=PROJECT,
    )

    with SqliteAdvisorUnitOfWork(connection).transaction() as repos:
        stored = repos.verdicts.get(verdict.id, tenant_id=TENANT, project_id=PROJECT)
    assert stored is not None
    assert stored.status is VerdictStatus.REJECTED
    assert decision.outcome is DecisionOutcome.REJECT
    with pytest.raises(InvalidVerdictTransitionError):
        service.record_decision(
            verdict.id,
            DecisionOutcome.ACCEPT,
            "reconsider",
            "reviewer",
            tenant_id=TENANT,
            project_id=PROJECT,
        )


def test_record_decision_typed_errors_for_bad_input_and_missing_verdict(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    service, _ = _service(connection)
    insert_verdict(connection, "verdict-pre")
    connection.execute(
        "UPDATE advisor_verdicts SET status = ? WHERE id = ?", ("ACCEPTED", "verdict-pre")
    )

    with pytest.raises(InvalidVerdictTransitionError):
        service.record_decision(
            "verdict-pre",
            DecisionOutcome.ACCEPT,
            "already decided",
            "local-user",
            tenant_id=TENANT,
            project_id=PROJECT,
        )
    with pytest.raises(AdvisorNotFoundError):
        service.record_decision(
            "missing-verdict",
            DecisionOutcome.ACCEPT,
            "no such verdict",
            "local-user",
            tenant_id=TENANT,
            project_id=PROJECT,
        )
    verdict = service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),))).verdict
    with pytest.raises(AdvisorValidationError):
        service.record_decision(
            verdict.id,
            DecisionOutcome.ACCEPT,
            "x" * (REASON_MAX_LENGTH + 1),
            "local-user",
            tenant_id=TENANT,
            project_id=PROJECT,
        )
    with pytest.raises(AdvisorValidationError):
        service.record_decision(
            verdict.id,
            "MAYBE",  # type: ignore[arg-type]
            "invalid outcome",
            "local-user",
            tenant_id=TENANT,
            project_id=PROJECT,
        )
    assert _count(connection, "advisor_decisions") == 0


def test_scope_isolation_across_tenants_and_projects(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    service, builder = _service(connection)
    with SqliteAdvisorUnitOfWork(connection).transaction() as repos:
        repos.profiles.upsert(
            profile(tenant_id=OTHER_TENANT, project_id=PROJECT, context_budget_bytes=4096)
        )

    result = service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),)))

    assert builder.requests[0].budget_bytes == 32768
    with SqliteAdvisorUnitOfWork(connection).transaction() as repos:
        assert repos.verdicts.list_by_project(tenant_id=OTHER_TENANT, project_id=PROJECT) == ()
        assert repos.verdicts.list_by_project(tenant_id=TENANT, project_id=OTHER_PROJECT) == ()
    with pytest.raises(AdvisorNotFoundError):
        service.record_decision(
            result.verdict.id,
            DecisionOutcome.ACCEPT,
            "wrong scope",
            "local-user",
            tenant_id=OTHER_TENANT,
            project_id=PROJECT,
        )

    other = service.evaluate(
        request_for(
            tenant_id=OTHER_TENANT,
            project_id=PROJECT,
            alternatives=(alternative("a1", WAL_TITLE),),
        )
    )
    assert other.verdict.tenant_id == OTHER_TENANT
    assert other.verdict.project_id == PROJECT
    assert builder.requests[-1].budget_bytes == 4096


class _ExplodingAudit:
    """Audit repository that fails after the verdict and evidence were written."""

    def append(self, event: object) -> None:
        raise RuntimeError("audit write failed")

    def list_for_project(
        self, *, tenant_id: str, project_id: str, limit: int = 100, offset: int = 0
    ) -> tuple[()]:
        return ()


class _StaticProfiles:
    """Profile repository returning one crafted profile."""

    def __init__(self, stored: ProjectProfile) -> None:
        self._stored = stored

    def get(self, tenant_id: str, project_id: str) -> ProjectProfile:
        return self._stored

    def upsert(self, profile_obj: ProjectProfile) -> ProjectProfile:
        raise AssertionError("profile upsert is not expected during evaluate")


class _WrappedUnitOfWork:
    """Real SQLite unit of work with optional injected repositories."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        profiles: object | None = None,
        audit: object | None = None,
    ) -> None:
        self._connection = connection
        self._profiles = profiles
        self._audit = audit

    def _wrap(self, repos: object) -> object:
        return SimpleNamespace(
            verdicts=repos.verdicts,  # type: ignore[attr-defined]
            decisions=repos.decisions,  # type: ignore[attr-defined]
            audit=self._audit if self._audit is not None else repos.audit,  # type: ignore[attr-defined]
            profiles=(
                self._profiles if self._profiles is not None else repos.profiles  # type: ignore[attr-defined]
            ),
        )

    @contextmanager
    def read(self) -> Iterator[object]:
        with SqliteAdvisorUnitOfWork(self._connection).read() as repos:
            yield self._wrap(repos)

    @contextmanager
    def transaction(self) -> Iterator[object]:
        with SqliteAdvisorUnitOfWork(self._connection).transaction() as repos:
            yield self._wrap(repos)


def test_evaluate_applies_stored_profile_channels_state_and_budget_cap(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    service, builder = _service(connection)
    channels = ChannelSelection(lexical=True, semantic=False, code=False)
    with SqliteAdvisorUnitOfWork(connection).transaction() as repos:
        repos.profiles.upsert(
            profile(
                context_budget_bytes=4096,
                channels=channels,
                default_state_filter=MemoryState.UNCERTAIN,
            )
        )

    result = service.evaluate(
        request_for(alternatives=(alternative("a1", WAL_TITLE),), context_budget_bytes=8192)
    )

    context_request = builder.requests[0]
    assert context_request.budget_bytes == 4096
    assert context_request.channels == channels
    assert context_request.state_filter is MemoryState.UNCERTAIN
    assert result.verdict.effective_config["context_budget_bytes"] == 4096

    service.evaluate(
        request_for(alternatives=(alternative("a1", WAL_TITLE),), context_budget_bytes=2048)
    )
    assert builder.requests[-1].budget_bytes == 2048


def test_evaluate_rolls_back_everything_when_a_later_write_fails(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    service = AdvisorService(
        unit_of_work=_WrappedUnitOfWork(connection, audit=_ExplodingAudit()),
        context_builder=ScriptedContextBuilder(_package()),
        generator=RuleBasedDictamenGenerator(),
    )

    with pytest.raises(RuntimeError, match="audit write failed"):
        service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),)))

    assert _count(connection, "advisor_verdicts") == 0
    assert _count(connection, "advisor_verdict_evidence") == 0
    assert _count(connection, "audit_events") == 0


@pytest.mark.parametrize(
    ("overrides", "message"),
    (
        (
            {"advisor_mode": AdvisorMode.AUTONOMOUS},
            "autonomous_decision is not available in this phase",
        ),
        (
            {"external_models_allowed": True},
            "external_models_allowed must be False in this phase",
        ),
    ),
)
def test_evaluate_rejects_autonomous_and_external_model_profiles(
    tmp_path: Path, overrides: dict[str, object], message: str
) -> None:
    connection = _db(tmp_path)
    crafted = ProjectProfile.model_construct(tenant_id=TENANT, project_id=PROJECT, **overrides)
    builder = ScriptedContextBuilder(_package())
    service = AdvisorService(
        unit_of_work=_WrappedUnitOfWork(connection, profiles=_StaticProfiles(crafted)),
        context_builder=builder,
        generator=RuleBasedDictamenGenerator(),
    )

    with pytest.raises(AdvisorValidationError) as excinfo:
        service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),)))

    assert message in str(excinfo.value)
    assert builder.requests == []
    assert _count(connection, "advisor_verdicts") == 0
    assert _count(connection, "audit_events") == 0


def test_evaluate_rejects_invalid_request_with_typed_error(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    service, builder = _service(connection)
    invalid = AdvisorRequest.model_construct(
        tenant_id=TENANT,
        project_id=PROJECT,
        question="",
        alternatives=(),
        impact=Impact.LOW,
        context_budget_bytes=32768,
    )

    with pytest.raises(AdvisorValidationError):
        service.evaluate(invalid)

    assert builder.requests == []
    assert _count(connection, "advisor_verdicts") == 0
    assert _count(connection, "audit_events") == 0


class _ProbeContextBuilder:
    """Runs a callback during context build to probe the write lock."""

    def __init__(self, package: ContextPackage, probe: object) -> None:
        self._package = package
        self._probe = probe
        self.requests: list[ContextRequest] = []

    def build(self, request: ContextRequest) -> ContextPackage:
        self.requests.append(request)
        assert callable(self._probe)
        self._probe()
        return self._package


def _probe_connection(tmp_path: Path) -> sqlite3.Connection:
    return connect(tmp_path / "advisor.db", busy_timeout_ms=100)


def test_evaluate_does_not_hold_write_lock_during_context_build(tmp_path: Path) -> None:
    connection = _db(tmp_path)

    def write_during_build() -> None:
        other = _probe_connection(tmp_path)
        try:
            insert_verdict(other, "verdict-probe")
        finally:
            other.close()

    service = AdvisorService(
        unit_of_work=SqliteAdvisorUnitOfWork(connection),
        context_builder=_ProbeContextBuilder(_package(), write_during_build),
        generator=RuleBasedDictamenGenerator(),
    )

    result = service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),)))

    assert result.verdict.status is VerdictStatus.PROPOSED
    probe = connection.execute(
        "SELECT id FROM advisor_verdicts WHERE id = ?", ("verdict-probe",)
    ).fetchone()
    assert probe is not None


def test_evaluate_raises_profile_changed_when_profile_moves_during_build(
    tmp_path: Path,
) -> None:
    connection = _db(tmp_path)
    with SqliteAdvisorUnitOfWork(connection).transaction() as repos:
        repos.profiles.upsert(profile(context_budget_bytes=4096))

    def update_during_build() -> None:
        other = _probe_connection(tmp_path)
        try:
            with SqliteAdvisorUnitOfWork(other).transaction() as repos:
                repos.profiles.upsert(profile(context_budget_bytes=8192))
        finally:
            other.close()

    service = AdvisorService(
        unit_of_work=SqliteAdvisorUnitOfWork(connection),
        context_builder=_ProbeContextBuilder(_package(), update_during_build),
        generator=RuleBasedDictamenGenerator(),
    )

    with pytest.raises(ProfileChangedError):
        service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),)))

    assert _count(connection, "advisor_verdicts") == 0
    assert _count(connection, "advisor_verdict_evidence") == 0
    assert _count(connection, "audit_events") == 0


def test_record_decision_rolls_back_when_audit_append_fails(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    service, _ = _service(connection)
    verdict = service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),))).verdict
    failing = AdvisorService(
        unit_of_work=_WrappedUnitOfWork(connection, audit=_ExplodingAudit()),
        context_builder=ScriptedContextBuilder(_package()),
        generator=RuleBasedDictamenGenerator(),
    )

    with pytest.raises(RuntimeError, match="audit write failed"):
        failing.record_decision(
            verdict.id,
            DecisionOutcome.ACCEPT,
            "evidence is sufficient",
            "local-user",
            tenant_id=TENANT,
            project_id=PROJECT,
        )

    assert _count(connection, "advisor_decisions") == 0
    assert _count(connection, "audit_events") == 1
    with SqliteAdvisorUnitOfWork(connection).transaction() as repos:
        stored = repos.verdicts.get(verdict.id, tenant_id=TENANT, project_id=PROJECT)
    assert stored is not None
    assert stored.status is VerdictStatus.PROPOSED


def _stored_evidence(
    connection: sqlite3.Connection, verdict_id: str
) -> tuple[tuple[VerdictEvidenceKind, str, EvidenceStance], ...]:
    stored = SqliteAdvisorVerdictEvidenceRepository(connection).list_for_verdict(
        verdict_id, tenant_id=TENANT, project_id=PROJECT
    )
    return tuple((ref.kind, ref.ref_id, ref.stance) for ref in stored)


def test_evaluate_dedupes_same_memory_across_sections_opposes_wins(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    package = context_package(
        {
            ContextItemKind.MEMORY: (
                context_item(ContextItemKind.MEMORY, "use sqlite wal journaling", 1.0),
            ),
            ContextItemKind.EVIDENCE: (
                context_item(
                    ContextItemKind.EVIDENCE,
                    "avoid sqlite wal journaling under contention",
                    0.8,
                ),
            ),
        },
        citations=(
            cite("c1", ContextItemKind.MEMORY, "memory-1"),
            cite("c2", ContextItemKind.EVIDENCE, "memory-1"),
        ),
    )
    service, _ = _service(connection, package)

    result = service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),)))

    assert len(result.evidence_refs) == 1
    ref = result.evidence_refs[0]
    assert (ref.kind, ref.ref_id, ref.memory_id, ref.stance) == (
        VerdictEvidenceKind.MEMORY,
        "memory-1",
        "memory-1",
        EvidenceStance.OPPOSES,
    )
    assert _stored_evidence(connection, result.verdict.id) == (
        (VerdictEvidenceKind.MEMORY, "memory-1", EvidenceStance.OPPOSES),
    )


def test_evaluate_dedupes_repeated_code_symbol_evidence(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    package = context_package(
        {
            ContextItemKind.CODE_SYMBOL: (
                context_item(
                    ContextItemKind.CODE_SYMBOL,
                    "sqlite wal journaling helper",
                    1.0,
                    memory_id=None,
                    version_id=None,
                    source_ids=(),
                    evidence_ids=(),
                    code_symbol_id="symbol-1",
                    path="src/app.py",
                ),
                context_item(
                    ContextItemKind.CODE_SYMBOL,
                    "sqlite wal journaling helper caller",
                    0.7,
                    memory_id=None,
                    version_id=None,
                    source_ids=(),
                    evidence_ids=(),
                    code_symbol_id="symbol-1",
                    path="src/app.py",
                ),
            ),
        },
        citations=(cite("sym-1", ContextItemKind.CODE_SYMBOL, "symbol-1", "symbol-1"),),
    )
    service, _ = _service(connection, package)

    result = service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),)))

    assert [(ref.kind, ref.ref_id) for ref in result.evidence_refs] == [
        (VerdictEvidenceKind.CODE_SYMBOL, "symbol-1")
    ]
    assert _stored_evidence(connection, result.verdict.id) == (
        (VerdictEvidenceKind.CODE_SYMBOL, "symbol-1", EvidenceStance.SUPPORTS),
    )


def test_evaluate_dedupes_fallback_citation_identity_across_sections(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    package = context_package(
        {
            ContextItemKind.MEMORY: (
                context_item(
                    ContextItemKind.MEMORY,
                    "use sqlite wal journaling",
                    1.0,
                    memory_id=None,
                    version_id="version-1",
                    source_ids=(),
                    evidence_ids=(),
                ),
            ),
            ContextItemKind.EVIDENCE: (
                context_item(
                    ContextItemKind.EVIDENCE,
                    "avoid sqlite wal journaling under contention",
                    0.8,
                    memory_id=None,
                    version_id="version-2",
                    source_ids=(),
                    evidence_ids=(),
                ),
            ),
        },
        citations=(
            cite("fallback-citation", ContextItemKind.MEMORY, "memory-label"),
            cite("fallback-citation", ContextItemKind.EVIDENCE, "evidence-label"),
        ),
    )
    service, _ = _service(connection, package)

    result = service.evaluate(request_for(alternatives=(alternative("a1", WAL_TITLE),)))

    assert len(result.evidence_refs) == 1
    ref = result.evidence_refs[0]
    assert (ref.kind, ref.ref_id, ref.memory_id, ref.stance) == (
        VerdictEvidenceKind.MEMORY,
        "fallback-citation",
        None,
        EvidenceStance.OPPOSES,
    )
    assert _stored_evidence(connection, result.verdict.id) == (
        (VerdictEvidenceKind.MEMORY, "fallback-citation", EvidenceStance.OPPOSES),
    )
