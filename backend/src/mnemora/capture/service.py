"""Capture service: ingest batches, read snapshots and list sessions (S6, S7).

No audit event is written per batch (too noisy). Capture writes only the
capture_* tables and reads advisor_verdicts for the pending count; memory,
code and advisor tables are never modified by capture (D4).
"""

from __future__ import annotations

from mnemora.capture.errors import CaptureLimitError, CaptureValidationError
from mnemora.capture.models import (
    AppendBatchResult,
    CaptureBatch,
    CaptureSessionState,
    CaptureSnapshot,
)
from mnemora.capture.ports import (
    MAX_SESSION_LIST_LIMIT,
    MAX_SESSION_LIST_OFFSET,
    CaptureUnitOfWork,
)

DEFAULT_SESSION_LIST_LIMIT = 20


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaptureValidationError(f"{field} must be a non-empty string")
    return value


def _validate_paging(limit: int, offset: int) -> None:
    if limit < 1:
        raise CaptureValidationError("limit must be >= 1")
    if limit > MAX_SESSION_LIST_LIMIT:
        raise CaptureLimitError(f"limit must be at most {MAX_SESSION_LIST_LIMIT}")
    if offset < 0:
        raise CaptureValidationError("offset must be >= 0")
    if offset > MAX_SESSION_LIST_OFFSET:
        raise CaptureValidationError(f"offset must be at most {MAX_SESSION_LIST_OFFSET}")


class CaptureService:
    """Application service over the capture unit of work."""

    def __init__(self, *, unit_of_work: CaptureUnitOfWork) -> None:
        self._unit_of_work = unit_of_work

    def ingest_batch(self, batch: CaptureBatch) -> AppendBatchResult:
        """Persist one idempotent, redacted batch in a single transaction."""
        with self._unit_of_work.transaction() as repos:
            return repos.events.append_batch(batch)

    def get_snapshot(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> CaptureSnapshot | None:
        """Return the deterministic snapshot for one session, or None if unknown."""
        scope_tenant = _require_text(tenant_id, "tenant_id")
        scope_project = _require_text(project_id, "project_id")
        scope_session = _require_text(session_id, "session_id")
        with self._unit_of_work.read() as repos:
            return repos.snapshots.snapshot(
                tenant_id=scope_tenant,
                project_id=scope_project,
                session_id=scope_session,
            )

    def list_sessions(
        self,
        *,
        tenant_id: str,
        project_id: str,
        limit: int = DEFAULT_SESSION_LIST_LIMIT,
        offset: int = 0,
    ) -> tuple[CaptureSessionState, ...]:
        """List capture sessions for one project, newest activity first."""
        scope_tenant = _require_text(tenant_id, "tenant_id")
        scope_project = _require_text(project_id, "project_id")
        _validate_paging(limit, offset)
        with self._unit_of_work.read() as repos:
            return repos.events.list_sessions(
                tenant_id=scope_tenant,
                project_id=scope_project,
                limit=limit,
                offset=offset,
            )


__all__ = ["DEFAULT_SESSION_LIST_LIMIT", "CaptureService"]
