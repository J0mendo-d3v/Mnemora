"""SQLite repository for the append-only capture journal (S6, S7; D3, D4).

Events are stored in canonical fixed-width UTC ISO text so raw comparisons on
the timestamp columns stay deterministic. ``append_batch`` is idempotent by
``(session_id, source, seq)``: resending an event is a no-op counted as a
duplicate. Out-of-order or gapped sequences are accepted, tracked through the
per-source watermark (``last_seq`` and ``last_contiguous_seq``) and reported.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import ClassVar

from mnemora.capture.enums import CaptureEventType, CaptureOutcome
from mnemora.capture.errors import CaptureValidationError
from mnemora.capture.models import (
    AppendBatchResult,
    CaptureBatch,
    CaptureEvent,
    CaptureEventRecord,
    CaptureSeqReport,
    CaptureSessionState,
    CaptureWatermark,
    canonical_json,
    redact_event,
)
from mnemora.capture.ports import MAX_SESSION_LIST_LIMIT, MAX_SESSION_LIST_OFFSET
from mnemora.infra.sqlite.repository import Repository

_SESSION_COLUMNS = (
    "tenant_id, project_id, session_id, harness, first_seen_at, last_seen_at, ended_at, event_count"
)
_EVENT_COLUMNS = (
    "tenant_id, project_id, session_id, source, seq, event_type, occurred_at, "
    "received_at, harness, actor, tool_name, outcome, duration_ms, path_refs, "
    "counts, evidence_ref, redactions"
)


def canonical_utc_text(value: datetime) -> str:
    """Return the canonical fixed-width UTC ISO text stored for capture times."""
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return normalized.isoformat(timespec="microseconds")


def _session_from_row(row: sqlite3.Row) -> CaptureSessionState:
    ended_raw = row["ended_at"]
    return CaptureSessionState.parse(
        {
            "tenant_id": str(row["tenant_id"]),
            "project_id": str(row["project_id"]),
            "session_id": str(row["session_id"]),
            "harness": str(row["harness"]),
            "first_seen_at": datetime.fromisoformat(str(row["first_seen_at"])),
            "last_seen_at": datetime.fromisoformat(str(row["last_seen_at"])),
            "ended_at": None if ended_raw is None else datetime.fromisoformat(str(ended_raw)),
            "event_count": int(row["event_count"]),
        }
    )


def _event_record_from_row(row: sqlite3.Row) -> CaptureEventRecord:
    raw_paths = json.loads(str(row["path_refs"]))
    assert isinstance(raw_paths, list)
    raw_counts = json.loads(str(row["counts"]))
    assert isinstance(raw_counts, dict)
    outcome_raw = row["outcome"]
    event = CaptureEvent.parse(
        {
            "tenant_id": str(row["tenant_id"]),
            "project_id": str(row["project_id"]),
            "session_id": str(row["session_id"]),
            "source": str(row["source"]),
            "seq": int(row["seq"]),
            "event_type": CaptureEventType(str(row["event_type"])),
            "occurred_at": datetime.fromisoformat(str(row["occurred_at"])),
            "harness": str(row["harness"]),
            "actor": str(row["actor"]),
            "tool_name": None if row["tool_name"] is None else str(row["tool_name"]),
            "outcome": None if outcome_raw is None else CaptureOutcome(str(outcome_raw)),
            "duration_ms": None if row["duration_ms"] is None else int(row["duration_ms"]),
            "path_refs": tuple(str(path) for path in raw_paths),
            "counts": {str(key): int(value) for key, value in raw_counts.items()},
            "evidence_ref": None if row["evidence_ref"] is None else str(row["evidence_ref"]),
        }
    )
    return CaptureEventRecord.parse(
        {
            "event": event,
            "received_at": datetime.fromisoformat(str(row["received_at"])),
            "redactions": int(row["redactions"]),
        }
    )


def _watermark_from_row(row: sqlite3.Row) -> CaptureWatermark:
    return CaptureWatermark.parse(
        {
            "source": str(row["source"]),
            "last_seq": int(row["last_seq"]),
            "last_contiguous_seq": int(row["last_contiguous_seq"]),
            "updated_at": datetime.fromisoformat(str(row["updated_at"])),
        }
    )


class SqliteCaptureEventRepository(Repository):
    """Appends events atomically and reads sessions, events and watermarks."""

    tables: ClassVar[tuple[str, ...]] = (
        "capture_events",
        "capture_sessions",
        "capture_watermarks",
    )

    def append_batch(self, batch: CaptureBatch) -> AppendBatchResult:
        with self.savepoint("capture_append_batch"):
            return self._append_batch(batch)

    def _append_batch(self, batch: CaptureBatch) -> AppendBatchResult:
        tenant_id = batch.tenant_id
        project_id = batch.project_id
        accepted = 0
        duplicate = 0
        redactions = 0
        gaps: list[CaptureSeqReport] = []
        out_of_order: list[CaptureSeqReport] = []
        watermarks: dict[tuple[str, str], tuple[int, int]] = {}
        for raw_event in batch.events:
            event, event_redactions = redact_event(raw_event)
            key = (event.session_id, event.source)
            if key not in watermarks:
                watermarks[key] = self._watermark_pair(tenant_id, project_id, event)
            last_seq_before, contiguous_before = watermarks[key]
            if self._event_exists(tenant_id, project_id, event):
                duplicate += 1
                continue
            received_at = datetime.now(UTC)
            self._upsert_session(event)
            self._insert_event(event, received_at=received_at, redactions=event_redactions)
            if event.seq > last_seq_before + 1:
                gaps.append(self._report(event, last_seq_before, contiguous_before))
            elif event.seq < last_seq_before:
                out_of_order.append(self._report(event, last_seq_before, contiguous_before))
            new_last_seq = max(last_seq_before, event.seq)
            new_contiguous = self._advance_contiguous(
                tenant_id, project_id, event, contiguous_before
            )
            self._upsert_watermark(
                event,
                last_seq=new_last_seq,
                last_contiguous_seq=new_contiguous,
                updated_at=received_at,
            )
            watermarks[key] = (new_last_seq, new_contiguous)
            accepted += 1
            redactions += event_redactions
        return AppendBatchResult(
            accepted=accepted,
            duplicate=duplicate,
            redactions=redactions,
            gaps=tuple(gaps),
            out_of_order=tuple(out_of_order),
        )

    @staticmethod
    def _report(
        event: CaptureEvent, last_seq_before: int, contiguous_before: int
    ) -> CaptureSeqReport:
        return CaptureSeqReport(
            source=event.source,
            seq=event.seq,
            last_seq_before=last_seq_before,
            last_contiguous_seq=contiguous_before,
        )

    def _watermark_pair(
        self, tenant_id: str, project_id: str, event: CaptureEvent
    ) -> tuple[int, int]:
        row = self.connection.execute(
            """
            SELECT last_seq, last_contiguous_seq
            FROM capture_watermarks
            WHERE tenant_id = ? AND project_id = ? AND session_id = ? AND source = ?
            """,
            (tenant_id, project_id, event.session_id, event.source),
        ).fetchone()
        if row is None:
            return (-1, -1)
        return (int(row["last_seq"]), int(row["last_contiguous_seq"]))

    def _seq_exists(
        self,
        tenant_id: str,
        project_id: str,
        session_id: str,
        source: str,
        seq: int,
    ) -> bool:
        row = self.connection.execute(
            """
            SELECT 1
            FROM capture_events
            WHERE tenant_id = ? AND project_id = ? AND session_id = ? AND source = ? AND seq = ?
            """,
            (tenant_id, project_id, session_id, source, seq),
        ).fetchone()
        return row is not None

    def _event_exists(self, tenant_id: str, project_id: str, event: CaptureEvent) -> bool:
        return self._seq_exists(tenant_id, project_id, event.session_id, event.source, event.seq)

    def _upsert_session(self, event: CaptureEvent) -> None:
        occurred_at = canonical_utc_text(event.occurred_at)
        ended_at = occurred_at if event.event_type is CaptureEventType.SESSION_ENDED else None
        self.connection.execute(
            """
            INSERT INTO capture_sessions (
                tenant_id, project_id, session_id, harness,
                first_seen_at, last_seen_at, ended_at, event_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1)
            ON CONFLICT (tenant_id, project_id, session_id) DO UPDATE SET
                harness = excluded.harness,
                first_seen_at = MIN(capture_sessions.first_seen_at, excluded.first_seen_at),
                last_seen_at = MAX(capture_sessions.last_seen_at, excluded.last_seen_at),
                ended_at = CASE
                    WHEN excluded.ended_at IS NULL THEN capture_sessions.ended_at
                    WHEN capture_sessions.ended_at IS NULL THEN excluded.ended_at
                    ELSE MAX(capture_sessions.ended_at, excluded.ended_at)
                END,
                event_count = capture_sessions.event_count + 1
            """,
            (
                event.tenant_id,
                event.project_id,
                event.session_id,
                event.harness,
                occurred_at,
                occurred_at,
                ended_at,
            ),
        )

    def _insert_event(self, event: CaptureEvent, *, received_at: datetime, redactions: int) -> None:
        self.connection.execute(
            f"""
            INSERT INTO capture_events ({_EVENT_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.tenant_id,
                event.project_id,
                event.session_id,
                event.source,
                event.seq,
                event.event_type.value,
                canonical_utc_text(event.occurred_at),
                canonical_utc_text(received_at),
                event.harness,
                event.actor,
                event.tool_name,
                None if event.outcome is None else event.outcome.value,
                event.duration_ms,
                canonical_json(list(event.path_refs)),
                canonical_json(dict(event.counts)),
                event.evidence_ref,
                redactions,
            ),
        )

    def _advance_contiguous(
        self,
        tenant_id: str,
        project_id: str,
        event: CaptureEvent,
        contiguous_before: int,
    ) -> int:
        if event.seq != contiguous_before + 1:
            return contiguous_before
        next_seq = event.seq + 1
        while self._seq_exists(tenant_id, project_id, event.session_id, event.source, next_seq):
            next_seq += 1
        return next_seq - 1

    def _upsert_watermark(
        self,
        event: CaptureEvent,
        *,
        last_seq: int,
        last_contiguous_seq: int,
        updated_at: datetime,
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO capture_watermarks (
                tenant_id, project_id, session_id, source,
                last_seq, last_contiguous_seq, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (tenant_id, project_id, session_id, source) DO UPDATE SET
                last_seq = excluded.last_seq,
                last_contiguous_seq = excluded.last_contiguous_seq,
                updated_at = excluded.updated_at
            """,
            (
                event.tenant_id,
                event.project_id,
                event.session_id,
                event.source,
                last_seq,
                last_contiguous_seq,
                canonical_utc_text(updated_at),
            ),
        )

    def list_events(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> tuple[CaptureEventRecord, ...]:
        rows = self.connection.execute(
            f"""
            SELECT {_EVENT_COLUMNS}
            FROM capture_events
            WHERE tenant_id = ? AND project_id = ? AND session_id = ?
            ORDER BY source ASC, seq ASC
            """,
            (tenant_id, project_id, session_id),
        ).fetchall()
        return tuple(_event_record_from_row(row) for row in rows)

    def list_watermarks(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> tuple[CaptureWatermark, ...]:
        rows = self.connection.execute(
            """
            SELECT source, last_seq, last_contiguous_seq, updated_at
            FROM capture_watermarks
            WHERE tenant_id = ? AND project_id = ? AND session_id = ?
            ORDER BY source ASC
            """,
            (tenant_id, project_id, session_id),
        ).fetchall()
        return tuple(_watermark_from_row(row) for row in rows)

    def get_session(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> CaptureSessionState | None:
        row = self.connection.execute(
            f"""
            SELECT {_SESSION_COLUMNS}
            FROM capture_sessions
            WHERE tenant_id = ? AND project_id = ? AND session_id = ?
            """,
            (tenant_id, project_id, session_id),
        ).fetchone()
        return None if row is None else _session_from_row(row)

    def list_sessions(
        self, *, tenant_id: str, project_id: str, limit: int, offset: int
    ) -> tuple[CaptureSessionState, ...]:
        if limit < 1:
            raise CaptureValidationError("limit must be >= 1")
        if limit > MAX_SESSION_LIST_LIMIT:
            raise CaptureValidationError(f"limit must be at most {MAX_SESSION_LIST_LIMIT}")
        if offset < 0:
            raise CaptureValidationError("offset must be >= 0")
        if offset > MAX_SESSION_LIST_OFFSET:
            raise CaptureValidationError(f"offset must be at most {MAX_SESSION_LIST_OFFSET}")
        rows = self.connection.execute(
            f"""
            SELECT {_SESSION_COLUMNS}
            FROM capture_sessions
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY last_seen_at DESC, session_id ASC
            LIMIT ? OFFSET ?
            """,
            (tenant_id, project_id, limit, offset),
        ).fetchall()
        return tuple(_session_from_row(row) for row in rows)
