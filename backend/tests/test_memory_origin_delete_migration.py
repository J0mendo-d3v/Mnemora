"""Migration tests for memory textual evidence origin cleanup schema (S6, S12)."""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations

NOW = "2026-01-01T00:00:00.000000+00:00"
ALL_MIGRATIONS = tuple(sorted(path.name for path in MIGRATIONS_DIR.glob("*.sql")))


def _base_migrations_dir(tmp_path: Path, max_version: str = "0017") -> Path:
    base_dir = tmp_path / f"base-migrations-{max_version}"
    base_dir.mkdir(parents=True)
    for name in ALL_MIGRATIONS:
        if name[:4] <= max_version:
            shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)
    return base_dir


def test_memory_origin_delete_migration_proves_on_populated_v17_database(tmp_path: Path) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    connection = connect(tmp_path / "upgrade.db", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 17
        assert base_state.latest_version == 17
        connection.execute(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence, content_hash,
                current_version_id, created_at, updated_at, kind
            ) VALUES (
                'memory-1', 'default', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE', 'HIGH',
                'hash-1', NULL, ?, ?, 'fact'
            )
            """,
            (NOW, NOW),
        )
        connection.execute(
            """
            INSERT INTO memory_versions (
                id, tenant_id, project_id, memory_id, version_number, content,
                content_hash, actor, created_at, embedding_content_hash
            ) VALUES (
                'version-1', 'default', 'proj-1', 'memory-1', 1, 'database is mysql',
                'hash-1', 'developer', ?, ''
            )
            """,
            (NOW,),
        )
        connection.execute(
            """
            INSERT INTO memory_sources (
                id, tenant_id, project_id, memory_id, source_type, actor, session_id,
                harness, artifact_ref, created_at
            ) VALUES (
                'source-1', 'default', 'proj-1', 'memory-1', 'session', 'developer',
                'session-1', 'pi', 'artifact-1', ?
            )
            """,
            (NOW,),
        )
        connection.execute(
            """
            INSERT INTO memory_evidence (
                id, tenant_id, project_id, memory_id, source_id, evidence_type,
                reference, excerpt, created_at
            ) VALUES (
                'evidence-1', 'default', 'proj-1', 'memory-1', 'source-1', 'artifact',
                'artifact-1', 'kept excerpt text', ?
            )
            """,
            (NOW,),
        )

        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        assert [tuple(row) for row in connection.execute("PRAGMA integrity_check")] == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        row = connection.execute(
            "SELECT checksum FROM schema_migrations WHERE version = 18"
        ).fetchone()
        assert row is not None
        assert (
            str(row[0])
            == hashlib.sha256(
                (MIGRATIONS_DIR / "0018_memory_origin_delete.sql").read_bytes()
            ).hexdigest()
        )
        assert [
            tuple(evidence_row)
            for evidence_row in connection.execute(
                "SELECT reference, excerpt FROM memory_evidence"
            ).fetchall()
        ] == [("artifact-1", "kept excerpt text")]
        assert int(connection.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0]) == 1
        assert int(connection.execute("SELECT COUNT(*) FROM memory_versions").fetchone()[0]) == 1

        index_names = {
            str(index_row[0])
            for index_row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        assert "idx_memory_sources_session" in index_names
        assert "idx_memory_evidence_source" in index_names
        columns = {
            str(column_row[1])
            for column_row in connection.execute(
                "PRAGMA table_info(memory_origin_delete_idempotency)"
            ).fetchall()
        }
        assert {
            "id",
            "tenant_id",
            "project_id",
            "session_id",
            "idempotency_key",
            "actor",
            "reason",
            "result_json",
            "created_at",
        } <= columns
        insert_sql = """
            INSERT INTO memory_origin_delete_idempotency (
                id, tenant_id, project_id, session_id, idempotency_key, actor, reason,
                result_json, created_at
            ) VALUES (?, 'default', 'proj-1', 'session-1', ?, 'reviewer', 'cleanup', ?, ?)
        """
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(insert_sql, ("bad-json", "key-bad", "not-json", NOW))
        connection.execute(insert_sql, ("record-1", "key-1", "{}", NOW))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            connection.execute(insert_sql, ("record-2", "key-1", "{}", NOW))
        assert apply_migrations(connection).latest_version == 24
    finally:
        connection.close()
