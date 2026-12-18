"""Real-model ONNX provider tests (marked `model`, skipped when model/extras absent)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from mnemora.embeddings.errors import (
    EmbeddingProfileMismatchError,
    EmbeddingRuntimeUnavailableError,
)
from mnemora.embeddings.manifest import (
    load_manifest,
    manifest_model_dir,
    manifest_runtime,
)
from mnemora.embeddings.ports import EmbeddingHealth
from mnemora.embeddings.profile import EmbeddingProfile
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.infra.embeddings.onnx_provider import OnnxEmbeddingProvider
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.migrations import apply_migrations

pytestmark = pytest.mark.model


class CountingProvider:
    def __init__(self, inner: OnnxEmbeddingProvider) -> None:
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


@pytest.fixture(scope="module")
def provider() -> OnnxEmbeddingProvider:
    manifest = load_manifest()
    directory = manifest_model_dir(manifest)
    if not directory.is_dir():
        pytest.skip("embedding model not downloaded on this machine")
    try:
        return OnnxEmbeddingProvider(threads=2)
    except EmbeddingRuntimeUnavailableError:
        pytest.skip("optional embeddings extra is not installed")


def test_real_provider_profile_and_health_check_report_model_revision_runtime(
    provider: OnnxEmbeddingProvider,
) -> None:
    manifest = load_manifest()
    directory = manifest_model_dir(manifest)
    profile = provider.get_profile()
    int8 = manifest_runtime(manifest, "onnx_int8")
    expected_precision = (
        int8.precision if int8 is not None and (directory / int8.model_file).is_file() else "fp32"
    )

    assert profile.provider_id == "onnxruntime"
    assert profile.model_id == manifest.model_id
    assert profile.model_revision == manifest.revision
    assert profile.tokenizer_revision == manifest.revision
    assert profile.runtime == "onnxruntime-cpu"
    assert profile.precision == expected_precision
    assert profile.dimensions == 384
    assert profile.normalization == "l2"
    assert profile.preprocessing_version == manifest.preprocessing_version

    health = provider.health_check()
    assert health.healthy is True
    assert health.model_id == profile.model_id
    assert health.model_revision == manifest.revision
    assert health.runtime == profile.runtime
    assert health.precision == profile.precision
    assert health.dimensions == 384


def test_real_provider_vectors_are_384_dim_l2_normalized_and_deterministic(
    provider: OnnxEmbeddingProvider,
) -> None:
    profile = provider.get_profile()
    texts = [
        "Deploy uses WAL mode",
        "Configuración en español con Unicode NFKC",
        "SELECT id FROM users WHERE active = true;",
    ]

    first = provider.embed_documents(texts, profile)
    second = provider.embed_documents(texts, profile)

    assert len(first) == 3
    assert first == second
    for vector in first:
        assert vector.profile_id == profile.profile_id
        assert vector.dimensions == 384
        assert len(vector.values) == 384
        norm = math.sqrt(sum(value * value for value in vector.values))
        assert math.isclose(norm, 1.0, abs_tol=1e-4)
    assert first[0] != first[1]

    single = provider.embed_documents([texts[0]], profile)[0]
    assert provider.embed_query(texts[0], profile) == single
    assert provider.embed_query("  " + texts[0] + "  ", profile) == single
    assert provider.embed_documents([], profile) == []


def test_real_provider_embed_documents_is_batch_invariant(
    provider: OnnxEmbeddingProvider,
) -> None:
    profile = provider.get_profile()
    texts = [
        "hola",
        "Deploy uses WAL mode",
        "SELECT id FROM users WHERE active = true;",
        "Configuración en español con Unicode NFKC y una frase bastante más larga "
        "que obliga a rellenar con tokens de padding las secuencias cortas del lote.",
        "vector search",
        "import sqlite3",
        "Os vectores normalizados se almacenan como blobs float32 little-endian.",
        "OK",
    ]

    batched = provider.embed_documents(texts, profile)
    singles = [provider.embed_documents([text], profile)[0] for text in texts]
    queries = [provider.embed_query(text, profile) for text in texts]

    assert [vector.to_bytes() for vector in batched] == [vector.to_bytes() for vector in singles]
    assert [vector.to_bytes() for vector in batched] == [vector.to_bytes() for vector in queries]


def test_real_provider_rejects_incompatible_profile(provider: OnnxEmbeddingProvider) -> None:
    profile = provider.get_profile()
    other = (
        replace(profile, precision="fp32")
        if profile.precision != "fp32"
        else replace(profile, precision="int8-dynamic-quint8-avx2")
    )

    with pytest.raises(EmbeddingProfileMismatchError):
        provider.embed_documents(["text"], other)
    with pytest.raises(EmbeddingProfileMismatchError):
        provider.embed_query("text", other)


def test_real_provider_supports_configured_threads(provider: OnnxEmbeddingProvider) -> None:
    manifest = load_manifest()
    if not manifest_model_dir(manifest).is_dir():
        pytest.skip("embedding model not downloaded on this machine")
    try:
        single_threaded = OnnxEmbeddingProvider(threads=1)
    except EmbeddingRuntimeUnavailableError:
        pytest.skip("optional embeddings extra is not installed")

    profile = single_threaded.get_profile()
    vectors = single_threaded.embed_documents(["Deploy uses WAL mode"], profile)

    assert single_threaded.get_profile() == provider.get_profile()
    assert len(vectors) == 1
    assert vectors[0].dimensions == 384
    norm = math.sqrt(sum(value * value for value in vectors[0].values))
    assert math.isclose(norm, 1.0, abs_tol=1e-4)


def test_cached_path_returns_identical_vector_without_calling_provider_again(
    provider: OnnxEmbeddingProvider, tmp_path: Path
) -> None:
    counting = CountingProvider(provider)
    profile = provider.get_profile()
    database_path = tmp_path / "cache.db"

    connection = connect(database_path, busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        service = CachedEmbeddingService(counting, SqliteEmbeddingCacheRepository(connection))
        first = service.embed_documents(["Deploy uses WAL mode"], profile)
        assert len(counting.document_calls) == 1

        second = service.embed_documents(["Deploy uses WAL mode"], profile)
        assert len(counting.document_calls) == 1
        assert second == first
    finally:
        connection.close()

    second_connection = connect(database_path, busy_timeout_ms=1000)
    try:
        counting_after = CountingProvider(provider)
        service_after = CachedEmbeddingService(
            counting_after, SqliteEmbeddingCacheRepository(second_connection)
        )
        assert service_after.embed_documents(["Deploy uses WAL mode"], profile) == first
        assert service_after.embed_query("Deploy uses WAL mode", profile) == first[0]
        assert counting_after.document_calls == []
        assert counting_after.query_calls == []
    finally:
        second_connection.close()


def test_cached_path_rejects_changed_profile_without_touching_cache(
    provider: OnnxEmbeddingProvider, tmp_path: Path
) -> None:
    profile = provider.get_profile()
    changed = replace(profile, precision="other-precision")
    database_path = tmp_path / "cache.db"
    connection = connect(database_path, busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        cache = SqliteEmbeddingCacheRepository(connection)
        service = CachedEmbeddingService(CountingProvider(provider), cache)
        service.embed_documents(["Deploy uses WAL mode"], profile)

        with pytest.raises(EmbeddingProfileMismatchError):
            service.embed_documents(["Deploy uses WAL mode"], changed)

        rows = connection.execute("SELECT COUNT(*) FROM embedding_cache").fetchone()
        assert rows is not None and int(rows[0]) == 1
        assert cache.get("no-such-key") is None
    finally:
        connection.close()
