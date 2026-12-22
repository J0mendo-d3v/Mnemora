"""Tests for retrieval get-by-id and transaction rollback of the FTS index."""

import itertools
import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from memory_api_support import delete_with_consent
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash
from mnemora.memory.ports import MemoryEventRepository, MemoryRepositories
from mnemora.retrieval.models import SearchQuery
from mnemora.retrieval.service import RetrievalService

NOW = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)
_KEYS = itertools.count(1)


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "retrieval_get.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def curator(connection: sqlite3.Connection) -> CuratorService:
    return CuratorService(SqliteMemoryUnitOfWork(connection))


@pytest.fixture
def retrieval(connection: sqlite3.Connection) -> RetrievalService:
    return RetrievalService(SqliteMemoryRetrievalRepository(connection))


def _request(content: str, **overrides: object) -> IngestRequest:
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
        "confidence": Confidence.MEDIUM,
        "source_type": "session",
        "artifact_ref": "artifact-1",
        "evidence_type": "artifact",
        "evidence_refs": ("artifact-1",),
        "observed_at": NOW,
        "idempotency_key": f"key-{next(_KEYS)}",
    }
    fields.update(overrides)
    return IngestRequest(**fields)  # type: ignore[arg-type]


def test_get_by_id_returns_item_with_current_version_and_state(
    curator: CuratorService, retrieval: RetrievalService
) -> None:
    created = curator.ingest(_request("Current content version"))

    retrieved = retrieval.get_by_id(created.memory_id)

    assert retrieved is not None
    assert retrieved.item.id == created.memory_id
    assert retrieved.item.state is MemoryState.CANDIDATE
    assert retrieved.item.tenant_id == "default"
    assert retrieved.item.project_id == "proj-1"
    assert retrieved.version.id == created.version_id
    assert retrieved.version.memory_id == created.memory_id
    assert retrieved.version.version_number == 1
    assert retrieved.version.content == "Current content version"

    curator.promote(created.memory_id, actor="reviewer")
    promoted = retrieval.get_by_id(created.memory_id)
    assert promoted is not None
    assert promoted.item.state is MemoryState.ACTIVE
    assert promoted.version.id == created.version_id


def test_get_by_id_returns_none_for_missing_and_deleted_memories(
    curator: CuratorService, retrieval: RetrievalService
) -> None:
    assert retrieval.get_by_id("missing-memory") is None

    created = curator.ingest(_request("Soon deleted content"))
    curator.promote(created.memory_id, actor="reviewer")
    delete_with_consent(curator, created.memory_id)

    assert retrieval.get_by_id(created.memory_id) is None


class _FailingEvents(MemoryEventRepository):
    def append(self, event: object) -> None:
        raise RuntimeError("injected event failure")

    def list_for_memory(self, memory_id: str) -> list[object]:
        raise AssertionError("not used")


class _FailingUnitOfWork:
    def __init__(self, inner: SqliteMemoryUnitOfWork) -> None:
        self._inner = inner

    def transaction(self, capability: object = None) -> AbstractContextManager[MemoryRepositories]:
        @contextmanager
        def _tx() -> Iterator[MemoryRepositories]:
            with self._inner.transaction(capability) as repos:  # type: ignore[arg-type]
                yield replace(repos, events=_FailingEvents())

        return _tx()


def test_ingest_rollback_leaves_index_unchanged(
    connection: sqlite3.Connection,
    curator: CuratorService,
    retrieval: RetrievalService,
) -> None:
    existing = curator.ingest(_request("existing searchable token"))
    curator.promote(existing.memory_id, actor="reviewer")
    failing_curator = CuratorService(_FailingUnitOfWork(SqliteMemoryUnitOfWork(connection)))

    with pytest.raises(RuntimeError, match="injected event failure"):
        failing_curator.ingest(_request("rolled back token"))

    query = SearchQuery(
        tenant_id="default",
        project_id="proj-1",
        query="rolled",
        states=(MemoryState.CANDIDATE,),
    )
    assert retrieval.search(query) == []
    existing_results = retrieval.search(
        SearchQuery(tenant_id="default", project_id="proj-1", query="existing")
    )
    assert [result.memory_id for result in existing_results] == [existing.memory_id]


def test_state_change_rollback_leaves_indexed_state_unchanged(
    connection: sqlite3.Connection,
    curator: CuratorService,
    retrieval: RetrievalService,
) -> None:
    created = curator.ingest(_request("state rollback token"))
    failing_curator = CuratorService(_FailingUnitOfWork(SqliteMemoryUnitOfWork(connection)))

    with pytest.raises(RuntimeError, match="injected event failure"):
        failing_curator.promote(created.memory_id, actor="reviewer")

    retrieved = retrieval.get_by_id(created.memory_id)
    assert retrieved is not None
    assert retrieved.item.state is MemoryState.CANDIDATE
    candidate_results = retrieval.search(
        SearchQuery(
            tenant_id="default",
            project_id="proj-1",
            query="state rollback",
            states=(MemoryState.CANDIDATE,),
        )
    )
    assert [result.memory_id for result in candidate_results] == [created.memory_id]
    active_results = retrieval.search(
        SearchQuery(tenant_id="default", project_id="proj-1", query="state rollback")
    )
    assert active_results == []
