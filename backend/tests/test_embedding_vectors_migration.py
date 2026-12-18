"""Tests for migration 0007_embedding_vectors.sql (spec 8.4, 9; D5, D7)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect, transaction
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations

PROFILE_SQL = """
INSERT INTO embedding_profiles (
    profile_id, provider_id, model_id, model_revision, tokenizer_revision,
    runtime, precision, dimensions, normalization, task_type,
    preprocessing_version, chunking_version, created_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

ITEM_SQL = """
INSERT INTO memory_items (
    id, tenant_id, project_id, memory_type, state, confidence, content_hash,
    current_version_id, created_at, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

VERSION_SQL = """
INSERT INTO memory_versions (
    id, tenant_id, project_id, memory_id, version_number,
    content, content_hash, actor, created_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

VECTOR_SQL = """
INSERT INTO embedding_vectors (
    memory_version_id, profile_id, tenant_id, project_id,
    dimensions, vector, created_at, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""


def _table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def _insert_profile(connection: sqlite3.Connection, profile_id: str = "profile-1") -> None:
    connection.execute(
        PROFILE_SQL,
        (
            profile_id,
            "onnxruntime",
            "granite-embedding-97m-multilingual-r2",
            "a" * 40,
            "a" * 40,
            "onnxruntime-cpu",
            "int8-dynamic-quint8-avx2",
            384,
            "l2",
            "semantic_search",
            "granite-r2-nfkc-cls-l2-v1",
            "fixed-512-tokens-v1",
            "2026-01-01T00:00:00+00:00",
        ),
    )


def _insert_memory(connection: sqlite3.Connection, suffix: str = "1") -> None:
    connection.execute(
        ITEM_SQL,
        (
            f"memory-{suffix}",
            "default",
            "proj-1",
            "PROJECT_MEMORY",
            "ACTIVE",
            "MEDIUM",
            f"hash-{suffix}",
            None,
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:00:00+00:00",
        ),
    )
    connection.execute(
        VERSION_SQL,
        (
            f"version-{suffix}",
            "default",
            "proj-1",
            f"memory-{suffix}",
            1,
            "content",
            f"hash-{suffix}",
            "developer",
            "2026-01-01T00:00:00+00:00",
        ),
    )


def _insert_vector(
    connection: sqlite3.Connection,
    *,
    memory_version_id: str = "version-1",
    profile_id: str = "profile-1",
    dimensions: int = 384,
    payload: bytes | None = None,
) -> None:
    blob = payload if payload is not None else b"\x00" * (dimensions * 4)
    connection.execute(
        VECTOR_SQL,
        (
            memory_version_id,
            profile_id,
            "default",
            "proj-1",
            dimensions,
            blob,
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:00:00+00:00",
        ),
    )


def test_embedding_vectors_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 8
        assert state.latest_version == 8
        assert state.latest_name == "memory_version_embedding_hash"
        assert "embedding_vectors" in _table_names(connection)

        columns = {
            str(row[1]): bool(row[3])
            for row in connection.execute("PRAGMA table_info(embedding_vectors)").fetchall()
        }
        assert columns["tenant_id"] is True
        assert columns["project_id"] is True
        assert columns["memory_version_id"] is True
        assert columns["profile_id"] is True
        assert columns["dimensions"] is True
        assert columns["vector"] is True

        referenced = {
            str(row[2]) for row in connection.execute("PRAGMA foreign_key_list(embedding_vectors)")
        }
        assert {"memory_versions", "embedding_profiles"} <= referenced
    finally:
        connection.close()


def test_embedding_vectors_migration_applies_over_previous_base_and_preserves_data(
    tmp_path: Path,
) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in (
        "0001_initial.sql",
        "0002_memory.sql",
        "0003_memory_idempotency.sql",
        "0004_memory_fts.sql",
        "0005_memory_idempotency_state.sql",
        "0006_embedding_cache.sql",
    ):
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 6
        assert base_state.latest_version == 6
        _insert_profile(connection)
        _insert_memory(connection)
        connection.execute(
            """
            INSERT INTO embedding_cache (
                cache_key, profile_id, dimensions, vector, created_at
            ) VALUES ('key-1', 'profile-1', 384, ?, '2026-01-01T00:00:00+00:00')
            """,
            (b"\x00" * (384 * 4),),
        )

        state = apply_migrations(connection)

        assert state.applied_count == 8
        assert state.latest_version == 8
        assert state.latest_name == "memory_version_embedding_hash"
        assert "embedding_vectors" in _table_names(connection)
        assert [
            str(row[0]) for row in connection.execute("SELECT cache_key FROM embedding_cache")
        ] == ["key-1"]
        assert [str(row[0]) for row in connection.execute("SELECT id FROM memory_items")] == [
            "memory-1"
        ]
    finally:
        connection.close()


def test_embedding_vectors_constraints_and_fks_leave_data_unchanged(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        apply_migrations(connection)
        _insert_profile(connection)
        _insert_memory(connection)
        _insert_vector(connection)
        before = [tuple(row) for row in connection.execute("SELECT * FROM embedding_vectors")]

        with pytest.raises(sqlite3.IntegrityError):
            _insert_vector(connection)  # duplicate (version, profile)
        with pytest.raises(sqlite3.IntegrityError):
            _insert_vector(connection, profile_id="missing-profile")
        with pytest.raises(sqlite3.IntegrityError):
            _insert_vector(connection, memory_version_id="missing-version")
        with pytest.raises(sqlite3.IntegrityError):
            _insert_vector(
                connection,
                profile_id="profile-1",
                dimensions=768,
            )
        with pytest.raises(sqlite3.IntegrityError):
            _insert_vector(connection, profile_id="profile-1", payload=b"\x00" * 12)
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                VECTOR_SQL,
                (
                    "version-1",
                    "profile-1",
                    "default",
                    "proj-1",
                    384,
                    None,
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                ),
            )

        after = [tuple(row) for row in connection.execute("SELECT * FROM embedding_vectors")]
        assert after == before
    finally:
        connection.close()


def test_rollback_leaves_vectors_unchanged(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        apply_migrations(connection)
        _insert_profile(connection)
        _insert_memory(connection)
        _insert_vector(connection)
        before = [tuple(row) for row in connection.execute("SELECT * FROM embedding_vectors")]

        class Boom(RuntimeError):
            pass

        with pytest.raises(Boom), transaction(connection):
            connection.execute("UPDATE embedding_vectors SET vector = ?", (b"\x01" * (384 * 4),))
            connection.execute("DELETE FROM embedding_vectors")
            raise Boom

        after = [tuple(row) for row in connection.execute("SELECT * FROM embedding_vectors")]
        assert after == before
    finally:
        connection.close()
