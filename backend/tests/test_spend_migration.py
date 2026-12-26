"""Tests for migration 0023_spend_ledger.sql (W1, S2, S8)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations
from spend_support import (
    NOW,
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    SESSION,
    TENANT,
    insert_ledger_row,
    insert_refusal_row,
    ledger_rows,
    open_database,
)

EXPECTED_COLUMNS = {
    "tenant_id",
    "project_id",
    "entry_id",
    "session_id",
    "source",
    "feature",
    "reason_code",
    "estimated_tokens",
    "actual_tokens",
    "used",
    "created_at",
}
EXPECTED_INDEXES = {
    "idx_spend_ledger_scope_created",
    "idx_spend_ledger_session",
    "idx_spend_refusals_scope_created",
}
BASE_MIGRATIONS = tuple(
    sorted(path.name for path in MIGRATIONS_DIR.glob("*.sql") if path.name[:4] <= "0022")
)


def _table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def _index_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def _trigger_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall()
    return {str(row[0]) for row in rows}


def test_spend_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        assert {"spend_ledger", "spend_refusals"} <= _table_names(connection)
        assert _index_names(connection) >= EXPECTED_INDEXES
        ledger_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(spend_ledger)")
        }
        assert set(ledger_columns) == EXPECTED_COLUMNS
        assert "content" not in ledger_columns
        assert "text" not in ledger_columns
        columns = {
            str(row[1]): row for row in connection.execute("PRAGMA table_info(spend_ledger)")
        }
        assert columns["tenant_id"][4] == "'default'"
        refusal_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(spend_refusals)")
        }
        assert {"tenant_id", "project_id", "refusal_code", "created_at"} <= refusal_columns
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_spend_migration_upgrades_0022_base_preserving_data(tmp_path: Path) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 22
        assert base_state.latest_version == 22
        connection.execute(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence, content_hash,
                current_version_id, created_at, updated_at, kind
            ) VALUES ('memory-1', 'default', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE', 'HIGH',
                      'hash-1', NULL, ?, ?, 'fact')
            """,
            (NOW, NOW),
        )

        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        assert [str(row[0]) for row in connection.execute("SELECT id FROM memory_items")] == [
            "memory-1"
        ]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_spend_timestamps_reject_non_canonical_raw_writes(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_ledger_row(connection)
        insert_refusal_row(connection)
        for bad in (
            "2026-02-03T00:00:00+00:00",
            "2026-02-03T02:00:00.000000+02:00",
            "2026-02-03T00:00:00.000000Z",
            "2026-02-03 00:00:00.000000+00:00",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                insert_ledger_row(connection, entry_id="bad", created_at=bad)
            with pytest.raises(sqlite3.IntegrityError):
                insert_refusal_row(connection, created_at=bad)
        assert len(ledger_rows(connection)) == 1
    finally:
        connection.close()


def test_spend_checks_reject_invalid_source_reason_and_values(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_ledger_row(connection)
        before = ledger_rows(connection)
        invalid_overrides: list[dict[str, object]] = [
            {"entry_id": "bad-source", "source": "free_text"},
            {"entry_id": "bad-tokens", "estimated_tokens": -1},
            {"entry_id": "bad-actual", "actual_tokens": -1},
            {"entry_id": "bad-used", "used": 2},
            {"entry_id": "bad-session", "session_id": "bad session"},
            {"entry_id": "bad-feature", "feature": "bad feature"},
            {"entry_id": "bad-reason", "reason_code": "not a code"},
            {"entry_id": "", "source": "injection"},
        ]
        for overrides in invalid_overrides:
            with pytest.raises(sqlite3.IntegrityError):
                insert_ledger_row(connection, **overrides)  # type: ignore[arg-type]
        with pytest.raises(sqlite3.IntegrityError):
            insert_refusal_row(connection, refusal_code="not allowed")
        assert ledger_rows(connection) == before
    finally:
        connection.close()


def test_spend_ledger_is_deletable_and_scoped_for_purge(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_ledger_row(connection, entry_id="e1", session_id=SESSION)
        insert_ledger_row(connection, entry_id="e2", session_id="session-2")
        insert_ledger_row(
            connection,
            entry_id="e3",
            tenant_id=OTHER_TENANT,
            session_id=SESSION,
        )
        insert_ledger_row(
            connection,
            entry_id="e4",
            project_id=OTHER_PROJECT,
            session_id=SESSION,
        )
        spend_triggers = {name for name in _trigger_names(connection) if "spend_" in name}
        assert spend_triggers == set()

        connection.execute(
            "DELETE FROM spend_ledger WHERE tenant_id = ? AND project_id = ? AND session_id = ?",
            (TENANT, PROJECT, "session-2"),
        )
        assert [row[2] for row in ledger_rows(connection)] == ["e1", "e3", "e4"]
        connection.execute("UPDATE spend_ledger SET used = 1 WHERE entry_id = 'e1'")
        assert (
            connection.execute("SELECT used FROM spend_ledger WHERE entry_id = 'e1'").fetchone()[0]
            == 1
        )
    finally:
        connection.close()
