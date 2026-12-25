"""Ports for the spending ledger context (W1, S2, S11)."""

from __future__ import annotations

from contextlib import AbstractContextManager
from datetime import datetime
from typing import Protocol

from mnemora.spend.models import (
    AppendSpendResult,
    SpendBatch,
    SpendSummary,
)


class SpendLedgerRepository(Protocol):
    """Persistence port for spend rows, refusals and the bounded summary."""

    def append_batch(self, batch: SpendBatch) -> AppendSpendResult: ...

    def record_refusals(
        self,
        *,
        tenant_id: str,
        project_id: str,
        codes: tuple[str, ...],
        created_at: datetime,
    ) -> int: ...

    def summary(
        self,
        *,
        tenant_id: str,
        project_id: str,
        since: datetime,
        until: datetime,
    ) -> SpendSummary: ...

    def purge_for_session(self, *, tenant_id: str, project_id: str, session_id: str) -> int: ...

    def purge_for_project(self, *, tenant_id: str, project_id: str) -> int: ...


class SpendRepositories(Protocol):
    """Repositories bound to one spending ledger unit-of-work scope."""

    @property
    def ledger(self) -> SpendLedgerRepository: ...


class SpendUnitOfWork(Protocol):
    """Opens read and write scopes and binds the spending repositories."""

    def read(self) -> AbstractContextManager[SpendRepositories]: ...

    def transaction(self) -> AbstractContextManager[SpendRepositories]: ...


__all__ = [
    "SpendLedgerRepository",
    "SpendRepositories",
    "SpendUnitOfWork",
]
