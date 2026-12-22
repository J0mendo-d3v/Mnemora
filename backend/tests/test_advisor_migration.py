"""Tests for migration 0010_advisor.sql (S7, S9, S11; D6)."""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
from pathlib import Path

import pytest

from advisor_support import (
    ADVISOR_TABLES,
    NOW,
    OTHER_PROJECT,
    OTHER_TENANT,
    PROJECT,
    TENANT,
    index_names,
    insert_decision,
    insert_evidence,
    insert_verdict,
    open_database,
    table_names,
    trigger_names,
)
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations

CANONICAL_CREATED_AT = "2026-02-03T00:00:00.000000+00:00"
NON_CANONICAL_TIMESTAMPS = (
    "2026-02-03T00:00:00+00:00",
    "2026-02-03T02:00:00.000000+02:00",
    "2026-02-03T00:00:00.000000Z",
    "2026-02-03 00:00:00.000000+00:00",
    "2026-02-03T00:00:00.00000+00:00",
)

SCOPED_TABLES = ADVISOR_TABLES
BASE_MIGRATIONS = tuple(
    sorted(
        path.name for path in MIGRATIONS_DIR.glob("000*.sql") if not path.name.startswith("0010")
    )
)
EXPECTED_INDEXES = {
    "idx_advisor_verdicts_project",
    "idx_advisor_verdicts_status",
    "idx_advisor_verdict_evidence_memory",
    "idx_advisor_decisions_project",
    "idx_advisor_decisions_outcome",
    "idx_audit_events_project",
    "idx_audit_events_scope",
}


def _open(path: Path) -> sqlite3.Connection:
    return connect(path, busy_timeout_ms=1000)


def _schema_sql(connection: sqlite3.Connection) -> dict[str, str]:
    rows = connection.execute(
        """
        SELECT type, name, sql FROM sqlite_master
        WHERE sql IS NOT NULL
          AND (
              tbl_name LIKE 'advisor_%'
              OR tbl_name = 'audit_events'
              OR name LIKE 'idx_audit_events_%'
          )
        ORDER BY type, name
        """
    ).fetchall()
    return {f"{row['type']}:{row['name']}": str(row["sql"]) for row in rows}


def _scoped_columns(connection: sqlite3.Connection, table: str) -> dict[str, bool]:
    return {
        str(row[1]): bool(row[3])
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }


