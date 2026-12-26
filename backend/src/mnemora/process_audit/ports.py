"""Ports for the process auditor context (P1, S2, S9, S13, S19)."""

from __future__ import annotations

from contextlib import AbstractContextManager
from datetime import datetime
from typing import Protocol

from mnemora.process_audit.enums import FindingClass, FindingSeverity, FindingStatus
from mnemora.process_audit.models import (
    Finding,
    FindingPage,
    LifecycleEvent,
    PendingItem,
    RuleStat,
)


class ProcessAuditRepository(Protocol):
    """Persistence port for findings, lifecycle events and the pending register."""

    def insert_finding(self, finding: Finding) -> None: ...

    def update_finding(self, finding: Finding) -> None: ...

    def get_finding(
        self, *, tenant_id: str, project_id: str, finding_id: str
    ) -> Finding | None: ...

    def get_finding_by_key(
        self, *, tenant_id: str, project_id: str, stable_key: str
    ) -> Finding | None: ...

    def list_findings(
        self,
        *,
        tenant_id: str,
        project_id: str,
        status: FindingStatus | None,
        rule_id: str | None,
        severity: FindingSeverity | None,
        finding_class: FindingClass | None,
        finding_id: str | None,
        limit: int,
    ) -> FindingPage: ...

    def count_findings(self, *, tenant_id: str, project_id: str) -> int: ...

    def evict_oldest_expired(self, *, tenant_id: str, project_id: str) -> str | None: ...

    def append_event(self, *, tenant_id: str, project_id: str, event: LifecycleEvent) -> None: ...

    def session_shown_count(self, *, tenant_id: str, project_id: str, session_id: str) -> int: ...

    def display_candidates(
        self,
        *,
        tenant_id: str,
        project_id: str,
        session_id: str,
        now: datetime,
        limit: int,
    ) -> tuple[tuple[Finding, ...], bool]: ...

    def mark_shown(
        self,
        *,
        tenant_id: str,
        project_id: str,
        session_id: str,
        finding_ids: tuple[str, ...],
        now: datetime,
    ) -> None: ...

    def insert_pending(self, item: PendingItem) -> None: ...

    def update_pending(self, item: PendingItem) -> None: ...

    def get_pending(
        self, *, tenant_id: str, project_id: str, pending_id: str
    ) -> PendingItem | None: ...

    def get_pending_by_key(
        self, *, tenant_id: str, project_id: str, item_key: str
    ) -> PendingItem | None: ...

    def list_open_pending(self, *, tenant_id: str, project_id: str) -> tuple[PendingItem, ...]: ...

    def rule_stats(
        self, *, tenant_id: str, project_id: str, rule_id: str | None
    ) -> tuple[RuleStat, ...]: ...


class ProcessAuditRepositories(Protocol):
    """Repositories bound to one process auditor unit-of-work scope."""

    @property
    def audit(self) -> ProcessAuditRepository: ...


class ProcessAuditUnitOfWork(Protocol):
    """Opens read and write scopes and binds the process auditor repositories."""

    def read(self) -> AbstractContextManager[ProcessAuditRepositories]: ...

    def transaction(self) -> AbstractContextManager[ProcessAuditRepositories]: ...


__all__ = [
    "ProcessAuditRepositories",
    "ProcessAuditRepository",
    "ProcessAuditUnitOfWork",
]
