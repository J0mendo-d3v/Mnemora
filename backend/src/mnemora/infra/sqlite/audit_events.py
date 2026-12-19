"""SQLite append-only repository for audit events (S9; D6)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import ClassVar

from mnemora.audit.errors import AuditValidationError
from mnemora.audit.models import AuditEvent, thaw_payload, validate_audit_payload
from mnemora.infra.sqlite.advisor_verdicts import canonical_utc_text
from mnemora.infra.sqlite.repository import Repository


def _event_from_row(row: sqlite3.Row) -> AuditEvent:
    raw_payload = json.loads(str(row["payload"]))
    if not isinstance(raw_payload, dict):
        raise AuditValidationError("stored audit payload is not a JSON object")
    payload: dict[str, object] = {str(key): value for key, value in raw_payload.items()}
    return AuditEvent.parse(
        {
            "id": str(row["id"]),
            "tenant_id": str(row["tenant_id"]),
            "project_id": str(row["project_id"]),
            "actor": str(row["actor"]),
            "action": str(row["action"]),
            "subject_type": str(row["subject_type"]),
            "subject_id": str(row["subject_id"]),
            "payload": payload,
            "created_at": datetime.fromisoformat(str(row["created_at"])),
        }
    )


class SqliteAuditEventRepository(Repository):
    """Appends audit events and reads them scoped by tenant/project."""

    tables: ClassVar[tuple[str, ...]] = ("audit_events",)

    def append(self, event: AuditEvent) -> None:
        validate_audit_payload(event.payload)
        try:
            payload = json.dumps(
                thaw_payload(event.payload),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
        except (TypeError, ValueError) as exc:
            raise AuditValidationError("audit payload must be JSON-serializable") from exc
        self.connection.execute(
            """
            INSERT INTO audit_events (
                id, tenant_id, project_id, actor, action, subject_type, subject_id,
                event_type, payload, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.id,
                event.tenant_id,
                event.project_id,
                event.actor,
                event.action,
                event.subject_type,
                event.subject_id,
                event.action,
                payload,
                canonical_utc_text(event.created_at),
            ),
        )

    def list_for_project(
        self, *, tenant_id: str, project_id: str, limit: int = 100, offset: int = 0
    ) -> tuple[AuditEvent, ...]:
        if limit < 1:
            raise AuditValidationError("limit must be >= 1")
        if offset < 0:
            raise AuditValidationError("offset must be >= 0")
        rows = self.connection.execute(
            """
            SELECT id, tenant_id, project_id, actor,
                   CASE WHEN action = '' THEN event_type ELSE action END AS action,
                   subject_type, subject_id, payload, created_at
            FROM audit_events
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY created_at ASC, id ASC
            LIMIT ? OFFSET ?
            """,
            (tenant_id, project_id, limit, offset),
        ).fetchall()
        return tuple(_event_from_row(row) for row in rows)
