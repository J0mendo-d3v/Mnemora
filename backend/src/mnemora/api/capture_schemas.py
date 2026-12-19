"""Pydantic request and response contracts for the capture HTTP API (S6, S7)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from mnemora.capture.enums import CaptureEventType, CaptureOutcome
from mnemora.capture.models import (
    IDENTIFIER_PATTERN,
    MAX_ACTOR_LENGTH,
    MAX_BATCH_EVENTS,
    MAX_DURATION_MS,
    MAX_EVIDENCE_REF_LENGTH,
    MAX_HARNESS_LENGTH,
    MAX_PATH_LENGTH,
    MAX_PATH_REFS,
    MAX_SESSION_ID_LENGTH,
    MAX_SOURCE_LENGTH,
    MAX_TOOL_NAME_LENGTH,
    SCOPE_ID_PATTERN,
    SESSION_ID_PATTERN,
    SOURCE_PATTERN,
)


class CaptureApiRequest(BaseModel):
    """Request base model rejecting unknown fields."""

    model_config = ConfigDict(extra="forbid")


class CaptureApiResponse(BaseModel):
    """Response base model reading attributes from domain models."""

    model_config = ConfigDict(from_attributes=True)


class CaptureEventRequest(CaptureApiRequest):
    """One event payload accepted inside a capture batch."""

    tenant_id: str | None = None
    project_id: str | None = None
    session_id: str = Field(
        min_length=1,
        max_length=MAX_SESSION_ID_LENGTH,
        pattern=SESSION_ID_PATTERN,
    )
    source: str = Field(
        min_length=1,
        max_length=MAX_SOURCE_LENGTH,
        pattern=SOURCE_PATTERN,
    )
    seq: int = Field(ge=0)
    event_type: CaptureEventType
    occurred_at: datetime
    harness: str = Field(
        min_length=1,
        max_length=MAX_HARNESS_LENGTH,
        pattern=IDENTIFIER_PATTERN,
    )
    actor: str = Field(
        min_length=1,
        max_length=MAX_ACTOR_LENGTH,
        pattern=IDENTIFIER_PATTERN,
    )
    tool_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_TOOL_NAME_LENGTH,
    )
    outcome: CaptureOutcome | None = None
    duration_ms: int | None = Field(default=None, ge=0, le=MAX_DURATION_MS)
    path_refs: list[Annotated[str, Field(max_length=MAX_PATH_LENGTH)]] = Field(
        default_factory=list,
        max_length=MAX_PATH_REFS,
    )
    counts: dict[str, int] = Field(default_factory=dict)
    evidence_ref: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_EVIDENCE_REF_LENGTH,
    )


class CaptureEventsRequest(CaptureApiRequest):
    """Request body for `POST /v1/capture/events`."""

    project_id: str = Field(
        min_length=1,
        max_length=128,
        pattern=SCOPE_ID_PATTERN,
    )
    events: list[CaptureEventRequest] = Field(
        min_length=1,
        max_length=MAX_BATCH_EVENTS,
    )


class CaptureSeqReportModel(CaptureApiResponse):
    """One sequence anomaly report returned after accepting a batch."""

    source: str
    seq: int
    last_seq_before: int
    last_contiguous_seq: int


class CaptureWatermarkModel(CaptureApiResponse):
    """Current per-session, per-source watermark after a batch append."""

    session_id: str
    source: str
    last_seq: int
    last_contiguous_seq: int


class CaptureEventsResponse(CaptureApiResponse):
    """Response body for `POST /v1/capture/events`."""

    accepted: int
    duplicates: int
    redactions: int
    watermarks: list[CaptureWatermarkModel]
    gaps: list[CaptureSeqReportModel]
    out_of_order: list[CaptureSeqReportModel]


class CaptureSessionModel(CaptureApiResponse):
    """Stored capture session aggregate returned by the session listing."""

    tenant_id: str
    project_id: str
    session_id: str
    harness: str
    first_seen_at: datetime
    last_seen_at: datetime
    ended_at: datetime | None
    event_count: int


class CaptureSessionListResponse(CaptureApiResponse):
    """Paginated session listing for one project."""

    project_id: str
    limit: int
    offset: int
    results: list[CaptureSessionModel]


class CaptureSnapshotResponse(CaptureApiResponse):
    """Deterministic compact snapshot for one capture session."""

    algorithm_version: int
    tenant_id: str
    project_id: str
    session_id: str
    started_at: datetime | None
    ended_at: datetime | None
    event_counts: dict[str, int]
    tool_counts: dict[str, int]
    tool_failure_counts: dict[str, int]
    modified_files: list[str]
    modified_files_total: int
    compaction_count: int
    last_seq_by_source: dict[str, int]
    sources_total: int
    sources_truncated: bool
    pending_verdicts: int
    snapshot_hash: str
