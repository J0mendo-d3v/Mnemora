"""Migration tests for 0012 memory reappearance after DELETED (R-B8)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, MigrationError, apply_migrations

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


def _assert_migration_13_applied(connection: sqlite3.Connection) -> None:
    row = connection.execute("SELECT name FROM schema_migrations WHERE version = 13").fetchone()
    assert row is not None
    assert str(row[0]) == "memory_deletion"


def test_memory_reappearance_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = connect(tmp_path / "fresh.db", busy_timeout_ms=1000)
    try:
        state = apply_migrations(connection)

        assert state.applied_count >= 13
        assert state.latest_version >= 13
        _assert_migration_13_applied(connection)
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

        assert state.applied_count >= 13
        assert state.latest_version >= 13
        _assert_migration_13_applied(connection)
        after = _snapshot(connection)
        assert {
            key: value
            for key, value in after.items()
            if key not in ("memory_items", "memory_evidence")
        } == {
            key: value
            for key, value in before.items()
            if key not in ("memory_items", "memory_evidence")
        }
        assert after["memory_evidence"] == [
            (*row, "UNTRUSTED") for row in before["memory_evidence"]
        ]
        assert [row[:10] for row in after["memory_items"]] == before["memory_items"]
        assert all(
            row[10] == "fact" and row[11:] == (None, None, None, None, None, "UNTRUSTED")
            for row in after["memory_items"]
        )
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
        first = apply_migrations(connection)
        assert first.latest_version >= 13
        _assert_migration_13_applied(connection)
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

        assert second.applied_count >= 13
        assert second.latest_version >= 13
        _assert_migration_13_applied(connection)
        assert [
            tuple(row)
            for row in connection.execute(
                "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version"
            )
        ] == migration_rows
        assert snapshot_with_reappearance == _snapshot(connection)
        assert after_first["memory_versions"] == snapshot_with_reappearance["memory_versions"]
        assert snapshot_with_reappearance["memory_items"][0][:10] == before_deleted[0]
        assert snapshot_with_reappearance["memory_items"][0][10:] == (
            "fact",
            None,
            None,
            None,
            None,
            None,
            "UNTRUSTED",
        )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            _insert_item(connection, "active-duplicate", state="ACTIVE", content_hash="hash-shared")
    finally:
        connection.close()


def _base_migrations_dir(tmp_path: Path) -> Path:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir(parents=True)
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)
    return base_dir


def _foreign_keys(connection: sqlite3.Connection) -> int:
    row = connection.execute("PRAGMA foreign_keys").fetchone()
    assert row is not None
    return int(row[0])


def test_memory_reappearance_migration_ignores_unrelated_pre_existing_orphan(
    tmp_path: Path,
) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    connection = connect(tmp_path / "unrelated-orphan.db", busy_timeout_ms=1000)
    try:
        apply_migrations(connection, migrations_dir=base_dir)
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute(
            """
            INSERT INTO code_files (
                tenant_id, project_id, relative_path, language, size, sha256,
                status, error, mtime_ns, indexed_at, resolution_pending
            ) VALUES (
                'default', 'orphan-project', 'missing.py', 'python', 0, ?,
                'INDEXED', NULL, NULL, ?, 0
            )
            """,
            ("0" * 64, NOW),
        )
        connection.execute("PRAGMA foreign_keys = ON")

        state = apply_migrations(connection)

        assert state.latest_version >= 13
        _assert_migration_13_applied(connection)
        assert _foreign_keys(connection) == 1
        assert connection.execute("PRAGMA foreign_key_check(code_files)").fetchall() != []
        orphan = connection.execute(
            "SELECT relative_path FROM code_files WHERE project_id = 'orphan-project'"
        ).fetchone()
        assert orphan is not None
        assert str(orphan[0]) == "missing.py"
    finally:
        connection.close()


def test_memory_reappearance_migration_aborts_on_new_child_violation_and_rolls_back(
    tmp_path: Path,
) -> None:
    base_only = _base_migrations_dir(tmp_path / "base-only")
    migration_dir = _base_migrations_dir(tmp_path / "forced")
    migration_path = migration_dir / "0012_memory_reappearance.sql"
    migration_path.write_text(
        (MIGRATIONS_DIR / migration_path.name).read_text(encoding="utf-8")
        + """
