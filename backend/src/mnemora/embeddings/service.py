"""Cached embedding service reusing exact (text, profile) vectors (S5, S7)."""

from collections.abc import Sequence

from mnemora.embeddings.cache_key import embedding_cache_key
from mnemora.embeddings.errors import EmbeddingProfileMismatchError, EmbeddingValidationError
from mnemora.embeddings.ports import EmbeddingCache, EmbeddingHealth, EmbeddingProvider
from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.vectors import EmbeddingVector


class CachedEmbeddingService:
    """Wraps a provider with an exact cache and enforces profile compatibility."""

    def __init__(self, provider: EmbeddingProvider, cache: EmbeddingCache) -> None:
        self._provider = provider
        self._cache = cache

    def get_profile(self) -> EmbeddingProfile:
        return self._provider.get_profile()

    def health_check(self) -> EmbeddingHealth:
        return self._provider.health_check()

    def _ensure_provider_profile(self, profile: EmbeddingProfile) -> None:
        provider_profile = self._provider.get_profile()
        if (
            provider_profile.profile_id != profile.profile_id
            or provider_profile.dimensions != profile.dimensions
        ):
            raise EmbeddingProfileMismatchError(
                f"provider profile {provider_profile.profile_id} is incompatible with "
                f"requested profile {profile.profile_id}"
            )

    def embed_documents(
        self, items: Sequence[str], profile: EmbeddingProfile
    ) -> list[EmbeddingVector]:
        self._ensure_provider_profile(profile)
        resolved: dict[str, EmbeddingVector] = {}
        pending: dict[str, str] = {}
        keys: list[str] = []
        for text in items:
            key = embedding_cache_key(text, profile)
            keys.append(key)
            if key in resolved or key in pending:
                continue
            cached = self._cache.get(key)
            if cached is None:
                pending[key] = text
                continue
            cached.ensure_compatible(profile)
            resolved[key] = cached
        if pending:
            pending_keys = list(pending)
            vectors = self._provider.embed_documents(list(pending.values()), profile)
            if len(vectors) != len(pending_keys):
                raise EmbeddingValidationError(
                    f"provider returned {len(vectors)} vectors for {len(pending_keys)} documents"
                )
            for key, vector in zip(pending_keys, vectors, strict=True):
                vector.ensure_compatible(profile)
                self._cache.put(key, vector)
                resolved[key] = vector
        return [resolved[key] for key in keys]

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector:
        self._ensure_provider_profile(profile)
        key = embedding_cache_key(query, profile)
        cached = self._cache.get(key)
        if cached is not None:
            cached.ensure_compatible(profile)
            return cached
        vector = self._provider.embed_query(query, profile)
        vector.ensure_compatible(profile)
        self._cache.put(key, vector)
        return vector
