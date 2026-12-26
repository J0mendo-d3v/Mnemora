"""Migration tests for code-linked memory anchors (T15, S9, S12)."""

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
SHA = "a" * 64


def _base_migrations_dir(tmp_path: Path, max_version: str = "0020") -> Path:
    base_dir = tmp_path / f"base-migrations-{max_version}"
    base_dir.mkdir(parents=True)
    for name in ALL_MIGRATIONS:
        if name[:4] <= max_version:
            shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)
    return base_dir


def test_memory_anchors_migration_proves_on_populated_v20_database(tmp_path: Path) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    connection = connect(tmp_path / "upgrade.db", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 20
        assert base_state.latest_version == 20
        connection.execute(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence, content_hash,
                current_version_id, created_at, updated_at, kind
            ) VALUES (
                'memory-1', 'default', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE', 'HIGH',
                'hash-1', NULL, ?, ?, 'decision'
            )
            """,
            (NOW, NOW),
        )

        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        assert [tuple(row) for row in connection.execute("PRAGMA integrity_check")] == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        checksum_row = connection.execute(
            "SELECT checksum FROM schema_migrations WHERE version = 21"
        ).fetchone()
        assert checksum_row is not None
        assert (
            str(checksum_row[0])
            == hashlib.sha256((MIGRATIONS_DIR / "0021_memory_anchors.sql").read_bytes()).hexdigest()
        )
        assert connection.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0] == 1

        columns = {
            str(row[1]): row for row in connection.execute("PRAGMA table_info(memory_anchors)")
        }
        assert {
            "memory_id",
            "tenant_id",
            "project_id",
            "relative_path",
            "qualified_name",
            "file_sha256",
            "created_at",
        } == set(columns)
        assert columns["tenant_id"][4] == "'default'"
        assert columns["qualified_name"][4] == "''"
        assert int(columns["qualified_name"][3]) == 1
        assert int(columns["memory_id"][5]) == 1
        primary_key = sorted(
            (int(row[5]), str(row[1]))
            for row in connection.execute("PRAGMA table_info(memory_anchors)").fetchall()
            if int(row[5]) > 0
        )
        assert [name for _, name in primary_key] == [
            "memory_id",
            "relative_path",
            "qualified_name",
        ]
        indexes = {
            str(row[1])
            for row in connection.execute(
                "SELECT type, name FROM sqlite_master WHERE type = 'index' "
                "AND tbl_name = 'memory_anchors'"
            ).fetchall()
        }
        assert any("scope" in name or "path" in name for name in indexes)

        insert_sql = """
            INSERT INTO memory_anchors (
                memory_id, tenant_id, project_id, relative_path, qualified_name,
                file_sha256, created_at
            ) VALUES (?, 'default', 'proj-1', ?, ?, ?, ?)
        """
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            connection.execute(
                insert_sql,
                ("missing-memory", "pkg/a.py", "", SHA, NOW),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                insert_sql,
                ("memory-1", "pkg/a.py", "", "short", NOW),
            )
        connection.execute(insert_sql, ("memory-1", "pkg/a.py", "", SHA, NOW))
        connection.execute(insert_sql, ("memory-1", "pkg/a.py", "pkg.app.run", SHA, NOW))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            connection.execute(insert_sql, ("memory-1", "pkg/a.py", "", SHA, NOW))

        connection.execute("DELETE FROM memory_items WHERE id = 'memory-1'")
        assert connection.execute("SELECT COUNT(*) FROM memory_anchors").fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_memory_anchors_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = connect(tmp_path / "fresh.db", busy_timeout_ms=1000)
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
