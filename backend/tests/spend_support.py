"""Shared builders and SQL helpers for the spending ledger tests (W1, S2)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.spend import SpendEntry, SpendSource

TENANT = "default"
OTHER_TENANT = "other-tenant"
PROJECT = "proj-1"
OTHER_PROJECT = "proj-2"
SESSION = "session-1"
OTHER_SESSION = "session-2"
NOW = "2026-02-03T00:00:00.000000+00:00"
OTHER_TS = "2026-02-03T12:00:00.000000+00:00"


def open_database(path: Path) -> sqlite3.Connection:
    connection = connect(path, busy_timeout_ms=1000)
    apply_migrations(connection)
    return connection


def entry_data(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "tenant_id": TENANT,
        "project_id": PROJECT,
        "entry_id": "entry-1",
        "session_id": SESSION,
        "source": SpendSource.INJECTION,
        "feature": "session_index",
        "reason_code": "session_start_index",
        "characters": 400,
        "actual_tokens": None,
        "used": None,
        "created_at": datetime(2026, 2, 3, 12, 0, tzinfo=UTC),
    }
    base.update(overrides)
    return base


def entry(**overrides: object) -> SpendEntry:
    return SpendEntry.parse(entry_data(**overrides))


def insert_ledger_row(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    entry_id: str = "entry-1",
    session_id: str = SESSION,
    source: str = "injection",
    feature: str = "session_index",
    reason_code: str = "session_start_index",
    estimated_tokens: int = 100,
    actual_tokens: int | None = None,
    used: int | None = None,
    created_at: str = NOW,
) -> None:
    connection.execute(
        """
        INSERT INTO spend_ledger (
            tenant_id, project_id, entry_id, session_id, source, feature,
            reason_code, estimated_tokens, actual_tokens, used, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            tenant_id,
            project_id,
            entry_id,
            session_id,
            source,
            feature,
            reason_code,
            estimated_tokens,
            actual_tokens,
            used,
            created_at,
        ),
    )


def insert_refusal_row(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    refusal_code: str = "unknown_reason_code",
    created_at: str = NOW,
) -> None:
    connection.execute(
        """
        INSERT INTO spend_refusals (tenant_id, project_id, refusal_code, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (tenant_id, project_id, refusal_code, created_at),
    )


def refusal_rows(connection: sqlite3.Connection) -> list[tuple[object, ...]]:
    return [
        tuple(row)
        for row in connection.execute(
            "SELECT tenant_id, project_id, refusal_code, created_at FROM spend_refusals ORDER BY id"
        ).fetchall()
    ]


def ledger_rows(connection: sqlite3.Connection) -> list[tuple[object, ...]]:
    return [
        tuple(row)
        for row in connection.execute(
            "SELECT tenant_id, project_id, entry_id, session_id, source, feature, "
            "reason_code, estimated_tokens, actual_tokens, used, created_at "
            "FROM spend_ledger ORDER BY entry_id"
        ).fetchall()
    ]
