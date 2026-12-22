"""Migration tests for 0014 memory lifecycle schema (S12, S3, S4)."""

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


def _base_migrations_dir(tmp_path: Path, max_version: str = "0013") -> Path:
    base_dir = tmp_path / f"base-migrations-{max_version}"
    base_dir.mkdir(parents=True)
    for name in ALL_MIGRATIONS:
        if name[:4] <= max_version:
            shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)
    return base_dir


def _insert_populated_rows(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        INSERT INTO memory_items (
            id, tenant_id, project_id, memory_type, state, confidence, content_hash,
            current_version_id, created_at, updated_at
        ) VALUES (
            'memory-active', 'default', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE', 'HIGH',
            'hash-active', NULL, ?, ?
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
            'version-active', 'default', 'proj-1', 'memory-active', 1,
            'database is mysql', 'hash-active', 'developer', ?, ''
        )
        """,
        (NOW,),
    )
    connection.execute(
        "UPDATE memory_items SET current_version_id = 'version-active' WHERE id = 'memory-active'"
    )
    connection.execute(
        """
        INSERT INTO memory_sources (
            id, tenant_id, project_id, memory_id, source_type, actor, session_id,
            harness, artifact_ref, created_at
        ) VALUES (
            'source-active', 'default', 'proj-1', 'memory-active', 'session',
            'developer', 'session-1', 'pi', 'artifact-1', ?
        )
        """,
        (NOW,),
    )
    connection.execute(
        """
        INSERT INTO memory_evidence (
            id, tenant_id, project_id, memory_id, source_id, evidence_type,
            reference, created_at
        ) VALUES (
            'evidence-active', 'default', 'proj-1', 'memory-active', 'source-active',
            'artifact', 'artifact-1', ?
        )
        """,
        (NOW,),
    )
    connection.execute(
        """
        INSERT INTO memory_events (
            id, tenant_id, project_id, memory_id, event_type, actor, confidence,
            evidence_refs, payload, created_at
        ) VALUES (
            'event-active', 'default', 'proj-1', 'memory-active', 'MEMORY_CREATED',
            'developer', 'MEDIUM', '["artifact-1"]', '{}', ?
        )
        """,
        (NOW,),
    )
    connection.execute(
        """
        INSERT INTO memory_idempotency (
            id, tenant_id, project_id, idempotency_key, memory_id, version_id,
            created, state, created_at
        ) VALUES (
            'idem-active', 'default', 'proj-1', 'key-active', 'memory-active',
            'version-active', 1, 'ACTIVE', ?
        )
        """,
        (NOW,),
    )
    connection.execute(
        """
        INSERT INTO memory_fts (memory_id, tenant_id, project_id, state, content)
        VALUES ('memory-active', 'default', 'proj-1', 'ACTIVE', 'database is mysql')
        """
    )
    connection.execute(
        """
        INSERT INTO memory_items (
            id, tenant_id, project_id, memory_type, state, confidence, content_hash,
            current_version_id, created_at, updated_at
        ) VALUES (
            'memory-deleted', 'default', 'proj-1', 'PROJECT_MEMORY', 'DELETED', 'MEDIUM',
            'hash-deleted', NULL, ?, ?
        )
        """,
        (NOW, NOW),
    )


def test_memory_lifecycle_migration_proves_on_populated_v13_database(tmp_path: Path) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    connection = connect(tmp_path / "upgrade.db", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 13
        assert base_state.latest_version == 13
        _insert_populated_rows(connection)
        before_items = {
            str(row["id"]): {
                key: row[key]
                for key in (
                    "id",
                    "tenant_id",
                    "project_id",
                    "memory_type",
                    "state",
                    "confidence",
                    "content_hash",
                    "current_version_id",
                    "created_at",
                    "updated_at",
                )
            }
            for row in connection.execute("SELECT * FROM memory_items").fetchall()
        }
        before_counts = {
            table: int(
                connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # type: ignore[index]
            )
            for table in (
                "memory_items",
                "memory_versions",
                "memory_sources",
                "memory_evidence",
                "memory_events",
                "memory_idempotency",
                "memory_fts",
            )
        }

        state = apply_migrations(connection)

        assert state.applied_count == 15
        assert state.latest_version == 15
        assert state.latest_name == "memory_superseded_index"
        integrity = [tuple(row) for row in connection.execute("PRAGMA integrity_check").fetchall()]
        assert integrity == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert (
            str(
                connection.execute(
                    "SELECT checksum FROM schema_migrations WHERE version = 14"
                ).fetchone()[0]
            )
            == hashlib.sha256(
                (MIGRATIONS_DIR / "0014_memory_lifecycle.sql").read_bytes()
            ).hexdigest()
        )

        after_counts = {
            table: int(
                connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # type: ignore[index]
            )
            for table in before_counts
        }
        assert after_counts == before_counts
        rows = connection.execute("SELECT * FROM memory_items ORDER BY id").fetchall()
        assert len(rows) == len(before_items)
        for row in rows:
            memory_id = str(row["id"])
            for key, value in before_items[memory_id].items():
                assert row[key] == value
            assert row["kind"] == "fact"
            assert row["topic_key"] is None
            assert row["valid_from"] is None
            assert row["valid_to"] is None
            assert row["superseded_by"] is None

        indexes = {
            str(row["name"]): str(row["sql"])
            for row in connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index' "
                "AND tbl_name = 'memory_items' AND sql IS NOT NULL"
            ).fetchall()
        }
        assert "idx_memory_items_unique_non_deleted" not in indexes
        assert "idx_memory_items_unique_current" in indexes
        assert "state <> 'DELETED'" in indexes["idx_memory_items_unique_current"]
        assert "valid_to IS NULL" in indexes["idx_memory_items_unique_current"]
        assert "idx_memory_items_current_decision" in indexes
        decision_index = indexes["idx_memory_items_current_decision"]
        assert "kind = 'decision'" in decision_index
        assert "state = 'ACTIVE'" in decision_index
        assert "topic_key IS NOT NULL" in decision_index
    finally:
        connection.close()


def test_memory_superseded_index_migration_adds_partial_index(tmp_path: Path) -> None:
    base_dir = _base_migrations_dir(tmp_path, "0014")
    connection = connect(tmp_path / "index-upgrade.db", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 14
        assert base_state.latest_version == 14
        assert base_state.latest_name == "memory_lifecycle"

        state = apply_migrations(connection)

        assert state.applied_count == 15
        assert state.latest_version == 15
        assert state.latest_name == "memory_superseded_index"
        integrity = [tuple(row) for row in connection.execute("PRAGMA integrity_check").fetchall()]
        assert integrity == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        row = connection.execute(
            "SELECT checksum FROM schema_migrations WHERE version = 15"
        ).fetchone()
        assert row is not None
        assert (
            str(row[0])
            == hashlib.sha256(
                (MIGRATIONS_DIR / "0015_memory_superseded_index.sql").read_bytes()
            ).hexdigest()
        )
        index_row = connection.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'index' AND name = 'idx_memory_items_superseded_by'"
        ).fetchone()
        assert index_row is not None
        normalized = " ".join(str(index_row[0]).split()).lower()
        assert "on memory_items (superseded_by)" in normalized
        assert "where superseded_by is not null" in normalized
    finally:
        connection.close()


def test_memory_lifecycle_schema_enforces_kinds_validity_and_current_decisions(
    tmp_path: Path,
) -> None:
    connection = connect(tmp_path / "schema.db", busy_timeout_ms=1000)
    try:
        apply_migrations(connection)
        item_sql = """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence, content_hash,
                current_version_id, created_at, updated_at, kind, topic_key,
                valid_from, valid_to
            ) VALUES (
                ?, 'default', 'proj-1', 'PROJECT_MEMORY', ?, 'MEDIUM', ?, NULL,
                ?, ?, ?, ?, ?, ?
            )
        """
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                item_sql,
                (
                    "bad-kind",
                    "ACTIVE",
                    "hash-bad-kind",
                    NOW,
                    NOW,
                    "unknown",
                    None,
                    None,
                    None,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                item_sql,
                (
                    "bad-validity",
                    "ACTIVE",
                    "hash-bad-validity",
                    NOW,
                    NOW,
                    "fact",
                    None,
                    "2026-02-01T00:00:00.000000+00:00",
                    "2026-01-01T00:00:00.000000+00:00",
                ),
            )
        connection.execute(
            item_sql,
            (
                "decision-1",
                "ACTIVE",
                "hash-decision-1",
                NOW,
                NOW,
                "decision",
                "topic-1",
                None,
                None,
            ),
        )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            connection.execute(
                item_sql,
                (
                    "decision-2",
                    "ACTIVE",
                    "hash-decision-2",
                    NOW,
                    NOW,
                    "decision",
                    "topic-1",
                    None,
                    None,
                ),
            )
        # A closed decision frees the topic for a current decision.
        connection.execute(
            item_sql,
            (
                "decision-closed",
                "ACTIVE",
                "hash-decision-closed",
                NOW,
                NOW,
                "decision",
                "topic-2",
                "2026-01-01T00:00:00.000000+00:00",
                "2026-02-01T00:00:00.000000+00:00",
            ),
        )
        connection.execute(
            item_sql,
            (
                "decision-current",
                "ACTIVE",
                "hash-decision-current",
                NOW,
                NOW,
                "decision",
                "topic-2",
                None,
                None,
            ),
        )
        # Closed content hash can be reused while another current row owns it once.
        connection.execute(
            item_sql,
            (
                "fact-closed",
                "ACTIVE",
                "hash-repeat",
                NOW,
                NOW,
                "fact",
                None,
                "2026-01-01T00:00:00.000000+00:00",
                "2026-02-01T00:00:00.000000+00:00",
            ),
        )
        connection.execute(
            item_sql,
            (
                "fact-current",
                "ACTIVE",
                "hash-repeat",
                NOW,
                NOW,
                "fact",
                None,
                "2026-02-01T00:00:00.000000+00:00",
                None,
            ),
        )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            connection.execute(
                item_sql,
                (
                    "fact-duplicate",
                    "CANDIDATE",
                    "hash-repeat",
                    NOW,
                    NOW,
                    "fact",
                    None,
                    None,
                    None,
                ),
            )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
