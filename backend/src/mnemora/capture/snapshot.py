"""Deterministic pure snapshot builder for the capture journal (S7; D4)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from mnemora.capture.enums import CaptureEventType
from mnemora.capture.models import (
    MAX_MODIFIED_FILES,
    MAX_TOP_TOOL_COUNTS,
    CaptureEventRecord,
    CaptureSessionState,
    CaptureSnapshot,
    compute_snapshot_hash,
)


def _top_counts(counts: dict[str, int], limit: int) -> dict[str, int]:
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]
    return {name: value for name, value in sorted(ranked)}


def _bounds(
    session: CaptureSessionState | None, events: Sequence[CaptureEventRecord]
) -> tuple[datetime | None, datetime | None]:
    if session is not None:
        return session.first_seen_at, session.ended_at
    if not events:
        return None, None
    times = [record.event.occurred_at for record in events]
    return min(times), max(times)


def build_snapshot(
    *,
    tenant_id: str,
    project_id: str,
    session_id: str,
    session: CaptureSessionState | None,
    events: Sequence[CaptureEventRecord],
    watermarks: Mapping[str, int],
    pending_verdicts: int,
) -> CaptureSnapshot:
    """Aggregate stored rows into a deterministic, bounded snapshot (S7)."""
    ordered = sorted(events, key=lambda record: (record.event.source, record.event.seq))
    event_counts: dict[str, int] = {}
    tool_counts: dict[str, int] = {}
    failure_counts: dict[str, int] = {}
    modified: set[str] = set()
    compaction_count = 0
    for record in ordered:
        event = record.event
        key = event.event_type.value
        event_counts[key] = event_counts.get(key, 0) + 1
        if event.event_type is CaptureEventType.TOOL_EXECUTED and event.tool_name is not None:
            tool_counts[event.tool_name] = tool_counts.get(event.tool_name, 0) + 1
        if event.event_type is CaptureEventType.TOOL_FAILED and event.tool_name is not None:
            failure_counts[event.tool_name] = failure_counts.get(event.tool_name, 0) + 1
        if event.event_type is CaptureEventType.FILE_CHANGED:
            modified.update(event.path_refs)
        if event.event_type is CaptureEventType.SESSION_COMPACTED:
            compaction_count += 1
    sorted_files = sorted(modified)
    started_at, ended_at = _bounds(session, ordered)
    snapshot = CaptureSnapshot(
        tenant_id=tenant_id,
        project_id=project_id,
        session_id=session_id,
        started_at=started_at,
        ended_at=ended_at,
        event_counts=dict(sorted(event_counts.items())),
        tool_counts=_top_counts(tool_counts, MAX_TOP_TOOL_COUNTS),
        tool_failure_counts=_top_counts(failure_counts, MAX_TOP_TOOL_COUNTS),
        modified_files=tuple(sorted_files[:MAX_MODIFIED_FILES]),
        modified_files_total=len(sorted_files),
        compaction_count=compaction_count,
        last_seq_by_source=dict(sorted(watermarks.items())),
        pending_verdicts=pending_verdicts,
    )
    return snapshot.model_copy(update={"snapshot_hash": compute_snapshot_hash(snapshot)})


__all__ = ["build_snapshot"]
