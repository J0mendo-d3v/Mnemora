"""Behavior tests for memory kinds, validity, supersede, as-of and history (S3, S4, S12)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection as app_connection
from memory_api_support import curator, delete_with_consent, payload
from mnemora.api import create_app
from mnemora.config.pip import ProjectProfile
from mnemora.config.settings import Settings
from mnemora.context_engine import (
    ChannelSelection,
    ContextEngineService,
    ContextItemKind,
    ContextRequest,
)
from mnemora.curator.service import CuratorService, SupersedeResult
from mnemora.embeddings.fake import FakeEmbeddingProvider
from mnemora.embeddings.indexing import EmbeddingIndexService
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.context_channels import build_context_engine
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_repository import SqliteMemoryItemRepository
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import MemoryItem
from mnemora.memory.enums import Confidence, MemoryKind, MemoryState, MemoryType
from mnemora.memory.errors import (
    DuplicateMemoryError,
    InvalidMemoryTransitionError,
    MemoryIdempotencyConflictError,
    MemoryValidationError,
    SecretContentError,
)
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash
from mnemora.retrieval.models import SearchQuery
from mnemora.retrieval.service import RetrievalService

T0 = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
T1 = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)
T2 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
NOW = T0
TABLES = (
    "memory_items",
    "memory_versions",
    "memory_sources",
    "memory_evidence",
    "memory_events",
    "memory_idempotency",
    "memory_supersede_idempotency",
    "memory_fts",
)


class _MutableClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "lifecycle.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def curator_service(connection: sqlite3.Connection) -> CuratorService:
    return CuratorService(SqliteMemoryUnitOfWork(connection))


def _request(
    content: str = "la base de datos es MySQL",
    *,
    key: str = "key-1",
    observed_at: datetime = NOW,
    **overrides: object,
) -> IngestRequest:
    fields: dict[str, object] = {
        "tenant_id": "default",
        "project_id": "proj-1",
        "memory_type": MemoryType.PROJECT_MEMORY,
        "content": content,
        "content_hash": content_hash(content),
        "actor": "developer",
        "session_id": "session-1",
        "harness": "pi",
        "event_type": "observation",
        "confidence": Confidence.HIGH,
        "source_type": "session",
        "artifact_ref": "artifact-1",
        "evidence_type": "artifact",
        "evidence_refs": ("artifact-1",),
        "observed_at": observed_at,
        "idempotency_key": key,
    }
    fields.update(overrides)
    return IngestRequest(**fields)  # type: ignore[arg-type]


def _snapshot(connection: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    return {
        table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]
        for table in (*TABLES, "audit_events")
    }


def _promoted(curator: CuratorService, request: IngestRequest) -> str:
    created = curator.ingest(request)
    if created.state is not MemoryState.ACTIVE:
        curator.promote(created.memory_id, actor="reviewer")
    return created.memory_id


def test_ingest_accepts_kind_topic_key_and_valid_from(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    result = curator_service.ingest(
        _request(
            "no usar mongodb",
            kind=MemoryKind.CONSTRAINT,
            topic_key="database-choice",
            valid_from=T0,
        )
    )

    item = SqliteMemoryItemRepository(connection).get(result.memory_id)
    assert item is not None
    assert item.kind is MemoryKind.CONSTRAINT
    assert item.topic_key == "database-choice"
    assert item.valid_from == T0
    assert item.valid_to is None
    assert item.superseded_by is None


def test_ingest_topic_key_passes_through_secret_filter(
    connection: sqlite3.Connection,
) -> None:
    gateway = IngestionGateway(CuratorService(SqliteMemoryUnitOfWork(connection)))
    observation = Observation(
        tenant_id="default",
        project_id="proj-1",
        memory_type=MemoryType.PROJECT_MEMORY,
        content="safe content",
        actor="developer",
        session_id="session-1",
        harness="pi",
        timestamp=NOW,
        event_type="observation",
        confidence=Confidence.HIGH,
        source_type="session",
        artifact_ref="artifact-1",
        evidence_refs=("artifact-1",),
        evidence_type="artifact",
        idempotency_key="secret-topic-key",
        kind=MemoryKind.FACT,
        topic_key="sk-abcdefghijklmnopqrstuvwx",
    )

    with pytest.raises(SecretContentError):
        gateway.ingest(observation)


def test_find_by_content_hash_ignores_closed_memories(connection: sqlite3.Connection) -> None:
    capability = issue_memory_write_capability()
    repository = SqliteMemoryItemRepository(connection, capability=capability)
    closed = MemoryItem(
        id="closed-memory",
        project_id="proj-1",
        memory_type=MemoryType.PROJECT_MEMORY,
        state=MemoryState.ACTIVE,
        content_hash="hash-closed",
        valid_from=T0,
        valid_to=T1,
        created_at=T0,
        updated_at=T1,
    )
    repository.add(closed)

    assert (
        repository.find_by_content_hash(
            tenant_id="default",
            project_id="proj-1",
            memory_type=MemoryType.PROJECT_MEMORY,
            content_hash="hash-closed",
        )
        is None
    )

    repository.add(
        MemoryItem(
            id="open-memory",
            project_id="proj-1",
            memory_type=MemoryType.PROJECT_MEMORY,
            state=MemoryState.CANDIDATE,
            content_hash="hash-open",
            created_at=T1,
            updated_at=T1,
        )
    )
    found = repository.find_by_content_hash(
        tenant_id="default",
        project_id="proj-1",
        memory_type=MemoryType.PROJECT_MEMORY,
        content_hash="hash-open",
    )
    assert found is not None and found.id == "open-memory"


def test_supersede_closes_previous_creates_new_links_and_audits(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    previous_id = _promoted(
        curator_service,
        _request("la base de datos es MySQL", key="mysql", topic_key="database", valid_from=T0),
    )

    result = curator_service.supersede(
        previous_id,
        _request("la base de datos es PostgreSQL", key="pg-ingest", observed_at=T1),
        since=T1,
        reason="migration to PostgreSQL",
        actor="reviewer",
        idempotency_key="supersede-db",
    )

    assert isinstance(result, SupersedeResult)
    assert result.previous_id == previous_id
    assert result.new_memory_id != previous_id
    assert result.since == T1
    assert result.state is MemoryState.ACTIVE
    assert result.replayed is False

    previous = SqliteMemoryItemRepository(connection).get(previous_id)
    new = SqliteMemoryItemRepository(connection).get(result.new_memory_id)
    assert previous is not None and new is not None
    assert previous.state is MemoryState.ACTIVE
    assert previous.valid_to == T1
    assert previous.superseded_by == new.id
    assert new.state is MemoryState.ACTIVE
    assert new.valid_from == T1
    assert new.valid_to is None
    assert new.superseded_by is None
    assert new.topic_key == "database"

    old_events = [
        str(row[0])
        for row in connection.execute(
            "SELECT event_type FROM memory_events WHERE memory_id = ? ORDER BY rowid",
            (previous_id,),
        )
    ]
    assert old_events[-1] == "MEMORY_SUPERSEDED"
    new_events = [
        str(row[0])
        for row in connection.execute(
            "SELECT event_type FROM memory_events WHERE memory_id = ? ORDER BY rowid",
            (new.id,),
        )
    ]
    assert "MEMORY_CREATED" in new_events
    audit_rows = connection.execute(
        "SELECT action, payload FROM audit_events WHERE action = 'memory.supersede'"
    ).fetchall()
    assert len(audit_rows) == 1
    audit_payload = json.loads(str(audit_rows[0]["payload"]))
    assert audit_payload["previous_id"] == previous_id
    assert audit_payload["new_memory_id"] == new.id
    assert "la base de datos" not in str(audit_rows[0]["payload"])

    context = build_context_engine(
        connection,
        Settings(database_path=Path("/unused"), sqlite_busy_timeout_ms=1000),
    )
    package = context.build(
        ContextRequest(
            tenant_id="default",
            project_id="proj-1",
            query="base de datos",
            channels=ChannelSelection(lexical=True, semantic=False, code=False),
        )
    )
    memory_items = package.items_by_section[ContextItemKind.MEMORY]
    assert [item.text for item in memory_items] == [
        "[project] [desde 2026-03] la base de datos es PostgreSQL "
        "(antes: la base de datos es MySQL)"
    ]

    retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection))
    results = retrieval.search(
        SearchQuery(tenant_id="default", project_id="proj-1", query="base de datos")
    )
    assert [result.memory_id for result in results] == [new.id]


def test_supersede_replay_returns_same_result_and_changes_nothing(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    previous_id = _promoted(
        curator_service,
        _request("la base de datos es MySQL", key="mysql", topic_key="database", valid_from=T0),
    )
    new_request = _request("la base de datos es PostgreSQL", key="pg-ingest", observed_at=T1)
    first = curator_service.supersede(
        previous_id,
        new_request,
        since=T1,
        reason="migration",
        actor="reviewer",
        idempotency_key="supersede-replay",
    )
    before = _snapshot(connection)

    replay = curator_service.supersede(
        previous_id,
        new_request,
        since=T1,
        reason="migration",
        actor="reviewer",
        idempotency_key="supersede-replay",
    )

    assert replay.previous_id == first.previous_id
    assert replay.new_memory_id == first.new_memory_id
    assert replay.since == first.since
    assert replay.state == first.state
    assert replay.replayed is True
    assert _snapshot(connection) == before

    with pytest.raises(MemoryIdempotencyConflictError):
        curator_service.supersede(
            previous_id,
            _request("la base de datos es SQLite", key="sqlite-ingest", observed_at=T1),
            since=T1,
            reason="migration",
            actor="reviewer",
            idempotency_key="supersede-replay",
        )
    assert _snapshot(connection) == before


def test_rejected_supersede_changes_nothing(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    candidate = curator_service.ingest(
        _request("la base de datos es MySQL", key="candidate", valid_from=T0)
    )
    before = _snapshot(connection)
    with pytest.raises(InvalidMemoryTransitionError):
        curator_service.supersede(
            candidate.memory_id,
            _request("la base de datos es PostgreSQL", key="pg-1", observed_at=T1),
            since=T1,
            reason="migration",
            actor="reviewer",
            idempotency_key="supersede-candidate",
        )
    assert _snapshot(connection) == before

    previous_id = _promoted(
        curator_service,
        _request("la base de datos es MySQL v2", key="mysql", valid_from=T1),
    )
    before_since = _snapshot(connection)
    with pytest.raises(MemoryValidationError):
        curator_service.supersede(
            previous_id,
            _request("la base de datos es PostgreSQL", key="pg-2", observed_at=T1),
            since=T1,
            reason="migration",
            actor="reviewer",
            idempotency_key="supersede-since",
        )
    assert _snapshot(connection) == before_since

    first = curator_service.supersede(
        previous_id,
        _request("la base de datos es PostgreSQL", key="pg-3", observed_at=T2),
        since=T2,
        reason="migration",
        actor="reviewer",
        idempotency_key="supersede-ok",
    )
    before_closed = _snapshot(connection)
    with pytest.raises(InvalidMemoryTransitionError):
        curator_service.supersede(
            previous_id,
            _request("la base de datos es SQLite", key="sqlite", observed_at=T2),
            since=T2,
            reason="migration",
            actor="reviewer",
            idempotency_key="supersede-closed",
        )
    assert _snapshot(connection) == before_closed
    assert first.new_memory_id

    deprecated_id = _promoted(
        curator_service,
        _request("deprecated fact", key="deprecated", valid_from=T0),
    )
    curator_service.deprecate(deprecated_id, actor="reviewer", reason="never correct")
    before_deprecated = _snapshot(connection)
    with pytest.raises(InvalidMemoryTransitionError):
        curator_service.supersede(
            deprecated_id,
            _request("replacement fact", key="replacement", observed_at=T1),
            since=T1,
            reason="migration",
            actor="reviewer",
            idempotency_key="supersede-deprecated",
        )
    assert _snapshot(connection) == before_deprecated


def test_two_current_decisions_with_same_topic_key_are_rejected(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    first = curator_service.ingest(
        _request("use PostgreSQL", key="d1", kind=MemoryKind.DECISION, topic_key="db-choice")
    )
    second = curator_service.ingest(
        _request("use MySQL", key="d2", kind=MemoryKind.DECISION, topic_key="db-choice")
    )
    curator_service.promote(first.memory_id, actor="reviewer")

    with pytest.raises(DuplicateMemoryError):
        curator_service.promote(second.memory_id, actor="reviewer")

    stored = SqliteMemoryItemRepository(connection).get(second.memory_id)
    assert stored is not None
    assert stored.state is MemoryState.CANDIDATE
    active = connection.execute(
        "SELECT COUNT(*) FROM memory_items WHERE kind = 'decision' "
        "AND state = 'ACTIVE' AND valid_to IS NULL AND topic_key = 'db-choice'"
    ).fetchone()
    assert active is not None and int(active[0]) == 1


def test_as_of_and_history_follow_mysql_postgresql_mysql_sequence(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    mysql_content = "la base de datos es MySQL"
    pg_content = "la base de datos es PostgreSQL"
    mysql_id = _promoted(
        curator_service,
        _request(
            mysql_content,
            key="mysql-1",
            observed_at=T0,
            topic_key="database",
            valid_from=T0,
        ),
    )
    to_pg = curator_service.supersede(
        mysql_id,
        _request(pg_content, key="pg", observed_at=T1, topic_key="database"),
        since=T1,
        reason="migration to postgresql",
        actor="reviewer",
        idempotency_key="to-pg",
    )
    pg_id = to_pg.new_memory_id
    to_mysql = curator_service.supersede(
        pg_id,
        _request(mysql_content, key="mysql-2", observed_at=T2, topic_key="database"),
        since=T2,
        reason="rollback to mysql",
        actor="reviewer",
        idempotency_key="to-mysql",
    )
    second_mysql_id = to_mysql.new_memory_id
    assert len({mysql_id, pg_id, second_mysql_id}) == 3

    retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection))

    def ids_at(as_of: datetime | None) -> list[str]:
        query = SearchQuery(
            tenant_id="default",
            project_id="proj-1",
            query="base de datos",
            as_of=as_of,
        )
        return [result.memory_id for result in retrieval.search(query)]

    before_change = datetime(2026, 2, 1, tzinfo=UTC)
    during_pg = datetime(2026, 6, 1, tzinfo=UTC)
    after_rollback = datetime(2026, 12, 1, tzinfo=UTC)
    assert ids_at(None) == [second_mysql_id]
    assert ids_at(before_change) == [mysql_id]
    assert ids_at(T1) == [pg_id]
    assert ids_at(during_pg) == [pg_id]
    assert ids_at(T2) == [second_mysql_id]
    assert ids_at(after_rollback) == [second_mysql_id]

    history = retrieval.history_by_topic_key(
        tenant_id="default",
        project_id="proj-1",
        topic_key="database",
    )
    assert [entry.memory_id for entry in history] == [mysql_id, pg_id, second_mysql_id]
    assert [entry.content for entry in history] == [mysql_content, pg_content, mysql_content]
    assert history[0].valid_from == T0 and history[0].valid_to == T1
    assert history[0].superseded_by == pg_id
    assert history[1].valid_from == T1 and history[1].valid_to == T2
    assert history[1].superseded_by == second_mysql_id
    assert history[2].valid_from == T2 and history[2].valid_to is None
    assert history[2].superseded_by is None


def test_physical_delete_clears_superseded_by_link_without_fk_violations(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    previous_id = _promoted(
        curator_service,
        _request("la base de datos es MySQL", key="mysql", topic_key="database", valid_from=T0),
    )
    replacement = curator_service.supersede(
        previous_id,
        _request("la base de datos es PostgreSQL", key="pg", observed_at=T1),
        since=T1,
        reason="migration",
        actor="reviewer",
        idempotency_key="supersede-delete",
    )
    delete_with_consent(curator_service, replacement.new_memory_id)

    previous = SqliteMemoryItemRepository(connection).get(previous_id)
    assert previous is not None
    assert previous.superseded_by is None
    assert previous.state is MemoryState.ACTIVE
    assert previous.valid_to == T1
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_http_supersede_as_of_history_and_context(
    client: TestClient, tmp_settings: Settings
) -> None:
    created = client.post(
        "/v1/memory/ingest",
        json=payload(
            content="la base de datos es MySQL",
            idempotency_key="http-mysql",
            kind="fact",
            topic_key="database",
            valid_from="2026-01-15T12:00:00+00:00",
        ),
    )
    assert created.status_code == 201, created.text
    previous_id = str(created.json()["memory_id"])
    promoted = client.post(
        f"/v1/memory/{previous_id}/promote",
        params={"project_id": "proj-1"},
        json={"actor": "reviewer", "reason": "reviewed", "idempotency_key": "http-promote"},
    )
    assert promoted.status_code == 200, promoted.text

    supersede_body = payload(
        content="la base de datos es PostgreSQL",
        idempotency_key="http-supersede",
        since="2026-11-15T12:00:00+00:00",
        reason="migration to postgresql",
        actor="reviewer",
    )
    replaced = client.post(
        f"/v1/memory/{previous_id}/supersede",
        params={"project_id": "proj-1"},
        json=supersede_body,
    )
    assert replaced.status_code == 200, replaced.text
    replaced_body = replaced.json()
    assert replaced_body["previous_id"] == previous_id
    new_id = str(replaced_body["new_memory_id"])
    assert new_id != previous_id
    assert replaced_body["state"] == "ACTIVE"

    replayed = client.post(
        f"/v1/memory/{previous_id}/supersede",
        params={"project_id": "proj-1"},
        json=supersede_body,
    )
    assert replayed.status_code == 200, replayed.text
    assert replayed.json() == replaced_body

    default_search = client.get(
        "/v1/memory/search",
        params={"q": "base de datos", "project_id": "proj-1"},
    )
    assert default_search.status_code == 200
    assert [item["memory_id"] for item in default_search.json()["results"]] == [new_id]

    old_search = client.get(
        "/v1/memory/search",
        params={
            "q": "base de datos",
            "project_id": "proj-1",
            "as_of": "2026-06-01T00:00:00Z",
        },
    )
    assert old_search.status_code == 200
    assert [item["memory_id"] for item in old_search.json()["results"]] == [previous_id]

    history = client.get(
        "/v1/memory/history",
        params={"topic_key": "database", "project_id": "proj-1"},
    )
    assert history.status_code == 200, history.text
    entries = history.json()["entries"]
    assert [entry["memory_id"] for entry in entries] == [previous_id, new_id]
    assert [entry["content"] for entry in entries] == [
        "la base de datos es MySQL",
        "la base de datos es PostgreSQL",
    ]
    assert entries[0]["superseded_by"] == new_id
    assert entries[0]["valid_to"]
    assert entries[1]["valid_from"]

    context = client.post(
        "/v1/context/build",
        json={
            "project_id": "proj-1",
            "query": "base de datos",
            "channels": {"lexical": True, "semantic": False, "code": False},
        },
    )
    assert context.status_code == 200, context.text
    package = context.json()["package"]
    memory_items = package["items_by_section"]["MEMORY"]
    assert [item["text"] for item in memory_items] == [
        "[project] [desde 2026-11] la base de datos es PostgreSQL "
        "(antes: la base de datos es MySQL)"
    ]


def test_http_supersede_rejects_invalid_since_and_changes_nothing(
    client: TestClient, tmp_settings: Settings
) -> None:
    created = client.post(
        "/v1/memory/ingest",
        json=payload(
            content="la base de datos es MySQL",
            idempotency_key="invalid-since-ingest",
            topic_key="database",
            valid_from="2026-06-01T00:00:00+00:00",
        ),
    )
    assert created.status_code == 201, created.text
    previous_id = str(created.json()["memory_id"])
    with curator(tmp_settings) as service:
        service.promote(previous_id, actor="reviewer")
    with app_connection(tmp_settings) as conn:
        before = {
            table: [
                tuple(row)
                for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            ]
            for table in (
                "memory_items",
                "memory_versions",
                "memory_sources",
                "memory_evidence",
                "memory_events",
                "memory_supersede_idempotency",
                "audit_events",
            )
        }

    response = client.post(
        f"/v1/memory/{previous_id}/supersede",
        params={"project_id": "proj-1"},
        json=payload(
            content="la base de datos es PostgreSQL",
            idempotency_key="invalid-since-supersede",
            since="2026-06-01T00:00:00+00:00",
            reason="too early",
            actor="reviewer",
        ),
    )

    assert response.status_code == 422
    with app_connection(tmp_settings) as conn:
        after = {
            table: [
                tuple(row)
                for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            ]
            for table in before
        }
    assert after == before


def test_http_supersede_rejects_conflicting_valid_from_and_accepts_equal(
    client: TestClient, tmp_settings: Settings
) -> None:
    with curator(tmp_settings) as service:
        previous_id = _promoted(
            service,
            _request(
                "la base de datos es MySQL",
                key="valid-from-ingest",
                topic_key="database",
                valid_from=T0,
            ),
        )
    with app_connection(tmp_settings) as conn:
        before = _snapshot(conn)
    base = payload(content="la base de datos es PostgreSQL", reason="migration", actor="reviewer")
    conflict = client.post(
        f"/v1/memory/{previous_id}/supersede",
        params={"project_id": "proj-1"},
        json={
            **base,
            "idempotency_key": "conflicting-valid-from",
            "since": "2026-11-15T12:00:00+00:00",
            "valid_from": "2026-10-01T00:00:00+00:00",
        },
    )
    assert conflict.status_code == 422
    with app_connection(tmp_settings) as conn:
        assert _snapshot(conn) == before
    equal = client.post(
        f"/v1/memory/{previous_id}/supersede",
        params={"project_id": "proj-1"},
        json={
            **base,
            "idempotency_key": "equal-valid-from",
            "since": "2026-11-15T12:00:00+00:00",
            "valid_from": "2026-11-15T13:00:00+01:00",
        },
    )
    assert equal.status_code == 200, equal.text


def test_http_ingest_rejects_secret_topic_key_and_invalid_kind(
    client: TestClient, tmp_settings: Settings
) -> None:
    secret = client.post(
        "/v1/memory/ingest",
        json=payload(
            content="safe topic content",
            idempotency_key="secret-topic",
            topic_key="sk-abcdefghijklmnopqrstuvwx",
        ),
    )
    assert secret.status_code == 422
    invalid = client.post(
        "/v1/memory/ingest",
        json=payload(
            content="invalid kind content",
            idempotency_key="invalid-kind",
            kind="not-a-kind",
        ),
    )
    assert invalid.status_code == 422
    with app_connection(tmp_settings) as conn:
        row = conn.execute("SELECT COUNT(*) FROM memory_items").fetchone()
    assert row is not None and int(row[0]) == 0


def test_context_uses_constraint_kind_without_keywords(tmp_path: Path) -> None:
    db_path = tmp_path / "constraint.db"
    connection = connect(db_path, busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        service = CuratorService(SqliteMemoryUnitOfWork(connection))
        previous_id = _promoted(
            service,
            _request("no usar mongodb", key="mongo-ban", kind=MemoryKind.CONSTRAINT),
        )
        assert previous_id
        engine: ContextEngineService = build_context_engine(
            connection,
            Settings(database_path=db_path, sqlite_busy_timeout_ms=1000),
        )
        package = engine.build(
            ContextRequest(
                tenant_id="default",
                project_id="proj-1",
                query="mongodb",
                channels=ChannelSelection(lexical=True, semantic=False, code=False),
            )
        )
        constraints = package.items_by_section.get(ContextItemKind.CONSTRAINT, ())
        assert [item.text for item in constraints] == ["[project] no usar mongodb"]
    finally:
        connection.close()


def test_default_search_and_context_exclude_future_valid_from(
    connection: sqlite3.Connection,
) -> None:
    clock = _MutableClock(T0)
    future = T2
    provider = FakeEmbeddingProvider()
    embeddings = CachedEmbeddingService(provider, SqliteEmbeddingCacheRepository(connection))
    vectors = SqliteEmbeddingVectorStore(connection)
    indexer = EmbeddingIndexService(embeddings, vectors)
    service = CuratorService(SqliteMemoryUnitOfWork(connection), embedding_index=indexer)
    memory_id = _promoted(
        service,
        _request(
            "la base de datos es PostgreSQL",
            key="future-pg",
            topic_key="database",
            valid_from=future,
            observed_at=T0,
        ),
    )
    SqliteAdvisorProfileRepository(connection).upsert(
        ProjectProfile(
            tenant_id="default",
            project_id="proj-1",
            channels=ChannelSelection(lexical=True, semantic=True, code=False),
        )
    )
    settings = Settings(database_path=Path("/unused"), sqlite_busy_timeout_ms=1000)
    retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection, clock=clock))
    engine = build_context_engine(
        connection,
        settings,
        embedding_provider=provider,
        vector_store=vectors,
        clock=clock,
    )

    def search_ids(as_of: datetime | None = None) -> list[str]:
        results = retrieval.search(
            SearchQuery(
                tenant_id="default",
                project_id="proj-1",
                query="base de datos",
                as_of=as_of,
            )
        )
        return [result.memory_id for result in results]

    request = ContextRequest(
        tenant_id="default",
        project_id="proj-1",
        query="base de datos",
        channels=ChannelSelection(lexical=True, semantic=True, code=False),
    )

    assert search_ids() == []
    assert search_ids(future - timedelta(seconds=1)) == []
    assert search_ids(future) == [memory_id]
    assert search_ids(future + timedelta(days=1)) == [memory_id]

    hidden = engine.build_detailed(request)
    assert hidden.package.items_by_section.get(ContextItemKind.MEMORY, ()) == ()
    channel_usage = {entry.channel: entry for entry in hidden.diagnostics.channels}
    assert channel_usage["lexical"].used is True
    assert channel_usage["lexical"].candidates == 0
    assert channel_usage["semantic"].used is True
    assert channel_usage["semantic"].candidates == 0

    history = retrieval.history_by_topic_key(
        tenant_id="default",
        project_id="proj-1",
        topic_key="database",
    )
    assert [entry.memory_id for entry in history] == [memory_id]
    assert history[0].valid_from == future

    clock.current = future + timedelta(seconds=1)
    assert search_ids() == [memory_id]
    visible = engine.build_detailed(request)
    memory_items = visible.package.items_by_section[ContextItemKind.MEMORY]
    assert [item.provenance.memory_id for item in memory_items] == [memory_id]


def test_supersede_replay_rejects_same_key_different_topic_or_kind(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    previous_id = _promoted(
        curator_service,
        _request("la base de datos es MySQL", key="mysql", topic_key="database", valid_from=T0),
    )
    new_request = _request(
        "la base de datos es PostgreSQL",
        key="pg-ingest",
        observed_at=T1,
        kind=MemoryKind.DECISION,
        topic_key="database",
    )
    first = curator_service.supersede(
        previous_id,
        new_request,
        since=T1,
        reason="migration",
        actor="reviewer",
        idempotency_key="supersede-fields",
    )
    before = _snapshot(connection)

    replay = curator_service.supersede(
        previous_id,
        new_request,
        since=T1,
        reason="migration",
        actor="reviewer",
        idempotency_key="supersede-fields",
    )
    assert replay.replayed is True
    assert replay.new_memory_id == first.new_memory_id
    assert _snapshot(connection) == before

    conflicts = (
        (new_request.model_copy(update={"topic_key": "other-topic"}), "migration"),
        (new_request.model_copy(update={"kind": MemoryKind.FACT}), "migration"),
        (new_request, "different reason"),
    )
    for conflicting_request, conflicting_reason in conflicts:
        with pytest.raises(MemoryIdempotencyConflictError):
            curator_service.supersede(
                previous_id,
                conflicting_request,
                since=T1,
                reason=conflicting_reason,
                actor="reviewer",
                idempotency_key="supersede-fields",
            )
        assert _snapshot(connection) == before


def test_delete_previous_side_of_supersede_purges_idempotency_records(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    previous_id = _promoted(
        curator_service,
        _request("la base de datos es MySQL", key="mysql", topic_key="database", valid_from=T0),
    )
    replacement = curator_service.supersede(
        previous_id,
        _request("la base de datos es PostgreSQL", key="pg", observed_at=T1),
        since=T1,
        reason="migration to postgresql",
        actor="reviewer",
        idempotency_key="supersede-purge-previous",
    )
    rows = connection.execute(
        "SELECT COUNT(*) FROM memory_supersede_idempotency "
        "WHERE previous_id = ? OR new_memory_id = ?",
        (previous_id, replacement.new_memory_id),
    ).fetchone()
    assert rows is not None and int(rows[0]) == 1

    delete_with_consent(curator_service, previous_id)

    leftover = connection.execute(
        "SELECT COUNT(*) FROM memory_supersede_idempotency "
        "WHERE previous_id = ? OR new_memory_id = ?",
        (previous_id, replacement.new_memory_id),
    ).fetchone()
    assert leftover is not None and int(leftover[0]) == 0
    total = connection.execute("SELECT COUNT(*) FROM memory_supersede_idempotency").fetchone()
    assert total is not None and int(total[0]) == 0
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    new_item = SqliteMemoryItemRepository(connection).get(replacement.new_memory_id)
    assert new_item is not None
    assert new_item.state is MemoryState.ACTIVE


def test_delete_new_side_of_supersede_purges_idempotency_records(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    previous_id = _promoted(
        curator_service,
        _request("la base de datos es MySQL", key="mysql", topic_key="database", valid_from=T0),
    )
    replacement = curator_service.supersede(
        previous_id,
        _request("la base de datos es PostgreSQL", key="pg", observed_at=T1),
        since=T1,
        reason="migration to postgresql",
        actor="reviewer",
        idempotency_key="supersede-purge-new",
    )
    delete_with_consent(curator_service, replacement.new_memory_id)

    leftover = connection.execute(
        "SELECT COUNT(*) FROM memory_supersede_idempotency "
        "WHERE previous_id = ? OR new_memory_id = ?",
        (previous_id, replacement.new_memory_id),
    ).fetchone()
    assert leftover is not None and int(leftover[0]) == 0
    total = connection.execute("SELECT COUNT(*) FROM memory_supersede_idempotency").fetchone()
    assert total is not None and int(total[0]) == 0
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    previous = SqliteMemoryItemRepository(connection).get(previous_id)
    assert previous is not None
    assert previous.superseded_by is None
    assert previous.state is MemoryState.ACTIVE
