"""Deterministic pure snapshot builder for the capture journal (S7; D4)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from mnemora.capture.models import (
    MAX_MODIFIED_FILES,
    MAX_SNAPSHOT_SOURCES,
    MAX_TOP_TOOL_COUNTS,
    CaptureSnapshot,
    compute_snapshot_hash,
)


@dataclass(frozen=True, slots=True)
class SnapshotProjection:
    """Bounded aggregate projection gathered by the snapshot repository."""

    event_counts: Mapping[str, int]
    tool_counts: Mapping[str, int]
    tool_failure_counts: Mapping[str, int]
    modified_files: tuple[str, ...]
    modified_files_total: int
    compaction_count: int
    started_at: datetime | None
    ended_at: datetime | None


def _top_counts(counts: Mapping[str, int], limit: int) -> dict[str, int]:
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]
    return {name: value for name, value in sorted(ranked)}


def _source_cap(
    watermarks: Mapping[str, int], sources_total: int | None
) -> tuple[dict[str, int], int, bool]:
    total = len(watermarks) if sources_total is None else max(sources_total, len(watermarks))
    ranked = sorted(watermarks.items(), key=lambda item: (-item[1], item[0]))[:MAX_SNAPSHOT_SOURCES]
    selected = {source: last_seq for source, last_seq in sorted(ranked)}
    return selected, total, total > len(selected)


def build_snapshot(
    *,
    tenant_id: str,
    project_id: str,
    session_id: str,
    projection: SnapshotProjection,
    watermarks: Mapping[str, int],
    pending_verdicts: int,
    sources_total: int | None = None,
) -> CaptureSnapshot:
    """Assemble a deterministic, bounded snapshot from pre-aggregated values (S7)."""
    last_seq_by_source, total_sources, truncated = _source_cap(watermarks, sources_total)
    sorted_files = sorted(projection.modified_files)
    snapshot = CaptureSnapshot(
        tenant_id=tenant_id,
        project_id=project_id,
        session_id=session_id,
        started_at=projection.started_at,
        ended_at=projection.ended_at,
        event_counts=dict(sorted(projection.event_counts.items())),
        tool_counts=_top_counts(projection.tool_counts, MAX_TOP_TOOL_COUNTS),
        tool_failure_counts=_top_counts(projection.tool_failure_counts, MAX_TOP_TOOL_COUNTS),
        modified_files=tuple(sorted_files[:MAX_MODIFIED_FILES]),
        modified_files_total=projection.modified_files_total,
        compaction_count=projection.compaction_count,
        last_seq_by_source=last_seq_by_source,
        sources_total=total_sources,
        sources_truncated=truncated,
        pending_verdicts=pending_verdicts,
    )
    return snapshot.model_copy(update={"snapshot_hash": compute_snapshot_hash(snapshot)})


__all__ = ["SnapshotProjection", "build_snapshot"]
