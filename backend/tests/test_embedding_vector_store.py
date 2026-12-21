"""SQLite-Vector vector store adapter tests (spec 8.4, 9; D5, D7)."""

from __future__ import annotations

import itertools
import math
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from mnemora.embeddings.errors import EmbeddingProfileMismatchError
from mnemora.embeddings.fake import FAKE_PROFILE
from mnemora.embeddings.profile import EMBEDDING_DIMENSIONS, EmbeddingProfile
from mnemora.embeddings.vector_store import VectorSearchHit
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_repository import (
    SqliteMemoryItemRepository,
    SqliteMemoryVersionRepository,
)
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import MemoryItem, MemoryVersion
from mnemora.memory.enums import MemoryState, MemoryType

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CAPABILITY = issue_memory_write_capability()
_IDS = itertools.count(1)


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


def make_vector(
    profile: EmbeddingProfile,
    values: list[float] | tuple[float, ...] | None = None,
) -> EmbeddingVector:
    raw = values if values is not None else [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)
    return EmbeddingVector(
        profile_id=profile.profile_id,
        values=tuple(raw),
        dimensions=profile.dimensions,
    )


def _basis(profile: EmbeddingProfile, axis: int) -> EmbeddingVector:
    values = [0.0] * profile.dimensions
    values[axis] = 1.0
    return make_vector(profile, values)


def _add_version(
    connection: sqlite3.Connection,
    memory_id: str,
    *,
    tenant_id: str = "default",
    project_id: str = "proj-1",
    version_number: int = 1,
) -> str:
    version_id = f"{memory_id}-version-{version_number}"
    SqliteMemoryVersionRepository(connection, capability=CAPABILITY).add(
        MemoryVersion(
            id=version_id,
            tenant_id=tenant_id,
            project_id=project_id,
            memory_id=memory_id,
            version_number=version_number,
            content=f"content {memory_id} {version_number}",
            content_hash=f"hash-{memory_id}-{version_number}",
            actor="developer",
            created_at=NOW,
        )
    )
    items = SqliteMemoryItemRepository(connection, capability=CAPABILITY)
    item = items.get(memory_id)
    assert item is not None
    items.update(item.model_copy(update={"current_version_id": version_id}))
    return version_id