def test_advisor_migration_applies_from_empty_database(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        state = apply_migrations(connection)

        assert state.applied_count == 15
        assert state.latest_version == 15
        assert state.latest_name == "memory_superseded_index"
        assert set(ADVISOR_TABLES) <= table_names(connection)
        assert index_names(connection) >= EXPECTED_INDEXES
        assert trigger_names(connection) >= {
            "advisor_decisions_append_only_update",
            "advisor_decisions_append_only_delete",
            "advisor_verdicts_insert_proposed_only",
            "audit_events_append_only_update",
            "audit_events_append_only_delete",
        }
        for table in SCOPED_TABLES:
            columns = _scoped_columns(connection, table)
            assert columns["tenant_id"] is True
            assert columns["project_id"] is True

        profile_columns = _scoped_columns(connection, "advisor_project_profiles")
        assert {"profile_version", "config", "updated_at"} <= set(profile_columns)
        verdict_columns = set(_scoped_columns(connection, "advisor_verdicts"))
        assert {
            "id",
            "created_at",
            "question",
            "impact",
            "status",
            "confidence",
            "intervention_level",
            "dictamen",
            "context_hash",
            "pip_version",
            "effective_config",
            "generator_id",
            "generator_version",
            "output_hash",
        } <= verdict_columns
        audit_columns = set(_scoped_columns(connection, "audit_events"))
        assert {
            "actor",
            "action",
            "subject_type",
            "subject_id",
            "payload",
            "created_at",
        } <= audit_columns
    finally:
        connection.close()


def test_advisor_migration_applies_over_0009_base_and_preserves_data(tmp_path: Path) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    connection = _open(tmp_path / "db.sqlite")
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 9
        assert base_state.latest_version == 9
        assert base_state.latest_name == "code_graph"
        connection.execute(
            """
            INSERT INTO audit_events (id, tenant_id, project_id, event_type, created_at)
            VALUES ('evt-legacy', 'default', 'proj-1', 'startup', ?)
            """,
            (NOW,),
        )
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
        assert set(ADVISOR_TABLES) <= table_names(connection)
        assert [str(row[0]) for row in connection.execute("SELECT id FROM audit_events")] == [
            "evt-legacy"
        ]
        assert [str(row[0]) for row in connection.execute("SELECT id FROM memory_items")] == [
            "memory-1"
        ]
        row = connection.execute(
            "SELECT actor, action, subject_type, subject_id FROM audit_events"
        ).fetchone()
        assert row is not None
        assert str(row["actor"]) != ""
        assert str(row["subject_type"]) != ""
    finally:
        connection.close()


def test_advisor_migration_alters_audit_events_on_existing_0001_database_with_legacy_rows(
    tmp_path: Path,
) -> None:
    base_dir = tmp_path / "base-0001"
    base_dir.mkdir()
    shutil.copyfile(MIGRATIONS_DIR / "0001_initial.sql", base_dir / "0001_initial.sql")

    connection = _open(tmp_path / "db.sqlite")
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 1
        connection.execute(
            """
            INSERT INTO audit_events (id, tenant_id, project_id, event_type, payload, created_at)
            VALUES ('evt-legacy-0001', 'default', 'proj-1', 'startup', '{"k": 1}', ?)
            """,
            (NOW,),
        )

        state = apply_migrations(connection)

        assert state.applied_count == 15
        assert state.latest_version == 15
        row = connection.execute(
            "SELECT id, actor, action, subject_type, subject_id, payload "
            "FROM audit_events WHERE id = 'evt-legacy-0001'"
        ).fetchone()
        assert row is not None
        assert str(row["actor"]) != ""
        assert str(row["action"]) == ""
        assert str(row["subject_type"]) != ""
        assert str(row["subject_id"]) != ""
        assert str(row["payload"]) == '{"k": 1}'
    finally:
        connection.close()


def test_advisor_migration_schema_is_identical_from_empty_and_0009_base(tmp_path: Path) -> None:
    base_dir = tmp_path / "base-migrations"
    base_dir.mkdir()
    for name in BASE_MIGRATIONS:
        shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)

    fresh = _open(tmp_path / "fresh.sqlite")
    upgraded = _open(tmp_path / "upgraded.sqlite")
    try:
        apply_migrations(fresh)
        fresh_schema = _schema_sql(fresh)
        assert any(key.startswith("table:advisor_") for key in fresh_schema)

        base_state = apply_migrations(upgraded, migrations_dir=base_dir)
        assert base_state.latest_version == 9
        upgraded_state = apply_migrations(upgraded)
        assert upgraded_state.latest_version == 15
        assert _schema_sql(upgraded) == fresh_schema
        assert apply_migrations(fresh).applied_count == 15
    finally:
        fresh.close()
        upgraded.close()


