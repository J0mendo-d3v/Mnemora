"""Curator deletion of vectors, cache and FTS inside one transaction (S9, D6)."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from memory_api_support import delete_with_consent
from mnemora.curator.service import CuratorService
from mnemora.embeddings.cache_key import embedding_cache_key
from mnemora.embeddings.fake import FAKE_PROFILE, FakeEmbeddingProvider
from mnemora.embeddings.indexing import EmbeddingIndexService
from mnemora.embeddings.normalization import normalize_text
from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.infra.sqlite.connection import connect, transaction
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_profiles import SqliteEmbeddingProfileRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_repository import (
    SqliteMemoryEventRepository,
    SqliteMemoryItemRepository,
    SqliteMemoryVersionRepository,
)
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import MemoryVersion
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.memory.errors import InvalidMemoryTransitionError
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash

NOW = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)
CAPABILITY = issue_memory_write_capability()
OBSERVED_TABLES = (
    "embedding_vectors",
    "embedding_cache",
    "embedding_profiles",
    "memory_fts",
    "memory_items",
    "memory_events",
)


def _make_profile(**overrides: object) -> EmbeddingProfile:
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


def _request(
    *,
    project_id: str = "proj-1",
    tenant_id: str = "default",
    content: str = "deploy uses wal mode",
) -> IngestRequest:
    return IngestRequest(
        tenant_id=tenant_id,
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
        idempotency_key=f"key-{tenant_id}-{project_id}-{content_hash(content)[:8]}",
    )


def _snapshot(connection: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    return {
        table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]
        for table in OBSERVED_TABLES
    }


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "deletion.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


def _indexer(
    connection: sqlite3.Connection,
    provider: FakeEmbeddingProvider | None = None,
) -> EmbeddingIndexService:
    provider = provider or FakeEmbeddingProvider()
    cache_repository = SqliteEmbeddingCacheRepository(connection)
    embedding_service = CachedEmbeddingService(provider, cache_repository)
    return EmbeddingIndexService(embedding_service, SqliteEmbeddingVectorStore(connection))


def _ingest_and_index(
    connection: sqlite3.Connection,
    curator: CuratorService,
    *,
    project_id: str = "proj-1",
    tenant_id: str = "default",
    content: str,
) -> tuple[str, str]:
    result = curator.ingest(_request(project_id=project_id, tenant_id=tenant_id, content=content))
    assert result.version_id is not None
    version = SqliteMemoryVersionRepository(connection, capability=CAPABILITY).get(
        result.version_id
    )
    assert version is not None
    _indexer(connection).index_version(version)
    return result.memory_id, result.version_id


def test_delete_removes_vectors_fts_and_only_unshared_cache_entries(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    memory_a, version_a = _ingest_and_index(connection, curator, content="alpha unique")
    memory_b, version_b = _ingest_and_index(connection, curator, content="beta unique")
    memory_c, version_c = _ingest_and_index(
        connection, curator, project_id="proj-1", content="shared content"
    )
    memory_d, version_d = _ingest_and_index(
        connection, curator, project_id="proj-2", content="shared content"
    )
    profile = FAKE_PROFILE
    cache = SqliteEmbeddingCacheRepository(connection)
    alpha_key = embedding_cache_key("alpha unique", profile)
    beta_key = embedding_cache_key("beta unique", profile)
    shared_key = embedding_cache_key("shared content", profile)

    before = _snapshot(connection)
    assert before["embedding_vectors"] != []
    assert cache.get(alpha_key) is not None
    assert cache.get(shared_key) is not None

    deleted_a = delete_with_consent(curator, memory_a)

    assert deleted_a.state is MemoryState.DELETED
    vectors = {
        tuple(row)
        for row in connection.execute("SELECT memory_version_id, profile_id FROM embedding_vectors")
    }
    assert (version_a, profile.profile_id) not in vectors
    assert (version_b, profile.profile_id) in vectors
    assert (version_c, profile.profile_id) in vectors
    assert (version_d, profile.profile_id) in vectors
    assert cache.get(alpha_key) is None
    assert cache.get(beta_key) is not None
    assert cache.get(shared_key) is not None
    fts_ids = {str(row[0]) for row in connection.execute("SELECT memory_id FROM memory_fts")}
    assert memory_a not in fts_ids
    assert {memory_b, memory_c, memory_d} <= fts_ids

    delete_with_consent(curator, memory_c)

    assert cache.get(shared_key) is not None
    assert (
        SqliteEmbeddingVectorStore(connection).get(memory_version_id=version_d, profile=profile)
        is not None
    )
    assert (
        SqliteEmbeddingVectorStore(connection).get(memory_version_id=version_c, profile=profile)
        is None
    )
    fts_ids = {str(row[0]) for row in connection.execute("SELECT memory_id FROM memory_fts")}
    assert memory_c not in fts_ids
    assert memory_d in fts_ids

    delete_with_consent(curator, memory_d)

    assert cache.get(shared_key) is None
    assert cache.get(beta_key) is not None
    assert version_b != version_d


def test_delete_removes_vectors_for_all_versions_and_all_profiles(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    memory, version_one = _ingest_and_index(connection, curator, content="version one")
    profile_one = FAKE_PROFILE
    profile_two = _make_profile(precision="int8")
    version_repository = SqliteMemoryVersionRepository(connection, capability=CAPABILITY)
    item_repository = SqliteMemoryItemRepository(connection, capability=CAPABILITY)
    version_two = "version-two-id"
    version_repository.add(
        MemoryVersion(
            id=version_two,
            tenant_id="default",
            project_id="proj-1",
            memory_id=memory,
            version_number=2,
            content="version two",
            content_hash=content_hash("version two"),
            actor="developer",
            created_at=NOW,
        )
    )
    item = item_repository.get(memory)
    assert item is not None
    item_repository.update(item.model_copy(update={"current_version_id": version_two}))
    first_version = version_repository.get(version_one)
    second_version = version_repository.get(version_two)
    assert first_version is not None and second_version is not None
    _indexer(connection).index_version(second_version)
    _indexer(connection, FakeEmbeddingProvider(profile_two)).index_version(first_version)
    cache = SqliteEmbeddingCacheRepository(connection)
    keys = [
        embedding_cache_key("version one", profile_one),
        embedding_cache_key("version two", profile_one),
        embedding_cache_key("version one", profile_two),
    ]
    assert all(cache.get(key) is not None for key in keys)
    assert connection.execute("SELECT COUNT(*) FROM embedding_vectors").fetchone()[0] == 3

    delete_with_consent(curator, memory)

    assert connection.execute("SELECT COUNT(*) FROM embedding_vectors").fetchone()[0] == 0
    assert all(cache.get(key) is None for key in keys)


def test_deprecate_and_uncertain_keep_vectors_and_cache(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    memory, version = _ingest_and_index(connection, curator, content="kept while retired")
    cache_key = embedding_cache_key("kept while retired", FAKE_PROFILE)
    cache = SqliteEmbeddingCacheRepository(connection)
    store = SqliteEmbeddingVectorStore(connection)

    curator.mark_uncertain(memory, actor="reviewer")
    assert store.get(memory_version_id=version, profile=FAKE_PROFILE) is not None
    assert cache.get(cache_key) is not None

    curator.deprecate(memory, actor="reviewer")
    assert store.get(memory_version_id=version, profile=FAKE_PROFILE) is not None
    assert cache.get(cache_key) is not None
    hits = store.search(
        query_vector=cache.get(cache_key),  # type: ignore[arg-type]
        profile=FAKE_PROFILE,
        project_id="proj-1",
        states=(MemoryState.DEPRECATED,),
        limit=10,
    )
    assert [hit.memory_id for hit in hits] == [memory]
    default_hits = store.search(
        query_vector=cache.get(cache_key),  # type: ignore[arg-type]
        profile=FAKE_PROFILE,
        project_id="proj-1",
        limit=10,
    )
    assert default_hits == []


def test_delete_rollback_restores_vectors_cache_fts_and_state(
    connection: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    memory, version = _ingest_and_index(connection, curator, content="rollback target")
    curator.promote(memory, actor="reviewer")
    cache_key = embedding_cache_key("rollback target", FAKE_PROFILE)
    before = _snapshot(connection)

    def fail_append(self: object, event: object) -> None:
        raise RuntimeError("simulated event failure")

    monkeypatch.setattr(SqliteMemoryEventRepository, "append", fail_append)
    with pytest.raises(RuntimeError, match="simulated event failure"):
        delete_with_consent(curator, memory)

    assert _snapshot(connection) == before
    store = SqliteEmbeddingVectorStore(connection)
    assert store.get(memory_version_id=version, profile=FAKE_PROFILE) is not None
    assert SqliteEmbeddingCacheRepository(connection).get(cache_key) is not None
    fts_row = connection.execute(
        "SELECT memory_id FROM memory_fts WHERE memory_id = ?", (memory,)
    ).fetchone()
    assert fts_row is not None
    state_row = connection.execute(
        "SELECT state FROM memory_items WHERE id = ?", (memory,)
    ).fetchone()
    assert state_row is not None and state_row["state"] == MemoryState.ACTIVE.value


def test_replayed_delete_changes_nothing(connection: sqlite3.Connection) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    memory, _version = _ingest_and_index(connection, curator, content="delete once")
    approval = curator.record_delete_approval(memory, actor="reviewer", reason="cleanup")
    curator.delete(memory, approval_id=approval.id)
    before = _snapshot(connection)

    with pytest.raises(InvalidMemoryTransitionError):
        curator.delete(memory, approval_id=approval.id)

    assert _snapshot(connection) == before


def _local_embedding_hash(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def test_delete_keeps_shared_whitespace_variant_case_variant_unrelated_and_vectorless_profile(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    memory_a, _version_a = _ingest_and_index(
        connection, curator, project_id="proj-1", content="Alpha Unique"
    )
    memory_b, _version_b = _ingest_and_index(
        connection, curator, project_id="proj-2", content="Alpha Unique  \n"
    )
    _memory_c, _version_c = _ingest_and_index(
        connection, curator, project_id="proj-3", content="alpha unique"
    )
    _memory_u, _version_u = _ingest_and_index(
        connection, curator, project_id="proj-4", content="unrelated content"
    )
    vectorless_profile = _make_profile(precision="fp16")
    SqliteEmbeddingProfileRepository(connection).save(vectorless_profile)
    vectorless_provider = FakeEmbeddingProvider(vectorless_profile)
    vectorless_vector = vectorless_provider.embed_documents(["Alpha Unique"], vectorless_profile)[0]
    cache = SqliteEmbeddingCacheRepository(connection)
    shared_key = embedding_cache_key("Alpha Unique", FAKE_PROFILE)
    case_key = embedding_cache_key("alpha unique", FAKE_PROFILE)
    unrelated_key = embedding_cache_key("unrelated content", FAKE_PROFILE)
    vectorless_key = embedding_cache_key("Alpha Unique", vectorless_profile)
    assert embedding_cache_key("Alpha Unique  \n", FAKE_PROFILE) == shared_key
    cache.put(vectorless_key, vectorless_vector)
    assert all(
        cache.get(key) is not None for key in (shared_key, case_key, unrelated_key, vectorless_key)
    )

    delete_with_consent(curator, memory_a)

    assert cache.get(shared_key) is not None
    assert cache.get(case_key) is not None
    assert cache.get(unrelated_key) is not None
    assert cache.get(vectorless_key) is not None

    delete_with_consent(curator, memory_b)

    assert cache.get(shared_key) is None
    assert cache.get(vectorless_key) is None
    assert cache.get(case_key) is not None
    assert cache.get(unrelated_key) is not None


def test_delete_uses_indexed_content_hash_lookup_at_scale(
    connection: sqlite3.Connection,
) -> None:
    total = 20000
    now = "2026-01-01T00:00:00+00:00"
    with transaction(connection):
        connection.executemany(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence,
                content_hash, current_version_id, created_at, updated_at
            ) VALUES (?, 'default', 'bulk', 'PROJECT_MEMORY', 'ACTIVE', 'MEDIUM', ?, NULL, ?, ?)
            """,
            ((f"other-memory-{index}", f"hash-{index}", now, now) for index in range(total)),
        )
        connection.executemany(
            """
            INSERT INTO memory_versions (
                id, tenant_id, project_id, memory_id, version_number,
                content, content_hash, embedding_content_hash, actor, created_at
            ) VALUES (?, 'default', 'bulk', ?, 1, ?, ?, ?, 'bulk', ?)
            """,
            (
                (
                    f"other-version-{index}",
                    f"other-memory-{index}",
                    f"corpus content {index}",
                    f"hash-{index}",
                    _local_embedding_hash(f"corpus content {index}"),
                    now,
                )
                for index in range(total)
            ),
        )
        connection.executemany(
            "UPDATE memory_items SET current_version_id = ? WHERE id = ?",
            ((f"other-version-{index}", f"other-memory-{index}") for index in range(total)),
        )
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    memory_id, _version_id = _ingest_and_index(
        connection, curator, project_id="bulk", content="target unique content"
    )
    target_hash = _local_embedding_hash("target unique content")
    plan_rows = connection.execute(
        """
        EXPLAIN QUERY PLAN
        SELECT 1 FROM memory_versions AS mv
        JOIN memory_items AS mi ON mi.id = mv.memory_id
        WHERE mv.embedding_content_hash = ?
          AND mv.memory_id <> ?
          AND mi.state <> 'DELETED'
        LIMIT 1
        """,
        (target_hash, memory_id),
    ).fetchall()
    plan = " ".join(str(row["detail"]) for row in plan_rows)
    assert "idx_memory_versions_embedding_hash" in plan

    started = time.perf_counter()
    deleted = delete_with_consent(curator, memory_id)
    elapsed = time.perf_counter() - started

    assert deleted.state is MemoryState.DELETED
    assert elapsed < 2.0
    assert (
        connection.execute(
            "SELECT COUNT(*) FROM memory_versions WHERE memory_id = ?", (memory_id,)
        ).fetchone()[0]
        == 0
    )
