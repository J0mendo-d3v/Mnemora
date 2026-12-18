"""Retrieval contracts: search query, ranking hits and hydrated memories (D7)."""

from pydantic import BaseModel, ConfigDict, Field

from mnemora.memory.entities import MemoryItem, MemoryVersion
from mnemora.memory.enums import Confidence, MemoryState, MemoryType


class SearchQuery(BaseModel):
    """Validated search request scoped to one tenant and project."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    query: str
    states: tuple[MemoryState, ...] = (MemoryState.ACTIVE,)
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0)


class MemorySearchResult(BaseModel):
    """One ranked hit with the memory's current version content and state."""

    model_config = ConfigDict(frozen=True)

    memory_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    memory_type: MemoryType
    state: MemoryState
    confidence: Confidence
    content: str
    score: float


class RetrievedMemory(BaseModel):
    """A memory item hydrated with its current immutable version."""

    model_config = ConfigDict(frozen=True)

    item: MemoryItem
    version: MemoryVersion
