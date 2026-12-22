"""Shared helpers for HTTP-level memory API tests."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from mnemora.config.settings import Settings
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork

MEMORY_TABLES = (
    "memory_items",
    "memory_versions",
    "memory_sources",
    "memory_evidence",
    "memory_events",
    "memory_idempotency",
    "memory_fts",
)


def payload(**overrides: object) -> dict[str, object]:
    """Valid ingest request body with optional overrides."""
    fields: dict[str, object] = {
        "tenant_id": "default",
        "project_id": "proj-1",
        "memory_type": "PROJECT_MEMORY",
        "content": "Deploy uses WAL mode",
        "actor": "developer",
        "session_id": "session-1",
        "harness": "pi",
        "timestamp": "2026-01-02T03:04:05+00:00",
        "event_type": "observation",
        "confidence": "HIGH",
        "source_type": "session",
        "artifact_ref": "artifact-1",
        "evidence_refs": ["artifact-1"],
        "evidence_type": "artifact",
        "idempotency_key": "key-1",
    }
    fields.update(overrides)
    return fields


@contextmanager
def connection(settings: Settings) -> Iterator[sqlite3.Connection]:
    """Open a throwaway connection to the app database."""
    conn = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def curator(settings: Settings) -> Iterator[CuratorService]:
    """Curator service bound to the app database for state setup."""
    with connection(settings) as conn:
        yield CuratorService(SqliteMemoryUnitOfWork(conn))


def delete_with_consent(
    service: CuratorService,
    memory_id: str,
    *,
    actor: str = "reviewer",
    reason: str = "test cleanup",
):
    """Record a delete approval and delete through the Curator consent flow."""
    approval = service.record_delete_approval(memory_id, actor=actor, reason=reason)
    return service.delete(memory_id, approval_id=approval.id)


def counts(settings: Settings) -> dict[str, int]:
    """Row counts for every memory table, including the FTS index."""
    result: dict[str, int] = {}
    with connection(settings) as conn:
        for table in MEMORY_TABLES:
            row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
            assert row is not None
            result[table] = int(row[0])
    return result
