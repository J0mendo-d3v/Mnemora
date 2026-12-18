"""Tests for migration 0006_embedding_cache.sql (spec 8.4, 8.5; D4, D5)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect, transaction
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations

EMBEDDING_TABLES = ("embedding_profiles", "embedding_cache")

PROFILE_SQL = """
INSERT INTO embedding_profiles (
    profile_id, provider_id, model_id, model_revision, tokenizer_revision,
    runtime, precision, dimensions, normalization, task_type,
    preprocessing_version, chunking_version, created_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

CACHE_SQL = """
INSERT INTO embedding_cache (
    cache_key, profile_id, dimensions, vector, created_at
) VALUES (?, ?, ?, ?, ?)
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


def _insert_cache(
    connection: sqlite3.Connection,
    *,
    cache_key: str = "key-1",
    profile_id: str = "profile-1",
    dimensions: int = 384,
    payload: bytes | None = None,
) -> None:
    blob = payload if payload is not None else b"\x00" * (dimensions * 4)
    connection.execute(
        CACHE_SQL,
        (cache_key, profile_id, dimensions, blob, "2026-01-01T00:00:00+00:00"),
    )


def test_embedding_cache_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 8
        assert state.latest_version == 8
        assert state.latest_name == "memory_version_embedding_hash"
        assert set(EMBEDDING_TABLES) <= _table_names(connection)
        assert "embedding_vectors" in _table_names(connection)

        for table in EMBEDDING_TABLES:
            columns = {
                str(row[1]): bool(row[3])
                for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
            }
            assert columns["tenant_id"] is True
            assert columns["project_id"] is True
            assert columns["profile_id"] is True

        cache_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(embedding_cache)")
        }
        assert {"cache_key", "dimensions", "vector", "created_at"} <= cache_columns
        foreign_keys = connection.execute("PRAGMA foreign_key_list(embedding_cache)").fetchall()
        assert foreign_keys == []
    finally:
        connection.close()


def test_embedding_cache_migration_applies_over_previous_base_and_preserves_data(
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
    ):
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 5
        assert base_state.latest_version == 5
        connection.execute(
            """
            INSERT INTO audit_events (id, tenant_id, project_id, event_type, created_at)
            VALUES ('evt-1', 'default', 'proj-1', 'startup', '2026-01-01T00:00:00+00:00')
            """
        )
        connection.execute(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence, content_hash,
                current_version_id, created_at, updated_at
            ) VALUES (
                'memory-1', 'default', 'proj-1', 'PROJECT_MEMORY', 'CANDIDATE', 'MEDIUM',
                'hash-1', NULL, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'
            )
            """
        )

        state = apply_migrations(connection)

        assert state.applied_count == 8
        assert state.latest_version == 8
        assert state.latest_name == "memory_version_embedding_hash"
        assert "embedding_vectors" in _table_names(connection)
        audit_ids = [
            str(row[0]) for row in connection.execute("SELECT id FROM audit_events").fetchall()
        ]
        assert audit_ids == ["evt-1"]
        memory_ids = [
            str(row[0]) for row in connection.execute("SELECT id FROM memory_items").fetchall()
        ]
        assert memory_ids == ["memory-1"]
        assert _table_names(connection) >= set(EMBEDDING_TABLES)
    finally:
        connection.close()


def test_embedding_cache_check_constraints_leave_data_unchanged(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        apply_migrations(connection)
        _insert_profile(connection)
        _insert_cache(connection)
        profiles_before = [
            tuple(row) for row in connection.execute("SELECT * FROM embedding_profiles")
        ]
        cache_before = [tuple(row) for row in connection.execute("SELECT * FROM embedding_cache")]

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                PROFILE_SQL,
                (
                    "bad-dims",
                    "onnxruntime",
                    "granite",
                    "a" * 40,
                    "a" * 40,
                    "onnxruntime-cpu",
                    "fp32",
                    768,
                    "l2",
                    "semantic_search",
                    "pre",
                    "chunk",
                    "2026-01-01T00:00:00+00:00",
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            _insert_cache(connection, cache_key="bad-dims", dimensions=768)
        with pytest.raises(sqlite3.IntegrityError):
            _insert_cache(connection, cache_key="bad-blob", payload=b"\x00" * 12)
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                CACHE_SQL, ("null-vector", "profile-1", 384, None, "2026-01-01T00:00:00+00:00")
            )

        profiles_after = [
            tuple(row) for row in connection.execute("SELECT * FROM embedding_profiles")
        ]
        cache_after = [tuple(row) for row in connection.execute("SELECT * FROM embedding_cache")]
        assert profiles_after == profiles_before
        assert cache_after == cache_before
    finally:
        connection.close()


def test_rollback_leaves_cache_unchanged(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        apply_migrations(connection)
        _insert_profile(connection)
        _insert_cache(connection, cache_key="kept")
        before = [tuple(row) for row in connection.execute("SELECT * FROM embedding_cache")]

        class Boom(RuntimeError):
            pass

        with pytest.raises(Boom), transaction(connection):
            _insert_cache(connection, cache_key="rolled-back")
            connection.execute("DELETE FROM embedding_cache WHERE cache_key = 'kept'")
            raise Boom

        after = [tuple(row) for row in connection.execute("SELECT * FROM embedding_cache")]
        assert after == before
        assert [str(row[0]) for row in after] == ["kept"]
    finally:
        connection.close()
