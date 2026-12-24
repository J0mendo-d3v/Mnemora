"""Hardening tests for the curator model backend path (T21a, S15)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import structlog.testing

from mnemora.config.curator_model import CuratorModelSettings
from mnemora.curator.model import (
    CuratorModelError,
    CuratorModelProfile,
    CuratorModelRelation,
    CuratorModelRequest,
    CuratorModelResponse,
    CuratorModelUnavailableError,
    CuratorModelValidationError,
)
from mnemora.curator.model_consent import CuratorModelConsentStore
from mnemora.curator.model_draft import (
    CURATOR_MODEL_ACTOR,
    FALLBACK_INVALID_RESPONSE,
    FALLBACK_MODEL_FAILED,
    FALLBACK_MODEL_OFF,
    FALLBACK_NO_CANDIDATES,
    FALLBACK_REQUEST_TOO_LARGE,
    CuratorModelDrafter,
)
from mnemora.curator.model_fake import FAKE_CURATOR_MODEL_PROFILE, FakeCuratorModel
from mnemora.curator.model_http import OpenAiCompatibleCuratorModel
from mnemora.curator.relations import RELATION_DETECTOR_ACTOR
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import MemoryItem, MemoryVersion
from mnemora.memory.enums import Confidence, IngestionChannel, MemoryKind, MemoryState, MemoryType
from mnemora.memory.normalization import content_hash
from mnemora.proposals.errors import ProposalConflictError

NOW = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
TENANT = "default"
PROJECT = "proj-1"
SECRET = "config DB_PASSWORD=hunter2hunter2"
RESPONSE_CAP_BYTES = 65536
_CONSENT = SimpleNamespace(is_confirmed=lambda **kw: True)


class MutableClock:
    def __init__(self, current: datetime = NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "curator-model-hardening.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def curator(connection: sqlite3.Connection) -> CuratorService:
    return CuratorService(SqliteMemoryUnitOfWork(connection), clock=MutableClock(NOW))


@pytest.fixture
def consent(tmp_path: Path) -> CuratorModelConsentStore:
    return CuratorModelConsentStore(tmp_path / "curator-model-consent.json")


def _observation(
    content: str,
    *,
    key: str,
    topic_key: str | None = None,
) -> Observation:
    return Observation(
        tenant_id=TENANT,
        project_id=PROJECT,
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
        idempotency_key=key,
        kind=MemoryKind.FACT,
        topic_key=topic_key,
    )


def _ingest(
    curator: CuratorService, content: str, *, key: str, topic_key: str | None = None
) -> str:
    return (
        IngestionGateway(curator)
        .ingest(
            _observation(content, key=key, topic_key=topic_key),
            channel=IngestionChannel.AGENT_ADAPTER,
        )
        .memory_id
    )


def _insert_legacy(connection: sqlite3.Connection, content: str, *, key: str) -> str:
    capability = issue_memory_write_capability()
    with SqliteMemoryUnitOfWork(connection).transaction(capability) as repos:
        item = MemoryItem(
            tenant_id=TENANT,
            project_id=PROJECT,
            memory_type=MemoryType.PROJECT_MEMORY,
            state=MemoryState.CANDIDATE,
            confidence=Confidence.HIGH,
            content_hash=content_hash(content),
            created_at=NOW,
            updated_at=NOW,
        )
        repos.items.add(item)
        version = MemoryVersion(
            tenant_id=TENANT,
            project_id=PROJECT,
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


def _confirm_fake(consent: CuratorModelConsentStore) -> None:
    consent.confirm(
        provider=FAKE_CURATOR_MODEL_PROFILE.provider_id,
        model=FAKE_CURATOR_MODEL_PROFILE.model_id,
    )


def _proposal_count(connection: sqlite3.Connection) -> int:
    return int(connection.execute("SELECT COUNT(*) FROM memory_proposals").fetchone()[0])


def _relation_response(
    memory_id: str, relation: str, *, reason: str = "model reason"
) -> CuratorModelResponse:
    return CuratorModelResponse(
        relations=(CuratorModelRelation(memory_id=memory_id, relation=relation, reason=reason),)
    )


@dataclass
class FakeHttp:
    handler: Callable[[httpx.Request], httpx.Response]
    requests: list[httpx.Request] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)


class CountingStream(httpx.SyncByteStream):
    """Stream that records how many chunks the transport actually consumed."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.yielded = 0

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self._chunks:
            self.yielded += 1
            yield chunk


