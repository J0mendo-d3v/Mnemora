"""Frozen memory domain entities (spec 7.1, 7.2, 7.5; decisions D1, D2)."""

from datetime import UTC, datetime
from typing import Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mnemora.memory.enums import Confidence, MemoryState, MemoryType

_GLOBAL_TYPES = (MemoryType.PERSONAL_GLOBAL_KNOWLEDGE, MemoryType.USER_MEMORY)
_GLOBAL_PROJECT_ID = "*"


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

    @model_validator(mode="after")
    def _validate_scope(self) -> Self:
        if (
            self.memory_type in _GLOBAL_TYPES
            and self.project_id != _GLOBAL_PROJECT_ID
        ):
            raise ValueError(
                f"{self.memory_type.value} requires project_id={_GLOBAL_PROJECT_ID!r}"
            )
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
