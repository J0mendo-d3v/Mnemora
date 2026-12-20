"""Port for profile-scoped exact vector storage and search (S6, S8, D5)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.memory.enums import MemoryState


@dataclass(frozen=True, slots=True)
class VectorSearchHit:
    """One exact cosine search hit for a stored memory version vector."""

    memory_id: str
    memory_version_id: str
    profile_id: str
    score: float


class VectorStore(Protocol):
    """Exact vector persistence and search boundary hidden behind the port.

    Search considers only each memory's current version (`memory_items.current_version_id`);
    superseded version vectors remain stored so an idempotent delete can remove them all.
    """

    def upsert(
        self,
        *,
        memory_version_id: str,
        vector: EmbeddingVector,
        profile: EmbeddingProfile,
    ) -> None: ...

    def get(
        self,
        *,
        memory_version_id: str,
        profile: EmbeddingProfile,
    ) -> EmbeddingVector | None: ...

    def delete_by_memory(self, memory_id: str) -> int: ...

    def search(
        self,
        *,
        query_vector: EmbeddingVector,
        profile: EmbeddingProfile,
        tenant_id: str = "default",
        project_id: str,
        states: Sequence[MemoryState] = (MemoryState.ACTIVE,),
        limit: int = 10,
    ) -> list[VectorSearchHit]: ...
