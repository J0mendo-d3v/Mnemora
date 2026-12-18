"""Fake provider and cached embedding service tests (S5, S6, S7, D7)."""

from __future__ import annotations

import math
from collections.abc import Sequence

import pytest

from mnemora.embeddings.errors import EmbeddingProfileMismatchError
from mnemora.embeddings.fake import FAKE_PROFILE, FakeEmbeddingProvider
from mnemora.embeddings.ports import EmbeddingHealth
from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.embeddings.vectors import EmbeddingVector


def make_profile(**overrides: object) -> EmbeddingProfile:
    fields: dict[str, object] = {
        "provider_id": FAKE_PROFILE.provider_id,
        "model_id": FAKE_PROFILE.model_id,
        "model_revision": FAKE_PROFILE.model_revision,
        "tokenizer_revision": FAKE_PROFILE.tokenizer_revision,
        "runtime": FAKE_PROFILE.runtime,
        "precision": FAKE_PROFILE.precision,
        "dimensions": FAKE_PROFILE.dimensions,
        "normalization": FAKE_PROFILE.normalization,
        "task_type": FAKE_PROFILE.task_type,
        "preprocessing_version": FAKE_PROFILE.preprocessing_version,
        "chunking_version": FAKE_PROFILE.chunking_version,
    }
    fields.update(overrides)
    return EmbeddingProfile(**fields)  # type: ignore[arg-type]


class MemoryCache:
    """In-memory `EmbeddingCache` port implementation for unit tests."""

    def __init__(self) -> None:
        self.entries: dict[str, EmbeddingVector] = {}
        self.calls: list[tuple[str, str]] = []

    def get(self, cache_key: str) -> EmbeddingVector | None:
        self.calls.append(("get", cache_key))
        return self.entries.get(cache_key)

    def put(self, cache_key: str, vector: EmbeddingVector) -> None:
        self.calls.append(("put", cache_key))
        self.entries[cache_key] = vector

    def delete(self, cache_key: str) -> None:
        self.calls.append(("delete", cache_key))
        self.entries.pop(cache_key, None)


class CountingProvider:
    """Wraps the fake provider and counts provider embeddings."""

    def __init__(self, inner: FakeEmbeddingProvider) -> None:
        self.inner = inner
        self.document_calls: list[list[str]] = []
        self.query_calls: list[str] = []

    def embed_documents(
        self, items: Sequence[str], profile: EmbeddingProfile
    ) -> list[EmbeddingVector]:
        self.document_calls.append(list(items))
        return self.inner.embed_documents(items, profile)

    def embed_query(self, query: str, profile: EmbeddingProfile) -> EmbeddingVector:
        self.query_calls.append(query)
        return self.inner.embed_query(query, profile)

    def get_profile(self) -> EmbeddingProfile:
        return self.inner.get_profile()

    def health_check(self) -> EmbeddingHealth:
        return self.inner.health_check()


def test_fake_provider_is_deterministic_l2_normalized_and_384_dimensional() -> None:
    provider = FakeEmbeddingProvider()
    profile = provider.get_profile()

    first = provider.embed_documents(["Deploy uses WAL mode", "Otra nota"], profile)
    second = provider.embed_documents(["Deploy uses WAL mode", "Otra nota"], profile)

    assert profile.dimensions == 384
    assert first == second
    assert len(first) == 2
    for vector in first:
        assert vector.profile_id == profile.profile_id
        assert vector.dimensions == 384
        assert len(vector.values) == 384
        assert math.isclose(math.sqrt(sum(v * v for v in vector.values)), 1.0, abs_tol=1e-5)
    assert first[0] != first[1]

    query = provider.embed_query("Deploy uses WAL mode", profile)
    assert query == first[0]
    assert provider.embed_query("  Deploy uses WAL mode  ", profile) == query

    health = provider.health_check()
    assert health.healthy is True
    assert health.model_id == profile.model_id
    assert health.model_revision == profile.model_revision
    assert health.runtime == profile.runtime
    assert health.dimensions == 384