def test_advisor_check_constraints_reject_invalid_enums_and_keep_data(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_verdict(connection)
        insert_evidence(connection, position=0)
        insert_decision(connection)
        before = {
            table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table}")]
            for table in ADVISOR_TABLES[1:]
        }

        invalid_statements = [
            (
                """
                INSERT INTO advisor_project_profiles (
                    tenant_id, project_id, profile_version, config, updated_at
                ) VALUES (?, ?, 0, '{}', ?)
                """,
                (TENANT, PROJECT, NOW),
            ),
            (
                """
                INSERT INTO advisor_verdicts (
                    id, tenant_id, project_id, created_at, question, impact, status,
                    confidence, intervention_level, dictamen, context_hash, pip_version,
                    effective_config, generator_id, generator_version, output_hash
                ) VALUES ('bad-impact', ?, ?, ?, 'q', 'EXTREME', 'PROPOSED', 'MEDIUM',
                          'OBSERVATION', '{}', ?, 1, '{}', 'g', '1', ?)
                """,
                (TENANT, PROJECT, NOW, "a" * 64, "b" * 64),
            ),
            (
                """
                INSERT INTO advisor_verdicts (
                    id, tenant_id, project_id, created_at, question, impact, status,
                    confidence, intervention_level, dictamen, context_hash, pip_version,
                    effective_config, generator_id, generator_version, output_hash
                ) VALUES ('bad-status', ?, ?, ?, 'q', 'LOW', 'APPROVED', 'MEDIUM',
                          'OBSERVATION', '{}', ?, 1, '{}', 'g', '1', ?)
                """,
                (TENANT, PROJECT, NOW, "a" * 64, "b" * 64),
            ),
            (
                """
                INSERT INTO advisor_verdicts (
                    id, tenant_id, project_id, created_at, question, impact, status,
                    confidence, intervention_level, dictamen, context_hash, pip_version,
                    effective_config, generator_id, generator_version, output_hash
                ) VALUES ('bad-confidence', ?, ?, ?, 'q', 'LOW', 'PROPOSED', 'VERIFIED',
                          'OBSERVATION', '{}', ?, 1, '{}', 'g', '1', ?)
                """,
                (TENANT, PROJECT, NOW, "a" * 64, "b" * 64),
            ),
            (
                """
                INSERT INTO advisor_verdicts (
                    id, tenant_id, project_id, created_at, question, impact, status,
                    confidence, intervention_level, dictamen, context_hash, pip_version,
                    effective_config, generator_id, generator_version, output_hash
                ) VALUES ('bad-intervention', ?, ?, ?, 'q', 'LOW', 'PROPOSED', 'MEDIUM',
                          'VETO', '{}', ?, 1, '{}', 'g', '1', ?)
                """,
                (TENANT, PROJECT, NOW, "a" * 64, "b" * 64),
            ),
            (
                """
                INSERT INTO advisor_verdicts (
                    id, tenant_id, project_id, created_at, question, impact, status,
                    confidence, intervention_level, dictamen, context_hash, pip_version,
                    effective_config, generator_id, generator_version, output_hash
                ) VALUES ('bad-hash', ?, ?, ?, 'q', 'LOW', 'PROPOSED', 'MEDIUM',
                          'OBSERVATION', '{}', 'short', 1, '{}', 'g', '1', ?)
                """,
                (TENANT, PROJECT, NOW, "b" * 64),
            ),
            (
                """
                INSERT INTO advisor_verdict_evidence (
                    tenant_id, project_id, verdict_id, kind, ref_id, memory_id, position, stance
                ) VALUES (?, ?, 'verdict-1', 'DOCUMENT', 'doc-1', NULL, 1, 'CONTEXT')
                """,
                (TENANT, PROJECT),
            ),
            (
                """
                INSERT INTO advisor_verdict_evidence (
                    tenant_id, project_id, verdict_id, kind, ref_id, memory_id, position, stance
                ) VALUES (?, ?, 'verdict-1', 'MEMORY', 'memory-2', 'memory-2', 1, 'MAYBE')
                """,
                (TENANT, PROJECT),
            ),
            (
                """
                INSERT INTO advisor_decisions (
                    id, tenant_id, project_id, verdict_id, decided_by, outcome, reason, created_at
                ) VALUES ('bad-decision', ?, ?, 'verdict-1', 'local-user', 'ABSTAIN', '', ?)
                """,
                (TENANT, PROJECT, NOW),
            ),
        ]
        for sql, params in invalid_statements:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(sql, params)

        after = {
            table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table}")]
            for table in ADVISOR_TABLES[1:]
        }
        assert after == before
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_advisor_verdict_evidence_memory_is_plain_text_without_memory_fk(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_verdict(connection)
        insert_evidence(
            connection, ref_id="memory-does-not-exist", memory_id="memory-does-not-exist"
        )
        evidence_fks = connection.execute(
            "PRAGMA foreign_key_list(advisor_verdict_evidence)"
        ).fetchall()
        assert {str(row[2]) for row in evidence_fks} == {"advisor_verdicts"}
        for table in ("memory_items", "memory_versions", "memory_events"):
            fks = connection.execute(f"PRAGMA foreign_key_list({table})").fetchall()
            assert all(not str(row[2]).startswith("advisor_") for row in fks)
        plan = " ".join(
            str(row["detail"])
            for row in connection.execute(
                """
                EXPLAIN QUERY PLAN
                SELECT 1 FROM advisor_verdict_evidence
                WHERE tenant_id = ? AND project_id = ? AND memory_id = ?
                """,
                (TENANT, PROJECT, "memory-does-not-exist"),
            ).fetchall()
        )
        assert "idx_advisor_verdict_evidence_memory" in plan
    finally:
        connection.close()


def test_advisor_composite_fks_reject_cross_scope_links(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_verdict(connection, "verdict-1", tenant_id=TENANT, project_id=PROJECT)
        insert_verdict(connection, "verdict-2", tenant_id=OTHER_TENANT, project_id=PROJECT)

        invalid_statements = [
            (
                """
                INSERT INTO advisor_verdict_evidence (
                    tenant_id, project_id, verdict_id, kind, ref_id, memory_id, position, stance
                ) VALUES (?, ?, 'verdict-1', 'MEMORY', 'memory-2', 'memory-2', 1, 'CONTEXT')
                """,
                (TENANT, OTHER_PROJECT),
            ),
            (
                """
                INSERT INTO advisor_verdict_evidence (
                    tenant_id, project_id, verdict_id, kind, ref_id, memory_id, position, stance
                ) VALUES (?, ?, 'verdict-1', 'MEMORY', 'memory-2', 'memory-2', 1, 'CONTEXT')
                """,
                (OTHER_TENANT, PROJECT),
            ),
            (
                """
                INSERT INTO advisor_decisions (
                    id, tenant_id, project_id, verdict_id, decided_by, outcome, reason, created_at
                ) VALUES ('cross-project', ?, ?, 'verdict-1', 'local-user', 'ACCEPT', '', ?)
                """,
                (TENANT, OTHER_PROJECT, NOW),
            ),
            (
                """
                INSERT INTO advisor_decisions (
                    id, tenant_id, project_id, verdict_id, decided_by, outcome, reason, created_at
                ) VALUES ('cross-tenant', ?, ?, 'verdict-1', 'local-user', 'ACCEPT', '', ?)
                """,
                (OTHER_TENANT, PROJECT, NOW),
            ),
        ]
        for sql, params in invalid_statements:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(sql, params)

        assert (
            connection.execute("SELECT COUNT(*) FROM advisor_verdict_evidence").fetchone()[0] == 0
        )
        assert connection.execute("SELECT COUNT(*) FROM advisor_decisions").fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_advisor_verdict_delete_cascades_evidence_and_restricts_decisions(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_verdict(connection, "verdict-1")
        insert_evidence(connection, verdict_id="verdict-1", position=0)
        connection.execute("DELETE FROM advisor_verdicts WHERE id = 'verdict-1'")
        assert (
            connection.execute("SELECT COUNT(*) FROM advisor_verdict_evidence").fetchone()[0] == 0
        )

        insert_verdict(connection, "verdict-2")
        insert_decision(connection, verdict_id="verdict-2")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM advisor_verdicts WHERE id = 'verdict-2'")
        assert connection.execute("SELECT COUNT(*) FROM advisor_decisions").fetchone()[0] == 1
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_advisor_decisions_are_append_only_at_database_level(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_verdict(connection)
        insert_decision(connection)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE advisor_decisions SET reason = 'changed' WHERE id = 'decision-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM advisor_decisions WHERE id = 'decision-1'")
        rows = connection.execute("SELECT id, reason FROM advisor_decisions").fetchall()
        assert [tuple(row) for row in rows] == [("decision-1", "accepted")]
    finally:
        connection.close()


def test_advisor_verdict_insert_requires_proposed_status_at_database_level(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        for status in ("ACCEPTED", "REJECTED", "SUPERSEDED"):
            with pytest.raises(sqlite3.IntegrityError, match="PROPOSED"):
                insert_verdict(connection, f"bad-{status}", status=status)
        assert connection.execute("SELECT COUNT(*) FROM advisor_verdicts").fetchone()[0] == 0
    finally:
        connection.close()


def test_advisor_owned_timestamps_reject_non_canonical_raw_writes(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        insert_verdict(connection, "verdict-canonical", created_at=CANONICAL_CREATED_AT)
        insert_decision(
            connection,
            "decision-canonical",
            verdict_id="verdict-canonical",
            created_at=CANONICAL_CREATED_AT,
        )
        connection.execute(
            """
            INSERT INTO advisor_project_profiles (
                tenant_id, project_id, profile_version, config, updated_at
            ) VALUES (?, ?, 1, '{}', ?)
            """,
            (TENANT, PROJECT, CANONICAL_CREATED_AT),
        )

        for index, timestamp in enumerate(NON_CANONICAL_TIMESTAMPS):
            with pytest.raises(sqlite3.IntegrityError):
                insert_verdict(connection, f"bad-verdict-{index}", created_at=timestamp)
            with pytest.raises(sqlite3.IntegrityError):
                insert_decision(
                    connection,
                    f"bad-decision-{index}",
                    verdict_id="verdict-canonical",
                    created_at=timestamp,
                )
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO advisor_project_profiles (
                        tenant_id, project_id, profile_version, config, updated_at
                    ) VALUES (?, ?, 1, '{}', ?)
                    """,
                    (TENANT, f"bad-project-{index}", timestamp),
                )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE advisor_verdicts SET created_at = ? WHERE id = 'verdict-canonical'",
                (NON_CANONICAL_TIMESTAMPS[0],),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE advisor_project_profiles SET updated_at = ? "
                "WHERE tenant_id = ? AND project_id = ?",
                (NON_CANONICAL_TIMESTAMPS[0], TENANT, PROJECT),
            )

        assert [str(row[0]) for row in connection.execute("SELECT id FROM advisor_verdicts")] == [
            "verdict-canonical"
        ]
        assert [str(row[0]) for row in connection.execute("SELECT id FROM advisor_decisions")] == [
            "decision-canonical"
        ]
        assert (
            connection.execute(
                "SELECT updated_at FROM advisor_project_profiles WHERE project_id = ?",
                (PROJECT,),
            ).fetchone()[0]
            == CANONICAL_CREATED_AT
        )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_advisor_migration_0010_checksum_is_pinned(tmp_path: Path) -> None:
    # Migration 0010 was amended in place before its first release to add the
    # canonical UTC timestamp CHECK constraints; the pin tracks that amendment.
    expected = "b73340a2cbd4d138157f9602a2fe2b59f9406191446597bcea12f725deb51480"
    assert (
        hashlib.sha256((MIGRATIONS_DIR / "0010_advisor.sql").read_bytes()).hexdigest() == expected
    )

    connection = open_database(tmp_path / "db.sqlite")
    try:
        row = connection.execute(
            "SELECT checksum FROM schema_migrations WHERE version = 10"
        ).fetchone()
        assert row is not None
        assert str(row[0]) == expected
    finally:
        connection.close()


def test_audit_events_are_append_only_after_0010(tmp_path: Path) -> None:
    connection = open_database(tmp_path / "db.sqlite")
    try:
        connection.execute(
            """
            INSERT INTO audit_events (
                id, tenant_id, project_id, actor, action, subject_type, subject_id,
                event_type, payload, created_at
            ) VALUES ('evt-1', ?, ?, 'local-user', 'advisor.evaluate', 'verdict',
                      'verdict-1', 'advisor.evaluate', '{}', ?)
            """,
            (TENANT, PROJECT, NOW),
        )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("UPDATE audit_events SET actor = 'other' WHERE id = 'evt-1'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM audit_events WHERE id = 'evt-1'")
        rows = connection.execute("SELECT id, actor FROM audit_events").fetchall()
        assert [tuple(row) for row in rows] == [("evt-1", "local-user")]
    finally:
        connection.close()
