"""Tests for the numbered SQLite migrations runner."""

import hashlib
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import (
    MIGRATIONS_DIR,
    MigrationError,
    apply_migrations,
    discover_migrations,
)

INITIAL_SQL = """
CREATE TABLE audit_events (
    id TEXT PRIMARY KEY,
    tenant_id TEXT,
    project_id TEXT,
    event_type TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

INDEX_SQL = """
CREATE INDEX idx_audit_events_project ON audit_events (project_id);
"""

ALLOWED_TABLE_PREFIXES = (
    "memory_",
    "kg_",
    "code_",
    "doc_",
    "embedding_",
    "audit_",
    "advisor_",
    "capture_",
    "spend_",
    "process_audit_",
)


def _write_migration(directory: Path, filename: str, sql: str) -> Path:
    path = directory / filename
    path.write_text(sql, encoding="utf-8")
    return path


def _migrations_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "migrations"
    directory.mkdir()
    return directory


def _applied_rows(connection: sqlite3.Connection) -> list[tuple[object, ...]]:
    rows = connection.execute(
        "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version"
    ).fetchall()
    return [tuple(row) for row in rows]


def test_apply_migrations_records_version_name_checksum_and_timestamp(tmp_path: Path) -> None:
    directory = _migrations_dir(tmp_path)
    first = _write_migration(directory, "0001_initial.sql", INITIAL_SQL)
    second = _write_migration(directory, "0002_project_index.sql", INDEX_SQL)

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        state = apply_migrations(connection, migrations_dir=directory)

        assert state.applied_count == 2
        assert state.latest_version == 2
        assert state.latest_name == "project_index"

        rows = _applied_rows(connection)
        assert [(row[0], row[1]) for row in rows] == [(1, "initial"), (2, "project_index")]
        assert rows[0][2] == hashlib.sha256(first.read_bytes()).hexdigest()
        assert rows[1][2] == hashlib.sha256(second.read_bytes()).hexdigest()
        for row in rows:
            assert datetime.fromisoformat(str(row[3])).tzinfo is not None
    finally:
        connection.close()


def test_apply_migrations_is_idempotent(tmp_path: Path) -> None:
    directory = _migrations_dir(tmp_path)
    _write_migration(directory, "0001_initial.sql", INITIAL_SQL)

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        first_state = apply_migrations(connection, migrations_dir=directory)
        applied_at_before = _applied_rows(connection)[0][3]

        second_state = apply_migrations(connection, migrations_dir=directory)

        assert second_state == first_state
        assert _applied_rows(connection)[0][3] == applied_at_before
        assert len(_applied_rows(connection)) == 1
    finally:
        connection.close()


def test_apply_migrations_fails_loudly_on_checksum_drift(tmp_path: Path) -> None:
    directory = _migrations_dir(tmp_path)
    migration = _write_migration(directory, "0001_initial.sql", INITIAL_SQL)

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        apply_migrations(connection, migrations_dir=directory)
        _write_migration(directory, "0002_project_index.sql", INDEX_SQL)
        migration.write_text(INITIAL_SQL + "\n-- tampered\n", encoding="utf-8")

        with pytest.raises(MigrationError) as excinfo:
            apply_migrations(connection, migrations_dir=directory)

        message = str(excinfo.value)
        assert message.startswith("checksum drift for migration 0001_initial: applied ")
        assert "recorded checksum differs from the packaged file" in message
        assert "restore" in message
        assert "back up" in message
        assert "memory" in message
        assert "embedding" in message
        assert "audit" in message
        assert "delete" not in message.lower()

        # Drift aborts the run: no pending migration is recorded and identity is kept.
        assert [(row[0], row[1]) for row in _applied_rows(connection)] == [(1, "initial")]
    finally:
        connection.close()


def test_failed_migration_runs_in_one_transaction(tmp_path: Path) -> None:
    directory = _migrations_dir(tmp_path)
    _write_migration(directory, "0001_initial.sql", INITIAL_SQL)
    _write_migration(
        directory,
        "0002_broken.sql",
        """
CREATE TABLE tmp_partial (id INTEGER PRIMARY KEY);
INSERT INTO table_that_does_not_exist (id) VALUES (1);
""",
    )

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        with pytest.raises(MigrationError, match="0002_broken"):
            apply_migrations(connection, migrations_dir=directory)

        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert "tmp_partial" not in tables
        assert [(row[0], row[1]) for row in _applied_rows(connection)] == [(1, "initial")]
    finally:
        connection.close()


def test_discover_migrations_rejects_malformed_filenames(tmp_path: Path) -> None:
    directory = _migrations_dir(tmp_path)
    _write_migration(directory, "0001_initial.sql", INITIAL_SQL)
    _write_migration(directory, "not_numbered.sql", INITIAL_SQL)

    with pytest.raises(MigrationError, match=r"not_numbered\.sql"):
        discover_migrations(directory)


def test_discover_migrations_rejects_duplicate_versions(tmp_path: Path) -> None:
    directory = _migrations_dir(tmp_path)
    _write_migration(directory, "0001_initial.sql", INITIAL_SQL)
    _write_migration(directory, "0001_other.sql", INITIAL_SQL)

    with pytest.raises(MigrationError, match="duplicate"):
        discover_migrations(directory)


def test_packaged_initial_migration_reserves_tenant_and_project_conventions(
    tmp_path: Path,
) -> None:
    assert (MIGRATIONS_DIR / "0001_initial.sql").is_file()

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        state = apply_migrations(connection)

        assert state.applied_count >= 1
        assert state.latest_version is not None and state.latest_version >= 1

        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(audit_events)").fetchall()
        }
        assert {"tenant_id", "project_id"} <= columns

        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        owned = tables - {"schema_migrations"}
        assert owned, "initial migration must own at least one placeholder table"
        assert all(table.startswith(ALLOWED_TABLE_PREFIXES) for table in owned)
    finally:
        connection.close()
