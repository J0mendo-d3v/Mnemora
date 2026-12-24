"""Pydantic request and response contracts for the memory HTTP API (S7, D7)."""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mnemora.ingestion.observation import Observation
from mnemora.ingestion.sanitization import contains_secret_like
from mnemora.memory.enums import (
    Confidence,
    FeedbackOutcome,
    MemoryKind,
    MemoryState,
    MemoryType,
    SourceTrust,
)
from mnemora.memory.ingest import MAX_EXCERPT_CHARS
from mnemora.memory.kinds import normalize_applies_to_terms
from mnemora.retrieval.models import MemoryHistoryEntry, MemorySearchResult, SessionIndexItem


class ErrorResponse(BaseModel):
    """Uniform error payload returned by the API endpoints."""

    detail: str


class MemoryIngestRequest(Observation):
    """Request contract for `POST /v1/memory/ingest`."""


class MemoryIngestResponse(BaseModel):
    """Response contract for `POST /v1/memory/ingest`."""

    memory_id: str = Field(min_length=1)
    state: MemoryState
    duplicate: bool
    suggested_kind: MemoryKind | None = None


class MemorySearchResponse(BaseModel):
    """Response contract for `GET /v1/memory/search`."""

    results: list[MemorySearchResult]


def _reject_secret_text(value: str | None) -> str | None:
    """Reject credential-like free text before it can reach audit storage."""
    if value is not None and contains_secret_like(value):
        raise ValueError("must not contain credential-like content")
    return value


MAX_MAINTENANCE_ACTOR_CHARS = 128
MAX_MAINTENANCE_REASON_CHARS = 1000
MAX_MAINTENANCE_EVIDENCE_REF_CHARS = 256


class MemoryMaintenanceRequest(BaseModel):
    """Request body for non-destructive Curator maintenance operations."""

    # Strip surrounding whitespace before min_length validation so blank or
    # whitespace-only actor, reason and evidence_ref values are rejected and
    # stored values never carry padding.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    actor: str = Field(min_length=1, max_length=MAX_MAINTENANCE_ACTOR_CHARS)
    reason: str = Field(min_length=1, max_length=MAX_MAINTENANCE_REASON_CHARS)
    evidence_ref: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_MAINTENANCE_EVIDENCE_REF_CHARS,
    )
    idempotency_key: str = Field(min_length=1)

    @field_validator("actor", "reason", "evidence_ref", "idempotency_key")
    @classmethod
    def _no_secret_text(cls, value: str | None) -> str | None:
        return _reject_secret_text(value)


class MemoryMaintenanceResponse(BaseModel):
    """Response body for a successful Curator maintenance transition."""

    memory_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    state: MemoryState


class MemoryApprovalRequest(BaseModel):
    """Request body recording explicit consent for destructive deletion."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    actor: str = Field(min_length=1, max_length=MAX_MAINTENANCE_ACTOR_CHARS)
    reason: str = Field(min_length=1, max_length=MAX_MAINTENANCE_REASON_CHARS)

    @field_validator("actor", "reason")
    @classmethod
    def _no_secret_text(cls, value: str) -> str:
        return _reject_secret_text(value) or ""


class MemoryApprovalResponse(BaseModel):
    """Recorded consent approval linked to one append-only audit event."""

    approval_id: str = Field(min_length=1)
    audit_event_id: str = Field(min_length=1)
    memory_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    operation: Literal["DELETE"]
    actor: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    approved_at: datetime


class MemoryDeleteRequest(BaseModel):
    """Request body for consent-gated destructive deletion."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    approval_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)

    @field_validator("approval_id", "idempotency_key")
    @classmethod
    def _no_secret_text(cls, value: str) -> str:
        return _reject_secret_text(value) or ""


class MemoryDeleteResponse(BaseModel):
    """Response body for an audited destructive deletion replay-safe result."""

    memory_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    state: MemoryState
    approval_id: str = Field(min_length=1)


MAX_ORIGIN_SESSION_CHARS = 200


