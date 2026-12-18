"""Contracts between the Ingestion Gateway and the Curator (S4, D5)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from mnemora.memory.enums import Confidence, MemoryState, MemoryType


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


class IngestResult(BaseModel):
    """Outcome of an ingest, replayed verbatim for a repeated idempotency key."""

    model_config = ConfigDict(frozen=True)

    memory_id: str = Field(min_length=1)
    version_id: str | None = None
    created: bool
    state: MemoryState = MemoryState.CANDIDATE
    replayed: bool = False

    def __eq__(self, other: object) -> bool:
        """Compare identity fields; replay metadata does not change the result."""
        if not isinstance(other, IngestResult):
            return False
        return (
            self.memory_id == other.memory_id
            and self.version_id == other.version_id
            and self.created == other.created
        )
