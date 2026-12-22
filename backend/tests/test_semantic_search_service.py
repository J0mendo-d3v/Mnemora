"""Tests for the domain semantic search service over vector ports (S1, S10)."""

from __future__ import annotations

import itertools
import sqlite3
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from memory_api_support import delete_with_consent
from mnemora.curator.service import CuratorService
from mnemora.embeddings.errors import (
    EmbeddingDimensionError,
    EmbeddingProfileMismatchError,
    NoActiveEmbeddingProfileError,
)
from mnemora.embeddings.fake import FAKE_PROFILE, FakeEmbeddingProvider
from mnemora.embeddings.indexing import EmbeddingIndexService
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
from mnemora.memory.entities import MemoryVersion
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash
from mnemora.retrieval.models import SemanticSearchQuery
from mnemora.retrieval.semantic import SemanticSearchService

NOW = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)
_KEYS = itertools.count(1)


def make_profile(**overrides: object) -> EmbeddingProfile:
    fields: dict[str, object] = {
        "provider_id": FAKE_PROFILE.provider_id,
        "model_id": FAKE_PROFILE.model_id,
        "model_revision": FAKE_PROFILE.model_revision,
        "tokenizer_revision": FAKE_PROFILE.tokenizer_revision,
        "runtime": FAKE_PROFILE.runtime,
        "precision": FAKE_PROFILE.precision,
        "normalization": FAKE_PROFILE.normalization,
        "task_type": FAKE_PROFILE.task_type,
        "preprocessing_version": FAKE_PROFILE.preprocessing_version,
        "chunking_version": FAKE_PROFILE.chunking_version,
    }
    fields.update(overrides)
    return EmbeddingProfile(**fields)  # type: ignore[arg-type]


class CountingProvider:
    def __init__(self, inner: FakeEmbeddingProvider) -> None:
        self.inner = inner
        self.document_calls: list[list[str]] = []
        self.query_calls: list[str] = []

    def embed_documents(
        self, items: Sequence[str], profile: EmbeddingProfile
    ) -> list[EmbeddingVector]:
        self.document_calls.append(list(items))
        return self.inner.embed_documents(items, profile)

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector:
        self.query_calls.append(query)
        return self.inner.embed_query(query, profile)

    def get_profile(self) -> EmbeddingProfile:
        return self.inner.get_profile()

    def health_check(self) -> EmbeddingHealth:
        return self.inner.health_check()


class NoProfileEmbedding:
    def get_profile(self) -> None:
        return None

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector:
        raise AssertionError("embed_query must not run without an active profile")


class MismatchedVectorEmbedding:
    def __init__(self, vector: EmbeddingVector) -> None:
        self.vector = vector

    def get_profile(self) -> EmbeddingProfile:
        return FAKE_PROFILE

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector:
        return self.vector


def _request(*, project_id: str = "proj-1", content: str) -> IngestRequest:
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
        idempotency_key=f"key-{next(_KEYS)}",
    )


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "semantic.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


def _setup(
    connection: sqlite3.Connection,
) -> tuple[CountingProvider, SemanticSearchService, dict[str, MemoryVersion]]:
    provider = CountingProvider(FakeEmbeddingProvider())
    embedding_service = CachedEmbeddingService(provider, SqliteEmbeddingCacheRepository(connection))
    store = SqliteEmbeddingVectorStore(connection)
    indexer = EmbeddingIndexService(embedding_service, store)
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    versions: dict[str, MemoryVersion] = {}
    versions["deploy"] = _ingest_and_version(
        connection, curator, indexer, content="deploy uses wal mode"
    )
    versions["solar"] = _ingest_and_version(
        connection, curator, indexer, content="solar panel energy"
    )
    versions["other"] = _ingest_and_version(
        connection, curator, indexer, content="deploy uses wal mode", project_id="proj-2"
    )
    service = SemanticSearchService(embedding_service, store)
    return provider, service, versions


def _ingest_and_version(
    connection: sqlite3.Connection,
    curator: CuratorService,
    indexer: EmbeddingIndexService,
    *,
    content: str,
    project_id: str = "proj-1",
    state: MemoryState = MemoryState.ACTIVE,
) -> MemoryVersion:
    result = curator.ingest(_request(project_id=project_id, content=content))
    assert result.version_id is not None
    version = SqliteMemoryVersionRepository(connection).get(result.version_id)
    assert version is not None
    if state is MemoryState.ACTIVE:
        curator.promote(result.memory_id, actor="reviewer")
    elif state is MemoryState.UNCERTAIN:
        curator.mark_uncertain(result.memory_id, actor="reviewer")
    elif state is MemoryState.DEPRECATED:
        curator.deprecate(result.memory_id, actor="reviewer")
    elif state is MemoryState.DELETED:
        delete_with_consent(curator, result.memory_id)
        return version
    indexer.index_version(version)
    return version


