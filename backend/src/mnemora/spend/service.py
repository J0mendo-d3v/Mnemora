"""Spend service: record batches and refusals, read bounded summaries, purge (W1).

The ledger is operational telemetry, not memory: it carries no content text and
never requires the memory write capability. It writes only `spend_ledger` and
`spend_refusals` and reads them back through the same tenant/project scoping as
the capture journal. The backend never makes a network call to report anything.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from mnemora.spend.errors import SpendLimitError, SpendValidationError
from mnemora.spend.models import (
    MAX_SUMMARY_DAYS,
    AppendSpendResult,
    SpendBatch,
    SpendSummary,
)
from mnemora.spend.ports import SpendUnitOfWork

DEFAULT_SUMMARY_DAYS = 7


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SpendValidationError(f"{field} must be a non-empty string")
    return value


def _validate_window(since: datetime, until: datetime) -> tuple[datetime, datetime]:
    if since.tzinfo is None or until.tzinfo is None:
        raise SpendValidationError("since and until must be timezone-aware UTC datetimes")
    lower = since.astimezone(UTC)
    upper = until.astimezone(UTC)
    if upper < lower:
        raise SpendValidationError("until must not be earlier than since")
    return lower, upper


class SpendService:
    """Application service over the spending ledger unit of work."""

    def __init__(self, *, unit_of_work: SpendUnitOfWork) -> None:
        self._unit_of_work = unit_of_work

    def record_batch(self, batch: SpendBatch) -> AppendSpendResult:
        """Persist one idempotent batch of spend entries in a single transaction."""
        with self._unit_of_work.transaction() as repos:
            return repos.ledger.append_batch(batch)

    def record_refusals(
        self,
        *,
        tenant_id: str,
        project_id: str,
        codes: tuple[str, ...],
        created_at: datetime | None = None,
    ) -> int:
        """Count refused requests that carried an unknown reason code."""
        scope_tenant = _require_text(tenant_id, "tenant_id")
        scope_project = _require_text(project_id, "project_id")
        if not codes:
            return 0
        moment = datetime.now(UTC) if created_at is None else created_at
        with self._unit_of_work.transaction() as repos:
            return repos.ledger.record_refusals(
                tenant_id=scope_tenant,
                project_id=scope_project,
                codes=codes,
                created_at=moment,
            )

    def summary(
        self,
        *,
        tenant_id: str,
        project_id: str,
        since: datetime,
        until: datetime,
    ) -> SpendSummary:
        """Return the bounded spending summary for one project and window."""
        scope_tenant = _require_text(tenant_id, "tenant_id")
        scope_project = _require_text(project_id, "project_id")
        lower, upper = _validate_window(since, until)
        if (upper - lower) > timedelta(days=MAX_SUMMARY_DAYS + 1):
            raise SpendLimitError(f"summary window must be at most {MAX_SUMMARY_DAYS} days")
        with self._unit_of_work.read() as repos:
            return repos.ledger.summary(
                tenant_id=scope_tenant,
                project_id=scope_project,
                since=lower,
                until=upper,
            )

    def purge_for_session(self, *, tenant_id: str, project_id: str, session_id: str) -> int:
        """Delete the ledger rows of one session within one project scope."""
        scope_tenant = _require_text(tenant_id, "tenant_id")
        scope_project = _require_text(project_id, "project_id")
        scope_session = _require_text(session_id, "session_id")
        with self._unit_of_work.transaction() as repos:
            return repos.ledger.purge_for_session(
                tenant_id=scope_tenant,
                project_id=scope_project,
                session_id=scope_session,
            )

    def purge_for_project(self, *, tenant_id: str, project_id: str) -> int:
        """Delete every ledger row of one project scope (helper, not yet wired)."""
        scope_tenant = _require_text(tenant_id, "tenant_id")
        scope_project = _require_text(project_id, "project_id")
        with self._unit_of_work.transaction() as repos:
            return repos.ledger.purge_for_project(
                tenant_id=scope_tenant,
                project_id=scope_project,
            )


__all__ = ["DEFAULT_SUMMARY_DAYS", "SpendService"]
