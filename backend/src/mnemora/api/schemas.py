"""Pydantic request and response contracts for the memory HTTP API (S7, D7)."""

from pydantic import BaseModel, Field

from mnemora.ingestion.observation import Observation
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.retrieval.models import MemorySearchResult


class ErrorResponse(BaseModel):
    """Uniform error payload returned by the memory endpoints."""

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
