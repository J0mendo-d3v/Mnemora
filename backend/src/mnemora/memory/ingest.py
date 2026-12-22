"""Contracts between the Ingestion Gateway and the Curator (S4, D5)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from mnemora.memory.enums import Confidence, MemoryKind, MemoryState, MemoryType


class IngestRequest(BaseModel):
    """Normalized observation handed to the Curator for a transactional commit."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    memory_type: MemoryType
    content: str = Field(min_length=1)
    content_hash: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    harness: str = Field(min_length=1)
    event_type: str = Field(min_length=1)
    confidence: Confidence
    source_type: str = Field(min_length=1)
    artifact_ref: str | None = None
    evidence_type: str = Field(min_length=1)
    evidence_refs: tuple[str, ...] = ()
    observed_at: datetime
    idempotency_key: str = Field(min_length=1)
    kind: MemoryKind = MemoryKind.FACT
    topic_key: str | None = Field(default=None, min_length=1)
    valid_from: datetime | None = None


class IngestResult(BaseModel):
    """Outcome of an ingest, replayed verbatim for a repeated idempotency key."""

    model_config = ConfigDict(frozen=True)

    memory_id: str = Field(min_length=1)
    version_id: str | None = None
    created: bool
    state: MemoryState = MemoryState.CANDIDATE
    replayed: bool = False


class SupersedeResult(BaseModel):
    """Outcome of a supersede transaction, replayed for a repeated key."""

    model_config = ConfigDict(frozen=True)

    previous_id: str = Field(min_length=1)
    new_memory_id: str = Field(min_length=1)
    new_version_id: str | None = None
    since: datetime
    state: MemoryState = MemoryState.ACTIVE
    replayed: bool = False