class MemoryOriginDeleteRequest(BaseModel):
    """Request body for deleting everything that came from one session."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    actor: str = Field(min_length=1, max_length=MAX_MAINTENANCE_ACTOR_CHARS)
    reason: str = Field(min_length=1, max_length=MAX_MAINTENANCE_REASON_CHARS)
    idempotency_key: str = Field(min_length=1)

    @field_validator("actor", "reason", "idempotency_key")
    @classmethod
    def _no_secret_text(cls, value: str) -> str:
        return _reject_secret_text(value) or ""


class MemoryOriginDeleteResponse(BaseModel):
    """Response body for an audited delete-by-origin operation."""

    session_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    deleted_memory_ids: list[str]
    kept_memory_ids: list[str]
    removed_evidence: int
    removed_sources: int
    updated_proposals: int
    updated_verdicts: int
    removed_verdict_evidence: int
    removed_supersede_rows: int
    audit_event_id: str = Field(min_length=1)


MAX_TOPIC_KEY_CHARS = 200


class MemorySupersedeRequest(BaseModel):
    """Request body for replacing a current memory with a new valid fact."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tenant_id: str | None = None
    project_id: str | None = None
    memory_type: MemoryType = MemoryType.PROJECT_MEMORY
    content: str = Field(min_length=1)
    kind: MemoryKind = MemoryKind.FACT
    topic_key: str | None = Field(default=None, min_length=1, max_length=MAX_TOPIC_KEY_CHARS)
    applies_to: tuple[str, ...] | None = None
    valid_from: datetime | None = Field(
        default=None,
        description="Optional; must equal since after UTC normalization; it is the only boundary.",
    )
    actor: str = Field(min_length=1, max_length=MAX_MAINTENANCE_ACTOR_CHARS)
    session_id: str = Field(default="api-supersede", min_length=1)
    harness: str = Field(default="api", min_length=1)
    timestamp: datetime | None = None
    event_type: str = Field(default="supersede", min_length=1)
    confidence: Confidence = Confidence.MEDIUM
    source_type: str = Field(default="session", min_length=1)
    artifact_ref: str | None = None
    evidence_refs: tuple[str, ...] = ()
    evidence_type: str = Field(default="artifact", min_length=1)
    excerpt: str | None = Field(default=None, min_length=1, max_length=MAX_EXCERPT_CHARS)
    since: datetime
    reason: str = Field(min_length=1, max_length=MAX_MAINTENANCE_REASON_CHARS)
    idempotency_key: str = Field(min_length=1)

    @field_validator("actor", "reason", "idempotency_key")
    @classmethod
    def _no_secret_text(cls, value: str) -> str:
        return _reject_secret_text(value) or ""

    @field_validator("applies_to")
    @classmethod
    def _normalize_applies_to(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        return normalize_applies_to_terms(value)


class MemorySupersedeResponse(BaseModel):
    """Response body for one supersede transaction or its idempotent replay."""

    previous_id: str = Field(min_length=1)
    new_memory_id: str = Field(min_length=1)
    new_version_id: str | None = None
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    state: MemoryState
    since: datetime


class MemoryFeedbackRequest(BaseModel):
    """Request body for recording one outcome signal for a memory (S10)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    session_id: str = Field(min_length=1, max_length=MAX_ORIGIN_SESSION_CHARS)
    outcome: FeedbackOutcome
    actor: str = Field(min_length=1, max_length=MAX_MAINTENANCE_ACTOR_CHARS)
    content: str | None = Field(default=None, min_length=1, max_length=2000)

    @field_validator("session_id", "actor", "content")
    @classmethod
    def _no_secret_text(cls, value: str | None) -> str | None:
        return _reject_secret_text(value)

    @model_validator(mode="after")
    def _validate_content(self) -> Self:
        if self.outcome is FeedbackOutcome.CORRECTED and self.content is None:
            raise ValueError("corrected feedback requires replacement content")
        if self.outcome is not FeedbackOutcome.CORRECTED and self.content is not None:
            raise ValueError("content is only allowed for corrected feedback")
        return self


class MemoryFeedbackResponse(BaseModel):
    """Response body for one recorded feedback signal and replacement proposal."""

    feedback_id: str = Field(min_length=1)
    memory_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    outcome: FeedbackOutcome
    source_trust: SourceTrust
    created_at: datetime
    replayed: bool
    proposal_id: str | None = None


class MemoryHistoryResponse(BaseModel):
    """Response contract for `GET /v1/memory/history`."""

    entries: list[MemoryHistoryEntry]


class MemorySessionIndexResponse(BaseModel):
    """Response contract for `GET /v1/memory/session-index` (S8)."""

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    text: str
    current_count: int = Field(ge=0)
    candidate_count: int = Field(ge=0)
    items: list[SessionIndexItem]


class MemoryDetailResponse(BaseModel):
    """Response contract for `GET /v1/memory/{memory_id}`."""

    memory_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    memory_type: MemoryType
    state: MemoryState
    confidence: Confidence
    content: str
    version_id: str = Field(min_length=1)
    version_number: int = Field(ge=1)
