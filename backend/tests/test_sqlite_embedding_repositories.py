"""SQLite adapters for embedding profiles and the exact cache (D4, D5, S7)."""

from __future__ import annotations

import sqlite3
import struct
from collections.abc import Iterator
from pathlib import Path

import pytest

from mnemora.embeddings.cache_key import embedding_cache_key
from mnemora.embeddings.fake import FAKE_PROFILE, FakeEmbeddingProvider
from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.infra.sqlite.connection import connect, transaction
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_profiles import SqliteEmbeddingProfileRepository
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.infra.sqlite.repository import Repository


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "embeddings.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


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


def make_vector(profile: EmbeddingProfile) -> EmbeddingVector:
    values = [(index + 1) / 1000.0 for index in range(384)]
    return EmbeddingVector(profile_id=profile.profile_id, values=tuple(values))


def test_embedding_repositories_own_their_tables() -> None:
    assert issubclass(SqliteEmbeddingProfileRepository, Repository)
    assert issubclass(SqliteEmbeddingCacheRepository, Repository)
    assert SqliteEmbeddingProfileRepository.tables == ("embedding_profiles",)
    assert SqliteEmbeddingCacheRepository.tables == ("embedding_cache",)


def test_profile_repository_round_trips_and_is_idempotent(
    connection: sqlite3.Connection,
) -> None:
    repository = SqliteEmbeddingProfileRepository(connection)
    profile = make_profile()

    assert repository.get(profile.profile_id) is None
    repository.save(profile)
    repository.save(profile)

    loaded = repository.get(profile.profile_id)
    assert loaded == profile
    assert repository.get("missing-profile") is None

    row = connection.execute(
        "SELECT tenant_id, project_id, dimensions FROM embedding_profiles WHERE profile_id = ?",
        (profile.profile_id,),
    ).fetchone()
    assert tuple(row) == ("default", "default", 384)


def test_cache_repository_stores_little_endian_float32_and_deletes(
    connection: sqlite3.Connection,
) -> None:
    repository = SqliteEmbeddingCacheRepository(connection)
    profile = make_profile()
    vector = make_vector(profile)

    assert repository.get("key-1") is None
    repository.put("key-1", vector)

    loaded = repository.get("key-1")
    assert loaded == vector
    assert loaded is not None and loaded.to_bytes() == vector.to_bytes()

    row = connection.execute(
        "SELECT dimensions, vector FROM embedding_cache WHERE cache_key = 'key-1'"
    ).fetchone()
    assert row is not None
    payload = bytes(row["vector"])
    assert int(row["dimensions"]) == 384
    assert len(payload) == 384 * 4
    assert payload[:4] == struct.pack("<f", vector.values[0])

    repository.delete("key-1")
    assert repository.get("key-1") is None
    repository.delete("key-1")


def test_cache_repository_overwrites_existing_key(connection: sqlite3.Connection) -> None:
    repository = SqliteEmbeddingCacheRepository(connection)
    profile = make_profile()
    first = make_vector(profile)
    second = EmbeddingVector(profile_id=profile.profile_id, values=tuple([0.02] * 384))

    repository.put("key-1", first)
    repository.put("key-1", second)

    loaded = repository.get("key-1")
    assert loaded == second
    count = connection.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()
    assert count is not None and int(count[0]) == 1


def test_rollback_leaves_cache_repository_rows_unchanged(
    connection: sqlite3.Connection,
) -> None:
    repository = SqliteEmbeddingCacheRepository(connection)
    profile = make_profile()
    vector = make_vector(profile)
    repository.put("kept", vector)

    class Boom(RuntimeError):
        pass

    with pytest.raises(Boom), transaction(connection):
        repository.put("rolled-back", vector)
        repository.delete("kept")
        raise Boom

    assert repository.get("rolled-back") is None
    assert repository.get("kept") == vector


def test_cached_service_persists_vectors_across_connections(tmp_path: Path) -> None:
    database_path = tmp_path / "shared.db"
    provider = FakeEmbeddingProvider()
    profile = provider.get_profile()

    first_connection = connect(database_path, busy_timeout_ms=1000)
    apply_migrations(first_connection)
    try:
        cache = SqliteEmbeddingCacheRepository(first_connection)
        service = CachedEmbeddingService(provider, cache)
        vector = service.embed_documents(["Deploy uses WAL mode"], profile)[0]
        key = embedding_cache_key("Deploy uses WAL mode", profile)
        assert cache.get(key) == vector
    finally:
        first_connection.close()

    second_connection = connect(database_path, busy_timeout_ms=1000)
    try:
        cache = SqliteEmbeddingCacheRepository(second_connection)
        assert cache.get(key) == vector
    finally:
        second_connection.close()
