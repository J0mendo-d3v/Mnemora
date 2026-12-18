"""Tests for explicit memory-version indexing and optional ingest wiring (S8, D6)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from mnemora.config.settings import Settings
from mnemora.curator.service import CuratorService
from mnemora.embeddings.cache_key import embedding_cache_key
from mnemora.embeddings.fake import FakeEmbeddingProvider
from mnemora.embeddings.indexing import (
    EmbeddingIndexService,
    build_embedding_index_service,
)
from mnemora.embeddings.ports import EmbeddingHealth
from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_repository import SqliteMemoryVersionRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.enums import Confidence, MemoryType
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash

NOW = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)


class CountingProvider:
    """Counts provider calls while delegating to the deterministic fake provider."""

    def __init__(self, inner: FakeEmbeddingProvider) -> None:
        self.inner = inner
        self.document_calls: list[list[str]] = []

    def embed_documents(
        self, items: Sequence[str], profile: EmbeddingProfile
    ) -> list[EmbeddingVector]:
        self.document_calls.append(list(items))
        return self.inner.embed_documents(items, profile)

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector:
        return self.inner.embed_query(query, profile)

    def get_profile(self) -> EmbeddingProfile:
        return self.inner.get_profile()

    def health_check(self) -> EmbeddingHealth:
        return self.inner.health_check()


class FailingProvider(CountingProvider):
    """Fails document embedding until explicitly re-enabled for catch-up."""

    def __init__(self, inner: FakeEmbeddingProvider) -> None:
        super().__init__(inner)
        self.fail = True

    def embed_documents(
        self, items: Sequence[str], profile: EmbeddingProfile
    ) -> list[EmbeddingVector]:
        self.document_calls.append(list(items))
        if self.fail:
            raise RuntimeError("provider offline")
        return self.inner.embed_documents(items, profile)


def _request(*, project_id: str = "proj-1", content: str = "deploy uses wal mode") -> IngestRequest:
    return IngestRequest(
        tenant_id="default",
        project_id=project_id,
        memory_type=MemoryType.PROJECT_MEMORY,
        content=content,
        content_hash=content_hash(content),
        actor="developer",
        session_id="session-1",
        harness="pi",
        event_type="observation",
        confidence=Confidence.MEDIUM,
        source_type="session",
        artifact_ref="artifact-1",
        evidence_type="artifact",
        evidence_refs=("artifact-1",),
        observed_at=NOW,
        idempotency_key=f"key-{project_id}-{content_hash(content)[:8]}",
    )


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "indexing.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


def test_index_service_embeds_through_cache_and_stores_vector(
    connection: sqlite3.Connection,
) -> None:
    provider = CountingProvider(FakeEmbeddingProvider())
    profile = provider.get_profile()
    cache_repository = SqliteEmbeddingCacheRepository(connection)
    embedding_service = CachedEmbeddingService(provider, cache_repository)
    vector_store = SqliteEmbeddingVectorStore(connection)
    indexer = EmbeddingIndexService(embedding_service, vector_store)
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))

    first = curator.ingest(_request(project_id="proj-1", content="deploy uses wal mode"))
    assert first.version_id is not None
    version = SqliteMemoryVersionRepository(connection).get(first.version_id)
    assert version is not None

    vector = indexer.index_version(version)

    assert len(provider.document_calls) == 1
    assert provider.document_calls == [["deploy uses wal mode"]]
    assert vector_store.get(memory_version_id=version.id, profile=profile) == vector
    cache_key = embedding_cache_key(version.content, profile)
    assert cache_repository.get(cache_key) == vector

    second = curator.ingest(_request(project_id="proj-2", content="deploy uses wal mode"))
    assert second.version_id is not None
    second_version = SqliteMemoryVersionRepository(connection).get(second.version_id)
    assert second_version is not None
    second_vector = indexer.index_version(second_version)

    assert len(provider.document_calls) == 1
    assert second_vector == vector
    assert vector_store.get(memory_version_id=second_version.id, profile=profile) == vector
    cache_count = connection.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()
    assert cache_count is not None and int(cache_count[0]) == 1
    vector_count = connection.execute("SELECT COUNT(*) FROM embedding_vectors").fetchone()
    assert vector_count is not None and int(vector_count[0]) == 2


def test_embedding_indexing_setting_is_off_by_default_and_ingest_stays_independent(
    connection: sqlite3.Connection,
) -> None:
    assert Settings.model_fields["embedding_indexing_enabled"].default is False
    settings = Settings(embedding_indexing_enabled=False)
    provider = CountingProvider(FakeEmbeddingProvider())
    profile = provider.get_profile()
    cache_repository = SqliteEmbeddingCacheRepository(connection)
    vector_store = SqliteEmbeddingVectorStore(connection)
    embedding_service = CachedEmbeddingService(provider, cache_repository)
    indexer = build_embedding_index_service(
        settings, embeddings=embedding_service, vectors=vector_store
    )
    assert indexer is None
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), embedding_index=indexer)

    result = curator.ingest(_request(project_id="proj-1", content="ingest without embeddings"))

    assert result.created is True
    assert provider.document_calls == []
    assert vector_store.get(memory_version_id=str(result.version_id), profile=profile) is None
    assert connection.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM memory_fts").fetchone()[0] == 1


def test_optional_ingest_wiring_indexes_new_versions_when_setting_is_on(
    connection: sqlite3.Connection,
) -> None:
    settings = Settings(embedding_indexing_enabled=True)
    provider = CountingProvider(FakeEmbeddingProvider())
    profile = provider.get_profile()
    cache_repository = SqliteEmbeddingCacheRepository(connection)
    vector_store = SqliteEmbeddingVectorStore(connection)
    embedding_service = CachedEmbeddingService(provider, cache_repository)
    indexer = build_embedding_index_service(
        settings, embeddings=embedding_service, vectors=vector_store
    )
    assert indexer is not None
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), embedding_index=indexer)

    result = curator.ingest(_request(project_id="proj-1", content="wired ingest"))

    assert provider.document_calls == [["wired ingest"]]
    assert result.version_id is not None
    assert vector_store.get(memory_version_id=result.version_id, profile=profile) is not None
    assert connection.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0] == 1


def test_provider_failure_does_not_abort_ingest_and_can_reindex_later(
    connection: sqlite3.Connection,
) -> None:
    settings = Settings(embedding_indexing_enabled=True)
    provider = FailingProvider(FakeEmbeddingProvider())
    profile = provider.get_profile()
    cache_repository = SqliteEmbeddingCacheRepository(connection)
    vector_store = SqliteEmbeddingVectorStore(connection)
    embedding_service = CachedEmbeddingService(provider, cache_repository)
    indexer = build_embedding_index_service(
        settings, embeddings=embedding_service, vectors=vector_store
    )
    assert indexer is not None
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), embedding_index=indexer)

    with capture_logs() as logs:
        result = curator.ingest(_request(project_id="proj-1", content="provider failure content"))

    assert result.created is True
    assert result.version_id is not None
    assert (
        connection.execute(
            "SELECT COUNT(*) FROM memory_fts WHERE memory_id = ?", (result.memory_id,)
        ).fetchone()[0]
        == 1
    )
    assert vector_store.get(memory_version_id=result.version_id, profile=profile) is None
    assert connection.execute("SELECT COUNT(*) FROM embedding_vectors").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0] == 0
    failure = next(entry for entry in logs if entry["event"] == "embedding.index_failed")
    assert failure["log_level"] == "warning"
    assert failure["memory_id"] == result.memory_id
    assert "provider failure content" not in str(logs)

    provider.fail = False
    version = SqliteMemoryVersionRepository(connection).get(result.version_id)
    assert version is not None
    indexer.index_version(version)

    assert vector_store.get(memory_version_id=version.id, profile=profile) is not None
    assert connection.execute("SELECT COUNT(*) FROM embedding_vectors").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0] == 1


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("vector store offline"),
        sqlite3.OperationalError("database is locked"),
    ],
    ids=["runtime", "sqlite_busy"],
)
def test_vector_store_failure_does_not_abort_ingest_or_leave_partial_cache(
    connection: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    settings = Settings(embedding_indexing_enabled=True)
    provider = CountingProvider(FakeEmbeddingProvider())
    cache_repository = SqliteEmbeddingCacheRepository(connection)
    vector_store = SqliteEmbeddingVectorStore(connection)
    embedding_service = CachedEmbeddingService(provider, cache_repository)
    indexer = build_embedding_index_service(
        settings, embeddings=embedding_service, vectors=vector_store
    )
    assert indexer is not None
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), embedding_index=indexer)

    def fail_upsert(self: object, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr(SqliteEmbeddingVectorStore, "upsert", fail_upsert)
    with capture_logs() as logs:
        result = curator.ingest(_request(project_id="proj-1", content="vector failure content"))

    assert result.created is True
    assert result.version_id is not None
    assert (
        connection.execute(
            "SELECT COUNT(*) FROM memory_fts WHERE memory_id = ?", (result.memory_id,)
        ).fetchone()[0]
        == 1
    )
    assert connection.execute("SELECT COUNT(*) FROM embedding_vectors").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0] == 0
    failure = next(entry for entry in logs if entry["event"] == "embedding.index_failed")
    assert failure["memory_id"] == result.memory_id
    assert "vector failure content" not in str(logs)


def test_idempotent_replay_does_not_reembed_with_indexing_enabled(
    connection: sqlite3.Connection,
) -> None:
    settings = Settings(embedding_indexing_enabled=True)
    provider = CountingProvider(FakeEmbeddingProvider())
    cache_repository = SqliteEmbeddingCacheRepository(connection)
    vector_store = SqliteEmbeddingVectorStore(connection)
    embedding_service = CachedEmbeddingService(provider, cache_repository)
    indexer = build_embedding_index_service(
        settings, embeddings=embedding_service, vectors=vector_store
    )
    assert indexer is not None
    curator = CuratorService(SqliteMemoryUnitOfWork(connection), embedding_index=indexer)
    request = _request(project_id="proj-1", content="replay keeps one embedding")

    first = curator.ingest(request)
    replay = curator.ingest(request)

    assert replay.replayed is True
    assert replay.memory_id == first.memory_id
    assert provider.document_calls == [["replay keeps one embedding"]]
    assert connection.execute("SELECT COUNT(*) FROM embedding_vectors").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()[0] == 1
