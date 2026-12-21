"""Migration tests for 0012 memory reappearance after DELETED (R-B8)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations

NOW = "2026-01-01T00:00:00+00:00"
BASE_MIGRATIONS = tuple(
    sorted(path.name for path in MIGRATIONS_DIR.glob("*.sql") if path.name[:4] <= "0011")
)
MEMORY_TABLES = (
    "memory_items",
    "memory_versions",
    "memory_sources",
    "memory_evidence",
    "memory_events",
    "memory_idempotency",
    "memory_fts",
)


def _item_sql() -> str:
    return """
        INSERT INTO memory_items (
            id, tenant_id, project_id, memory_type, state, confidence, content_hash,
            current_version_id, created_at, updated_at
        ) VALUES (?, 'default', 'proj-1', 'PROJECT_MEMORY', ?, 'MEDIUM', ?, ?, ?, ?)
    """


def _insert_item(
    connection: sqlite3.Connection,
    item_id: str,
    *,
    state: str,
    content_hash: str,
) -> None:
    connection.execute(_item_sql(), (item_id, state, content_hash, None, NOW, NOW))


def _insert_lineage(
    connection: sqlite3.Connection,
    item_id: str,
    *,
    content: str,
    content_hash: str,
    with_fts: bool,
) -> None:
    version_id = f"version-{item_id}"
    connection.execute(
        """
        INSERT INTO memory_versions (
            id, tenant_id, project_id, memory_id, version_number,
            content, content_hash, actor, created_at
        ) VALUES (?, 'default', 'proj-1', ?, 1, ?, ?, 'developer', ?)
        """,
        (version_id, item_id, content, content_hash, NOW),
    )
    connection.execute(
        "UPDATE memory_items SET current_version_id = ? WHERE id = ?",
        (version_id, item_id),
    )
    connection.execute(
        """
        INSERT INTO memory_sources (
            id, tenant_id, project_id, memory_id, source_type, actor, session_id,
            harness, artifact_ref, created_at
        ) VALUES (?, 'default', 'proj-1', ?, 'session', 'developer', 'session-1',
                  'pi', 'artifact-1', ?)
        """,
        (f"source-{item_id}", item_id, NOW),
    )
    connection.execute(
        """
        INSERT INTO memory_evidence (
            id, tenant_id, project_id, memory_id, source_id, evidence_type,
            reference, created_at
        ) VALUES (?, 'default', 'proj-1', ?, ?, 'artifact', 'artifact-1', ?)
        """,
        (f"evidence-{item_id}", item_id, f"source-{item_id}", NOW),
    )
    connection.execute(
        """
        INSERT INTO memory_events (
            id, tenant_id, project_id, memory_id, event_type, actor,
            confidence, evidence_refs, payload, created_at
        ) VALUES (?, 'default', 'proj-1', ?, 'MEMORY_CREATED', 'developer',
                  'MEDIUM', '["artifact-1"]', '{}', ?)
        """,
        (f"event-{item_id}", item_id, NOW),
    )
    connection.execute(
        """
        INSERT INTO memory_idempotency (
            id, tenant_id, project_id, idempotency_key, memory_id, version_id,
            created, state, created_at
        ) VALUES (?, 'default', 'proj-1', ?, ?, ?, 1, ?, ?)
        """,
        (
            f"idem-{item_id}",
            f"key-{item_id}",
            item_id,
            version_id,
            "DELETED" if not with_fts else "ACTIVE",
            NOW,
        ),
    )
    if with_fts:
        connection.execute(
            """
            INSERT INTO memory_fts (memory_id, tenant_id, project_id, state, content)
            VALUES (?, 'default', 'proj-1', 'ACTIVE', ?)
            """,
            (item_id, content),
        )


def _snapshot(connection: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    snapshot: dict[str, list[tuple[object, ...]]] = {}
    for table in MEMORY_TABLES:
        rows = connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
        snapshot[table] = [tuple(row) for row in rows]
    return snapshot


def _schema_objects(connection: sqlite3.Connection) -> dict[str, str]:
    rows = connection.execute(
        """
        SELECT type, name, sql FROM sqlite_master
        WHERE sql IS NOT NULL AND (tbl_name LIKE 'memory_%' OR name LIKE 'idx_memory_%')
        ORDER BY type, name
        """
    ).fetchall()
    return {f"{row['type']}:{row['name']}": str(row["sql"]) for row in rows}


def test_memory_reappearance_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = connect(tmp_path / "fresh.db", busy_timeout_ms=1000)
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 12
        assert state.latest_version == 12
        assert state.latest_name == "memory_reappearance"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        items_sql = str(
            connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'memory_items'"
            ).fetchone()[0]
        )
        assert "UNIQUE (tenant_id, project_id, memory_type, content_hash)" not in items_sql
        indexes = {
            str(row["name"]): str(row["sql"])
            for row in connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index' "
                "AND tbl_name = 'memory_items' AND sql IS NOT NULL"
            ).fetchall()
        }
        assert any(
            "UNIQUE INDEX" in sql.upper() and "WHERE state <> 'DELETED'" in sql
            for sql in indexes.values()
        )

        _insert_item(connection, "deleted-1", state="DELETED", content_hash="hash-shared")
        _insert_item(connection, "deleted-2", state="DELETED", content_hash="hash-shared")
        _insert_item(connection, "active-1", state="ACTIVE", content_hash="hash-shared")
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            _insert_item(connection, "active-2", state="CANDIDATE", content_hash="hash-shared")
        assert sorted(str(row[0]) for row in connection.execute("SELECT id FROM memory_items")) == [
            "active-1",
            "deleted-1",
            "deleted-2",
        ]
    finally:
        connection.close()


def test_memory_reappearance_migration_upgrades_0011_with_active_and_deleted_data(
    tmp_path: Path,
) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    connection = connect(tmp_path / "upgrade.db", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 11
        assert base_state.latest_version == 11
        _insert_item(connection, "active-1", state="ACTIVE", content_hash="hash-active")
        _insert_lineage(
            connection,
            "active-1",
            content="active content",
            content_hash="hash-active",
            with_fts=True,
        )
        _insert_item(connection, "deleted-1", state="DELETED", content_hash="hash-deleted")
        _insert_lineage(
            connection,
            "deleted-1",
            content="deleted content",
            content_hash="hash-deleted",
            with_fts=False,
        )
        before = _snapshot(connection)

        state = apply_migrations(connection)

        assert state.applied_count == 12
        assert state.latest_version == 12
        assert state.latest_name == "memory_reappearance"
        assert _snapshot(connection) == before
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        triggers = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            ).fetchall()
        }
        assert {
            "memory_events_append_only_update",
            "memory_events_append_only_delete",
            "audit_events_append_only_update",
            "audit_events_append_only_delete",
        } <= triggers
        assert {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"
            ).fetchall()
        } >= {
            "idx_memory_items_scope",
            "idx_memory_items_state",
            "idx_memory_events_memory",
            "idx_memory_idempotency_memory",
        }
        assert (
            connection.execute("PRAGMA foreign_key_list(memory_versions)").fetchall()[0][2]
            == "memory_items"
        )

        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            _insert_item(connection, "active-duplicate", state="ACTIVE", content_hash="hash-active")
    finally:
        connection.close()


def test_memory_reappearance_migration_allows_reappearance_and_is_idempotent(
    tmp_path: Path,
) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    connection = connect(tmp_path / "idempotent.db", busy_timeout_ms=1000)
    try:
        apply_migrations(connection, migrations_dir=base_dir)
        _insert_item(connection, "deleted-1", state="DELETED", content_hash="hash-shared")
        _insert_lineage(
            connection,
            "deleted-1",
            content="deleted content",
            content_hash="hash-shared",
            with_fts=False,
        )
        before_deleted = _snapshot(connection)["memory_items"]
        assert apply_migrations(connection).latest_version == 12
        migration_rows = [
            tuple(row)
            for row in connection.execute(
                "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version"
            )
        ]
        after_first = _snapshot(connection)

        _insert_item(connection, "reappeared", state="CANDIDATE", content_hash="hash-shared")
        snapshot_with_reappearance = _snapshot(connection)

        second = apply_migrations(connection)

        assert second.applied_count == 12
        assert second.latest_version == 12
        assert [
            tuple(row)
            for row in connection.execute(
                "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version"
            )
        ] == migration_rows
        assert snapshot_with_reappearance == _snapshot(connection)
        assert after_first["memory_versions"] == snapshot_with_reappearance["memory_versions"]
        assert snapshot_with_reappearance["memory_items"][0] == before_deleted[0]
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            _insert_item(connection, "active-duplicate", state="ACTIVE", content_hash="hash-shared")
    finally:
        connection.close()


def test_memory_reappearance_schema_is_identical_from_empty_and_0011_base(tmp_path: Path) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    fresh = connect(tmp_path / "fresh.sqlite", busy_timeout_ms=1000)
    upgraded = connect(tmp_path / "upgraded.sqlite", busy_timeout_ms=1000)
    try:
        apply_migrations(fresh)
        apply_migrations(upgraded, migrations_dir=base_dir)
        assert apply_migrations(upgraded).latest_version == 12
        assert _schema_objects(upgraded) == _schema_objects(fresh)
    finally:
        fresh.close()
        upgraded.close()