def _request() -> CuratorModelRequest:
    from mnemora.curator.model import CuratorModelMemory

    return CuratorModelRequest(
        memory=CuratorModelMemory(
            memory_id="m1",
            content="La base de datos es PostgreSQL",
            memory_type="PROJECT_MEMORY",
            kind="fact",
            topic_key="db-engine",
        ),
        candidates=(
            CuratorModelMemory(
                memory_id="m2",
                content="La base de datos es MySQL",
                memory_type="PROJECT_MEMORY",
                kind="fact",
                topic_key="db-engine",
            ),
        ),
    )


def _http_model(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    endpoint: str = "https://curator.example.com/v1/chat/completions",
    timeout_seconds: float = 30.0,
    clock: Callable[[], float] | None = None,
) -> tuple[OpenAiCompatibleCuratorModel, FakeHttp]:
    fake = FakeHttp(handler=handler)
    transport = httpx.MockTransport(fake)
    kwargs: dict[str, object] = {}
    if clock is not None:
        kwargs["clock"] = clock
    model = OpenAiCompatibleCuratorModel(
        endpoint=endpoint,
        model_id="curator-small",
        consent=_CONSENT,  # type: ignore[arg-type]
        timeout_seconds=timeout_seconds,
        client_factory=lambda: httpx.Client(transport=transport),
        **kwargs,  # type: ignore[arg-type]
    )
    return model, fake


# --- HTTPS-only non-loopback endpoints --------------------------------------


def test_non_loopback_endpoint_requires_https() -> None:
    with pytest.raises(ValueError):
        CuratorModelSettings(
            endpoint="http://curator.example.com/v1/chat/completions",
            model="curator-small",
        )
    assert CuratorModelSettings(
        endpoint="https://curator.example.com/v1/chat/completions",
        model="curator-small",
    ).configured
    for endpoint in (
        "http://127.0.0.1:11434/v1/chat/completions",
        "http://localhost:11434/v1/chat/completions",
        "http://[::1]:11434/v1/chat/completions",
    ):
        assert CuratorModelSettings(endpoint=endpoint, model="local").configured


