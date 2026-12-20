"""Tests for migration 0008 memory version embedding content hash (S9, D6)."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from mnemora.embeddings.normalization import normalize_text
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations

BASE_MIGRATIONS = (
    "0001_initial.sql",
    "0002_memory.sql",
    "0003_memory_idempotency.sql",
    "0004_memory_fts.sql",
    "0005_memory_idempotency_state.sql",
    "0006_embedding_cache.sql",
    "0007_embedding_vectors.sql",
)


def _embedding_hash(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def test_embedding_content_hash_migration_backfills_with_embedding_normalization(
    tmp_path: Path,
) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.latest_version == 7
        now = "2026-01-01T00:00:00+00:00"
        connection.execute(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence,
                content_hash, current_version_id, created_at, updated_at
            ) VALUES ('memory-1', 'default', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE',
                      'MEDIUM', 'hash-1', NULL, ?, ?)
            """,
            (now, now),
        )
        contents = {
            "version-1": "Alpha Unique",
            "version-2": "Alpha Unique  \n",
            "version-3": "alpha unique",
            "version-4": "cafe\u0301  ",
        }
        for index, (version_id, content) in enumerate(contents.items(), start=1):
            connection.execute(
                """
                INSERT INTO memory_versions (
                    id, tenant_id, project_id, memory_id, version_number,
                    content, content_hash, actor, created_at
                ) VALUES (?, 'default', 'proj-1', 'memory-1', ?, ?, ?, 'developer', ?)
                """,
                (version_id, index, content, f"hash-{index}", now),
            )

        state = apply_migrations(connection)

        assert state.applied_count == 8
        assert state.latest_version == 8
        assert state.latest_name == "memory_version_embedding_hash"
        rows = {
            str(row["id"]): str(row["embedding_content_hash"])
            for row in connection.execute("SELECT id, embedding_content_hash FROM memory_versions")
        }
        assert rows["version-1"] == _embedding_hash("Alpha Unique")
        assert rows["version-2"] == rows["version-1"]
        assert rows["version-3"] != rows["version-1"]
        assert rows["version-4"] == _embedding_hash("caf\u00e9")
        plan = " ".join(
            str(row["detail"])
            for row in connection.execute(
                """
                EXPLAIN QUERY PLAN
                SELECT 1 FROM memory_versions
                WHERE embedding_content_hash = ?
                """,
                (rows["version-1"],),
            ).fetchall()
        )
        assert "idx_memory_versions_embedding_hash" in plan
    finally:
        connection.close()


def test_embedding_content_hash_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 8
        assert state.latest_version == 8
        assert state.latest_name == "memory_version_embedding_hash"
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(memory_versions)")}
        assert "embedding_content_hash" in columns
    finally:
        connection.close()
