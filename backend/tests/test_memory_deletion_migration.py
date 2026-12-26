"""Migration tests for 0013 memory approvals and operation idempotency (R-X3, S5)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations

NOW = "2026-01-01T00:00:00+00:00"
BASE_MIGRATIONS = tuple(
    sorted(path.name for path in MIGRATIONS_DIR.glob("*.sql") if path.name[:4] <= "0012")
)


def _base_migrations_dir(tmp_path: Path) -> Path:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir(parents=True)
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)
    return base_dir


def _schema_objects(connection: sqlite3.Connection, prefix: str) -> dict[str, str]:
    rows = connection.execute(
        """
        SELECT type, name, sql FROM sqlite_master
        WHERE sql IS NOT NULL AND name LIKE ?
        ORDER BY type, name
        """,
        (f"{prefix}%",),
    ).fetchall()
    return {f"{row['type']}:{row['name']}": str(row["sql"]) for row in rows}


def _insert_memory_item(connection: sqlite3.Connection, memory_id: str) -> None:
    connection.execute(
        """
        INSERT INTO memory_items (
            id, tenant_id, project_id, memory_type, state, confidence,
            content_hash, current_version_id, created_at, updated_at
        ) VALUES (?, 'default', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE', 'HIGH',
                  'hash-delete', NULL, ?, ?)
        """,
        (memory_id, NOW, NOW),
    )


def test_memory_deletion_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = connect(tmp_path / "fresh.db", busy_timeout_ms=1000)
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"memory_approvals", "memory_operation_idempotency"} <= tables
        triggers = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            ).fetchall()
        }
        assert {
            "memory_approvals_append_only_update",
            "memory_approvals_append_only_delete",
        } <= triggers

        connection.execute(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence,
                content_hash, current_version_id, created_at, updated_at
            ) VALUES (
                'memory-1', 'default', 'proj-1', 'PROJECT_MEMORY', 'CANDIDATE', 'MEDIUM',
                'hash-1', NULL, ?, ?
            )
            """,
            (NOW, NOW),
        )
        connection.execute(
            """
            INSERT INTO audit_events (
                id, tenant_id, project_id, event_type, payload, created_at,
                actor, action, subject_type, subject_id
            ) VALUES (
                'audit-1', 'default', 'proj-1', 'memory.delete_approved', '{}', ?,
                'approver', 'memory.delete_approved', 'memory', 'memory-1'
            )
            """,
            (NOW,),
        )
        connection.execute(
            """
            INSERT INTO memory_approvals (
                id, tenant_id, project_id, memory_id, operation, actor, reason,
                approved_at, audit_event_id
            ) VALUES (
                'approval-1', 'default', 'proj-1', 'memory-1', 'DELETE',
                'approver', 'consent', ?, 'audit-1'
            )
            """,
            (NOW,),
        )
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            connection.execute(
                """
                INSERT INTO memory_approvals (
                    id, tenant_id, project_id, memory_id, operation, actor, reason,
                    approved_at, audit_event_id
                ) VALUES (
                    'approval-2', 'default', 'proj-1', 'memory-1', 'DELETE',
                    'approver', 'consent', ?, 'missing-audit'
                )
                """,
                (NOW,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE memory_approvals SET reason = 'tampered' WHERE id = 'approval-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM memory_approvals WHERE id = 'approval-1'")
        connection.execute(
            """
            INSERT INTO memory_operation_idempotency (
                id, tenant_id, project_id, idempotency_key, operation,
                memory_id, state, approval_id, created_at
            ) VALUES (
                'op-1', 'default', 'proj-1', 'key-1', 'delete',
                'memory-1', 'DELETED', 'approval-1', ?
            )
            """,
            (NOW,),
        )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            connection.execute(
                """
                INSERT INTO memory_operation_idempotency (
                    id, tenant_id, project_id, idempotency_key, operation,
                    memory_id, state, approval_id, created_at
                ) VALUES (
                    'op-2', 'default', 'proj-1', 'key-1', 'promote',
                    'memory-1', 'ACTIVE', NULL, ?
                )
                """,
                (NOW,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute(
                """
                INSERT INTO memory_operation_idempotency (
                    id, tenant_id, project_id, idempotency_key, operation,
                    memory_id, state, approval_id, created_at
                ) VALUES (
                    'op-3', 'default', 'proj-1', 'key-3', 'unknown',
                    'memory-1', 'ACTIVE', NULL, ?
                )
                """,
                (NOW,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute(
                """
                INSERT INTO memory_operation_idempotency (
                    id, tenant_id, project_id, idempotency_key, operation,
                    memory_id, state, approval_id, created_at
                ) VALUES (
                    'op-4', 'default', 'proj-1', 'key-4', 'delete',
                    'memory-1', 'DELETED', NULL, ?
                )
                """,
                (NOW,),
            )
        connection.execute(
            """
            INSERT INTO memory_operation_idempotency (
                id, tenant_id, project_id, idempotency_key, operation,
                memory_id, state, approval_id, created_at
            ) VALUES (
                'op-5', 'default', 'proj-1', 'key-5', 'promote',
                'memory-1', 'ACTIVE', NULL, ?
            )
            """,
            (NOW,),
        )
    finally:
        connection.close()


def test_memory_deletion_migration_upgrades_0012_and_is_idempotent(tmp_path: Path) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    connection = connect(tmp_path / "upgrade.db", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 12
        assert base_state.latest_version == 12
        assert base_state.latest_name == "memory_reappearance"
        _insert_memory_item(connection, "existing-memory")
        before_rows = [
            tuple(row)
            for row in connection.execute(
                "SELECT * FROM memory_items WHERE id = 'existing-memory'"
            ).fetchall()
        ]

        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        after_rows = [
            tuple(row)
            for row in connection.execute(
                "SELECT * FROM memory_items WHERE id = 'existing-memory'"
            ).fetchall()
        ]
        assert [row[:10] for row in after_rows] == before_rows
        assert after_rows[0][10:] == (
            "fact",
            None,
            None,
            None,
            None,
            None,
            "UNTRUSTED",
        )
        migration_rows = [
            tuple(row)
            for row in connection.execute(
                "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version"
            ).fetchall()
        ]
        before_second = {
            table: [
                tuple(row)
                for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            ]
            for table in ("memory_items", "memory_approvals", "memory_operation_idempotency")
        }

        second = apply_migrations(connection)

        assert second.applied_count == 24
        assert second.latest_version == 24
        assert [
            tuple(row)
            for row in connection.execute(
                "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version"
            ).fetchall()
        ] == migration_rows
        assert {
            table: [
                tuple(row)
                for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            ]
            for table in ("memory_items", "memory_approvals", "memory_operation_idempotency")
        } == before_second
    finally:
        connection.close()


def test_memory_deletion_schema_is_identical_from_empty_and_0012_base(tmp_path: Path) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    fresh = connect(tmp_path / "fresh.sqlite", busy_timeout_ms=1000)
    upgraded = connect(tmp_path / "upgraded.sqlite", busy_timeout_ms=1000)
    try:
        apply_migrations(fresh)
        apply_migrations(upgraded, migrations_dir=base_dir)
        apply_migrations(upgraded)
        for prefix in ("memory_approvals", "memory_operation_idempotency", "idx_memory_"):
            assert _schema_objects(upgraded, prefix) == _schema_objects(fresh, prefix)
    finally:
        fresh.close()
        upgraded.close()
