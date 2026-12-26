"""Tests for migration 0026_process_audit.sql (S2, S9, S13, S19)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations
from process_audit_support import (
    FINDING_COLUMNS,
    FINDING_ID,
    LATEST_NAME,
    LATEST_VERSION,
    NOW_TEXT,
    OTHER_PROJECT,
    OTHER_TENANT,
    PENDING_ID,
    PROCESS_AUDIT_TABLES,
    PROJECT,
    TENANT,
    finding_rows,
    insert_event_row,
    insert_finding_row,
    insert_pending_row,
    insert_session_shown_row,
    open_database,
    pending_rows,
    session_shown_rows,
)

BASE_MIGRATIONS = tuple(
    sorted(path.name for path in MIGRATIONS_DIR.glob("*.sql") if path.name[:4] <= "0025")
)
EXPECTED_COLUMNS = {
    "tenant_id",
    "project_id",
    "id",
    "rule_id",
    "location",
    "stable_key",
    "severity",
    "confidence",
    "finding_class",
    "specification_ids",
    "evidence_refs",
    "status",
    "shown_count",
    "repeat_count",
    "reverted",
    "last_shown_at",
    "created_at",
    "updated_at",
    "expires_at",
}
EXPECTED_INDEXES = {
    "idx_process_audit_findings_scope_status",
    "idx_process_audit_findings_rule",
    "idx_process_audit_events_finding",
    "idx_process_audit_events_status",
    "idx_process_audit_pending_open",
    "idx_process_audit_pending_scope",
    "idx_process_audit_session_shown_scope",
}
EXPECTED_TRIGGERS = {
    "process_audit_events_append_only_update",
    "process_audit_events_append_only_delete",
}
NON_CANONICAL_TIMESTAMPS = (
    "2026-02-03T00:00:00+00:00",
    "2026-02-03T02:00:00.000000+02:00",
    "2026-02-03T00:00:00.000000Z",
    "2026-02-03 00:00:00.000000+00:00",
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


def test_process_audit_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        state = apply_migrations(connection)

        assert state.applied_count == LATEST_VERSION
        assert state.latest_version == LATEST_VERSION
        assert state.latest_name == LATEST_NAME
        assert set(PROCESS_AUDIT_TABLES) <= _table_names(connection)
        assert _index_names(connection) >= EXPECTED_INDEXES
        assert _trigger_names(connection) >= EXPECTED_TRIGGERS

        columns = {
            str(row[1]): row
            for row in connection.execute("PRAGMA table_info(process_audit_findings)")
        }
        assert set(columns) == EXPECTED_COLUMNS
        assert "content" not in columns
        assert "text" not in columns
        assert "body" not in columns
        assert columns["tenant_id"][4] == "'default'"
        assert columns["severity"][3] == 1
        assert columns["confidence"][3] == 1
        assert columns["finding_class"][3] == 1
        assert columns["status"][3] == 1

        event_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(process_audit_events)")
        }
        assert {
            "tenant_id",
            "project_id",
            "finding_id",
            "from_status",
            "to_status",
            "actor_kind",
            "reason",
            "evidence_ref",
            "created_at",
        } <= event_columns
        assert "content" not in event_columns

        pending_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(process_audit_pending)")
        }
        assert {
            "tenant_id",
            "project_id",
            "id",
            "item_key",
            "title",
            "source",
            "opened_at",
            "last_shown_at",
            "backoff_stage",
            "closed_at",
            "closure_ref",
            "waived_by",
            "waiver_reason",
        } <= pending_columns
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_process_audit_migration_upgrades_0025_base_preserving_data(tmp_path: Path) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    connection = connect(tmp_path / "db.sqlite", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 25
        assert base_state.latest_version == 25
        connection.execute(
            """
            INSERT INTO spend_ledger (
                tenant_id, project_id, entry_id, session_id, source, feature,
                reason_code, estimated_tokens, actual_tokens, used, created_at
            ) VALUES (?, ?, 'entry-1', 'session-1', 'injection', 'session_index',
                      'session_start_index', 100, NULL, NULL, ?)
            """,
            (TENANT, PROJECT, NOW_TEXT),
        )

        state = apply_migrations(connection)

        assert state.applied_count == LATEST_VERSION
        assert state.latest_version == LATEST_VERSION
        assert state.latest_name == LATEST_NAME
        assert set(PROCESS_AUDIT_TABLES) <= _table_names(connection)
        assert [str(row[0]) for row in connection.execute("SELECT entry_id FROM spend_ledger")] == [
            "entry-1"
        ]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_process_audit_checks_reject_invalid_enums_and_json(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_finding_row(connection)
        before = finding_rows(connection)
        invalid_overrides: list[dict[str, object]] = [
            {"finding_id": "bad-severity", "stable_key": "k-1", "severity": "critical"},
            {"finding_id": "bad-confidence", "stable_key": "k-2", "confidence": "certain"},
            {"finding_id": "bad-class", "stable_key": "k-3", "finding_class": "opinion"},
            {"finding_id": "bad-status", "stable_key": "k-4", "status": "resolved"},
            {"finding_id": "bad-reverted", "stable_key": "k-5", "reverted": 2},
            {"finding_id": "bad-shown", "stable_key": "k-6", "shown_count": -1},
            {"finding_id": "bad-specs", "stable_key": "k-7", "specification_ids": "not-json"},
            {"finding_id": "bad-spec-type", "stable_key": "k-8", "specification_ids": "{}"},
            {"finding_id": "bad-refs", "stable_key": "k-9", "evidence_refs": "not-json"},
            {"finding_id": "bad-refs-empty", "stable_key": "k-10", "evidence_refs": "[]"},
            {"finding_id": "bad-refs-type", "stable_key": "k-11", "evidence_refs": "{}"},
            {
                "finding_id": "bad-refs-many",
                "stable_key": "k-12",
                "evidence_refs": '[{"kind":"task","ref":"a"},{"kind":"task","ref":"b"},'
                '{"kind":"task","ref":"c"},{"kind":"task","ref":"d"},'
                '{"kind":"task","ref":"e"},{"kind":"task","ref":"f"},'
                '{"kind":"task","ref":"g"},{"kind":"task","ref":"h"},'
                '{"kind":"task","ref":"i"}]',
            },
            {"finding_id": "bad-key-length", "stable_key": "k" * 211},
            {"finding_id": "", "stable_key": "k-13"},
            {"finding_id": "bad-rule", "stable_key": "k-14", "rule_id": "Not A Rule"},
            {"finding_id": "bad-location", "stable_key": "k-15", "location": "a b c"},
        ]
        for overrides in invalid_overrides:
            with pytest.raises(sqlite3.IntegrityError):
                insert_finding_row(connection, **overrides)  # type: ignore[arg-type]
        assert finding_rows(connection) == before
    finally:
        connection.close()


def test_process_audit_events_reject_invalid_actor_and_status(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_finding_row(connection)
        for overrides in (
            {"actor_kind": "model"},
            {"actor_kind": "reviewer"},
            {"to_status": "resolved"},
            {"from_status": "unknown"},
            {"evidence_ref": "has a space"},
            {"reason": "r" * 501},
        ):
            with pytest.raises(sqlite3.IntegrityError):
                insert_event_row(connection, **overrides)  # type: ignore[arg-type]
    finally:
        connection.close()


def test_process_audit_events_are_append_only(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_finding_row(connection)
        insert_event_row(connection)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("UPDATE process_audit_events SET reason = 'changed'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM process_audit_events")
    finally:
        connection.close()


def test_process_audit_pending_checks_reject_invalid_rows(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_pending_row(connection)
        before = pending_rows(connection)
        for overrides in (
            {"pending_id": "bad-source", "item_key": "k-1", "source": "rumor"},
            {"pending_id": "bad-stage", "item_key": "k-2", "backoff_stage": 7},
            {"pending_id": "bad-stage-negative", "item_key": "k-3", "backoff_stage": -1},
            {"pending_id": "bad-title", "item_key": "k-4", "title": ""},
            {"pending_id": "bad-title-length", "item_key": "k-5", "title": "t" * 201},
            {"pending_id": "bad-key", "item_key": "has space"},
            {"pending_id": "bad-key-length", "item_key": "k" * 257},
            {"pending_id": "bad-waiver", "item_key": "k-6", "waived_by": "reviewer"},
            {
                "pending_id": "bad-waiver-reason",
                "item_key": "k-7",
                "waiver_reason": "without waver",
            },
            {
                "pending_id": "bad-both",
                "item_key": "k-8",
                "closure_ref": "commit:abc",
                "waived_by": "reviewer",
                "waiver_reason": "reason",
            },
        ):
            with pytest.raises(sqlite3.IntegrityError):
                insert_pending_row(connection, **overrides)  # type: ignore[arg-type]
        assert pending_rows(connection) == before
    finally:
        connection.close()


def test_process_audit_timestamps_reject_non_canonical_raw_writes(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_finding_row(connection)
        insert_event_row(connection)
        insert_pending_row(connection)
        for bad in NON_CANONICAL_TIMESTAMPS:
            with pytest.raises(sqlite3.IntegrityError):
                insert_finding_row(
                    connection,
                    finding_id="bad-created",
                    stable_key="bad-created",
                    created_at=bad,
                )
            with pytest.raises(sqlite3.IntegrityError):
                insert_finding_row(
                    connection,
                    finding_id="bad-updated",
                    stable_key="bad-updated",
                    updated_at=bad,
                )
            with pytest.raises(sqlite3.IntegrityError):
                insert_finding_row(
                    connection,
                    finding_id="bad-expires",
                    stable_key="bad-expires",
                    expires_at=bad,
                )
            with pytest.raises(sqlite3.IntegrityError):
                insert_finding_row(
                    connection,
                    finding_id="bad-shown-at",
                    stable_key="bad-shown-at",
                    last_shown_at=bad,
                )
            with pytest.raises(sqlite3.IntegrityError):
                insert_event_row(connection, created_at=bad)
            with pytest.raises(sqlite3.IntegrityError):
                insert_pending_row(
                    connection, pending_id="bad-opened", item_key="k1", opened_at=bad
                )
            with pytest.raises(sqlite3.IntegrityError):
                insert_pending_row(
                    connection,
                    pending_id="bad-closed",
                    item_key="k2",
                    closed_at=bad,
                    closure_ref="commit:abc",
                )
    finally:
        connection.close()


def test_process_audit_keys_are_unique_within_scope(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_finding_row(connection, finding_id="f1")
        with pytest.raises(sqlite3.IntegrityError):
            insert_finding_row(connection, finding_id="f2")
        insert_finding_row(
            connection,
            finding_id="f3",
            tenant_id=OTHER_TENANT,
        )
        insert_finding_row(
            connection,
            finding_id="f4",
            project_id=OTHER_PROJECT,
        )

        insert_pending_row(connection, pending_id="p1", item_key="key-1")
        with pytest.raises(sqlite3.IntegrityError):
            insert_pending_row(connection, pending_id="p2", item_key="key-1")
        insert_pending_row(connection, pending_id="p3", item_key="key-1", project_id=OTHER_PROJECT)
        assert len(pending_rows(connection)) == 2
    finally:
        connection.close()


def test_process_audit_session_shown_rows_cascade_with_the_finding(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_finding_row(connection)
        insert_session_shown_row(connection)
        assert len(session_shown_rows(connection)) == 1
        connection.execute("DELETE FROM process_audit_findings WHERE id = ?", (FINDING_ID,))
        assert session_shown_rows(connection) == []
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_process_audit_tables_carry_tenant_and_project_columns(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        for table in PROCESS_AUDIT_TABLES:
            columns = {
                str(row[1]): row for row in connection.execute(f"PRAGMA table_info({table})")
            }
            assert "tenant_id" in columns, table
            assert "project_id" in columns, table
            assert columns["tenant_id"][3] == 1, table
            assert columns["project_id"][3] == 1, table
        assert PENDING_ID
        assert FINDING_COLUMNS
    finally:
        connection.close()
