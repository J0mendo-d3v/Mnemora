"""Migration tests for memory feedback (T16, S10, S12)."""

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


def _base_migrations_dir(tmp_path: Path, max_version: str = "0021") -> Path:
    base_dir = tmp_path / f"base-migrations-{max_version}"
    base_dir.mkdir(parents=True)
    for name in ALL_MIGRATIONS:
        if name[:4] <= max_version:
            shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)
    return base_dir


def test_memory_feedback_migration_proves_on_populated_v21_database(tmp_path: Path) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    connection = connect(tmp_path / "upgrade.db", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 21
        assert base_state.latest_version == 21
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

        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        assert [tuple(row) for row in connection.execute("PRAGMA integrity_check")] == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        checksum_row = connection.execute(
            "SELECT checksum FROM schema_migrations WHERE version = 22"
        ).fetchone()
        assert checksum_row is not None
        assert (
            str(checksum_row[0])
            == hashlib.sha256(
                (MIGRATIONS_DIR / "0022_memory_feedback.sql").read_bytes()
            ).hexdigest()
        )
        columns = {
            str(row[1]): row for row in connection.execute("PRAGMA table_info(memory_feedback)")
        }
        assert {
            "id",
            "memory_id",
            "tenant_id",
            "project_id",
            "session_id",
            "outcome",
            "source_trust",
            "created_at",
        } == set(columns)
        assert columns["tenant_id"][4] == "'default'"
        assert columns["source_trust"][4] == "'UNTRUSTED'"
        assert connection.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0] == 1

        insert_sql = """
            INSERT INTO memory_feedback (
                id, memory_id, tenant_id, project_id, session_id, outcome,
                source_trust, created_at
            ) VALUES (?, ?, 'default', 'proj-1', ?, ?, ?, ?)
        """
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            connection.execute(
                insert_sql,
                ("fb-missing", "missing-memory", "s1", "useful", "AGENT", NOW),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                insert_sql,
                ("fb-bad-outcome", "memory-1", "s1", "bored", "AGENT", NOW),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                insert_sql,
                ("fb-bad-trust", "memory-1", "s1", "useful", "ROOT", NOW),
            )
        connection.execute(
            insert_sql,
            ("fb-1", "memory-1", "s1", "useful", "USER", NOW),
        )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            connection.execute(
                insert_sql,
                ("fb-2", "memory-1", "s1", "useful", "AGENT", NOW),
            )
        connection.execute(
            insert_sql,
            ("fb-3", "memory-1", "s1", "dead_end", "AGENT", NOW),
        )
        connection.execute("DELETE FROM memory_items WHERE id = 'memory-1'")
        assert connection.execute("SELECT COUNT(*) FROM memory_feedback").fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_memory_feedback_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = connect(tmp_path / "fresh.db", busy_timeout_ms=1000)
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
