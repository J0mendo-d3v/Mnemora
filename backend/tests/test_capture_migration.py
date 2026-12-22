"""Tests for migration 0011_capture.sql (S6, S7; D3, D4)."""

from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from capture_support import (
    CAPTURE_TABLES,
    NOW,
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    SESSION,
    SOURCE,
    TENANT,
    index_names,
    insert_event_row,
    insert_session,
    insert_watermark,
    open_database,
    table_names,
    trigger_names,
)
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations

CANONICAL = "2026-02-03T00:00:00.000000+00:00"
NON_CANONICAL_TIMESTAMPS = (
    "2026-02-03T00:00:00+00:00",
    "2026-02-03T02:00:00.000000+02:00",
    "2026-02-03T00:00:00.000000Z",
    "2026-02-03 00:00:00.000000+00:00",
    "2026-02-03T00:00:00.00000+00:00",
)
BASE_MIGRATIONS = tuple(
    sorted(path.name for path in MIGRATIONS_DIR.glob("*.sql") if path.name[:4] <= "0010")
)
EXPECTED_INDEXES = {
    "idx_capture_sessions_project",
    "idx_capture_events_session",
    "idx_capture_events_type",
}


def _open(path: Path) -> sqlite3.Connection:
    return open_database(path)


def _raw(path: Path) -> sqlite3.Connection:
    return connect(path, busy_timeout_ms=1000)


def _schema_sql(connection: sqlite3.Connection) -> dict[str, str]:
    rows = connection.execute(
        """
        SELECT type, name, sql FROM sqlite_master
        WHERE sql IS NOT NULL AND tbl_name LIKE 'capture_%'
        ORDER BY type, name
        """
    ).fetchall()
    return {f"{row['type']}:{row['name']}": str(row["sql"]) for row in rows}


def _columns(connection: sqlite3.Connection, table: str) -> dict[str, bool]:
    return {
        str(row[1]): bool(row[3])
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }


def test_capture_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 15
        assert state.latest_version == 15
        assert state.latest_name == "memory_superseded_index"
        assert set(CAPTURE_TABLES) <= table_names(connection)
        assert index_names(connection) >= EXPECTED_INDEXES
        assert trigger_names(connection) >= {
            "capture_events_append_only_update",
            "capture_events_append_only_delete",
        }
        for table in CAPTURE_TABLES:
            columns = _columns(connection, table)
            assert columns["tenant_id"] is True
            assert columns["project_id"] is True
        session_columns = set(_columns(connection, "capture_sessions"))
        assert {
            "session_id",
            "harness",
            "first_seen_at",
            "last_seen_at",
            "ended_at",
            "event_count",
        } <= session_columns
        event_columns = set(_columns(connection, "capture_events"))
        assert {
            "session_id",
            "source",
            "seq",
            "event_type",
            "occurred_at",
            "received_at",
            "harness",
            "actor",
            "tool_name",
            "outcome",
            "duration_ms",
            "path_refs",
            "counts",
            "evidence_ref",
            "redactions",
        } <= event_columns
        watermark_columns = set(_columns(connection, "capture_watermarks"))
        assert {"session_id", "source", "last_seq", "updated_at"} <= watermark_columns
        assert datetime.fromisoformat(NOW).tzinfo is not None
    finally:
        connection.close()