def test_environment_settings_reject_non_https_remote_endpoint(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from mnemora.config.settings import Settings

    monkeypatch.setenv(
        "MNEMORA_CURATOR_MODEL_ENDPOINT", "http://curator.example.com/v1/chat/completions"
    )
    monkeypatch.setenv("MNEMORA_CURATOR_MODEL", "curator-small")
    settings = Settings(database_path=tmp_path / "hardening.db")
    with pytest.raises(ValueError):
        _ = settings.curator_model_settings


def test_http_transport_rejects_non_https_remote_endpoint() -> None:
    with pytest.raises(ValueError):
        OpenAiCompatibleCuratorModel(
            endpoint="http://curator.example.com/v1/chat/completions",
            model_id="curator-small",
            consent=_CONSENT,  # type: ignore[arg-type]
        )


# --- response size cap and total deadline -----------------------------------


def test_response_body_is_capped_while_streaming() -> None:
    content = json.dumps({"relations": []})
    raw = json.dumps({"choices": [{"message": {"role": "assistant", "content": content}}]})
    padded = raw + " " * (RESPONSE_CAP_BYTES * 2)
    chunks = [padded[index : index + 8192].encode() for index in range(0, len(padded), 8192)]
    stream = CountingStream(chunks)
    model, fake = _http_model(lambda request: httpx.Response(200, stream=stream))

    with pytest.raises(CuratorModelValidationError):
        model.draft(_request())

    assert len(fake.requests) == 1
    assert stream.yielded < len(chunks)


def test_draft_call_has_a_total_deadline_across_chunks() -> None:
    content = json.dumps({"relations": []})
    raw = json.dumps({"choices": [{"message": {"role": "assistant", "content": content}}]})
    chunks = [raw[:10].encode(), raw[10:20].encode(), raw[20:].encode()]
    ticks = iter([0.0, 4.0, 5.5, 5.5, 5.5, 5.5])
    model, fake = _http_model(
        lambda request: httpx.Response(200, stream=CountingStream(chunks)),
        timeout_seconds=5.0,
        clock=lambda: next(ticks, 100.0),
    )

    with pytest.raises(CuratorModelUnavailableError):
        model.draft(_request())

    assert len(fake.requests) == 1


# --- explicit candidate_ids scoping, dedupe and idempotence -----------------


def test_explicit_candidate_ids_are_trigger_scoped_deduplicated_and_idempotent(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    related = _ingest(curator, "La base de datos es PostgreSQL", key="rel-1", topic_key="db-engine")
    subject = _ingest(curator, "La base de datos es MySQL", key="rel-2", topic_key="db-engine")
    unrelated = _ingest(curator, "El despliegue usa WAL", key="unrel")
    _confirm_fake(consent)
    model = FakeCuratorModel(response=_relation_response(related, "replaces"))
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)

    result = drafter.draft_for_memory(
        tenant_id=TENANT,
        project_id=PROJECT,
        memory_id=subject,
        candidate_ids=(related, unrelated, related),
    )

    assert result.used_model is True
    assert len(model.requests) == 1
    assert model.requests[0].candidate_ids == (related,)
    assert len(result.proposals) == 1

    before = _proposal_count(connection)
    second = drafter.draft_for_memory(
        tenant_id=TENANT,
        project_id=PROJECT,
        memory_id=subject,
        candidate_ids=(related, unrelated, related),
    )

    assert second.used_model is False
    assert second.fallback_reason == FALLBACK_NO_CANDIDATES
    assert second.proposals == ()
    assert _proposal_count(connection) == before
    assert len(model.requests) == 1


# --- all-or-nothing storage -------------------------------------------------


class DeletingModel(FakeCuratorModel):
    """Deletes one sent candidate during the model call to force a store failure."""

    def __init__(
        self,
        curator: CuratorService,
        victim_id: str,
        response: CuratorModelResponse,
    ) -> None:
        super().__init__(response=response)
        self._curator = curator
        self._victim_id = victim_id

    def draft(self, request: CuratorModelRequest) -> CuratorModelResponse:
        self.requests.append(request)
        from memory_api_support import delete_with_consent

        delete_with_consent(self._curator, self._victim_id)
        return self._response


def test_model_drafts_are_stored_all_or_nothing_in_one_transaction(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    first = _ingest(curator, "La base de datos es PostgreSQL", key="a-1", topic_key="db-engine")
    second = _ingest(curator, "La base de datos es Oracle", key="a-2", topic_key="db-engine")
    subject = _ingest(curator, "La base de datos es MySQL", key="a-3", topic_key="db-engine")
    _confirm_fake(consent)
    response = CuratorModelResponse(
        relations=(
            CuratorModelRelation(memory_id=first, relation="same", reason="first"),
            CuratorModelRelation(memory_id=second, relation="same", reason="second"),
        )
    )
    model = DeletingModel(curator, second, response)
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)
    before = _proposal_count(connection)

    with pytest.raises(ProposalConflictError):
        drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=subject)

    assert _proposal_count(connection) == before
    assert len(model.requests) == 1


# --- request build reasons --------------------------------------------------


def test_request_build_error_reports_true_reason_not_too_large(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    blank = _insert_legacy(connection, "   ", key="blank")
    model = FakeCuratorModel()
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)
    before = _proposal_count(connection)

    result = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=blank)

    assert result.used_model is False
    assert result.fallback_reason == "request_invalid"
    assert result.fallback_reason != FALLBACK_REQUEST_TOO_LARGE
    assert result.failure_detail is not None
    assert "content" in result.failure_detail
    assert model.requests == []
    assert _proposal_count(connection) == before


