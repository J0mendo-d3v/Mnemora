"""End-to-end semantic search pipelines over the judged D8 corpus (S1, S10)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from memory_api_support import delete_with_consent
from mnemora.curator.service import CuratorService
from mnemora.embeddings.errors import EmbeddingRuntimeUnavailableError
from mnemora.embeddings.fake import FakeEmbeddingProvider
from mnemora.embeddings.indexing import EmbeddingIndexService
from mnemora.embeddings.manifest import load_manifest, manifest_model_dir, manifest_runtime
from mnemora.embeddings.ports import EmbeddingHealth, EmbeddingProvider
from mnemora.embeddings.profile import EMBEDDING_DIMENSIONS, EmbeddingProfile
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.embeddings.vectors import EmbeddingVector
from mnemora.infra.embeddings.onnx_provider import OnnxEmbeddingProvider
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.infra.sqlite.memory_repository import (
    SqliteMemoryItemRepository,
    SqliteMemoryVersionRepository,
)
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import MemoryVersion
from mnemora.memory.enums import Confidence, MemoryType
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash
from mnemora.retrieval.models import SemanticSearchQuery
from mnemora.retrieval.quality import mean_metrics, query_metrics
from mnemora.retrieval.semantic import SemanticSearchService

PROJECT_ID = "corpus"
NOW = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)
CAPABILITY = issue_memory_write_capability()
TOLERANCE = 0.02
DATA_DIR = Path(__file__).resolve().parents[1] / "benchmarks" / "data"

T1_BASELINES: dict[str, dict[str, Any]] = {
    "onnx_fp32": {
        "overall": {
            "recall@5": 0.9524,
            "recall@10": 0.9762,
            "mrr": 1.0000,
            "ndcg@10": 0.9797,
        },
        "by_lang": {
            "es": {
                "recall@5": 0.9643,
                "recall@10": 0.9643,
                "mrr": 1.0000,
                "ndcg@10": 0.9793,
            },
            "en": {
                "recall@5": 0.8929,
                "recall@10": 0.9643,
                "mrr": 1.0000,
                "ndcg@10": 0.9689,
            },
            "code": {
                "recall@5": 1.0000,
                "recall@10": 1.0000,
                "mrr": 1.0000,
                "ndcg@10": 0.9909,
            },
        },
    },
    "onnx_int8": {
        "overall": {
            "recall@5": 0.9524,
            "recall@10": 0.9762,
            "mrr": 1.0000,
            "ndcg@10": 0.9788,
        },
        "by_lang": {
            "es": {
                "recall@5": 0.9643,
                "recall@10": 1.0000,
                "mrr": 1.0000,
                "ndcg@10": 0.9797,
            },
            "en": {
                "recall@5": 0.8929,
                "recall@10": 0.9286,
                "mrr": 1.0000,
                "ndcg@10": 0.9672,
            },
            "code": {
                "recall@5": 1.0000,
                "recall@10": 1.0000,
                "mrr": 1.0000,
                "ndcg@10": 0.9895,
            },
        },
    },
}

T4_PIPELINE_BASELINES: dict[str, Any] = {
    "overall": {
        "recall@5": 0.9524,
        "recall@10": 0.9881,
        "mrr": 1.0000,
        "ndcg@10": 0.9800,
    },
    "by_lang": {
        "es": {
            "recall@5": 1.0000,
            "recall@10": 1.0000,
            "mrr": 1.0000,
            "ndcg@10": 0.9821,
        },
        "en": {
            "recall@5": 0.8571,
            "recall@10": 0.9643,
            "mrr": 1.0000,
            "ndcg@10": 0.9670,
        },
        "code": {
            "recall@5": 1.0000,
            "recall@10": 1.0000,
            "mrr": 1.0000,
            "ndcg@10": 0.9909,
        },
    },
}


class CountingProvider:
    """Counts provider embedding requests while delegating to the real provider."""

    def __init__(self, inner: EmbeddingProvider) -> None:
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


def _load_records(pattern: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in sorted(DATA_DIR.glob(pattern)):
        loaded = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(loaded, list)
        records.extend(loaded)
    return records


def _request(doc: dict[str, Any]) -> IngestRequest:
    content = str(doc["text"])
    return IngestRequest(
        tenant_id="default",
        project_id=PROJECT_ID,
        memory_type=MemoryType.PROJECT_MEMORY,
        content=content,
        content_hash=content_hash(content),
        actor="developer",
        session_id="session-1",
        harness="pi",
        event_type="observation",
        confidence=Confidence.MEDIUM,
        source_type="session",
        artifact_ref=f"corpus-{doc['id']}",
        evidence_type="artifact",
        evidence_refs=(f"corpus-{doc['id']}",),
        observed_at=NOW,
        idempotency_key=f"corpus-{doc['id']}",
    )


def _index_document(
    connection: sqlite3.Connection,
    curator: CuratorService,
    indexer: EmbeddingIndexService,
    doc: dict[str, Any],
) -> MemoryVersion:
    result = curator.ingest(_request(doc))
    assert result.version_id is not None
    curator.promote(result.memory_id, actor="reviewer")
    version = SqliteMemoryVersionRepository(connection, capability=CAPABILITY).get(
        result.version_id
    )
    assert version is not None
    indexer.index_version(version)
    return version


def _services(
    connection: sqlite3.Connection, provider: EmbeddingProvider
) -> tuple[
    CuratorService,
    CachedEmbeddingService,
    SqliteEmbeddingVectorStore,
    EmbeddingIndexService,
    SemanticSearchService,
]:
    cache = SqliteEmbeddingCacheRepository(connection)
    embeddings = CachedEmbeddingService(provider, cache)
    store = SqliteEmbeddingVectorStore(connection)
    indexer = EmbeddingIndexService(embeddings, store)
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    service = SemanticSearchService(embeddings, store)
    return curator, embeddings, store, indexer, service


def _replace_version(
    connection: sqlite3.Connection,
    indexer: EmbeddingIndexService,
    *,
    memory_id: str,
    old_version: MemoryVersion,
    new_content: str,
) -> MemoryVersion:
    new_version = MemoryVersion(
        id=f"{memory_id}-version-2",
        tenant_id=old_version.tenant_id,
        project_id=old_version.project_id,
        memory_id=memory_id,
        version_number=2,
        content=new_content,
        content_hash=content_hash(new_content),
        actor="developer",
        created_at=NOW,
    )
    SqliteMemoryVersionRepository(connection, capability=CAPABILITY).add(new_version)
    items = SqliteMemoryItemRepository(connection, capability=CAPABILITY)
    item = items.get(memory_id)
    assert item is not None
    items.update(item.model_copy(update={"current_version_id": new_version.id}))
    indexer.index_version(new_version)
    return new_version


def _assert_quality_within_baselines(metrics: dict[str, Any]) -> None:
    # Overall quality and per-language nDCG@10/MRR stay within 0.02 of both T1 runtimes.
    # Per-language recall uses the T4 batch-invariant pipeline baseline: T1 encoded the
    # corpus/queries in batches of 32, while the T2 provider encodes one text at a time
    # (documented INT8 batch-composition effect, at most 0.036 on per-language recall).
    for runtime_name, baseline in T1_BASELINES.items():
        for metric, expected in baseline["overall"].items():
            assert metrics["overall"][metric] == pytest.approx(expected, abs=TOLERANCE), (
                f"{runtime_name} overall {metric}: {metrics['overall'][metric]} vs {expected}"
            )
        for lang, expected_metrics in baseline["by_lang"].items():
            for metric in ("mrr", "ndcg@10"):
                assert metrics["by_lang"][lang][metric] == pytest.approx(
                    expected_metrics[metric], abs=TOLERANCE
                ), f"{runtime_name} {lang} {metric}: {metrics['by_lang'][lang][metric]}"
    for metric, expected in T4_PIPELINE_BASELINES["overall"].items():
        assert metrics["overall"][metric] == pytest.approx(expected, abs=TOLERANCE), (
            f"pipeline overall {metric}: {metrics['overall'][metric]} vs {expected}"
        )
    for lang, expected_metrics in T4_PIPELINE_BASELINES["by_lang"].items():
        for metric, expected in expected_metrics.items():
            assert metrics["by_lang"][lang][metric] == pytest.approx(expected, abs=TOLERANCE), (
                f"pipeline {lang} {metric}: {metrics['by_lang'][lang][metric]}"
            )


def test_fake_provider_semantic_search_pipeline_cache_update_delete(
    tmp_path: Path,
) -> None:
    documents = _load_records("documents_*.json")
    queries = _load_records("queries_*.json")
    provider = CountingProvider(FakeEmbeddingProvider())
    profile = provider.get_profile()
    connection = connect(tmp_path / "pipeline-fake.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        curator, embeddings, store, indexer, service = _services(connection, provider)
        versions: dict[str, MemoryVersion] = {}
        for doc in documents:
            versions[str(doc["id"])] = _index_document(connection, curator, indexer, doc)

        assert profile.dimensions == EMBEDDING_DIMENSIONS
        vector_dimensions = [
            int(row[0])
            for row in connection.execute("SELECT DISTINCT dimensions FROM embedding_vectors")
        ]
        assert vector_dimensions == [EMBEDDING_DIMENSIONS]
        assert connection.execute("SELECT COUNT(*) FROM embedding_vectors").fetchone()[0] == len(
            documents
        )

        first_doc = documents[0]
        first_version = versions[str(first_doc["id"])]
        document_calls = len(provider.document_calls)
        repeated = embeddings.embed_documents([str(first_doc["text"])], profile)[0]
        assert len(provider.document_calls) == document_calls
        assert repeated == store.get(memory_version_id=first_version.id, profile=profile)

        query = SemanticSearchQuery(project_id=PROJECT_ID, query=str(queries[0]["text"]), limit=10)
        response = service.search(query)
        assert response.profile == profile
        assert all(hit.profile_id == profile.profile_id for hit in response.results)
        query_calls = len(provider.query_calls)
        assert service.search(query) == response
        assert len(provider.query_calls) == query_calls

        new_content = "contenido actualizado sobre energía solar y baterías"
        new_version = _replace_version(
            connection,
            indexer,
            memory_id=first_version.memory_id,
            old_version=first_version,
            new_content=new_content,
        )
        updated = service.search(
            SemanticSearchQuery(project_id=PROJECT_ID, query=new_content, limit=10)
        )
        assert updated.results
        assert updated.results[0].memory_id == first_version.memory_id
        assert updated.results[0].memory_version_id == new_version.id
        assert store.get(memory_version_id=first_version.id, profile=profile) is not None

        delete_with_consent(curator, first_version.memory_id)
        after_delete = service.search(
            SemanticSearchQuery(project_id=PROJECT_ID, query=new_content, limit=10)
        )
        assert first_version.memory_id not in {hit.memory_id for hit in after_delete.results}
        assert store.get(memory_version_id=new_version.id, profile=profile) is None
    finally:
        connection.close()


def _real_provider() -> CountingProvider:
    manifest = load_manifest()
    directory = manifest_model_dir(manifest)
    if not directory.is_dir():
        pytest.skip("embedding model not downloaded on this machine")
    try:
        inner = OnnxEmbeddingProvider(threads=2)
    except EmbeddingRuntimeUnavailableError:
        pytest.skip("optional embeddings extra is not installed")
    return CountingProvider(inner)


@pytest.mark.model
def test_real_onnx_semantic_search_quality_cache_update_delete() -> None:
    manifest = load_manifest()
    directory = manifest_model_dir(manifest)
    if not directory.is_dir():
        pytest.skip("embedding model not downloaded on this machine")
    provider = _real_provider()
    profile = provider.get_profile()
    int8 = manifest_runtime(manifest, "onnx_int8")
    expected_precision = (
        int8.precision if int8 is not None and (directory / int8.model_file).is_file() else "fp32"
    )
    assert profile.precision == expected_precision
    assert profile.dimensions == EMBEDDING_DIMENSIONS

    documents = _load_records("documents_*.json")
    queries = _load_records("queries_*.json")
    with tempfile.TemporaryDirectory(prefix="mnemora-semantic-pipeline-") as scratch:
        connection = connect(Path(scratch) / "pipeline.db", busy_timeout_ms=5000)
        apply_migrations(connection)
        try:
            curator, embeddings, store, indexer, service = _services(connection, provider)
            versions: dict[str, MemoryVersion] = {}
            for doc in documents:
                versions[str(doc["id"])] = _index_document(connection, curator, indexer, doc)

            vector_dimensions = [
                int(row[0])
                for row in connection.execute("SELECT DISTINCT dimensions FROM embedding_vectors")
            ]
            assert vector_dimensions == [EMBEDDING_DIMENSIONS]
            assert connection.execute("SELECT COUNT(*) FROM embedding_vectors").fetchone()[
                0
            ] == len(documents)
            assert all(version.content for version in versions.values())

            first_doc = documents[0]
            first_version = versions[str(first_doc["id"])]
            document_calls = len(provider.document_calls)
            repeated = embeddings.embed_documents([str(first_doc["text"])], profile)[0]
            assert len(provider.document_calls) == document_calls
            assert repeated == store.get(memory_version_id=first_version.id, profile=profile)

            version_to_doc = {version.id: doc_id for doc_id, version in versions.items()}
            per_query: list[dict[str, float]] = []
            by_lang: dict[str, list[dict[str, float]]] = defaultdict(list)
            for query in queries:
                response = service.search(
                    SemanticSearchQuery(
                        project_id=PROJECT_ID,
                        query=str(query["text"]),
                        limit=10,
                    )
                )
                assert response.profile == profile
                assert all(hit.profile_id == profile.profile_id for hit in response.results)
                ranked_docs = [
                    version_to_doc[hit.memory_version_id]
                    for hit in response.results
                    if hit.memory_version_id in version_to_doc
                ]
                metrics = query_metrics(ranked_docs, query["relevance"])
                per_query.append(metrics)
                by_lang[str(query["lang"])].append(metrics)
            measured = {
                "overall": mean_metrics(per_query),
                "by_lang": {
                    lang: mean_metrics(lang_metrics)
                    for lang, lang_metrics in sorted(by_lang.items())
                },
            }
            _assert_quality_within_baselines(measured)

            query_text = str(queries[0]["text"])
            first_response = service.search(
                SemanticSearchQuery(project_id=PROJECT_ID, query=query_text, limit=10)
            )
            query_calls = len(provider.query_calls)
            second_response = service.search(
                SemanticSearchQuery(project_id=PROJECT_ID, query=query_text, limit=10)
            )
            assert second_response == first_response
            assert len(provider.query_calls) == query_calls

            new_content = "contenido actualizado sobre energía solar y baterías de litio"
            new_version = _replace_version(
                connection,
                indexer,
                memory_id=first_version.memory_id,
                old_version=first_version,
                new_content=new_content,
            )
            updated = service.search(
                SemanticSearchQuery(project_id=PROJECT_ID, query=new_content, limit=10)
            )
            assert updated.results
            assert updated.results[0].memory_id == first_version.memory_id
            assert updated.results[0].memory_version_id == new_version.id
            assert store.get(memory_version_id=first_version.id, profile=profile) is not None

            delete_with_consent(curator, first_version.memory_id)
            after_delete = service.search(
                SemanticSearchQuery(project_id=PROJECT_ID, query=new_content, limit=10)
            )
            assert first_version.memory_id not in {hit.memory_id for hit in after_delete.results}
            assert store.get(memory_version_id=new_version.id, profile=profile) is None
        finally:
            connection.close()