def test_capture_migration_applies_over_0010_base_and_preserves_data(tmp_path: Path) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    connection = _raw(tmp_path / "db.sqlite")
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 10
        assert base_state.latest_version == 10
        assert base_state.latest_name == "advisor"
        connection.execute(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence, content_hash,
                current_version_id, created_at, updated_at
            ) VALUES ('memory-1', 'default', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE',
                      'MEDIUM', 'hash-1', NULL, ?, ?)
            """,
            (NOW, NOW),
        )

        state = apply_migrations(connection)

        assert state.applied_count == 15
        assert state.latest_version == 15
        assert state.latest_name == "memory_superseded_index"
        assert set(CAPTURE_TABLES) <= table_names(connection)
        assert [str(row[0]) for row in connection.execute("SELECT id FROM memory_items")] == [
            "memory-1"
        ]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_capture_migration_schema_is_identical_from_empty_and_0010_base(tmp_path: Path) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    fresh = _open(tmp_path / "fresh.sqlite")
    upgraded = _raw(tmp_path / "upgraded.sqlite")
    try:
        apply_migrations(fresh)
        fresh_schema = _schema_sql(fresh)
        assert any(key.startswith("table:capture_") for key in fresh_schema)

        base_state = apply_migrations(upgraded, migrations_dir=base_dir)
        assert base_state.latest_version == 10
        upgraded_state = apply_migrations(upgraded)
        assert upgraded_state.latest_version == 15
        assert _schema_sql(upgraded) == fresh_schema
        assert apply_migrations(fresh).applied_count == 15
    finally:
        fresh.close()
        upgraded.close()


def test_capture_events_are_append_only_at_database_level(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        insert_session(connection)
        insert_event_row(connection)
        insert_watermark(connection)

        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("UPDATE capture_events SET actor = 'other' WHERE seq = 0")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM capture_events WHERE seq = 0")
        rows = connection.execute("SELECT actor FROM capture_events").fetchall()
        assert [tuple(row) for row in rows] == [("developer",)]

        connection.execute(
            "UPDATE capture_sessions SET event_count = 2 WHERE session_id = ?", (SESSION,)
        )
        connection.execute(
            "UPDATE capture_watermarks SET last_seq = 3 WHERE session_id = ?", (SESSION,)
        )
        assert connection.execute("SELECT event_count FROM capture_sessions").fetchone()[0] == 2
        assert connection.execute("SELECT last_seq FROM capture_watermarks").fetchone()[0] == 3
    finally:
        connection.close()


def test_capture_timestamps_reject_non_canonical_raw_writes(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        insert_session(connection, session_id="sess-canonical", first_seen_at=CANONICAL)
        insert_event_row(connection, session_id="sess-canonical", occurred_at=CANONICAL)
        insert_watermark(connection, session_id="sess-canonical", updated_at=CANONICAL)

        for index, timestamp in enumerate(NON_CANONICAL_TIMESTAMPS):
            with pytest.raises(sqlite3.IntegrityError):
                insert_session(connection, session_id=f"bad-{index}", first_seen_at=timestamp)
            with pytest.raises(sqlite3.IntegrityError):
                insert_event_row(
                    connection,
                    session_id="sess-canonical",
                    seq=10 + index,
                    received_at=timestamp,
                )
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO capture_watermarks (
                        tenant_id, project_id, session_id, source,
                        last_seq, last_contiguous_seq, updated_at
                    ) VALUES (?, ?, 'sess-canonical', ?, 0, 0, ?)
                    """,
                    (TENANT, PROJECT, f"bad-{index}", timestamp),
                )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE capture_sessions SET ended_at = ? WHERE session_id = 'sess-canonical'",
                (NON_CANONICAL_TIMESTAMPS[0],),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE capture_watermarks SET updated_at = ? WHERE session_id = 'sess-canonical'",
                (NON_CANONICAL_TIMESTAMPS[1],),
            )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_capture_check_constraints_reject_invalid_enums_and_sizes(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        insert_session(connection)
        insert_event_row(connection)
        before = {
            table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table}")]
            for table in CAPTURE_TABLES
        }

        invalid_statements: list[tuple[str, tuple[object, ...]]] = [
            (
                """
                INSERT INTO capture_sessions (
                    tenant_id, project_id, session_id, harness,
                    first_seen_at, last_seen_at, ended_at, event_count
                ) VALUES (?, ?, 'bad session', 'pi', ?, ?, NULL, 0)
                """,
                (TENANT, PROJECT, NOW, NOW),
            ),
            (
                """
                INSERT INTO capture_sessions (
                    tenant_id, project_id, session_id, harness,
                    first_seen_at, last_seen_at, ended_at, event_count
                ) VALUES (?, ?, 'sess-neg', 'pi', ?, ?, NULL, -1)
                """,
                (TENANT, PROJECT, NOW, NOW),
            ),
            (
                """
                INSERT INTO capture_events (
                    tenant_id, project_id, session_id, source, seq, event_type,
                    occurred_at, received_at, harness, actor, path_refs, counts
                ) VALUES (?, ?, 'sess-1', 'pi', 5, 'TASK_COMPLETED', ?, ?, 'pi', 'dev',
                          '[]', '{}')
                """,
                (TENANT, PROJECT, NOW, NOW),
            ),
            (
                """
                INSERT INTO capture_events (
                    tenant_id, project_id, session_id, source, seq, event_type,
                    occurred_at, received_at, harness, actor, path_refs, counts
                ) VALUES (?, ?, 'sess-1', 'pi', 5, 'TOOL_EXECUTED', ?, ?, 'pi', 'dev',
                          'not-json', '{}')
                """,
                (TENANT, PROJECT, NOW, NOW),
            ),
        ]
        for sql, params in invalid_statements:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(sql, params)

        after = {
            table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table}")]
            for table in CAPTURE_TABLES
        }
        assert after == before
    finally:
        connection.close()


