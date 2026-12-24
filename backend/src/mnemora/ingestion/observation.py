"""Validated observation accepted by the Ingestion Gateway (spec 7.5, 24.5)."""

from datetime import datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mnemora.memory.enums import Confidence, MemoryKind, MemoryType
from mnemora.memory.ingest import MAX_EXCERPT_CHARS
from mnemora.memory.kinds import normalize_applies_to_terms


class Observation(BaseModel):
    """One raw record with the full lineage context required by spec 24.5."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    memory_type: MemoryType
    content: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    harness: str = Field(min_length=1)
    timestamp: datetime
    event_type: str = Field(min_length=1)
    confidence: Confidence = Confidence.MEDIUM
    source_type: str = Field(default="session", min_length=1)
    artifact_ref: str | None = None
    evidence_refs: tuple[str, ...] = ()
    evidence_type: str = Field(default="artifact", min_length=1)
    excerpt: str | None = Field(default=None, min_length=1, max_length=MAX_EXCERPT_CHARS)
    idempotency_key: str = Field(min_length=1)
    kind: MemoryKind = MemoryKind.FACT
    topic_key: str | None = Field(default=None, min_length=1)
    valid_from: datetime | None = None
    applies_to: tuple[str, ...] | None = None

    @field_validator("applies_to")
    @classmethod
    def _normalize_applies_to(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        return normalize_applies_to_terms(value)

    @model_validator(mode="after")
    def _require_evidence(self) -> Self:
        if self.artifact_ref is None and not self.evidence_refs:
            raise ValueError("observation requires artifact_ref or evidence_refs")
        return self