def _add_memory(
    connection: sqlite3.Connection,
    *,
    memory_id: str | None = None,
    tenant_id: str = "default",
    project_id: str = "proj-1",
    state: MemoryState = MemoryState.ACTIVE,
) -> tuple[str, str]:
    if memory_id is None:
        memory_id = f"memory-{next(_IDS)}"
    SqliteMemoryItemRepository(connection, capability=CAPABILITY).add(
        MemoryItem(
            id=memory_id,
            tenant_id=tenant_id,
            project_id=project_id,
            memory_type=MemoryType.PROJECT_MEMORY,
            state=state,
            content_hash=f"hash-{memory_id}-1",
            current_version_id=None,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    return memory_id, _add_version(
        connection,
        memory_id,
        tenant_id=tenant_id,
        project_id=project_id,
        version_number=1,
    )


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "vectors.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def store(connection: sqlite3.Connection) -> SqliteEmbeddingVectorStore:
    return SqliteEmbeddingVectorStore(connection)


def test_vector_store_implements_port_and_owns_tables(
    store: SqliteEmbeddingVectorStore,
) -> None:
    assert SqliteEmbeddingVectorStore.tables[0] == "embedding_vectors"
    for method in ("upsert", "get", "delete_by_memory", "search"):
        assert callable(getattr(store, method))


def test_search_ranks_exactly_like_numpy_brute_force_on_fixed_seed_vectors(
    connection: sqlite3.Connection, store: SqliteEmbeddingVectorStore
) -> None:
    profile = make_profile()
    rng = np.random.default_rng(20260101)
    count = 300
    raw = rng.standard_normal((count, EMBEDDING_DIMENSIONS)).astype(np.float32)
    vectors = (raw / np.linalg.norm(raw, axis=1, keepdims=True)).astype(np.float32)
    query_raw = rng.standard_normal(EMBEDDING_DIMENSIONS).astype(np.float32)
    query_values = (query_raw / np.linalg.norm(query_raw)).astype(np.float32)

    entries: list[tuple[str, str]] = []
    for index in range(count):
        memory_id, version_id = _add_memory(connection, memory_id=f"memory-{index:03d}")
        store.upsert(
            memory_version_id=version_id,
            vector=make_vector(profile, vectors[index]),
            profile=profile,
        )
        entries.append((memory_id, version_id))

    hits = store.search(
        query_vector=make_vector(profile, query_values),
        profile=profile,
        project_id="proj-1",
        limit=10,
    )

    reference_scores = vectors @ query_values
    order = np.argsort(-reference_scores, kind="stable")[:10]
    assert [hit.memory_version_id for hit in hits] == [entries[i][1] for i in order]
    assert [hit.memory_id for hit in hits] == [entries[i][0] for i in order]
    assert all(hit.profile_id == profile.profile_id for hit in hits)
    for hit, index in zip(hits, order, strict=True):
        assert math.isclose(hit.score, float(reference_scores[index]), abs_tol=1e-5)


def test_search_only_returns_the_current_version_of_each_memory(
    connection: sqlite3.Connection, store: SqliteEmbeddingVectorStore
) -> None:
    profile = make_profile()
    query = _basis(profile, 0)
    memory, old_version = _add_memory(connection, memory_id="memory-current")
    new_version = _add_version(connection, memory, version_number=2)
    store.upsert(memory_version_id=old_version, vector=_basis(profile, 0), profile=profile)
    store.upsert(memory_version_id=new_version, vector=_basis(profile, 1), profile=profile)

    hits = store.search(query_vector=query, profile=profile, project_id="proj-1", limit=10)

    assert [(hit.memory_id, hit.memory_version_id) for hit in hits] == [(memory, new_version)]
    assert store.get(memory_version_id=old_version, profile=profile) is not None


def test_search_filters_by_state_and_tenant_and_project(
    connection: sqlite3.Connection, store: SqliteEmbeddingVectorStore
) -> None:
    profile = make_profile()
    query = _basis(profile, 0)
    target = _add_memory(connection, memory_id="active-target")
    candidate = _add_memory(connection, memory_id="candidate", state=MemoryState.CANDIDATE)
    uncertain = _add_memory(connection, memory_id="uncertain", state=MemoryState.UNCERTAIN)
    deleted = _add_memory(connection, memory_id="deleted", state=MemoryState.DELETED)
    other_tenant = _add_memory(connection, memory_id="other-tenant", tenant_id="other")
    other_project = _add_memory(connection, memory_id="other-project", project_id="proj-2")
    for _memory_id, version_id in (
        target,
        candidate,
        uncertain,
        deleted,
        other_tenant,
        other_project,
    ):
        store.upsert(memory_version_id=version_id, vector=query, profile=profile)

    default_hits = store.search(query_vector=query, profile=profile, project_id="proj-1", limit=10)
    assert [hit.memory_id for hit in default_hits] == ["active-target"]
    assert [hit.profile_id for hit in default_hits] == [profile.profile_id]

    explicit = store.search(
        query_vector=query,
        profile=profile,
        project_id="proj-1",
        states=(MemoryState.ACTIVE, MemoryState.CANDIDATE, MemoryState.UNCERTAIN),
        limit=10,
    )
    assert {hit.memory_id for hit in explicit} == {
        "active-target",
        "candidate",
        "uncertain",
    }

    deleted_only = store.search(
        query_vector=query,
        profile=profile,
        project_id="proj-1",
        states=(MemoryState.DELETED,),
        limit=10,
    )
    assert deleted_only == []
    assert (
        store.search(
            query_vector=query,
            profile=profile,
            project_id="proj-1",
            states=(MemoryState.ACTIVE, MemoryState.DELETED),
            limit=10,
        )
        == default_hits
    )
    assert [
        hit.memory_id
        for hit in store.search(
            query_vector=query,
            profile=profile,
            tenant_id="other",
            project_id="proj-1",
            limit=10,
        )
    ] == ["other-tenant"]
    assert [
        hit.memory_id
        for hit in store.search(
            query_vector=query,
            profile=profile,
            project_id="proj-2",
            limit=10,
        )
    ] == ["other-project"]


def test_search_is_restricted_to_one_profile_and_rejects_mixing(
    connection: sqlite3.Connection, store: SqliteEmbeddingVectorStore
) -> None:
    profile_a = make_profile()
    profile_b = make_profile(precision="fp32-other")
    memory_a, version_a = _add_memory(connection, memory_id="memory-a")
    memory_b, version_b = _add_memory(connection, memory_id="memory-b")
    vector_a = _basis(profile_a, 0)
    vector_b = _basis(profile_b, 1)
    store.upsert(memory_version_id=version_a, vector=vector_a, profile=profile_a)
    store.upsert(memory_version_id=version_b, vector=vector_b, profile=profile_b)

    hits_a = store.search(query_vector=vector_a, profile=profile_a, project_id="proj-1", limit=10)
    hits_b = store.search(query_vector=vector_b, profile=profile_b, project_id="proj-1", limit=10)

    assert [(hit.memory_id, hit.memory_version_id) for hit in hits_a] == [(memory_a, version_a)]
    assert [(hit.memory_id, hit.memory_version_id) for hit in hits_b] == [(memory_b, version_b)]
    assert store.get(memory_version_id=version_a, profile=profile_a) == vector_a
    assert store.get(memory_version_id=version_a, profile=profile_b) is None

    rows_before = [tuple(row) for row in connection.execute("SELECT * FROM embedding_vectors")]
    with pytest.raises(EmbeddingProfileMismatchError):
        store.search(query_vector=vector_b, profile=profile_a, project_id="proj-1")
    with pytest.raises(EmbeddingProfileMismatchError):
        store.upsert(memory_version_id=version_a, vector=vector_b, profile=profile_a)
    wide_profile = make_profile(precision="wide", dimensions=768)
    wide_vector = EmbeddingVector(
        profile_id=wide_profile.profile_id,
        values=tuple([0.0] * 767 + [1.0]),
        dimensions=768,
    )
    with pytest.raises(EmbeddingProfileMismatchError):
        store.upsert(memory_version_id=version_a, vector=wide_vector, profile=wide_profile)
    with pytest.raises(EmbeddingProfileMismatchError):
        store.search(
            query_vector=wide_vector,
            profile=wide_profile,
            project_id="proj-1",
        )
    with pytest.raises(EmbeddingProfileMismatchError):
        store.get(memory_version_id=version_a, profile=wide_profile)

    rows_after = [tuple(row) for row in connection.execute("SELECT * FROM embedding_vectors")]
    assert rows_after == rows_before


def test_upsert_update_replaces_the_vector_and_get_round_trips(
    connection: sqlite3.Connection, store: SqliteEmbeddingVectorStore
) -> None:
    profile = make_profile()
    _memory_id, version_id = _add_memory(connection)
    first = _basis(profile, 0)
    second = _basis(profile, 1)

    store.upsert(memory_version_id=version_id, vector=first, profile=profile)
    assert store.get(memory_version_id=version_id, profile=profile) == first

    store.upsert(memory_version_id=version_id, vector=second, profile=profile)
    loaded = store.get(memory_version_id=version_id, profile=profile)

    assert loaded == second
    assert loaded is not None and loaded.to_bytes() == second.to_bytes()
    count = connection.execute("SELECT COUNT(*) FROM embedding_vectors").fetchone()
    assert count is not None and int(count[0]) == 1
    row = connection.execute(
        "SELECT vector FROM embedding_vectors WHERE memory_version_id = ?", (version_id,)
    ).fetchone()
    assert row is not None and bytes(row["vector"]) == second.to_bytes()

    hits = store.search(query_vector=second, profile=profile, project_id="proj-1", limit=10)
    assert len(hits) == 1
    assert math.isclose(hits[0].score, 1.0, abs_tol=1e-5)


def test_delete_by_memory_removes_all_versions_and_profiles_of_that_memory(
    connection: sqlite3.Connection, store: SqliteEmbeddingVectorStore
) -> None:
    profile_a = make_profile()
    profile_b = make_profile(precision="int8")
    memory, version_one = _add_memory(connection, memory_id="memory-delete")
    version_two = _add_version(connection, memory, version_number=2)
    other_memory, other_version = _add_memory(connection, memory_id="memory-keep")
    store.upsert(memory_version_id=version_one, vector=_basis(profile_a, 0), profile=profile_a)
    store.upsert(memory_version_id=version_two, vector=_basis(profile_a, 1), profile=profile_a)
    store.upsert(memory_version_id=version_one, vector=_basis(profile_b, 0), profile=profile_b)
    store.upsert(memory_version_id=other_version, vector=_basis(profile_a, 2), profile=profile_a)

    deleted = store.delete_by_memory(memory)

    assert deleted == 3
    assert store.get(memory_version_id=version_one, profile=profile_a) is None
    assert store.get(memory_version_id=version_two, profile=profile_a) is None
    assert store.get(memory_version_id=version_one, profile=profile_b) is None
    assert store.get(memory_version_id=other_version, profile=profile_a) is not None
    assert store.delete_by_memory(memory) == 0
    assert store.get(memory_version_id=other_version, profile=profile_a) is not None
    assert other_memory != memory


def test_search_survives_reopen_and_sqlite_backup_copy(tmp_path: Path) -> None:
    database_path = tmp_path / "vectors.db"
    backup_path = tmp_path / "backup.db"
    profile = make_profile()
    query = _basis(profile, 0)

    first = connect(database_path, busy_timeout_ms=1000)
    apply_migrations(first)
    try:
        first_store = SqliteEmbeddingVectorStore(first)
        for index, axis in enumerate((0, 1, 2)):
            _memory_id, version_id = _add_memory(first, memory_id=f"reopen-{index}")
            first_store.upsert(
                memory_version_id=version_id,
                vector=_basis(profile, axis),
                profile=profile,
            )
        expected = first_store.search(
            query_vector=query, profile=profile, project_id="proj-1", limit=5
        )
        expected_vector = first_store.get(memory_version_id="reopen-0-version-1", profile=profile)
        assert [hit.memory_id for hit in expected] == ["reopen-0", "reopen-1", "reopen-2"]
    finally:
        first.close()

    reopened = connect(database_path, busy_timeout_ms=1000)
    try:
        reopened_store = SqliteEmbeddingVectorStore(reopened)
        reopened_hits = reopened_store.search(
            query_vector=query, profile=profile, project_id="proj-1", limit=5
        )
        assert reopened_hits == expected
        assert (
            reopened_store.get(memory_version_id="reopen-0-version-1", profile=profile)
            == expected_vector
        )
    finally:
        reopened.close()

    source = connect(database_path, busy_timeout_ms=1000)
    target = sqlite3.connect(backup_path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()

    backup = connect(backup_path, busy_timeout_ms=1000)
    try:
        backup_store = SqliteEmbeddingVectorStore(backup)
        backup_hits = backup_store.search(
            query_vector=query, profile=profile, project_id="proj-1", limit=5
        )
        assert backup_hits == expected
        assert (
            backup_store.get(memory_version_id="reopen-0-version-1", profile=profile)
            == expected_vector
        )
    finally:
        backup.close()


def test_vector_index_metadata_can_be_dropped_and_rebuilt_from_embedding_vectors(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "vectors.db"
    profile = make_profile()
    query = _basis(profile, 0)

    first = connect(database_path, busy_timeout_ms=1000)
    apply_migrations(first)
    try:
        first_store = SqliteEmbeddingVectorStore(first)
        _memory_id, version_id = _add_memory(first, memory_id="rebuild-0")
        other_memory, other_version = _add_memory(first, memory_id="rebuild-1")
        first_store.upsert(memory_version_id=version_id, vector=_basis(profile, 0), profile=profile)
        first_store.upsert(
            memory_version_id=other_version,
            vector=_basis(profile, 1),
            profile=profile,
        )
        expected = first_store.search(
            query_vector=query, profile=profile, project_id="proj-1", limit=5
        )
        stored_before = [
            tuple(row)
            for row in first.execute(
                "SELECT memory_version_id, vector FROM embedding_vectors ORDER BY 1"
            )
        ]
        assert [hit.memory_id for hit in expected] == ["rebuild-0", "rebuild-1"]
        assert other_memory == "rebuild-1"
    finally:
        first.close()

    maintenance = connect(database_path, busy_timeout_ms=1000)
    try:
        exists = maintenance.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '_sqliteai_vector'"
        ).fetchone()
        assert exists is not None
        maintenance.execute("DROP TABLE _sqliteai_vector")
    finally:
        maintenance.close()

    rebuilt = connect(database_path, busy_timeout_ms=1000)
    try:
        rebuilt_store = SqliteEmbeddingVectorStore(rebuilt)
        rebuilt_hits: list[VectorSearchHit] = rebuilt_store.search(
            query_vector=query, profile=profile, project_id="proj-1", limit=5
        )
        assert rebuilt_hits == expected
        stored_after = [
            tuple(row)
            for row in rebuilt.execute(
                "SELECT memory_version_id, vector FROM embedding_vectors ORDER BY 1"
            )
        ]
        assert stored_after == stored_before
        recreated = rebuilt.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '_sqliteai_vector'"
        ).fetchone()
        assert recreated is not None
    finally:
        rebuilt.close()
