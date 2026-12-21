"""Pydantic request and response contracts for the memory HTTP API (S7, D7)."""

from pydantic import BaseModel, ConfigDict, Field

from mnemora.ingestion.observation import Observation
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.retrieval.models import MemorySearchResult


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


class MemorySearchResponse(BaseModel):
    """Response contract for `GET /v1/memory/search`."""

    results: list[MemorySearchResult]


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


class MemoryMaintenanceResponse(BaseModel):
    """Response body for a successful Curator maintenance transition."""

    memory_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    state: MemoryState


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