def test_semantic_search_returns_ranked_hits_with_profile_and_scope(
    connection: sqlite3.Connection,
) -> None:
    provider, service, versions = _setup(connection)
    profile = provider.get_profile()

    response = service.search(
        SemanticSearchQuery(project_id="proj-1", query="deploy uses wal mode", limit=5)
    )

    assert response.profile == profile
    assert len(response.results) == 2
    top = response.results[0]
    assert top.memory_version_id == versions["deploy"].id
    assert top.memory_id == versions["deploy"].memory_id
    assert top.profile_id == profile.profile_id
    assert top.tenant_id == "default"
    assert top.project_id == "proj-1"
    assert top.score == pytest.approx(1.0, abs=1e-5)
    assert all(hit.memory_id != versions["other"].memory_id for hit in response.results)
    assert response.results == tuple(
        sorted(response.results, key=lambda hit: hit.score, reverse=True)
    )
    assert provider.query_calls == []


def test_semantic_search_honors_state_filters_and_excludes_deleted(
    connection: sqlite3.Connection,
) -> None:
    provider = CountingProvider(FakeEmbeddingProvider())
    embedding_service = CachedEmbeddingService(provider, SqliteEmbeddingCacheRepository(connection))
    store = SqliteEmbeddingVectorStore(connection)
    indexer = EmbeddingIndexService(embedding_service, store)
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    active = _ingest_and_version(connection, curator, indexer, content="active memory")
    candidate = _ingest_and_version(
        connection,
        curator,
        indexer,
        content="candidate memory",
        state=MemoryState.CANDIDATE,
    )
    deprecated = _ingest_and_version(
        connection,
        curator,
        indexer,
        content="deprecated memory",
        state=MemoryState.DEPRECATED,
    )
    deleted = _ingest_and_version(
        connection,
        curator,
        indexer,
        content="deleted memory",
        state=MemoryState.DELETED,
    )
    service = SemanticSearchService(embedding_service, store)

    active_hits = service.search(
        SemanticSearchQuery(project_id="proj-1", query="active memory", limit=10)
    )
    assert [hit.memory_version_id for hit in active_hits.results] == [active.id]

    candidate_hits = service.search(
        SemanticSearchQuery(
            project_id="proj-1",
            query="candidate memory",
            states=(MemoryState.CANDIDATE,),
            limit=10,
        )
    )
    assert [hit.memory_version_id for hit in candidate_hits.results] == [candidate.id]

    deprecated_hits = service.search(
        SemanticSearchQuery(
            project_id="proj-1",
            query="deprecated memory",
            states=(MemoryState.ACTIVE, MemoryState.DEPRECATED),
            limit=10,
        )
    )
    assert {hit.memory_version_id for hit in deprecated_hits.results} == {
        active.id,
        deprecated.id,
    }

    calls_before = len(provider.query_calls)
    deleted_only = service.search(
        SemanticSearchQuery(
            project_id="proj-1",
            query="deleted memory",
            states=(MemoryState.DELETED,),
            limit=10,
        )
    )
    assert deleted_only.results == ()
    assert deleted_only.profile == provider.get_profile()
    assert len(provider.query_calls) == calls_before
    deleted_per_version = deleted.id
    assert deleted_per_version not in {
        hit.memory_version_id for hit in active_hits.results + deprecated_hits.results
    }


def test_semantic_search_reuses_cached_query_and_document_vectors(
    connection: sqlite3.Connection,
) -> None:
    provider, service, _versions = _setup(connection)
    query = SemanticSearchQuery(project_id="proj-1", query="solar energy panel", limit=5)

    first = service.search(query)
    assert provider.query_calls == ["solar energy panel"]
    calls_after_first = list(provider.query_calls)
    second = service.search(query)

    assert second == first
    assert provider.query_calls == calls_after_first

    doc_embedding_calls = [list(call) for call in provider.document_calls]
    fresh = service.search(
        SemanticSearchQuery(project_id="proj-1", query="deploy uses wal mode", limit=5)
    )
    assert fresh.results
    assert provider.query_calls == calls_after_first
    assert provider.document_calls == doc_embedding_calls


def test_semantic_search_raises_when_no_active_profile(
    connection: sqlite3.Connection,
) -> None:
    service = SemanticSearchService(NoProfileEmbedding(), SqliteEmbeddingVectorStore(connection))

    with pytest.raises(NoActiveEmbeddingProfileError):
        service.search(SemanticSearchQuery(project_id="proj-1", query="anything"))


def test_semantic_search_rejects_dimension_and_profile_mismatch(
    connection: sqlite3.Connection,
) -> None:
    wide_profile = make_profile(precision="wide", dimensions=768)
    wide_provider = FakeEmbeddingProvider(wide_profile)
    wide_service = SemanticSearchService(
        CachedEmbeddingService(wide_provider, SqliteEmbeddingCacheRepository(connection)),
        SqliteEmbeddingVectorStore(connection),
    )
    with pytest.raises(EmbeddingDimensionError):
        wide_service.search(SemanticSearchQuery(project_id="proj-1", query="anything"))

    other_profile = make_profile(precision="other")
    wrong_vector = EmbeddingVector(
        profile_id=other_profile.profile_id,
        values=tuple([1.0] + [0.0] * 383),
    )
    mismatch_service = SemanticSearchService(
        MismatchedVectorEmbedding(wrong_vector),
        SqliteEmbeddingVectorStore(connection),
    )
    with pytest.raises(EmbeddingProfileMismatchError):
        mismatch_service.search(SemanticSearchQuery(project_id="proj-1", query="anything"))
