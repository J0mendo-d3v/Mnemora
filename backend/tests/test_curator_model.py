"""Acceptance tests for the optional curator model port and proposal drafting (T19a, S15)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mnemora.config.tiering import Tier2AutoApplyConfig
from mnemora.curator.model import (
    MAX_CURATOR_MODEL_CANDIDATES,
    MAX_CURATOR_MODEL_CONTENT_CHARS,
    CuratorModelMemory,
    CuratorModelProfile,
    CuratorModelRelation,
    CuratorModelRequest,
    CuratorModelResponse,
    CuratorModelSecretBlockedError,
    CuratorModelUnavailableError,
    CuratorModelValidationError,
    ensure_curator_request_safe,
)
from mnemora.curator.model_consent import CuratorModelConsentStore
from mnemora.curator.model_draft import (
    CURATOR_MODEL_ACTOR,
    FALLBACK_CONSENT_REQUIRED,
    FALLBACK_INVALID_RESPONSE,
    FALLBACK_MODEL_FAILED,
    FALLBACK_MODEL_OFF,
    FALLBACK_NO_CANDIDATES,
    FALLBACK_REQUEST_TOO_LARGE,
    FALLBACK_SECRET_BLOCKED,
    CuratorModelDrafter,
)
from mnemora.curator.model_fake import FAKE_CURATOR_MODEL_PROFILE, FakeCuratorModel
from mnemora.curator.relations import RELATION_DETECTOR_ACTOR
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import MemoryItem, MemoryVersion
from mnemora.memory.enums import (
    Confidence,
    IngestionChannel,
    MemoryKind,
    MemoryState,
    MemoryType,
)
from mnemora.memory.errors import MemoryNotFoundError
from mnemora.memory.normalization import content_hash
from mnemora.proposals.enums import ProposalOrigin, ProposalStatus, ProposalTier
from mnemora.proposals.errors import ProposalValidationError
from mnemora.proposals.models import MergeOperation, SupersedeOperation

NOW = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
TENANT = "default"
PROJECT = "proj-1"
SECRET_CONTENT = "config DB_PASSWORD=hunter2hunter2"


class MutableClock:
    def __init__(self, current: datetime = NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "curator-model.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def clock() -> MutableClock:
    return MutableClock(NOW)


@pytest.fixture
def curator(connection: sqlite3.Connection, clock: MutableClock) -> CuratorService:
    return CuratorService(SqliteMemoryUnitOfWork(connection), clock=clock)


@pytest.fixture
def consent(tmp_path: Path) -> CuratorModelConsentStore:
    return CuratorModelConsentStore(tmp_path / "curator-model-consent.json")


def _observation(
    content: str,
    *,
    key: str,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    topic_key: str | None = None,
    excerpt: str | None = None,
) -> Observation:
    return Observation(
        tenant_id=tenant_id,
        project_id=project_id,
        memory_type=MemoryType.PROJECT_MEMORY,
        content=content,
        actor="developer",
        session_id="session-1",
        harness="pi",
        timestamp=NOW,
        event_type="observation",
        confidence=Confidence.HIGH,
        source_type="session",
        artifact_ref=f"artifact-{key}",
        evidence_refs=(f"artifact-{key}",),
        evidence_type="artifact",
        excerpt=excerpt,
        idempotency_key=key,
        kind=MemoryKind.FACT,
        topic_key=topic_key,
    )


def _ingest(curator: CuratorService, content: str, *, key: str, **kwargs: object) -> str:
    observation = _observation(content, key=key, **kwargs)  # type: ignore[arg-type]
    return (
        IngestionGateway(curator)
        .ingest(observation, channel=IngestionChannel.AGENT_ADAPTER)
        .memory_id
    )


def _insert_legacy(
    connection: sqlite3.Connection,
    content: str,
    *,
    key: str,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    topic_key: str | None = None,
) -> str:
    capability = issue_memory_write_capability()
    with SqliteMemoryUnitOfWork(connection).transaction(capability) as repos:
        item = MemoryItem(
            tenant_id=tenant_id,
            project_id=project_id,
            memory_type=MemoryType.PROJECT_MEMORY,
            state=MemoryState.CANDIDATE,
            confidence=Confidence.HIGH,
            content_hash=content_hash(content),
            created_at=NOW,
            updated_at=NOW,
            topic_key=topic_key,
        )
        repos.items.add(item)
        version = MemoryVersion(
            tenant_id=tenant_id,
            project_id=project_id,
            memory_id=item.id,
            version_number=1,
            content=content,
            content_hash=item.content_hash,
            actor="developer",
            created_at=NOW,
        )
        repos.versions.add(version)
        repos.items.update(item.model_copy(update={"current_version_id": version.id}))
        return item.id


def _counts(connection: sqlite3.Connection) -> dict[str, int]:
    tables = (
        "memory_items",
        "memory_versions",
        "memory_sources",
        "memory_evidence",
        "memory_events",
        "memory_proposals",
        "memory_proposal_decisions",
        "memory_proposal_inverses",
        "audit_events",
    )
    return {
        table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        for table in tables
    }


def _states(connection: sqlite3.Connection) -> dict[str, tuple[str, str | None, str | None]]:
    rows = connection.execute(
        "SELECT id, state, valid_to, superseded_by FROM memory_items ORDER BY id"
    ).fetchall()
    return {
        str(row["id"]): (
            str(row["state"]),
            None if row["valid_to"] is None else str(row["valid_to"]),
            None if row["superseded_by"] is None else str(row["superseded_by"]),
        )
        for row in rows
    }


def _confirm_fake(consent: CuratorModelConsentStore) -> None:
    consent.confirm(
        provider=FAKE_CURATOR_MODEL_PROFILE.provider_id,
        model=FAKE_CURATOR_MODEL_PROFILE.model_id,
    )


def _relation_response(
    memory_id: str,
    relation: str,
    *,
    reason: str = "model reason",
    kind: MemoryKind | None = None,
    topic_key: str | None = None,
) -> CuratorModelResponse:
    return CuratorModelResponse(
        relations=(CuratorModelRelation(memory_id=memory_id, relation=relation, reason=reason),),
        kind=kind,
        topic_key=topic_key,
    )


# --- profile -----------------------------------------------------------------


def test_profile_pins_model_parameters_and_prompt_version() -> None:
    base = CuratorModelProfile(
        provider_id="https://api.example.com",
        model_id="curator-small",
        prompt_version="curator-prompt-v1",
        temperature=0.0,
        max_tokens=512,
    )
    same = CuratorModelProfile(
        provider_id="https://api.example.com",
        model_id="curator-small",
        prompt_version="curator-prompt-v1",
        temperature=0.0,
        max_tokens=512,
    )
    assert base.profile_id == same.profile_id
    assert len(base.profile_id) == 64

    variants = [
        CuratorModelProfile("https://other.example.com", "curator-small"),
        CuratorModelProfile("https://api.example.com", "curator-large"),
        CuratorModelProfile(
            "https://api.example.com", "curator-small", prompt_version="curator-prompt-v2"
        ),
        CuratorModelProfile("https://api.example.com", "curator-small", temperature=0.7),
        CuratorModelProfile("https://api.example.com", "curator-small", max_tokens=1024),
        CuratorModelProfile("https://api.example.com", "curator-small", reasoning_effort="high"),
    ]
    ids = {base.profile_id, *(variant.profile_id for variant in variants)}
    assert len(ids) == len(variants) + 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"provider_id": "", "model_id": "m"},
        {"provider_id": "p", "model_id": " "},
        {"provider_id": "p", "model_id": "m", "prompt_version": ""},
        {"provider_id": "p", "model_id": "m", "temperature": -0.1},
        {"provider_id": "p", "model_id": "m", "temperature": 2.5},
        {"provider_id": "p", "model_id": "m", "max_tokens": 0},
        {"provider_id": "p", "model_id": "m", "reasoning_effort": ""},
    ],
)
def test_profile_rejects_invalid_fields(kwargs: dict[str, object]) -> None:
    with pytest.raises(CuratorModelValidationError):
        CuratorModelProfile(**kwargs)  # type: ignore[arg-type]


# --- off / fallback ----------------------------------------------------------


def test_model_off_runs_deterministic_rules_and_writes_only_deterministic_proposals(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    first = _ingest(curator, "PostgreSQL 16 con pgvector", key="dup-1")
    _ingest(curator, "PostgreSQL 16 con pgvector,", key="dup-2")
    drafter = CuratorModelDrafter(curator, model=None, consent=consent)
    before = _counts(connection)

    result = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=first)

    assert result.used_model is False
    assert result.fallback_reason == FALLBACK_MODEL_OFF
    assert result.profile_id is None
    assert result.confirmation_required is None
    assert len(result.proposals) == 1
    proposal = result.proposals[0]
    assert proposal.origin is ProposalOrigin.REFLECT
    assert proposal.status is ProposalStatus.PENDING
    after = _counts(connection)
    assert after["memory_proposals"] == before["memory_proposals"] + 1
    assert after["audit_events"] == before["audit_events"] + 1
    audit = connection.execute("SELECT actor, payload FROM audit_events").fetchone()
    assert audit is not None
    assert audit["actor"] == RELATION_DETECTOR_ACTOR
    assert "model_profile" not in json.loads(str(audit["payload"]))


# --- drafting ----------------------------------------------------------------


def test_fake_model_drafts_pending_proposals_marked_with_profile_and_never_applies(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    candidate = _ingest(
        curator, "La base de datos es PostgreSQL", key="db-1", topic_key="db-engine"
    )
    subject = _ingest(curator, "La base de datos es MySQL", key="db-2", topic_key="db-engine")
    _confirm_fake(consent)
    model = FakeCuratorModel(
        response=_relation_response(
            candidate,
            "replaces",
            reason="la base migro de PostgreSQL a MySQL",
            kind=MemoryKind.DECISION,
            topic_key="db-engine",
        )
    )
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)
    before_states = _states(connection)
    before = _counts(connection)

    result = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=subject)

    assert result.used_model is True
    assert result.fallback_reason is None
    assert result.profile_id == FAKE_CURATOR_MODEL_PROFILE.profile_id
    assert len(model.requests) == 1
    assert len(result.proposals) == 1
    proposal = result.proposals[0]
    assert proposal.origin is ProposalOrigin.REFLECT
    assert proposal.status is ProposalStatus.PENDING
    assert proposal.tier is ProposalTier.TIER_3
    assert proposal.decided_at is None and proposal.decided_by is None
    assert FAKE_CURATOR_MODEL_PROFILE.profile_id in proposal.summary
    assert candidate in proposal.summary and subject in proposal.summary
    operation = proposal.operations[0]
    assert isinstance(operation, SupersedeOperation)
    assert operation.memory_id == candidate
    assert operation.replacement_memory_id == subject
    assert operation.replacement_version_id is not None
    assert operation.content == "La base de datos es MySQL"
    assert operation.kind is MemoryKind.DECISION
    assert operation.topic_key == "db-engine"
    assert operation.reason == "la base migro de PostgreSQL a MySQL"
    assert set(proposal.base_versions) == {candidate, subject}

    after = _counts(connection)
    assert after["memory_proposals"] == before["memory_proposals"] + 1
    assert after["memory_proposal_decisions"] == before["memory_proposal_decisions"]
    assert after["memory_proposal_inverses"] == before["memory_proposal_inverses"]
    assert _states(connection) == before_states
    audit = connection.execute(
        "SELECT actor, payload FROM audit_events ORDER BY created_at, rowid"
    ).fetchone()
    assert audit is not None
    assert audit["actor"] == CURATOR_MODEL_ACTOR
    payload = json.loads(str(audit["payload"]))
    assert payload["model_profile"] == FAKE_CURATOR_MODEL_PROFILE.profile_id
    assert payload["origin"] == "reflect"


def test_same_relation_drafts_a_merge_proposal_and_never_applies_even_with_tier2_enabled(
    connection: sqlite3.Connection, clock: MutableClock, consent: CuratorModelConsentStore
) -> None:
    curator = CuratorService(
        SqliteMemoryUnitOfWork(connection),
        tier2_config=Tier2AutoApplyConfig.from_pairs([(TENANT, PROJECT)]),
        clock=clock,
    )
    subject = _ingest(curator, "PostgreSQL 16 con pgvector", key="dup-1")
    candidate = _ingest(curator, "PostgreSQL 16 con pgvector,", key="dup-2")
    _confirm_fake(consent)
    model = FakeCuratorModel(response=_relation_response(candidate, "same", reason="same fact"))
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)
    before_states = _states(connection)

    result = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=subject)

    assert len(result.proposals) == 1
    proposal = result.proposals[0]
    assert proposal.status is ProposalStatus.PENDING
    assert proposal.tier is ProposalTier.TIER_3
    operation = proposal.operations[0]
    assert isinstance(operation, MergeOperation)
    assert operation.memory_id == subject
    assert operation.sources[0].memory_id == candidate
    assert _states(connection) == before_states


def test_model_drafts_only_the_memory_under_review_and_its_bounded_candidates(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    subject = _ingest(
        curator,
        "PostgreSQL 16 con pgvector",
        key="dup-0",
        excerpt="excerpto de la evidencia",
    )
    for index in range(1, 7):
        _ingest(curator, f"PostgreSQL 16 con pgvector {index}", key=f"dup-{index}")
    _ingest(curator, "UNRELATED-MARKER el despliegue usa WAL", key="unrelated")
    _confirm_fake(consent)
    model = FakeCuratorModel()
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)

    drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=subject)

    assert len(model.requests) == 1
    request = model.requests[0]
    assert request.memory.memory_id == subject
    assert len(request.candidates) == MAX_CURATOR_MODEL_CANDIDATES
    assert subject not in {candidate.memory_id for candidate in request.candidates}
    assert request.excerpts == ("excerpto de la evidencia",)
    sent = json.dumps(request.prompt_payload(), ensure_ascii=False)
    sent_ids = {candidate.memory_id for candidate in request.candidates}
    assert all(memory_id in sent for memory_id in sent_ids)
    all_memory_ids = {
        str(row[0]) for row in connection.execute("SELECT id FROM memory_items").fetchall()
    }
    assert len(all_memory_ids) == 8
    excluded_ids = all_memory_ids - {subject} - sent_ids
    assert len(excluded_ids) == 2
    for excluded in excluded_ids:
        assert excluded not in sent


def test_long_memory_content_is_truncated_before_it_is_sent(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    candidate = _ingest(curator, "PostgreSQL 16 con pgvector", key="dup-1", topic_key="db-engine")
    subject = _ingest(
        curator,
        "La base de datos es MySQL " + "y un detalle adicional " * 200,
        key="dup-2",
        topic_key="db-engine",
    )
    _confirm_fake(consent)
    model = FakeCuratorModel()
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)

    drafter.draft_for_memory(
        tenant_id=TENANT,
        project_id=PROJECT,
        memory_id=subject,
        candidate_ids=(candidate,),
    )

    assert len(model.requests) == 1
    request = model.requests[0]
    assert len(request.memory.content) == MAX_CURATOR_MODEL_CONTENT_CHARS
    assert request.memory.content.endswith("...")


def test_model_drafts_nothing_when_every_relation_is_different(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    candidate = _ingest(
        curator, "La base de datos es PostgreSQL", key="db-1", topic_key="db-engine"
    )
    subject = _ingest(curator, "El despliegue usa WAL", key="db-2", topic_key="db-engine")
    _confirm_fake(consent)
    model = FakeCuratorModel(response=_relation_response(candidate, "different"))
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)
    before = _counts(connection)

    result = drafter.draft_for_memory(
        tenant_id=TENANT, project_id=PROJECT, memory_id=subject, candidate_ids=(candidate,)
    )

    assert result.used_model is True
    assert result.proposals == ()
    assert _counts(connection) == before


def test_drafting_skips_relation_pairs_that_already_have_a_proposal(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    candidate = _ingest(
        curator, "La base de datos es PostgreSQL", key="db-1", topic_key="db-engine"
    )
    subject = _ingest(curator, "La base de datos es MySQL", key="db-2", topic_key="db-engine")
    _confirm_fake(consent)
    model = FakeCuratorModel(response=_relation_response(candidate, "replaces"))
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)

    first = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=subject)
    second = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=subject)

    assert len(first.proposals) == 1
    assert second.used_model is False
    assert second.fallback_reason == FALLBACK_NO_CANDIDATES
    assert second.proposals == ()
    assert len(model.requests) == 1
    assert _counts(connection)["memory_proposals"] == 1


# --- safeguards --------------------------------------------------------------


def test_secret_filter_blocks_the_call_before_anything_leaves(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    _ingest(curator, "El despliegue usa WAL", key="other")
    secret_memory = _insert_legacy(connection, SECRET_CONTENT, key="secret")
    _confirm_fake(consent)
    model = FakeCuratorModel()
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)
    before = _counts(connection)

    result = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=secret_memory)

    assert result.used_model is False
    assert result.fallback_reason == FALLBACK_SECRET_BLOCKED
    assert model.requests == []
    assert result.proposals == ()
    assert _counts(connection) == before


def test_blocked_model_still_falls_back_to_deterministic_relations(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    _ingest(curator, "PostgreSQL 16 con pgvector", key="dup-1", topic_key="db-engine")
    secret_memory = _insert_legacy(connection, SECRET_CONTENT, key="secret", topic_key="db-engine")
    _confirm_fake(consent)
    model = FakeCuratorModel()
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)
    before = _counts(connection)

    result = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=secret_memory)

    assert result.used_model is False
    assert result.fallback_reason == FALLBACK_SECRET_BLOCKED
    assert model.requests == []
    assert len(result.proposals) == 1
    proposal = result.proposals[0]
    assert proposal.origin is ProposalOrigin.REFLECT
    assert (
        connection.execute("SELECT actor FROM audit_events ORDER BY created_at, rowid").fetchone()[
            0
        ]
        == RELATION_DETECTOR_ACTOR
    )
    after = _counts(connection)
    assert after["memory_proposals"] == before["memory_proposals"] + 1


def test_secret_filter_blocks_a_request_carrying_a_secret_in_any_text_field() -> None:
    request = CuratorModelRequest(
        memory=CuratorModelMemory(
            memory_id="m1",
            content="safe content",
            memory_type="PROJECT_MEMORY",
            kind="fact",
        ),
        candidates=(
            CuratorModelMemory(
                memory_id="m2",
                content=SECRET_CONTENT,
                memory_type="PROJECT_MEMORY",
                kind="fact",
            ),
        ),
        excerpts=("excerpto seguro",),
    )
    with pytest.raises(CuratorModelSecretBlockedError):
        ensure_curator_request_safe(request)


def test_consent_is_required_once_naming_provider_and_model_and_blocks_the_call(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    def related_pair(suffix: str) -> tuple[str, str]:
        candidate = _ingest(
            curator,
            f"La base de datos es PostgreSQL {suffix}",
            key=f"db-{suffix}-1",
            topic_key=f"db-engine-{suffix}",
        )
        subject = _ingest(
            curator,
            f"La base de datos es MySQL {suffix}",
            key=f"db-{suffix}-2",
            topic_key=f"db-engine-{suffix}",
        )
        return candidate, subject

    candidate, subject = related_pair("a")
    model = FakeCuratorModel(response=_relation_response(candidate, "replaces"))
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)

    blocked = drafter.draft_for_memory(
        tenant_id=TENANT,
        project_id=PROJECT,
        memory_id=subject,
        candidate_ids=(candidate,),
    )

    assert blocked.used_model is False
    assert blocked.fallback_reason == FALLBACK_CONSENT_REQUIRED
    assert blocked.confirmation_required is not None
    assert FAKE_CURATOR_MODEL_PROFILE.provider_id in blocked.confirmation_required
    assert FAKE_CURATOR_MODEL_PROFILE.model_id in blocked.confirmation_required
    assert model.requests == []
    assert blocked.proposals
    assert all(proposal.origin is ProposalOrigin.REFLECT for proposal in blocked.proposals)

    consent.confirm(
        provider=FAKE_CURATOR_MODEL_PROFILE.provider_id,
        model="another-model",
    )
    second_candidate, second_subject = related_pair("b")
    second_model = FakeCuratorModel(response=_relation_response(second_candidate, "replaces"))
    second_drafter = CuratorModelDrafter(curator, model=second_model, consent=consent)
    still_blocked = second_drafter.draft_for_memory(
        tenant_id=TENANT,
        project_id=PROJECT,
        memory_id=second_subject,
        candidate_ids=(second_candidate,),
    )
    assert still_blocked.used_model is False
    assert still_blocked.fallback_reason == FALLBACK_CONSENT_REQUIRED
    assert second_model.requests == []

    _confirm_fake(consent)
    third_candidate, third_subject = related_pair("c")
    third_model = FakeCuratorModel(response=_relation_response(third_candidate, "replaces"))
    third_drafter = CuratorModelDrafter(curator, model=third_model, consent=consent)
    allowed = third_drafter.draft_for_memory(
        tenant_id=TENANT,
        project_id=PROJECT,
        memory_id=third_subject,
        candidate_ids=(third_candidate,),
    )
    assert allowed.used_model is True
    assert len(third_model.requests) == 1
    assert len(allowed.proposals) == 1
    assert allowed.proposals[0].origin is ProposalOrigin.REFLECT
    assert allowed.proposals[0].status is ProposalStatus.PENDING


def test_consent_store_persists_confirmations_and_ignores_corrupt_files(tmp_path: Path) -> None:
    path = tmp_path / "consent.json"
    store = CuratorModelConsentStore(path)
    assert store.is_confirmed(provider="https://api.example.com", model="m") is False
    store.confirm(provider="https://api.example.com", model="m")
    assert CuratorModelConsentStore(path).is_confirmed(
        provider="https://api.example.com", model="m"
    )
    assert not CuratorModelConsentStore(path).is_confirmed(
        provider="https://api.example.com", model="other"
    )
    path.write_text("{not json", encoding="utf-8")
    assert (
        CuratorModelConsentStore(path).is_confirmed(provider="https://api.example.com", model="m")
        is False
    )


def test_invalid_model_response_is_discarded_and_falls_back(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    candidate = _ingest(curator, "La base de datos es PostgreSQL", key="db-1")
    subject = _ingest(curator, "La base de datos es MySQL", key="db-2")
    _confirm_fake(consent)
    model = FakeCuratorModel(response=_relation_response("unknown-memory-id", "same"))
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)

    result = drafter.draft_for_memory(
        tenant_id=TENANT,
        project_id=PROJECT,
        memory_id=subject,
        candidate_ids=(candidate,),
    )

    assert result.used_model is False
    assert result.fallback_reason == FALLBACK_INVALID_RESPONSE
    assert len(result.proposals) == 1
    assert result.proposals[0].origin is ProposalOrigin.REFLECT
    assert (
        connection.execute("SELECT actor FROM audit_events ORDER BY created_at, rowid").fetchone()[
            0
        ]
        == RELATION_DETECTOR_ACTOR
    )
    assert len(model.requests) == 1


def test_model_response_rejects_secret_like_free_text() -> None:
    with pytest.raises(ValueError):
        CuratorModelRelation(memory_id="m1", relation="same", reason=SECRET_CONTENT)
    with pytest.raises(ValueError):
        CuratorModelResponse(topic_key="password=hunter2hunter2")


def test_model_failure_falls_back_without_retry(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    first = _ingest(curator, "PostgreSQL 16 con pgvector", key="dup-1")
    _ingest(curator, "PostgreSQL 16 con pgvector,", key="dup-2")
    _confirm_fake(consent)
    model = FakeCuratorModel(error=CuratorModelUnavailableError("timed out"))
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)

    result = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=first)

    assert result.used_model is False
    assert result.fallback_reason == FALLBACK_MODEL_FAILED
    assert len(model.requests) == 1
    assert len(result.proposals) == 1


# --- isolation and rejected input -------------------------------------------


def test_rejected_input_changes_nothing_and_never_crosses_tenant_scope(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    foreign = _ingest(
        curator,
        "La base de datos es PostgreSQL",
        key="db-foreign",
        tenant_id="other-tenant",
        project_id="proj-2",
    )
    _confirm_fake(consent)
    model = FakeCuratorModel()
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)
    before = _counts(connection)

    with pytest.raises(MemoryNotFoundError):
        drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=foreign)
    with pytest.raises(MemoryNotFoundError):
        drafter.draft_for_memory(
            tenant_id=TENANT, project_id=PROJECT, memory_id=foreign, candidate_ids=(foreign,)
        )
    with pytest.raises(ProposalValidationError):
        drafter.draft_for_memory(tenant_id=" ", project_id=PROJECT, memory_id=foreign)

    assert model.requests == []
    assert _counts(connection) == before


def test_foreign_candidate_is_rejected_and_changes_nothing(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    subject = _ingest(curator, "La base de datos es MySQL", key="db-2", topic_key="db-engine")
    foreign = _ingest(
        curator,
        "La base de datos es PostgreSQL",
        key="db-foreign",
        tenant_id="other-tenant",
        project_id="proj-2",
    )
    _confirm_fake(consent)
    model = FakeCuratorModel()
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)
    before = _counts(connection)

    with pytest.raises(MemoryNotFoundError):
        drafter.draft_for_memory(
            tenant_id=TENANT,
            project_id=PROJECT,
            memory_id=subject,
            candidate_ids=(foreign,),
        )

    assert model.requests == []
    assert _counts(connection) == before


def test_oversized_outbound_request_falls_back_before_sending(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    def heavy(index: int) -> str:
        # Every quote doubles its serialized size; six same-topic maximum-length
        # texts then exceed the bounded outbound request size before anything is sent.
        return '"' * 1990 + f"{index:010d}"

    subject = _ingest(curator, heavy(0), key="q-0", topic_key="heavy")
    candidates = tuple(
        _ingest(curator, heavy(index), key=f"q-{index}", topic_key="heavy") for index in range(1, 6)
    )
    _confirm_fake(consent)
    model = FakeCuratorModel()
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)
    before = _counts(connection)

    result = drafter.draft_for_memory(
        tenant_id=TENANT,
        project_id=PROJECT,
        memory_id=subject,
        candidate_ids=candidates,
    )

    assert result.used_model is False
    assert result.fallback_reason == FALLBACK_REQUEST_TOO_LARGE
    assert model.requests == []
    assert len(result.proposals) == len(candidates)
    assert all(proposal.origin is ProposalOrigin.REFLECT for proposal in result.proposals)
    actors = {
        str(row[0]) for row in connection.execute("SELECT actor FROM audit_events").fetchall()
    }
    assert actors == {RELATION_DETECTOR_ACTOR}
    assert _counts(connection)["memory_proposals"] == before["memory_proposals"] + len(candidates)


def test_deleted_memory_text_is_never_sent_to_the_model(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    from memory_api_support import delete_with_consent

    candidate = _ingest(curator, "La base de datos es PostgreSQL", key="db-1")
    subject = _ingest(curator, "La base de datos es MySQL", key="db-2")
    delete_with_consent(curator, candidate)
    _confirm_fake(consent)
    model = FakeCuratorModel()
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)
    before = _counts(connection)

    result = drafter.draft_for_memory(
        tenant_id=TENANT,
        project_id=PROJECT,
        memory_id=subject,
        candidate_ids=(candidate,),
    )

    assert result.used_model is False
    assert result.fallback_reason == FALLBACK_NO_CANDIDATES
    assert model.requests == []
    assert _counts(connection)["memory_proposals"] == before["memory_proposals"]
    with pytest.raises(MemoryNotFoundError):
        drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=candidate)
    assert _counts(connection)["memory_proposals"] == before["memory_proposals"]


def test_candidates_never_cross_project_or_tenant_scope(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    subject = _ingest(curator, "La base de datos es MySQL", key="db-2", topic_key="db-engine")
    _ingest(
        curator,
        "La base de datos es PostgreSQL",
        key="db-other-project",
        project_id="proj-2",
        topic_key="db-engine",
    )
    _ingest(
        curator,
        "La base de datos es PostgreSQL",
        key="db-other-tenant",
        tenant_id="other-tenant",
        topic_key="db-engine",
    )
    _confirm_fake(consent)
    model = FakeCuratorModel()
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)

    result = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=subject)

    assert result.used_model is False
    assert result.fallback_reason == FALLBACK_NO_CANDIDATES
    assert model.requests == []
    assert result.proposals == ()


def test_model_off_still_rejects_an_unknown_memory(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    _ingest(curator, "PostgreSQL 16 con pgvector", key="dup-1")
    drafter = CuratorModelDrafter(curator, model=None, consent=consent)
    before = _counts(connection)

    with pytest.raises(MemoryNotFoundError):
        drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id="missing")

    assert _counts(connection) == before
