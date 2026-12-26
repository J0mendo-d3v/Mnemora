"""Migration tests for the memory proposals schema (T12, S12)."""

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


def _base_migrations_dir(tmp_path: Path, max_version: str = "0016") -> Path:
    base_dir = tmp_path / f"base-migrations-{max_version}"
    base_dir.mkdir(parents=True)
    for name in ALL_MIGRATIONS:
        if name[:4] <= max_version:
            shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)
    return base_dir


def test_memory_proposals_migration_proves_on_populated_v16_database(tmp_path: Path) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    connection = connect(tmp_path / "upgrade.db", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 16
        assert base_state.latest_version == 16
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
        connection.execute(
            """
            INSERT INTO memory_versions (
                id, tenant_id, project_id, memory_id, version_number, content,
                content_hash, actor, created_at, embedding_content_hash
            ) VALUES (
                'version-1', 'default', 'proj-1', 'memory-1', 1, 'database is mysql',
                'hash-1', 'developer', ?, ''
            )
            """,
            (NOW,),
        )

        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        integrity = [tuple(row) for row in connection.execute("PRAGMA integrity_check").fetchall()]
        assert integrity == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        row = connection.execute(
            "SELECT checksum FROM schema_migrations WHERE version = 17"
        ).fetchone()
        assert row is not None
        assert (
            str(row[0])
            == hashlib.sha256(
                (MIGRATIONS_DIR / "0017_memory_proposals.sql").read_bytes()
            ).hexdigest()
        )
        assert connection.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM memory_versions").fetchone()[0] == 1

        columns = {
            str(row[1]): row for row in connection.execute("PRAGMA table_info(memory_proposals)")
        }
        assert {
            "id",
            "tenant_id",
            "project_id",
            "origin",
            "status",
            "summary",
            "operations",
            "base_versions",
            "created_at",
            "decided_at",
            "decided_by",
        } <= set(columns)
        assert columns["status"][4] == "'PENDING'"

        indexes = {
            str(row[1])
            for row in connection.execute(
                "SELECT type, name, sql FROM sqlite_master WHERE type = 'index' "
                "AND tbl_name = 'memory_proposals'"
            ).fetchall()
        }
        assert any("scope" in name or "status" in name for name in indexes)

        insert_sql = """
            INSERT INTO memory_proposals (
                id, tenant_id, project_id, origin, status, summary, operations,
                base_versions, created_at
            ) VALUES (?, 'default', 'proj-1', ?, ?, 'summary', ?, ?, ?)
        """
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                insert_sql,
                ("bad-origin", "unknown", "PENDING", "[]", "{}", NOW),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                insert_sql,
                ("bad-status", "agent", "DONE", "[]", "{}", NOW),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                insert_sql,
                ("bad-ops", "agent", "PENDING", "not-json", "{}", NOW),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                insert_sql,
                ("bad-base", "agent", "PENDING", "[]", "not-json", NOW),
            )
        connection.execute(
            insert_sql,
            (
                "proposal-1",
                "agent",
                "PENDING",
                '[{"op":"create"}]',
                '{"memory-1":"version-1"}',
                NOW,
            ),
        )
        connection.execute(
            """
            INSERT INTO memory_proposal_decisions (
                id, tenant_id, project_id, proposal_id, action, idempotency_key,
                status, actor, result_json, created_at
            ) VALUES (
                'decision-1', 'default', 'proj-1', 'proposal-1', 'apply', 'key-1',
                'APPLIED', 'reviewer', '{}', ?
            )
            """,
            (NOW,),
        )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            connection.execute(
                """
                INSERT INTO memory_proposal_decisions (
                    id, tenant_id, project_id, proposal_id, action, idempotency_key,
                    status, actor, result_json, created_at
                ) VALUES (
                    'decision-2', 'default', 'proj-1', 'proposal-1', 'reject', 'key-1',
                    'REJECTED', 'reviewer', '{}', ?
                )
                """,
                (NOW,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO memory_proposal_decisions (
                    id, tenant_id, project_id, proposal_id, action, idempotency_key,
                    status, actor, result_json, created_at
                ) VALUES (
                    'decision-3', 'default', 'proj-1', 'proposal-1', 'approve', 'key-3',
                    'APPLIED', 'reviewer', '{}', ?
                )
                """,
                (NOW,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            connection.execute(
                """
                INSERT INTO memory_proposal_decisions (
                    id, tenant_id, project_id, proposal_id, action, idempotency_key,
                    status, actor, result_json, created_at
                ) VALUES (
                    'decision-4', 'default', 'proj-1', 'missing-proposal', 'apply', 'key-4',
                    'APPLIED', 'reviewer', '{}', ?
                )
                """,
                (NOW,),
            )
    finally:
        connection.close()