INSERT INTO memory_versions (
    id, tenant_id, project_id, memory_id, version_number,
    content, content_hash, actor, created_at
) VALUES (
    'forced-orphan-version', 'default', 'proj-1', 'missing-memory', 1,
    'orphan', 'orphan-hash', 'developer', '2026-01-01T00:00:00+00:00'
);
""",
        encoding="utf-8",
    )
    connection = connect(tmp_path / "forced-violation.db", busy_timeout_ms=1000)
    try:
        apply_migrations(connection, migrations_dir=base_only)
        _insert_item(connection, "active-1", state="ACTIVE", content_hash="hash-active")
        _insert_lineage(
            connection,
            "active-1",
            content="active content",
            content_hash="hash-active",
            with_fts=True,
        )
        before_schema = _schema_objects(connection)
        before_snapshot = _snapshot(connection)

        with pytest.raises(MigrationError) as excinfo:
            apply_migrations(connection, migrations_dir=migration_dir)

        message = str(excinfo.value)
        assert "memory_versions" in message
        assert _foreign_keys(connection) == 1
        assert _schema_objects(connection) == before_schema
        assert _snapshot(connection) == before_snapshot
        assert not connection.execute(
            "SELECT 1 FROM memory_versions WHERE id = 'forced-orphan-version'"
        ).fetchall()
        latest = connection.execute(
            "SELECT version, name FROM schema_migrations ORDER BY version DESC LIMIT 1"
        ).fetchone()
        assert latest is not None
        assert (int(latest[0]), str(latest[1])) == (11, "capture")
    finally:
        connection.close()


@pytest.mark.parametrize("starting_foreign_keys", [1, 0])
def test_memory_reappearance_migration_restores_previous_foreign_keys_setting(
    tmp_path: Path, starting_foreign_keys: int
) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    connection = connect(tmp_path / f"fk-{starting_foreign_keys}.db", busy_timeout_ms=1000)
    try:
        apply_migrations(connection, migrations_dir=base_dir)
        connection.execute(f"PRAGMA foreign_keys = {'ON' if starting_foreign_keys else 'OFF'}")
        assert _foreign_keys(connection) == starting_foreign_keys

        state = apply_migrations(connection)

        assert state.latest_version >= 13
        _assert_migration_13_applied(connection)
        assert _foreign_keys(connection) == starting_foreign_keys
    finally:
        connection.close()


def test_memory_reappearance_migration_ignores_pre_existing_orphan_inside_rebuilt_table(
    tmp_path: Path,
) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    connection = connect(tmp_path / "rebuilt-orphan.db", busy_timeout_ms=1000)
    try:
        apply_migrations(connection, migrations_dir=base_dir)
        connection.execute("PRAGMA foreign_keys = OFF")
        _insert_item(connection, "removed", state="ACTIVE", content_hash="hash-removed")
        connection.execute(
            _item_sql(),
            ("orphan-item", "ACTIVE", "hash-orphan", "missing-version", NOW, NOW),
        )
        connection.execute("DELETE FROM memory_items WHERE id = 'removed'")
        before_violations = connection.execute("PRAGMA foreign_key_check(memory_items)").fetchall()
        assert len(before_violations) == 1
        connection.execute("PRAGMA foreign_keys = ON")

        state = apply_migrations(connection)

        assert state.latest_version >= 13
        _assert_migration_13_applied(connection)
        assert _foreign_keys(connection) == 1
        after_violations = connection.execute("PRAGMA foreign_key_check(memory_items)").fetchall()
        assert len(after_violations) == 1
        assert str(after_violations[0][2]) == "memory_versions"
        orphan = connection.execute(
            "SELECT id, current_version_id FROM memory_items WHERE rowid = ?",
            (int(after_violations[0][1]),),
        ).fetchone()
        assert orphan is not None
        assert str(orphan[0]) == "orphan-item"
        assert str(orphan[1]) == "missing-version"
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
        upgraded_state = apply_migrations(upgraded)
        assert upgraded_state.latest_version >= 13
        _assert_migration_13_applied(upgraded)
        assert _schema_objects(upgraded) == _schema_objects(fresh)
    finally:
        fresh.close()
        upgraded.close()
