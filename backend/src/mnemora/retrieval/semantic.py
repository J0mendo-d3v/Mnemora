"""Semantic search service over query embeddings and the VectorStore port (S10)."""

from mnemora.embeddings.errors import (
    EmbeddingDimensionError,
    EmbeddingProfileMismatchError,
    NoActiveEmbeddingProfileError,
)
from mnemora.embeddings.ports import EmbeddingQueryService
from mnemora.embeddings.profile import EMBEDDING_DIMENSIONS, EmbeddingProfile
from mnemora.embeddings.vector_store import VectorStore
from mnemora.memory.enums import MemoryState
from mnemora.retrieval.models import (
    SemanticSearchQuery,
    SemanticSearchResponse,
    SemanticSearchResult,
)


class SemanticSearchService:
    """Embeds a query with the active profile and ranks current memory versions."""

    def __init__(self, embeddings: EmbeddingQueryService, vectors: VectorStore) -> None:
        self._embeddings = embeddings
        self._vectors = vectors

    def search(self, query: SemanticSearchQuery) -> SemanticSearchResponse:
        profile = self._active_profile()
        states = tuple(state for state in query.states if state is not MemoryState.DELETED)
        if not states:
            return SemanticSearchResponse(profile=profile, results=())
        query_vector = self._embeddings.embed_query(query.query, profile)
        if query_vector.profile_id != profile.profile_id or query_vector.dimensions != (
            profile.dimensions
        ):
            raise EmbeddingProfileMismatchError(
                f"query vector profile {query_vector.profile_id} "
                f"({query_vector.dimensions}d) is incompatible with active profile "
                f"{profile.profile_id} ({profile.dimensions}d)"
            )
        hits = self._vectors.search(
            query_vector=query_vector,
            profile=profile,
            tenant_id=query.tenant_id,
            project_id=query.project_id,
            states=states,
            limit=query.limit,
        )
        results = tuple(
            SemanticSearchResult(
                memory_id=hit.memory_id,
                memory_version_id=hit.memory_version_id,
                tenant_id=query.tenant_id,
                project_id=query.project_id,
                profile_id=hit.profile_id,
                score=hit.score,
            )
            for hit in hits
        )
        return SemanticSearchResponse(profile=profile, results=results)

    def _active_profile(self) -> EmbeddingProfile:
        profile = self._embeddings.get_profile()
        if profile is None:
            raise NoActiveEmbeddingProfileError("no active embedding profile is configured")
        if profile.dimensions != EMBEDDING_DIMENSIONS:
            raise EmbeddingDimensionError(
                f"active embedding profile {profile.profile_id} has {profile.dimensions} "
                f"dimensions; expected {EMBEDDING_DIMENSIONS}"
            )
        return profile
