"""Migration tests for server-assigned source trust, proposal tiers and inverses (T20a, S16)."""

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


def _base_migrations_dir(tmp_path: Path, max_version: str = "0018") -> Path:
    base_dir = tmp_path / f"base-migrations-{max_version}"
    base_dir.mkdir(parents=True)
    for name in ALL_MIGRATIONS:
        if name[:4] <= max_version:
            shutil.copyfile(MIGRATIONS_DIR / name, base_dir / name)
    return base_dir


def _populate_v18(connection: sqlite3.Connection) -> None:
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
    connection.execute(
        """
        INSERT INTO memory_versions (
            id, tenant_id, project_id, memory_id, version_number, content,
            content_hash, actor, created_at, embedding_content_hash
        ) VALUES (
            'version-1', 'default', 'proj-1', 'memory-1', 1, 'legacy fact',
            'hash-1', 'developer', ?, ''
        )
        """,
        (NOW,),
    )
    connection.execute(
        """
        INSERT INTO memory_evidence (
            id, tenant_id, project_id, memory_id, source_id, evidence_type,
            reference, excerpt, created_at
        ) VALUES (
            'evidence-1', 'default', 'proj-1', 'memory-1', NULL, 'artifact',
            'artifact-1', 'legacy excerpt', ?
        )
        """,
        (NOW,),
    )
    connection.execute(
        """
        INSERT INTO memory_proposals (
            id, tenant_id, project_id, origin, status, summary, operations,
            base_versions, created_at
        ) VALUES (
            'proposal-legacy', 'default', 'proj-1', 'agent', 'PENDING',
            'legacy proposal', '[]', '{}', ?
        )
        """,
        (NOW,),
    )
    connection.execute(
        """
        INSERT INTO memory_proposal_decisions (
            id, tenant_id, project_id, proposal_id, action, idempotency_key,
            status, actor, result_json, created_at
        ) VALUES (
            'decision-legacy', 'default', 'proj-1', 'proposal-legacy', 'apply',
            'legacy-key', 'APPLIED', 'reviewer', '{}', ?
        )
        """,
        (NOW,),
    )