# --- model failure detail ---------------------------------------------------


def test_model_failure_detail_is_sanitized_logged_and_returned_as_reason(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    _ingest(curator, "PostgreSQL 16 con pgvector", key="f-1")
    subject = _ingest(curator, "PostgreSQL 16 con pgvector,", key="f-2")
    _confirm_fake(consent)
    model = FakeCuratorModel(error=CuratorModelUnavailableError(f"provider error {SECRET}"))
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)

    with structlog.testing.capture_logs() as logs:
        result = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=subject)

    assert result.used_model is False
    assert result.fallback_reason == FALLBACK_MODEL_FAILED
    assert result.failure_detail is not None
    assert "provider error" in result.failure_detail
    assert SECRET not in result.failure_detail
    assert "[REDACTED]" in result.failure_detail
    assert logs
    serialized = json.dumps(logs, default=str)
    assert "provider error" in serialized
    assert SECRET not in serialized
    assert "[REDACTED]" in serialized
    assert len(model.requests) == 1


# --- fallback stays scoped to the memory under review -----------------------


def test_fallback_does_not_scan_the_whole_project_for_a_single_memory_draft(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    _ingest(curator, "PostgreSQL 16 con pgvector", key="pair-a")
    _ingest(curator, "PostgreSQL 16 con pgvector,", key="pair-b")
    subject = _ingest(curator, "UNRELATED-MARKER el despliegue usa WAL", key="solo")
    before = _proposal_count(connection)
    drafter = CuratorModelDrafter(curator, model=None, consent=consent)

    result = drafter.draft_for_memory(tenant_id=TENANT, project_id=PROJECT, memory_id=subject)

    assert result.used_model is False
    assert result.fallback_reason == FALLBACK_MODEL_OFF
    assert result.proposals == ()
    assert _proposal_count(connection) == before


# --- relation targets validated against candidates actually sent ------------


def test_model_relation_targets_are_validated_against_candidates_sent(
    connection: sqlite3.Connection, curator: CuratorService, consent: CuratorModelConsentStore
) -> None:
    candidate = _ingest(curator, "PostgreSQL 16 con pgvector", key="v-1")
    subject = _ingest(curator, "PostgreSQL 16 con pgvector,", key="v-2")
    _confirm_fake(consent)
    duplicated = CuratorModelResponse(
        relations=(
            CuratorModelRelation(memory_id=candidate, relation="same", reason="a"),
            CuratorModelRelation(memory_id=candidate, relation="replaces", reason="b"),
        )
    )
    model = FakeCuratorModel(response=duplicated)
    drafter = CuratorModelDrafter(curator, model=model, consent=consent)

    result = drafter.draft_for_memory(
        tenant_id=TENANT,
        project_id=PROJECT,
        memory_id=subject,
        candidate_ids=(candidate,),
    )

    assert result.used_model is False
    assert result.fallback_reason == FALLBACK_INVALID_RESPONSE
    actors = [
        str(row[0])
        for row in connection.execute("SELECT actor FROM audit_events ORDER BY created_at, rowid")
    ]
    assert CURATOR_MODEL_ACTOR not in actors
    assert RELATION_DETECTOR_ACTOR in actors
    assert len(model.requests) == 1


def test_http_transport_discards_an_error_when_clock_exceeds_deadline_before_reading() -> None:
    ticks = iter([0.0, 5.0])
    model, fake = _http_model(
        lambda request: httpx.Response(
            200,
            stream=CountingStream([b'{"choices":[{"message":{"content":"{}"}}]}']),
        ),
        timeout_seconds=5.0,
        clock=lambda: next(ticks, 100.0),
    )
    with pytest.raises(CuratorModelUnavailableError):
        model.draft(_request())
    assert len(fake.requests) == 1


def test_error_class_hierarchy_is_unchanged() -> None:
    assert issubclass(CuratorModelUnavailableError, CuratorModelError)
    assert issubclass(CuratorModelValidationError, CuratorModelError)
    assert CuratorModelProfile(provider_id="p", model_id="m").profile_id