def test_capture_event_column_checks_reject_out_of_range_values(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        insert_session(connection)
        invalid_columns: list[tuple[dict[str, object], tuple[object, ...]]] = [
            ({"seq": -1}, ()),
            ({"outcome": "MAYBE"}, ()),
            ({"duration_ms": -1}, ()),
            ({"duration_ms": 86_400_001}, ()),
            ({"source": "x" * 33}, ()),
            ({"harness": "bad harness"}, ()),
            ({"actor": "bad actor"}, ()),
            ({"redactions": -1}, ()),
            ({"tool_name": "t" * 65}, ()),
            ({"evidence_ref": "e" * 257}, ()),
            ({"counts": "{oops"}, ()),
            ({"path_refs": "not-json"}, ()),
        ]
        for overrides, extra in invalid_columns:
            base: dict[str, object] = {
                "session_id": SESSION,
                "source": SOURCE,
                "seq": 7,
                "event_type": "TOOL_EXECUTED",
                "occurred_at": NOW,
                "received_at": NOW,
                "harness": "pi",
                "actor": "developer",
                "tool_name": "bash",
                "outcome": "OK",
                "duration_ms": 10,
                "path_refs": "[]",
                "counts": "{}",
                "evidence_ref": None,
                "redactions": 0,
            }
            base.update(overrides)
            columns = ", ".join(["tenant_id", "project_id", *base.keys()])
            placeholders = ", ".join(["?"] * (2 + len(base)))
            sql = f"INSERT INTO capture_events ({columns}) VALUES ({placeholders})"
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(sql, (TENANT, PROJECT, *base.values(), *extra))
        assert connection.execute("SELECT COUNT(*) FROM capture_events").fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_capture_composite_fks_reject_cross_scope_and_orphan_links(tmp_path: Path) -> None:
    connection = _open(tmp_path / "db.sqlite")
    try:
        insert_session(connection, tenant_id=TENANT, project_id=PROJECT)
        insert_session(
            connection,
            tenant_id=OTHER_TENANT,
            project_id=PROJECT,
            session_id="sess-other-tenant",
        )
        insert_session(
            connection,
            tenant_id=TENANT,
            project_id=OTHER_PROJECT,
            session_id="sess-other-project",
        )

        invalid_statements: list[tuple[str, tuple[object, ...]]] = [
            (
                """
                INSERT INTO capture_events (
                    tenant_id, project_id, session_id, source, seq, event_type,
                    occurred_at, received_at, harness, actor, path_refs, counts
                ) VALUES (?, ?, ?, 'pi', 0, 'TOOL_EXECUTED', ?, ?, 'pi', 'dev', '[]', '{}')
                """,
                (TENANT, OTHER_PROJECT, SESSION, NOW, NOW),
            ),
            (
                """
                INSERT INTO capture_events (
                    tenant_id, project_id, session_id, source, seq, event_type,
                    occurred_at, received_at, harness, actor, path_refs, counts
                ) VALUES (?, ?, ?, 'pi', 0, 'TOOL_EXECUTED', ?, ?, 'pi', 'dev', '[]', '{}')
                """,
                (OTHER_TENANT, PROJECT, SESSION, NOW, NOW),
            ),
            (
                """
                INSERT INTO capture_events (
                    tenant_id, project_id, session_id, source, seq, event_type,
                    occurred_at, received_at, harness, actor, path_refs, counts
                ) VALUES (?, ?, 'missing-session', 'pi', 0, 'TOOL_EXECUTED', ?, ?, 'pi',
                          'dev', '[]', '{}')
                """,
                (TENANT, PROJECT, NOW, NOW),
            ),
            (
                """
                INSERT INTO capture_watermarks (
                    tenant_id, project_id, session_id, source,
                    last_seq, last_contiguous_seq, updated_at
                ) VALUES (?, ?, ?, 'pi', 0, 0, ?)
                """,
                (TENANT, OTHER_PROJECT, SESSION, NOW),
            ),
            (
                """
                INSERT INTO capture_watermarks (
                    tenant_id, project_id, session_id, source,
                    last_seq, last_contiguous_seq, updated_at
                ) VALUES (?, ?, 'missing-session', 'pi', 0, 0, ?)
                """,
                (TENANT, PROJECT, NOW),
            ),
        ]
        for sql, params in invalid_statements:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(sql, params)

        assert connection.execute("SELECT COUNT(*) FROM capture_events").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM capture_watermarks").fetchone()[0] == 0
        fks = connection.execute("PRAGMA foreign_key_list(capture_events)").fetchall()
        assert {str(row[2]) for row in fks} == {"capture_sessions"}
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
