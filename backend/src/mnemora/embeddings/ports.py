"""Ports for embedding providers and the exact embedding cache (S5, S7)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.vectors import EmbeddingVector


@dataclass(frozen=True, slots=True)
class EmbeddingHealth:
    """Health report exposing which model, revision and runtime serve embeddings."""

    healthy: bool
    provider_id: str
    model_id: str
    model_revision: str
    runtime: str
    precision: str
    dimensions: int


class EmbeddingProvider(Protocol):
    """Embedding provider port exactly as S5 names its operations."""

    def embed_documents(
        self, items: Sequence[str], profile: EmbeddingProfile
    ) -> list[EmbeddingVector]: ...

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector: ...

    def get_profile(self) -> EmbeddingProfile: ...

    def health_check(self) -> EmbeddingHealth: ...


class EmbeddingCache(Protocol):
    """Exact cache port keyed by the D4 hash, independent of any vector table."""

    def get(self, cache_key: str) -> EmbeddingVector | None: ...

    def put(self, cache_key: str, vector: EmbeddingVector) -> None: ...

    def delete(self, cache_key: str) -> None: ...


class EmbeddingQueryService(Protocol):
    """Query-embedding port used by retrieval with the active profile."""

    def get_profile(self) -> EmbeddingProfile | None: ...

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector: ...
