"""Frozen memory domain entities (spec 7.1, 7.2, 7.5; decisions D1, D2)."""

from datetime import UTC, datetime
from typing import Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mnemora.memory.enums import (
    Confidence,
    FeedbackOutcome,
    MemoryKind,
    MemoryState,
    MemoryType,
    SourceTrust,
)
from mnemora.memory.errors import InvalidMemoryScopeError
from mnemora.memory.kinds import normalize_applies_to_terms

_GLOBAL_TYPES = (MemoryType.PERSONAL_GLOBAL_KNOWLEDGE, MemoryType.USER_MEMORY)
_GLOBAL_PROJECT_ID = "*"


def ensure_memory_scope(memory_type: MemoryType, project_id: str) -> None:
    """Raise `InvalidMemoryScopeError` when project scope contradicts the type."""
    if memory_type in _GLOBAL_TYPES and project_id != _GLOBAL_PROJECT_ID:
        raise InvalidMemoryScopeError(
            f"{memory_type.value} requires project_id={_GLOBAL_PROJECT_ID!r}"
        )


def _new_id() -> str:
    return str(uuid4())


def _utc_now() -> datetime:
    return datetime.now(UTC)


class _FrozenEntity(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str = Field(default_factory=_new_id, min_length=1)


class MemoryItem(_FrozenEntity):
    """A memory identity with its current state, confidence and dedup hash."""

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    memory_type: MemoryType
    state: MemoryState = MemoryState.CANDIDATE
    confidence: Confidence = Confidence.MEDIUM
    content_hash: str = Field(min_length=1)
    current_version_id: str | None = None
    created_at: datetime = Field(default_factory=_utc_now)
    updated_at: datetime = Field(default_factory=_utc_now)
    kind: MemoryKind = MemoryKind.FACT
    topic_key: str | None = Field(default=None, min_length=1)
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    superseded_by: str | None = Field(default=None, min_length=1)
    applies_to: tuple[str, ...] | None = None
    source_trust: SourceTrust = SourceTrust.UNTRUSTED

    @field_validator("applies_to")
    @classmethod
    def _normalize_applies_to(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        return normalize_applies_to_terms(value)

    @model_validator(mode="after")
    def _validate_scope(self) -> Self:
        try:
            ensure_memory_scope(self.memory_type, self.project_id)
        except InvalidMemoryScopeError as exc:
            raise ValueError(str(exc)) from exc
        return self

    @model_validator(mode="after")
    def _validate_validity(self) -> Self:
        if (
            self.valid_from is not None
            and self.valid_to is not None
            and self.valid_to <= self.valid_from
        ):
            raise ValueError("valid_to must be after valid_from")
        return self


class MemoryVersion(_FrozenEntity):
    """One immutable content version of a memory item."""

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(default="default", min_length=1)
    memory_id: str = Field(min_length=1)
    version_number: int = Field(ge=1)
    content: str
    content_hash: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    created_at: datetime = Field(default_factory=_utc_now)


class MemorySource(_FrozenEntity):
    """Origin of a memory (session, harness, actor, artifact)."""

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(default="default", min_length=1)
    memory_id: str = Field(min_length=1)
    source_type: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    session_id: str | None = None
    harness: str | None = None
    artifact_ref: str | None = None
    created_at: datetime = Field(default_factory=_utc_now)


class MemoryEvidence(_FrozenEntity):
    """Evidence supporting a memory item, optionally linked to a source."""

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(default="default", min_length=1)
    memory_id: str = Field(min_length=1)
    source_id: str | None = None
    evidence_type: str = Field(min_length=1)
    reference: str = Field(min_length=1)
    excerpt: str | None = None
    source_trust: SourceTrust = SourceTrust.UNTRUSTED
    created_at: datetime = Field(default_factory=_utc_now)


class MemoryAnchor(BaseModel):
    """A memory linked to a repository-relative file and symbol (S9, S12)."""

    model_config = ConfigDict(frozen=True)

    memory_id: str = Field(min_length=1)
    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    relative_path: str = Field(min_length=1)
    qualified_name: str = ""
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    created_at: datetime = Field(default_factory=_utc_now)


class MemoryFeedback(_FrozenEntity):
    """One outcome signal recorded for a memory and session (S10, S12)."""

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    memory_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    outcome: FeedbackOutcome
    source_trust: SourceTrust = SourceTrust.UNTRUSTED
    created_at: datetime = Field(default_factory=_utc_now)


class MemoryEvent(_FrozenEntity):
    """Append-only lineage event for a memory item (spec 7.5, 24.5)."""

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(default="default", min_length=1)
    memory_id: str = Field(min_length=1)
    event_type: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    session_id: str | None = None
    harness: str | None = None
    confidence: Confidence = Confidence.MEDIUM
    evidence_refs: tuple[str, ...] = ()
    payload: dict[str, object] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_utc_now)


class MemoryIdempotencyRecord(_FrozenEntity):
    """Stored ingest result replayed for a repeated idempotency key (D4, S6)."""

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    memory_id: str = Field(min_length=1)
    version_id: str | None = None
    created: bool
    state: MemoryState = MemoryState.CANDIDATE
    created_at: datetime = Field(default_factory=_utc_now)


class MemoryApproval(_FrozenEntity):
    """Recorded consent for a destructive memory operation, linked to audit."""

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    memory_id: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    approved_at: datetime = Field(default_factory=_utc_now)
    audit_event_id: str = Field(min_length=1)


class MemoryOperationIdempotencyRecord(_FrozenEntity):
    """Stored Curator maintenance/delete result replayed for a repeated key."""

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    memory_id: str = Field(min_length=1)
    state: MemoryState = MemoryState.CANDIDATE
    approval_id: str | None = None
    created_at: datetime = Field(default_factory=_utc_now)


class MemorySupersedeRecord(_FrozenEntity):
    """Stored supersede result replayed for a repeated idempotency key."""

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    previous_id: str = Field(min_length=1)
    new_memory_id: str = Field(min_length=1)
    new_version_id: str | None = None
    new_content_hash: str = Field(min_length=1)
    since: datetime
    reason: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    state: MemoryState = MemoryState.ACTIVE
    created_at: datetime = Field(default_factory=_utc_now)


class MemoryOriginDeleteRecord(_FrozenEntity):
    """Stored origin-delete result replayed for a repeated idempotency key."""

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    result_json: str = Field(min_length=2)
    created_at: datetime = Field(default_factory=_utc_now)
