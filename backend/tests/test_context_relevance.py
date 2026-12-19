"""Relevance evaluation tests over the synthetic context corpus (T4, D9)."""

from __future__ import annotations

import itertools
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

BENCHMARKS_DIR = Path(__file__).resolve().parents[1] / "benchmarks"
if str(BENCHMARKS_DIR) not in sys.path:
    sys.path.insert(0, str(BENCHMARKS_DIR))

from context_eval_corpus import (  # noqa: E402
    SeededCorpus,
    load_memories,
    load_queries,
    open_database,
    seed_corpus,
)

from mnemora.config.pip import ProjectProfile  # noqa: E402
from mnemora.config.settings import Settings  # noqa: E402
from mnemora.context_engine import (  # noqa: E402
    ChannelSelection,
    ContextBuildResult,
    ContextEngineService,
    ContextItemKind,
    ContextRequest,
    RrfParams,
)
from mnemora.embeddings.errors import (  # noqa: E402
    EmbeddingModelUnavailableError,
    EmbeddingRuntimeUnavailableError,
)
from mnemora.embeddings.fake import FakeEmbeddingProvider  # noqa: E402
from mnemora.embeddings.manifest import (  # noqa: E402
    load_manifest,
    manifest_model_dir,
    manifest_runtime,
)
from mnemora.infra.embeddings.onnx_provider import OnnxEmbeddingProvider  # noqa: E402
from mnemora.infra.sqlite.advisor_profiles import (  # noqa: E402
    SqliteAdvisorProfileRepository,
)
from mnemora.infra.sqlite.context_channels import build_context_engine  # noqa: E402
from mnemora.retrieval.quality import mean_metrics, query_metrics  # noqa: E402

CHANNELS_BOTH = ChannelSelection(lexical=True, semantic=True, code=False)
CHANNELS_LEXICAL = ChannelSelection(lexical=True, semantic=False, code=False)
CHANNELS_SEMANTIC = ChannelSelection(lexical=False, semantic=True, code=False)
EVAL_BUDGET_BYTES = 128 * 1024
BUDGET_LEVELS = (4 * 1024, 16 * 1024, 64 * 1024)
ALLOWED_STATES = {"ACTIVE", "UNCERTAIN", "DEPRECATED", "DELETED", "CANDIDATE"}


def _scopes(seeded: SeededCorpus) -> list[tuple[str, str]]:
    return sorted({(str(item["tenant"]), str(item["project"])) for item in seeded.memories})


def _configure(
    connection: Any,
    scopes: Sequence[tuple[str, str]],
    *,
    rrf: RrfParams | None = None,
    budget_bytes: int = EVAL_BUDGET_BYTES,
) -> None:
    repository = SqliteAdvisorProfileRepository(connection)
    for tenant_id, project_id in scopes:
        repository.upsert(
            ProjectProfile(
                tenant_id=tenant_id,
                project_id=project_id,
                channels=CHANNELS_BOTH,
                rrf=rrf or RrfParams(),
                context_budget_bytes=budget_bytes,
            )
        )


def _engine(connection: Any, database_path: Path, seeded: SeededCorpus) -> ContextEngineService:
    settings = Settings(database_path=database_path, sqlite_busy_timeout_ms=1000)
    return build_context_engine(
        connection,
        settings,
        embedding_provider=seeded.embeddings,
        vector_store=seeded.vectors,
    )


def _ranked_keys(result: ContextBuildResult, id_to_memory_key: Mapping[str, str]) -> list[str]:
    items = [
        item
        for kind in ContextItemKind
        for item in result.package.items_by_section.get(kind, ())
        if item.provenance.memory_id is not None
    ]
    items.sort(key=lambda item: (-item.score, item.provenance.memory_id or ""))
    return [
        id_to_memory_key[item.provenance.memory_id]
        for item in items
        if item.provenance.memory_id in id_to_memory_key
    ]


def _per_query_metrics(
    engine: ContextEngineService,
    seeded: SeededCorpus,
    id_to_memory_key: Mapping[str, str],
    *,
    channels: ChannelSelection,
    budget_bytes: int = EVAL_BUDGET_BYTES,
) -> tuple[list[dict[str, float]], int]:
    metrics: list[dict[str, float]] = []
    dropped = 0
    for query in seeded.queries:
        request = ContextRequest(
            tenant_id=str(query["tenant"]),
            project_id=str(query["project"]),
            query=str(query["text"]),
            channels=channels,
            budget_bytes=budget_bytes,
        )
        result = engine.build_detailed(request)
        dropped += result.diagnostics.scope_violations_dropped
        relevance = {str(key): int(grade) for key, grade in query["relevance"].items()}
        metrics.append(query_metrics(_ranked_keys(result, id_to_memory_key), relevance))
    return metrics, dropped


