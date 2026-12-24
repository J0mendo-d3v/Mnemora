"""Retrieval contracts: search query, ranking hits and hydrated memories (D7)."""

from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.memory.entities import MemoryItem, MemoryVersion
from mnemora.memory.enums import Confidence, MemoryKind, MemoryScope, MemoryState, MemoryType

MAX_SEARCH_QUERY_LENGTH = 256


class SearchQuery(BaseModel):
    """Validated search request scoped to one tenant and project."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    query: str = Field(min_length=1, max_length=MAX_SEARCH_QUERY_LENGTH)
    states: tuple[MemoryState, ...] = (MemoryState.ACTIVE,)
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0)
    as_of: datetime | None = None

    @field_validator("query")
    @classmethod
    def _require_non_blank_query(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query must not be blank")
        return value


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
    scope: MemoryScope | None = None
    preferred: bool = False


class MemoryHistoryEntry(BaseModel):
    """One memory in the ordered validity chain of a topic."""

    model_config = ConfigDict(frozen=True)

    memory_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    kind: MemoryKind
    topic_key: str | None = None
    state: MemoryState
    content: str | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    superseded_by: str | None = None
    applies_to: tuple[str, ...] | None = None
    suggested_kind: MemoryKind | None = None


class RetrievedMemory(BaseModel):
    """A memory item hydrated with its current immutable version."""

    model_config = ConfigDict(frozen=True)

    item: MemoryItem
    version: MemoryVersion


class SemanticSearchQuery(BaseModel):
    """Validated semantic search request scoped to one tenant and project."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(default="default", min_length=1)
    project_id: str = Field(min_length=1)
    query: str = Field(min_length=1, max_length=MAX_SEARCH_QUERY_LENGTH)
    states: tuple[MemoryState, ...] = (MemoryState.ACTIVE,)
    limit: int = Field(default=10, ge=1, le=50)

    @field_validator("query")
    @classmethod
    def _require_non_blank_query(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query must not be blank")
        return value


class SessionIndexRow(BaseModel):
    """One stored memory row read for the session index (S8)."""

    model_config = ConfigDict(frozen=True)

    memory_id: str = Field(min_length=1)
    kind: MemoryKind
    content: str
    valid_from: datetime | None = None
    scope: MemoryScope = MemoryScope.PROJECT


class SessionIndexSource(BaseModel):
    """Storage read result before rendering the bounded session index."""

    model_config = ConfigDict(frozen=True)

    current_count: int = Field(ge=0)
    candidate_count: int = Field(ge=0)
    rows: tuple[SessionIndexRow, ...] = ()
    visible_ids: tuple[str, ...] = ()


class SessionIndexItem(BaseModel):
    """One rendered item in the session index."""

    model_config = ConfigDict(frozen=True)

    ref: str = Field(min_length=1)
    memory_id: str = Field(min_length=1)
    kind: MemoryKind
    content: str
    valid_from: datetime | None = None
    scope: MemoryScope = MemoryScope.PROJECT


class SessionIndex(BaseModel):
    """Bounded, redacted project-memory index for session start (S8)."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    text: str
    current_count: int = Field(ge=0)
    candidate_count: int = Field(ge=0)
    items: tuple[SessionIndexItem, ...] = ()


@dataclass(frozen=True, slots=True)
class SemanticSearchResult:
    """One semantic hit with its memory identity, score and profile."""

    memory_id: str
    memory_version_id: str
    tenant_id: str
    project_id: str
    profile_id: str
    score: float


@dataclass(frozen=True, slots=True)
class SemanticSearchResponse:
    """Semantic hits together with the embedding profile that scored them."""

    profile: EmbeddingProfile
    results: tuple[SemanticSearchResult, ...]
