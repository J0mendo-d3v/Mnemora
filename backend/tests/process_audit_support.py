"""Shared builders and SQL helpers for the process auditor tests (S2, S9, S13, S19)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.process_audit.models import FindingInput, PendingItemInput

TENANT = "default"
OTHER_TENANT = "other-tenant"
PROJECT = "proj-1"
OTHER_PROJECT = "proj-2"
SESSION = "session-1"
OTHER_SESSION = "session-2"
FINDING_ID = "pf-fixture"
PENDING_ID = "pp-fixture"
NOW = datetime(2026, 2, 3, 12, 0, tzinfo=UTC)
NOW_TEXT = "2026-02-03T12:00:00.000000+00:00"
LATER = datetime(2026, 2, 3, 13, 0, tzinfo=UTC)
LATER_TEXT = "2026-02-03T13:00:00.000000+00:00"
LATEST_VERSION = 26
LATEST_NAME = "process_audit"

PROCESS_AUDIT_TABLES = (
    "process_audit_findings",
    "process_audit_events",
    "process_audit_pending",
    "process_audit_session_shown",
)

FINDING_COLUMNS = (
    "tenant_id, project_id, id, rule_id, location, stable_key, severity, confidence, "
    "finding_class, specification_ids, evidence_refs, status, shown_count, repeat_count, "
    "reverted, last_shown_at, created_at, updated_at, expires_at"
)


def open_database(path: Path) -> sqlite3.Connection:
    connection = connect(path, busy_timeout_ms=1000)
    apply_migrations(connection)
    return connection


def finding_input_data(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "tenant_id": TENANT,
        "project_id": PROJECT,
        "rule_id": "coverage.missing_status",
        "location": "odd/tasks/process-auditor.md",
        "severity": "major",
        "confidence": "high",
        "finding_class": "coverage",
        "specification_ids": ["S3", "S19"],
        "evidence_refs": [{"kind": "task", "ref": "odd/tasks/process-auditor.md"}],
        "expires_at": None,
    }
    base.update(overrides)
    return base


def finding_input(**overrides: object) -> FindingInput:
    return FindingInput.parse(finding_input_data(**overrides))


def pending_input_data(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "tenant_id": TENANT,
        "project_id": PROJECT,
        "key": "pending-key-1",
        "title": "Apply migration 0026",
        "source": "unapplied_migration",
        "opened_at": None,
    }
    base.update(overrides)
    return base


def pending_input(**overrides: object) -> PendingItemInput:
    return PendingItemInput.parse(pending_input_data(**overrides))


def insert_finding_row(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    finding_id: str = FINDING_ID,
    rule_id: str = "coverage.missing_status",
    location: str = "odd/tasks/process-auditor.md",
    stable_key: str = "coverage.missing_status#odd/tasks/process-auditor.md",
    severity: str = "major",
    confidence: str = "high",
    finding_class: str = "coverage",
    specification_ids: str = '["S3"]',
    evidence_refs: str = '[{"kind":"task","ref":"odd/tasks/process-auditor.md"}]',
    status: str = "open",
    shown_count: int = 0,
    repeat_count: int = 0,
    reverted: int = 0,
    last_shown_at: str | None = None,
    created_at: str = NOW_TEXT,
    updated_at: str = NOW_TEXT,
    expires_at: str | None = None,
) -> None:
    connection.execute(
        f"INSERT INTO process_audit_findings ({FINDING_COLUMNS}) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tenant_id,
            project_id,
            finding_id,
            rule_id,
            location,
            stable_key,
            severity,
            confidence,
            finding_class,
            specification_ids,
            evidence_refs,
            status,
            shown_count,
            repeat_count,
            reverted,
            last_shown_at,
            created_at,
            updated_at,
            expires_at,
        ),
    )


def insert_event_row(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    finding_id: str = FINDING_ID,
    from_status: str = "open",
    to_status: str = "acknowledged",
    actor_kind: str = "orchestrator",
    reason: str = "reviewed",
    evidence_ref: str | None = None,
    created_at: str = NOW_TEXT,
) -> None:
    connection.execute(
        """
        INSERT INTO process_audit_events (
            tenant_id, project_id, finding_id, from_status, to_status, actor_kind,
            reason, evidence_ref, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            tenant_id,
            project_id,
            finding_id,
            from_status,
            to_status,
            actor_kind,
            reason,
            evidence_ref,
            created_at,
        ),
    )


def insert_pending_row(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    pending_id: str = PENDING_ID,
    item_key: str = "pending-key-1",
    title: str = "Pending item",
    source: str = "advisory",
    opened_at: str = NOW_TEXT,
    last_shown_at: str | None = None,
    backoff_stage: int = 0,
    closed_at: str | None = None,
    closure_ref: str | None = None,
    waived_by: str | None = None,
    waiver_reason: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO process_audit_pending (
            tenant_id, project_id, id, item_key, title, source, opened_at,
            last_shown_at, backoff_stage, closed_at, closure_ref, waived_by,
            waiver_reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            tenant_id,
            project_id,
            pending_id,
            item_key,
            title,
            source,
            opened_at,
            last_shown_at,
            backoff_stage,
            closed_at,
            closure_ref,
            waived_by,
            waiver_reason,
        ),
    )


def insert_session_shown_row(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    session_id: str = SESSION,
    finding_id: str = FINDING_ID,
    shown_at: str = NOW_TEXT,
) -> None:
    connection.execute(
        """
        INSERT INTO process_audit_session_shown (
            tenant_id, project_id, session_id, finding_id, shown_at
        ) VALUES (?, ?, ?, ?, ?)
        """,
        (tenant_id, project_id, session_id, finding_id, shown_at),
    )


def finding_rows(connection: sqlite3.Connection) -> list[tuple[object, ...]]:
    rows = connection.execute(
        f"SELECT {FINDING_COLUMNS} FROM process_audit_findings "
        "ORDER BY tenant_id, project_id, stable_key"
    ).fetchall()
    return [tuple(row) for row in rows]


def event_rows(connection: sqlite3.Connection) -> list[tuple[object, ...]]:
    rows = connection.execute(
        """
        SELECT tenant_id, project_id, finding_id, from_status, to_status, actor_kind,
               reason, evidence_ref, created_at
        FROM process_audit_events ORDER BY id
        """
    ).fetchall()
    return [tuple(row) for row in rows]


def pending_rows(connection: sqlite3.Connection) -> list[tuple[object, ...]]:
    rows = connection.execute(
        """
        SELECT tenant_id, project_id, id, item_key, title, source, opened_at,
               last_shown_at, backoff_stage, closed_at, closure_ref, waived_by,
               waiver_reason
        FROM process_audit_pending ORDER BY tenant_id, project_id, item_key
        """
    ).fetchall()
    return [tuple(row) for row in rows]


def session_shown_rows(connection: sqlite3.Connection) -> list[tuple[object, ...]]:
    rows = connection.execute(
        """
        SELECT tenant_id, project_id, session_id, finding_id, shown_at
        FROM process_audit_session_shown ORDER BY session_id, finding_id
        """
    ).fetchall()
    return [tuple(row) for row in rows]