@pytest.fixture(scope="module")
def fake_corpus(
    tmp_path_factory: pytest.TempPathFactory,
) -> Any:
    directory = tmp_path_factory.mktemp("context-eval-fake")
    database_path = directory / "eval.db"
    connection = open_database(database_path)
    seeded = seed_corpus(connection, embedding_provider=FakeEmbeddingProvider())
    yield connection, database_path, seeded
    connection.close()


def test_corpus_is_self_consistent() -> None:
    memories = load_memories()
    queries = load_queries()
    memory_by_key = {str(item["key"]): item for item in memories}

    assert len(memories) == 120
    assert len(memory_by_key) == len(memories)
    assert len(queries) == 50
    assert len({str(query["id"]) for query in queries}) == len(queries)
    assert {str(item["tenant"]) for item in memories} == {"tenant-alfa", "tenant-beta"}
    assert len({str(item["project"]) for item in memories}) == 3
    assert {str(item["state"]) for item in memories} == ALLOWED_STATES
    assert {str(item["lang"]) for item in memories} == {"es", "en", "code"}
    for memory in memories:
        assert str(memory["text"]).strip()
        assert str(memory["source_kind"]).strip()
        datetime.fromisoformat(str(memory["created"]))

    scopes = {(str(item["tenant"]), str(item["project"])) for item in memories}
    for query in queries:
        scope = (str(query["tenant"]), str(query["project"]))
        assert scope in scopes
        assert str(query["text"]).strip()
        assert str(query["lang"]) in {"es", "en", "code"}
        relevance = query["relevance"]
        assert relevance
        for memory_key, grade in relevance.items():
            assert grade in (1, 2)
            memory = memory_by_key[str(memory_key)]
            assert memory["state"] == "ACTIVE"
            assert (memory["tenant"], memory["project"]) == scope
        forbidden = [str(item) for item in query["must_not_appear"]]
        assert forbidden
        assert set(forbidden).isdisjoint(set(relevance))
        for memory_key in forbidden:
            memory = memory_by_key[memory_key]
            assert not (
                memory["state"] == "ACTIVE" and (memory["tenant"], memory["project"]) == scope
            )


def test_no_out_of_scope_or_forbidden_item_appears_for_any_query(
    fake_corpus: Any,
) -> None:
    connection, database_path, seeded = fake_corpus
    _configure(connection, _scopes(seeded))
    engine = _engine(connection, database_path, seeded)
    id_to_memory_key = {
        memory_id: memory_key for memory_key, memory_id in seeded.memory_ids.items()
    }
    active_by_scope: dict[tuple[str, str], set[str]] = {}
    for memory in seeded.memories:
        if memory["state"] == "ACTIVE":
            scope = (str(memory["tenant"]), str(memory["project"]))
            active_by_scope.setdefault(scope, set()).add(str(memory["key"]))

    for query in seeded.queries:
        allowed = active_by_scope[(str(query["tenant"]), str(query["project"]))]
        forbidden = {str(item) for item in query["must_not_appear"]}
        for channels in (CHANNELS_LEXICAL, CHANNELS_SEMANTIC, CHANNELS_BOTH):
            request = ContextRequest(
                tenant_id=str(query["tenant"]),
                project_id=str(query["project"]),
                query=str(query["text"]),
                channels=channels,
                budget_bytes=EVAL_BUDGET_BYTES,
            )
            result = engine.build_detailed(request)
            assert result.diagnostics.scope_violations_dropped == 0
            for items in result.package.items_by_section.values():
                for item in items:
                    memory_id = item.provenance.memory_id
                    if memory_id is not None:
                        memory_key = id_to_memory_key[memory_id]
                        assert memory_key in allowed
                        assert memory_key not in forbidden
                    for bad_key in forbidden:
                        assert bad_key not in item.text
            for citation in result.package.citations:
                for bad_key in forbidden:
                    assert bad_key not in citation.citation_id
                    assert bad_key not in citation.label


def test_rrf_ndcg_with_fake_provider_stays_within_floor_of_lexical(
    fake_corpus: Any,
) -> None:
    connection, database_path, seeded = fake_corpus
    _configure(connection, _scopes(seeded))
    engine = _engine(connection, database_path, seeded)
    id_to_memory_key = {
        memory_id: memory_key for memory_key, memory_id in seeded.memory_ids.items()
    }
    lexical_metrics, _ = _per_query_metrics(
        engine, seeded, id_to_memory_key, channels=CHANNELS_LEXICAL
    )
    rrf_metrics, dropped = _per_query_metrics(
        engine, seeded, id_to_memory_key, channels=CHANNELS_BOTH
    )
    assert dropped == 0
    lexical_ndcg = mean_metrics(lexical_metrics)["ndcg@10"]
    rrf_ndcg = mean_metrics(rrf_metrics)["ndcg@10"]
    assert rrf_ndcg >= lexical_ndcg - 0.02


