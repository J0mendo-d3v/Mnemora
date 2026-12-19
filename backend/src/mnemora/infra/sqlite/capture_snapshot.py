"""Read-only snapshot projection over stored capture rows (S7; D4).

The snapshot repository reads capture tables and counts pending Advisor
PROPOSED verdicts from ``advisor_verdicts``. It never inserts, updates or
deletes rows in any table, and never writes memory, code or advisor tables.
"""

from __future__ import annotations

import sqlite3
from typing import ClassVar

from mnemora.capture.models import CaptureSnapshot
from mnemora.capture.snapshot import build_snapshot
from mnemora.infra.sqlite.capture_events import SqliteCaptureEventRepository
from mnemora.infra.sqlite.repository import Repository


class SqliteCaptureSnapshotRepository(Repository):
    """Projects stored capture rows into the deterministic compact snapshot."""

    tables: ClassVar[tuple[str, ...]] = (
        "capture_sessions",
        "capture_events",
        "capture_watermarks",
    )

    def __init__(self, connection: sqlite3.Connection) -> None:
        super().__init__(connection)
        self._events = SqliteCaptureEventRepository(connection)

    def snapshot(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> CaptureSnapshot | None:
        session = self._events.get_session(
            tenant_id=tenant_id, project_id=project_id, session_id=session_id
        )
        events = self._events.list_events(
            tenant_id=tenant_id, project_id=project_id, session_id=session_id
        )
        if session is None and not events:
            return None
        watermarks = {
            watermark.source: watermark.last_seq
            for watermark in self._events.list_watermarks(
                tenant_id=tenant_id, project_id=project_id, session_id=session_id
            )
        }
        pending = self.count_pending_verdicts(tenant_id=tenant_id, project_id=project_id)
        return build_snapshot(
            tenant_id=tenant_id,
            project_id=project_id,
            session_id=session_id,
            session=session,
            events=events,
            watermarks=watermarks,
            pending_verdicts=pending,
        )

    def count_pending_verdicts(self, *, tenant_id: str, project_id: str) -> int:
        row = self.connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM advisor_verdicts
            WHERE tenant_id = ? AND project_id = ? AND status = 'PROPOSED'
            """,
            (tenant_id, project_id),
        ).fetchone()
        return 0 if row is None else int(row["total"])


__all__ = ["SqliteCaptureSnapshotRepository"]
