"""Tests for migration 0002_memory.sql (spec 7.5, 19.1)."""

import shutil
import sqlite3
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations
from mnemora.retrieval.models import SearchQuery
from mnemora.retrieval.service import RetrievalService

MEMORY_TABLES = (
    "memory_items",
    "memory_versions",
    "memory_sources",
    "memory_evidence",
    "memory_events",
)

ITEM_SQL = """
INSERT INTO memory_items (
    id, tenant_id, project_id, memory_type, state, confidence, content_hash,
    current_version_id, created_at, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def _table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def _insert_valid_item(
    connection: sqlite3.Connection,
    item_id: str = "memory-1",
    *,
    state: str = "CANDIDATE",
    memory_type: str = "PROJECT_MEMORY",
    confidence: str = "MEDIUM",
) -> None:
    connection.execute(
        ITEM_SQL,
        (
            item_id,
            "default",
            "proj-1",
            memory_type,
            state,
            confidence,
            f"hash-{item_id}",
            None,
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:00:00+00:00",
        ),
    )


def test_memory_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 8
        assert state.latest_version == 8
        assert state.latest_name == "memory_version_embedding_hash"
        assert set(MEMORY_TABLES) <= _table_names(connection)
        assert "memory_fts" in _table_names(connection)

        for table in MEMORY_TABLES:
            columns = {
                str(row[1]): bool(row[3])
                for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
            }
            assert columns["tenant_id"] is True
            assert columns["project_id"] is True

        triggers = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            ).fetchall()
        }
        assert "memory_events_append_only_update" in triggers
        assert "memory_events_append_only_delete" in triggers
    finally:
        connection.close()


def test_memory_migration_applies_over_0001_base_and_preserves_data(tmp_path: Path) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    shutil.copyfile(
        MIGRATIONS_DIR / "0001_initial.sql",
        base_dir / "0001_initial.sql",
    )

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 1
        assert base_state.latest_version == 1
        connection.execute(
            """
            INSERT INTO audit_events (id, tenant_id, project_id, event_type, created_at)
            VALUES ('evt-1', 'default', 'proj-1', 'startup', '2026-01-01T00:00:00+00:00')
            """
        )

        state = apply_migrations(connection)

        assert state.applied_count == 8
        assert state.latest_version == 8
        assert state.latest_name == "memory_version_embedding_hash"
        assert set(MEMORY_TABLES) <= _table_names(connection)
        assert "memory_fts" in _table_names(connection)
        audit_ids = [
            str(row[0]) for row in connection.execute("SELECT id FROM audit_events").fetchall()
        ]
        assert audit_ids == ["evt-1"]
    finally:
        connection.close()


def test_memory_fts_migration_backfills_current_versions_and_skips_deleted(
    tmp_path: Path,
) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in ("0001_initial.sql", "0002_memory.sql", "0003_memory_idempotency.sql"):
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.latest_version == 3
        for item_id, state, content in (
            ("memory-active", "ACTIVE", "Configuración heredada"),
            ("memory-deleted", "DELETED", "Borrado herencia"),
        ):
            _insert_valid_item(connection, item_id, state=state)
            connection.execute(
                """
                INSERT INTO memory_versions (
                    id, tenant_id, project_id, memory_id, version_number,
                    content, content_hash, actor, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"version-{item_id}",
                    "default",
                    "proj-1",
                    item_id,
                    1,
                    content,
                    f"hash-{item_id}",
                    "developer",
                    "2026-01-01T00:00:00+00:00",
                ),
            )
            connection.execute(
                "UPDATE memory_items SET current_version_id = ? WHERE id = ?",
                (f"version-{item_id}", item_id),
            )

        state = apply_migrations(connection)
        assert state.latest_version == 8

        retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection))
        matches = retrieval.search(
            SearchQuery(tenant_id="default", project_id="proj-1", query="configuracion")
        )
        assert [result.memory_id for result in matches] == ["memory-active"]
        deleted_matches = retrieval.search(
            SearchQuery(tenant_id="default", project_id="proj-1", query="borrado")
        )
        assert deleted_matches == []
    finally:
        connection.close()


def test_memory_items_unique_per_tenant_project_type_and_hash(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        apply_migrations(connection)
        _insert_valid_item(connection, "memory-1")

        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            connection.execute(
                ITEM_SQL,
                (
                    "memory-2",
                    "default",
                    "proj-1",
                    "PROJECT_MEMORY",
                    "CANDIDATE",
                    "MEDIUM",
                    "hash-memory-1",
                    None,
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                ),
            )

        assert [str(row[0]) for row in connection.execute("SELECT id FROM memory_items")] == [
            "memory-1"
        ]
    finally:
        connection.close()


def test_check_and_not_null_constraints_leave_data_unchanged(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        apply_migrations(connection)
        _insert_valid_item(connection)
        before = connection.execute("SELECT * FROM memory_items").fetchall()

        invalid_cases = [
            {"state": "UNKNOWN"},
            {"memory_type": "UNKNOWN"},
            {"confidence": "UNKNOWN"},
        ]
        for index, invalid in enumerate(invalid_cases, start=2):
            with pytest.raises(sqlite3.IntegrityError):
                _insert_valid_item(connection, f"memory-{index}", **invalid)

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                ITEM_SQL,
                (
                    "memory-null-project",
                    "default",
                    None,
                    "PROJECT_MEMORY",
                    "CANDIDATE",
                    "MEDIUM",
                    "hash-null-project",
                    None,
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                ),
            )

        after = connection.execute("SELECT * FROM memory_items").fetchall()
        assert [tuple(row) for row in after] == [tuple(row) for row in before]
    finally:
        connection.close()


def test_memory_events_are_append_only_at_database_level(tmp_path: Path) -> None:
    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        apply_migrations(connection)
        _insert_valid_item(connection)
        connection.execute(
            """
            INSERT INTO memory_events (
                id, tenant_id, project_id, memory_id, event_type, actor,
                confidence, evidence_refs, payload, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "event-1",
                "default",
                "proj-1",
                "memory-1",
                "MEMORY_CREATED",
                "curator",
                "HIGH",
                "[]",
                "{}",
                "2026-01-01T00:00:00+00:00",
            ),
        )

        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("UPDATE memory_events SET actor = 'other' WHERE id = 'event-1'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM memory_events WHERE id = 'event-1'")

        events = connection.execute("SELECT id, actor FROM memory_events").fetchall()
        assert [tuple(row) for row in events] == [("event-1", "curator")]
    finally:
        connection.close()