def test_two_runs_produce_identical_packages_and_hashes(fake_corpus: Any) -> None:
    connection, database_path, seeded = fake_corpus
    _configure(connection, _scopes(seeded))
    first_engine = _engine(connection, database_path, seeded)
    second_engine = _engine(connection, database_path, seeded)
    for query in seeded.queries:
        request = ContextRequest(
            tenant_id=str(query["tenant"]),
            project_id=str(query["project"]),
            query=str(query["text"]),
            channels=CHANNELS_BOTH,
            budget_bytes=EVAL_BUDGET_BYTES,
        )
        first = first_engine.build_detailed(request)
        second = second_engine.build_detailed(request)
        assert first.package == second.package
        assert first.package.context_hash == second.package.context_hash
        assert first.diagnostics == second.diagnostics


def test_budget_recall_is_monotonic_non_decreasing(fake_corpus: Any) -> None:
    connection, database_path, seeded = fake_corpus
    id_to_memory_key = {
        memory_id: memory_key for memory_key, memory_id in seeded.memory_ids.items()
    }
    per_budget: dict[int, list[dict[str, float]]] = {}
    for budget in BUDGET_LEVELS:
        _configure(connection, _scopes(seeded), budget_bytes=budget)
        engine = _engine(connection, database_path, seeded)
        metrics, dropped = _per_query_metrics(
            engine,
            seeded,
            id_to_memory_key,
            channels=CHANNELS_BOTH,
            budget_bytes=budget,
        )
        assert dropped == 0
        per_budget[budget] = metrics
    for earlier, later in itertools.pairwise(BUDGET_LEVELS):
        for before, after in zip(per_budget[earlier], per_budget[later], strict=True):
            assert after["recall@5"] >= before["recall@5"]
            assert after["recall@10"] >= before["recall@10"]
        earlier_mean = mean_metrics(per_budget[earlier])
        later_mean = mean_metrics(per_budget[later])
        assert later_mean["recall@5"] >= earlier_mean["recall@5"]
        assert later_mean["recall@10"] >= earlier_mean["recall@10"]


@pytest.fixture(scope="module")
def real_provider() -> Any:
    manifest = load_manifest()
    directory = manifest_model_dir(manifest)
    if not directory.is_dir():
        pytest.skip("embedding model not downloaded on this machine")
    int8 = manifest_runtime(manifest, "onnx_int8")
    if int8 is None:
        pytest.skip("manifest has no onnx_int8 runtime")
    try:
        provider = OnnxEmbeddingProvider(threads=2)
    except (EmbeddingModelUnavailableError, EmbeddingRuntimeUnavailableError):
        pytest.skip("embedding model or optional extras are not available")
    if provider.get_profile().precision != int8.precision:
        pytest.skip("ONNX INT8 model file is not available")
    return provider


@pytest.mark.model
def test_real_model_rrf_meets_floor_and_acceptance(real_provider: Any, tmp_path: Path) -> None:
    database_path = tmp_path / "eval-real.db"
    connection = open_database(database_path)
    try:
        seeded = seed_corpus(connection, embedding_provider=real_provider)
        _configure(connection, _scopes(seeded))
        engine = _engine(connection, database_path, seeded)
        id_to_memory_key = {
            memory_id: memory_key for memory_key, memory_id in seeded.memory_ids.items()
        }
        lexical_metrics, _ = _per_query_metrics(
            engine, seeded, id_to_memory_key, channels=CHANNELS_LEXICAL
        )
        semantic_metrics, semantic_dropped = _per_query_metrics(
            engine, seeded, id_to_memory_key, channels=CHANNELS_SEMANTIC
        )
        rrf_metrics, rrf_dropped = _per_query_metrics(
            engine, seeded, id_to_memory_key, channels=CHANNELS_BOTH
        )
        assert semantic_dropped == 0
        assert rrf_dropped == 0
        lexical_ndcg = mean_metrics(lexical_metrics)["ndcg@10"]
        semantic_ndcg = mean_metrics(semantic_metrics)["ndcg@10"]
        rrf_ndcg = mean_metrics(rrf_metrics)["ndcg@10"]
        assert rrf_ndcg >= lexical_ndcg - 0.02
        assert rrf_ndcg >= max(lexical_ndcg, semantic_ndcg) - 0.02
        for query in seeded.queries:
            request = ContextRequest(
                tenant_id=str(query["tenant"]),
                project_id=str(query["project"]),
                query=str(query["text"]),
                channels=CHANNELS_BOTH,
                budget_bytes=EVAL_BUDGET_BYTES,
            )
            result = engine.build_detailed(request)
            assert result.diagnostics.scope_violations_dropped == 0
            forbidden = {str(item) for item in query["must_not_appear"]}
            for items in result.package.items_by_section.values():
                for item in items:
                    for bad_key in forbidden:
                        assert bad_key not in item.text
    finally:
        connection.close()