def test_fake_provider_rejects_incompatible_profile() -> None:
    provider = FakeEmbeddingProvider()
    other = make_profile(precision="int8")

    with pytest.raises(EmbeddingProfileMismatchError):
        provider.embed_documents(["text"], other)
    with pytest.raises(EmbeddingProfileMismatchError):
        provider.embed_query("text", other)


def test_cached_service_returns_identical_vector_without_calling_provider_again() -> None:
    provider = CountingProvider(FakeEmbeddingProvider())
    cache = MemoryCache()
    service = CachedEmbeddingService(provider, cache)
    profile = provider.get_profile()

    first = service.embed_documents(["Deploy uses WAL mode", "Deploy uses WAL mode"], profile)
    assert len(provider.document_calls) == 1
    assert provider.document_calls == [["Deploy uses WAL mode"]]
    assert first[0] == first[1]

    second = service.embed_documents(["Deploy uses WAL mode"], profile)
    assert len(provider.document_calls) == 1
    assert second == [first[0]]
    assert len(cache.entries) == 1

    query = service.embed_query("Deploy uses WAL mode", profile)
    assert provider.query_calls == []
    assert query == first[0]

    assert service.embed_query("Deploy uses WAL mode", profile) == query
    assert provider.query_calls == []

    uncached = service.embed_query("Nueva consulta", profile)
    assert provider.query_calls == ["Nueva consulta"]
    assert service.embed_query("Nueva consulta", profile) == uncached
    assert provider.query_calls == ["Nueva consulta"]


def test_cached_service_misses_when_profile_changes() -> None:
    cache = MemoryCache()
    provider_a = CountingProvider(FakeEmbeddingProvider())
    service_a = CachedEmbeddingService(provider_a, cache)
    profile_a = provider_a.get_profile()
    vector_a = service_a.embed_documents(["Deploy uses WAL mode"], profile_a)[0]

    other_profile = make_profile(precision="int8")
    provider_b = CountingProvider(FakeEmbeddingProvider(other_profile))
    service_b = CachedEmbeddingService(provider_b, cache)

    vector_b = service_b.embed_documents(["Deploy uses WAL mode"], other_profile)[0]

    assert len(provider_b.document_calls) == 1
    assert vector_b != vector_a
    assert vector_b.profile_id == other_profile.profile_id
    assert len(cache.entries) == 2


def test_cached_service_rejects_provider_profile_mismatch() -> None:
    provider = CountingProvider(FakeEmbeddingProvider())
    cache = MemoryCache()
    service = CachedEmbeddingService(provider, cache)
    other = make_profile(model_revision="c" * 40)

    with pytest.raises(EmbeddingProfileMismatchError):
        service.embed_documents(["text"], other)
    with pytest.raises(EmbeddingProfileMismatchError):
        service.embed_query("text", other)

    assert provider.document_calls == []
    assert provider.query_calls == []
    assert cache.entries == {}


def test_cached_service_rejects_cached_vector_from_other_profile() -> None:
    provider = CountingProvider(FakeEmbeddingProvider())
    cache = MemoryCache()
    service = CachedEmbeddingService(provider, cache)
    profile = provider.get_profile()
    other = make_profile(precision="int8")
    from mnemora.embeddings.cache_key import embedding_cache_key

    cache.entries[embedding_cache_key("text", profile)] = EmbeddingVector(
        profile_id=other.profile_id, values=tuple([0.01] * 384)
    )

    with pytest.raises(EmbeddingProfileMismatchError):
        service.embed_documents(["text"], profile)
    assert provider.document_calls == []


def test_cached_service_delegates_get_profile_and_health_check() -> None:
    provider = FakeEmbeddingProvider()
    service = CachedEmbeddingService(provider, MemoryCache())

    assert service.get_profile() == provider.get_profile()
    assert service.health_check() == provider.health_check()
