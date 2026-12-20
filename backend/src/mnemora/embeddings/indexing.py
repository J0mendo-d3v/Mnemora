"""Explicit indexing of memory versions into the vector store (S8, D6, D9)."""

from mnemora.config.settings import Settings
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.embeddings.vector_store import VectorStore
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.memory.entities import MemoryVersion


class EmbeddingIndexService:
    """Embeds one memory version through the exact cache and upserts its vector."""

    def __init__(self, embeddings: CachedEmbeddingService, vectors: VectorStore) -> None:
        self._embeddings = embeddings
        self._vectors = vectors

    def index_version(self, version: MemoryVersion) -> EmbeddingVector:
        profile = self._embeddings.get_profile()
        vector = self._embeddings.embed_documents([version.content], profile)[0]
        self._vectors.upsert(
            memory_version_id=version.id,
            vector=vector,
            profile=profile,
        )
        return vector


def build_embedding_index_service(
    settings: Settings,
    *,
    embeddings: CachedEmbeddingService,
    vectors: VectorStore,
) -> EmbeddingIndexService | None:
    """Return the optional ingest indexer only when explicitly enabled by settings."""
    if not settings.embedding_indexing_enabled:
        return None
    return EmbeddingIndexService(embeddings=embeddings, vectors=vectors)


__all__ = ["EmbeddingIndexService", "build_embedding_index_service"]
