"""Ports for the audit context (D6)."""

from typing import Protocol

from mnemora.audit.models import AuditEvent


class AuditEventRepository(Protocol):
    """Append-only persistence port for audit events."""

    def append(self, event: AuditEvent) -> None: ...

    def list_for_project(
        self, *, tenant_id: str, project_id: str, limit: int = 100, offset: int = 0
    ) -> tuple[AuditEvent, ...]: ...