def test_memory_trust_migration_upgrades_populated_v18_with_untrusted_legacy_rows(
    tmp_path: Path,
) -> None:
    base_dir = _base_migrations_dir(tmp_path)
    connection = connect(tmp_path / "upgrade.db", busy_timeout_ms=1000)
    try:
        base_state = apply_migrations(connection, migrations_dir=base_dir)
        assert base_state.applied_count == 18
        assert base_state.latest_version == 18
        _populate_v18(connection)

        state = apply_migrations(connection)

        assert state.applied_count == 24
        assert state.latest_version == 24
        assert state.latest_name == "code_extractor_version"
        assert [tuple(row) for row in connection.execute("PRAGMA integrity_check")] == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        checksum_row = connection.execute(
            "SELECT checksum FROM schema_migrations WHERE version = 19"
        ).fetchone()
        assert checksum_row is not None
        assert (
            str(checksum_row[0])
            == hashlib.sha256((MIGRATIONS_DIR / "0019_memory_trust.sql").read_bytes()).hexdigest()
        )

        assert (
            connection.execute(
                "SELECT source_trust FROM memory_items WHERE id = 'memory-1'"
            ).fetchone()[0]
            == "UNTRUSTED"
        )
        assert (
            connection.execute(
                "SELECT source_trust FROM memory_evidence WHERE id = 'evidence-1'"
            ).fetchone()[0]
            == "UNTRUSTED"
        )
        proposal_row = connection.execute(
            "SELECT tier, status, summary FROM memory_proposals WHERE id = 'proposal-legacy'"
        ).fetchone()
        assert proposal_row is not None
        assert tuple(proposal_row) == (3, "PENDING", "legacy proposal")
        assert (
            int(connection.execute("SELECT COUNT(*) FROM memory_proposal_decisions").fetchone()[0])
            == 1
        )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE memory_items SET source_trust = 'ROOT' WHERE id = 'memory-1'"
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE memory_evidence SET source_trust = 'ROOT' WHERE id = 'evidence-1'"
            )

        connection.execute(
            """
            INSERT INTO memory_items (
                id, tenant_id, project_id, memory_type, state, confidence, content_hash,
                current_version_id, created_at, updated_at, kind, source_trust
            ) VALUES (
                'memory-user', 'default', 'proj-1', 'PROJECT_MEMORY', 'ACTIVE', 'HIGH',
                'hash-user', NULL, ?, ?, 'fact', 'USER'
            )
            """,
            (NOW, NOW),
        )
        connection.execute(
            """
            INSERT INTO memory_evidence (
                id, tenant_id, project_id, memory_id, source_id, evidence_type,
                reference, excerpt, created_at, source_trust
            ) VALUES (
                'evidence-agent', 'default', 'proj-1', 'memory-user', NULL, 'artifact',
                'artifact-agent', NULL, ?, 'AGENT'
            )
            """,
            (NOW,),
        )

        proposal_sql = """
            INSERT INTO memory_proposals (
                id, tenant_id, project_id, origin, status, tier, summary, operations,
                base_versions, created_at
            ) VALUES (?, 'default', 'proj-1', 'human', ?, ?, 'summary', '[]', '{}', ?)
        """
        for index, status in enumerate(("AUTO_APPLIED", "VETOED", "REVERTED")):
            connection.execute(proposal_sql, (f"proposal-status-{index}", status, 2, NOW))
        for bad_status in ("AUTO", "VETOED_BY_HUMAN"):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(proposal_sql, ("bad-status", bad_status, 2, NOW))
        for bad_tier in (1, 4):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(proposal_sql, (f"bad-tier-{bad_tier}", "PENDING", bad_tier, NOW))

        inverse_sql = """
            INSERT INTO memory_proposal_inverses (
                id, tenant_id, project_id, proposal_id, operation_index,
                operation_name, memory_id, before_snapshot, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        connection.execute(
            inverse_sql,
            (
                "inverse-1",
                "default",
                "proj-1",
                "proposal-legacy",
                0,
                "reinforce",
                "memory-1",
                '{"state":"ACTIVE"}',
                NOW,
            ),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                inverse_sql,
                (
                    "inverse-bad-json",
                    "default",
                    "proj-1",
                    "proposal-legacy",
                    1,
                    "reinforce",
                    "memory-1",
                    "not-json",
                    NOW,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                inverse_sql,
                (
                    "inverse-bad-op",
                    "default",
                    "proj-1",
                    "proposal-legacy",
                    1,
                    "undo",
                    "memory-1",
                    "{}",
                    NOW,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            connection.execute(
                inverse_sql,
                (
                    "inverse-duplicate",
                    "default",
                    "proj-1",
                    "proposal-legacy",
                    0,
                    "reinforce",
                    "memory-1",
                    "{}",
                    NOW,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            connection.execute(
                inverse_sql,
                (
                    "inverse-missing-proposal",
                    "default",
                    "proj-1",
                    "missing",
                    0,
                    "reinforce",
                    "memory-1",
                    "{}",
                    NOW,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            connection.execute(
                inverse_sql,
                (
                    "inverse-missing-memory",
                    "default",
                    "proj-1",
                    "proposal-legacy",
                    2,
                    "reinforce",
                    "missing-memory",
                    "{}",
                    NOW,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError, match="scope"):
            connection.execute(
                inverse_sql,
                (
                    "inverse-cross-tenant",
                    "tenant-b",
                    "proj-1",
                    "proposal-legacy",
                    2,
                    "reinforce",
                    "memory-1",
                    "{}",
                    NOW,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE memory_proposal_inverses SET before_snapshot = '{}' WHERE id = 'inverse-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM memory_proposal_inverses WHERE id = 'inverse-1'")

        connection.execute(
            "UPDATE memory_proposals SET status = 'REJECTED' WHERE id = 'proposal-legacy'"
        )
        connection.execute("DELETE FROM memory_proposal_inverses WHERE id = 'inverse-1'")

        again = apply_migrations(connection)
        assert again.applied_count == 24
        assert again.latest_version == 24
    finally:
        connection.close()
