"""Read-only snapshot projection over stored capture rows (S7; D4).

The snapshot repository reads capture tables and counts pending Advisor
PROPOSED verdicts from ``advisor_verdicts``. It never inserts, updates or
deletes rows in any table, and never writes memory, code or advisor tables.
All counts are computed with SQL aggregation and bounded queries so a snapshot
never materializes every stored event row.
"""

from __future__ import annotations

import sqlite3
from typing import ClassVar

from mnemora.capture.enums import CaptureEventType
from mnemora.capture.models import (
    MAX_MODIFIED_FILES,
    MAX_SNAPSHOT_SOURCES,
    MAX_TOP_TOOL_COUNTS,
    CaptureSnapshot,
)
from mnemora.capture.snapshot import SnapshotProjection, build_snapshot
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
        if session is None:
            return None
        event_counts = self._event_counts(
            tenant_id=tenant_id, project_id=project_id, session_id=session_id
        )
        tool_counts = self._tool_counts(
            tenant_id=tenant_id,
            project_id=project_id,
            session_id=session_id,
            event_type=CaptureEventType.TOOL_EXECUTED.value,
        )
        failure_counts = self._tool_counts(
            tenant_id=tenant_id,
            project_id=project_id,
            session_id=session_id,
            event_type=CaptureEventType.TOOL_FAILED.value,
        )
        modified_files, modified_total = self._modified_files(
            tenant_id=tenant_id, project_id=project_id, session_id=session_id
        )
        watermarks, sources_total = self._watermarks(
            tenant_id=tenant_id, project_id=project_id, session_id=session_id
        )
        pending = self.count_pending_verdicts(tenant_id=tenant_id, project_id=project_id)
        projection = SnapshotProjection(
            event_counts=event_counts,
            tool_counts=tool_counts,
            tool_failure_counts=failure_counts,
            modified_files=modified_files,
            modified_files_total=modified_total,
            compaction_count=event_counts.get(CaptureEventType.SESSION_COMPACTED.value, 0),
            started_at=session.first_seen_at,
            ended_at=session.ended_at,
        )
        return build_snapshot(
            tenant_id=tenant_id,
            project_id=project_id,
            session_id=session_id,
            projection=projection,
            watermarks=watermarks,
            pending_verdicts=pending,
            sources_total=sources_total,
        )

    def _event_counts(self, *, tenant_id: str, project_id: str, session_id: str) -> dict[str, int]:
        rows = self.connection.execute(
            """
            SELECT event_type, COUNT(*) AS total
            FROM capture_events
            WHERE tenant_id = ? AND project_id = ? AND session_id = ?
            GROUP BY event_type
            ORDER BY event_type ASC
            """,
            (tenant_id, project_id, session_id),
        ).fetchall()
        return {str(row["event_type"]): int(row["total"]) for row in rows}

    def _tool_counts(
        self,
        *,
        tenant_id: str,
        project_id: str,
        session_id: str,
        event_type: str,
    ) -> dict[str, int]:
        rows = self.connection.execute(
            """
            SELECT tool_name, COUNT(*) AS total
            FROM capture_events
            WHERE tenant_id = ? AND project_id = ? AND session_id = ?
              AND event_type = ? AND tool_name IS NOT NULL
            GROUP BY tool_name
            ORDER BY total DESC, tool_name ASC
            LIMIT ?
            """,
            (tenant_id, project_id, session_id, event_type, MAX_TOP_TOOL_COUNTS),
        ).fetchall()
        return {str(row["tool_name"]): int(row["total"]) for row in rows}

    def _modified_files(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> tuple[tuple[str, ...], int]:
        total_row = self.connection.execute(
            """
            SELECT COUNT(DISTINCT paths.value) AS total
            FROM capture_events AS events, json_each(events.path_refs) AS paths
            WHERE events.tenant_id = ? AND events.project_id = ? AND events.session_id = ?
              AND events.event_type = 'FILE_CHANGED'
            """,
            (tenant_id, project_id, session_id),
        ).fetchone()
        rows = self.connection.execute(
            """
            SELECT paths.value AS path
            FROM capture_events AS events, json_each(events.path_refs) AS paths
            WHERE events.tenant_id = ? AND events.project_id = ? AND events.session_id = ?
              AND events.event_type = 'FILE_CHANGED'
            GROUP BY paths.value
            ORDER BY paths.value ASC
            LIMIT ?
            """,
            (tenant_id, project_id, session_id, MAX_MODIFIED_FILES),
        ).fetchall()
        total = 0 if total_row is None else int(total_row["total"])
        return tuple(str(row["path"]) for row in rows), total

    def _watermarks(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> tuple[dict[str, int], int]:
        total_row = self.connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM capture_watermarks
            WHERE tenant_id = ? AND project_id = ? AND session_id = ?
            """,
            (tenant_id, project_id, session_id),
        ).fetchone()
        rows = self.connection.execute(
            """
            SELECT source, last_seq
            FROM capture_watermarks
            WHERE tenant_id = ? AND project_id = ? AND session_id = ?
            ORDER BY last_seq DESC, source ASC
            LIMIT ?
            """,
            (tenant_id, project_id, session_id, MAX_SNAPSHOT_SOURCES),
        ).fetchall()
        total = 0 if total_row is None else int(total_row["total"])
        return {str(row["source"]): int(row["last_seq"]) for row in rows}, total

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
