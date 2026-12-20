"""Channel, RRF integration and semantic-wiring tests (S2, S4; D3)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from code_corpus_support import materialize_project
from code_index_support import FixedClock, build_services, register_project
from context_engine_support import (
    NOW,
    OTHER_PROJECT,
    PROJECT,
    TENANT,
    add_memory,
    open_database,
    settings_for,
)
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.kinds import Language
from mnemora.config.pip import ProjectProfile
from mnemora.context_engine import (
    SECTION_ORDER,
    ChannelSelection,
    ContextEngineService,
    ContextItemKind,
    ContextRequest,
    MemoryCandidate,
    RrfParams,
)
from mnemora.embeddings.fake import FakeEmbeddingProvider
from mnemora.embeddings.indexing import EmbeddingIndexService
from mnemora.embeddings.service import CachedEmbeddingService
from mnemora.embeddings.vector_store import VectorSearchHit
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.context_channels import (
    SqliteCodeSymbolChannel,
    SqliteLexicalMemoryChannel,
    SqliteSemanticMemoryChannel,
    build_context_engine,
)
from mnemora.infra.sqlite.context_decisions import SqliteAcceptedDecisionReader
from mnemora.infra.sqlite.context_provenance import SqliteMemoryProvenanceReader
from mnemora.infra.sqlite.embedding_cache import SqliteEmbeddingCacheRepository
from mnemora.infra.sqlite.embedding_vectors import SqliteEmbeddingVectorStore
from mnemora.memory.enums import Confidence, MemoryState


class ListMemoryChannel:
    """Channel returning a fixed ranking of prepared candidates."""

    def __init__(self, candidates: tuple[MemoryCandidate, ...]) -> None:
        self._candidates = candidates

    def search(self, request: ContextRequest, *, limit: int) -> tuple[MemoryCandidate, ...]:
        return self._candidates[:limit]


class StaticProfileReader:
    """Profile reader returning one stored profile."""

    def __init__(self, profile: ProjectProfile) -> None:
        self._profile = profile

    def get(self, tenant_id: str, project_id: str) -> ProjectProfile | None:
        if tenant_id == self._profile.tenant_id and project_id == self._profile.project_id:
            return self._profile
        return None


def _candidate(memory_id: str, text: str, score: float) -> MemoryCandidate:
    return MemoryCandidate(
        memory_id=memory_id,
        version_id=f"version-{memory_id}",
        tenant_id=TENANT,
        project_id=PROJECT,
        state=MemoryState.ACTIVE,
        confidence=Confidence.HIGH,
        text=text,
        score=score,
    )


def test_fused_order_and_scores_match_hand_computed_rrf(tmp_path) -> None:
    connection = open_database(tmp_path / "rrf.db")
    try:
        profile = ProjectProfile(
            tenant_id=TENANT,
            project_id=PROJECT,
            channels=ChannelSelection(lexical=True, semantic=True, code=False),
        )
        service = ContextEngineService(
            lexical=ListMemoryChannel(
                (
                    _candidate("mem-a", "alpha lexical first", 2.0),
                    _candidate("mem-b", "beta both channels", 1.0),
                )
            ),
            semantic=ListMemoryChannel(
                (
                    _candidate("mem-b", "beta both channels", 0.9),
                    _candidate("mem-c", "gamma semantic second", 0.5),
                )
            ),
            provenance=SqliteMemoryProvenanceReader(connection),
            decisions=SqliteAcceptedDecisionReader(connection),
            profile=StaticProfileReader(profile),
        )
        request = ContextRequest(
            tenant_id=TENANT,
            project_id=PROJECT,
            query="anything",
            channels={"lexical": True, "semantic": True, "code": False},
        )

        result = service.build_detailed(request)
        items = result.package.items_by_section[ContextItemKind.MEMORY]

        assert result.diagnostics.fused_candidates == 3
        assert [item.provenance.memory_id for item in items] == [
            "mem-b",
            "mem-a",
            "mem-c",
        ]
        k = RrfParams().k
        expected_b = 1.0 / (k + 2) + 1.0 / (k + 1)
        assert items[0].channel_scores == pytest.approx(
            {"lexical": 1.0 / (k + 2), "semantic": 1.0 / (k + 1)}
        )
        assert items[0].score == pytest.approx(expected_b)
        assert items[1].channel_scores == pytest.approx({"lexical": 1.0 / (k + 1)})
        assert items[2].channel_scores == pytest.approx({"semantic": 1.0 / (k + 2)})
        assert result.diagnostics.scope_violations_dropped == 0
    finally:
        connection.close()


def test_code_channel_packages_spans_freshness_and_stale_flag(tmp_path) -> None:
    corpus_root = materialize_project("python_project", tmp_path / "corpus")
    path = tmp_path / "code.db"
    connection = open_database(path)
    try:
        project = register_project(
            corpus_root, project_id="python_project", languages=(Language.PYTHON,)
        )
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(project)
        service = build_context_engine(connection, settings_for(path))
        request = ContextRequest(
            tenant_id=TENANT,
            project_id="python_project",
            query="User",
            channels={"lexical": False, "semantic": False, "code": True},
        )

        first = service.build_detailed(request)
        symbols = first.package.items_by_section[ContextItemKind.CODE_SYMBOL]
        assert symbols
        model_item = next(item for item in symbols if item.provenance.path == "app/models.py")
        assert model_item.provenance.code_symbol_id
        assert model_item.provenance.span is not None
        assert model_item.provenance.freshness is not None
        assert any(item.provenance.path == "app/services.py" for item in symbols)
        assert all("[STALE]" not in item.text for item in symbols)
        assert any(
            citation.citation_id == f"code:{model_item.provenance.code_symbol_id}"
            for citation in first.package.citations
        )

        models_file = corpus_root / "app" / "models.py"
        models_file.write_text(
            models_file.read_text(encoding="utf-8") + "\n\nEXTRA = 1\n",
            encoding="utf-8",
        )

        second = service.build_detailed(request)
        refreshed = second.package.items_by_section[ContextItemKind.CODE_SYMBOL]
        stale_model = next(item for item in refreshed if item.provenance.path == "app/models.py")
        fresh_services = next(
            item for item in refreshed if item.provenance.path == "app/services.py"
        )
        assert stale_model.text.startswith("[STALE] ")
        assert stale_model.provenance.stale is True
        assert fresh_services.provenance.stale is False
        assert "[STALE]" not in fresh_services.text
    finally:
        connection.close()


def test_semantic_channel_reports_unavailable_without_provider(tmp_path) -> None:
    connection = open_database(tmp_path / "semantic_off.db")
    try:
        add_memory(connection, "wal mode keeps writes durable")
        profile = ProjectProfile(
            tenant_id=TENANT,
            project_id=PROJECT,
            channels=ChannelSelection(lexical=True, semantic=True, code=False),
        )
        SqliteAdvisorProfileRepository(connection).upsert(profile)
        service = build_context_engine(connection, settings_for(tmp_path / "semantic_off.db"))
        request = ContextRequest(
            tenant_id=TENANT,
            project_id=PROJECT,
            query="wal mode",
            channels={"lexical": True, "semantic": True, "code": False},
        )

        result = service.build_detailed(request)

        semantic = next(
            entry for entry in result.diagnostics.channels if entry.channel == "semantic"
        )
        assert semantic.used is False
        assert semantic.reason == "provider_unavailable"
        assert semantic.candidates == 0
        assert result.package.items_by_section[ContextItemKind.MEMORY]
    finally:
        connection.close()


def test_semantic_channel_runs_with_fake_provider_and_store(tmp_path) -> None:
    path = tmp_path / "semantic_on.db"
    connection = open_database(path)
    try:
        provider = FakeEmbeddingProvider()
        embeddings = CachedEmbeddingService(provider, SqliteEmbeddingCacheRepository(connection))
        vectors = SqliteEmbeddingVectorStore(connection)
        indexer = EmbeddingIndexService(embeddings, vectors)
        memory_id = add_memory(
            connection,
            "wal mode keeps writes durable",
            embedding_index=indexer,
        )
        profile = ProjectProfile(
            tenant_id=TENANT,
            project_id=PROJECT,
            channels=ChannelSelection(lexical=False, semantic=True, code=False),
        )
        SqliteAdvisorProfileRepository(connection).upsert(profile)
        service = build_context_engine(
            connection, settings_for(path), embedding_provider=provider, vector_store=vectors
        )
        request = ContextRequest(
            tenant_id=TENANT,
            project_id=PROJECT,
            query="wal mode",
            channels={"lexical": False, "semantic": True, "code": False},
        )

        result = service.build_detailed(request)

        semantic = next(
            entry for entry in result.diagnostics.channels if entry.channel == "semantic"
        )
        assert semantic.used is True
        assert semantic.candidates == 1
        memory_items = result.package.items_by_section[ContextItemKind.MEMORY]
        assert [item.provenance.memory_id for item in memory_items] == [memory_id]
        assert "semantic" in memory_items[0].channel_scores
        assert result.diagnostics.scope_violations_dropped == 0
        assert [kind for kind in SECTION_ORDER if kind in result.package.items_by_section] == [
            ContextItemKind.MEMORY,
            ContextItemKind.EVIDENCE,
        ]
    finally:
        connection.close()


class LeakyVectorStore:
    """Vector store wrapper that appends out-of-scope hits for filter tests."""

    def __init__(self, delegate, extra_hits: tuple[VectorSearchHit, ...]) -> None:
        self._delegate = delegate
        self._extra_hits = extra_hits

    def search(self, **kwargs):  # type: ignore[no-untyped-def]
        return [*self._delegate.search(**kwargs), *self._extra_hits]


class NoProfileEmbeddings:
    """Query-embedding stub reporting that no active profile exists."""

    def get_profile(self):
        return None

    def embed_query(self, query: str, profile):
        raise AssertionError("embed_query must not run without an active profile")


def test_semantic_channel_error_is_reported_as_unavailable(tmp_path) -> None:
    path = tmp_path / "semantic_error.db"
    connection = open_database(path)
    try:
        add_memory(connection, "wal mode keeps writes durable")
        vectors = SqliteEmbeddingVectorStore(connection)
        profile = ProjectProfile(
            tenant_id=TENANT,
            project_id=PROJECT,
            channels=ChannelSelection(lexical=True, semantic=True, code=False),
        )
        SqliteAdvisorProfileRepository(connection).upsert(profile)
        service = build_context_engine(
            connection,
            settings_for(path),
            embedding_provider=NoProfileEmbeddings(),
            vector_store=vectors,
        )
        request = ContextRequest(
            tenant_id=TENANT,
            project_id=PROJECT,
            query="wal mode",
            channels={"lexical": True, "semantic": True, "code": False},
        )

        result = service.build_detailed(request)

        semantic = next(
            entry for entry in result.diagnostics.channels if entry.channel == "semantic"
        )
        assert semantic.used is False
        assert semantic.reason == "unavailable:NoActiveEmbeddingProfileError"
        assert ContextItemKind.MEMORY in result.package.items_by_section
        assert result.package.budget.truncated is False
    finally:
        connection.close()


def _version_id(connection, memory_id: str) -> str:  # type: ignore[no-untyped-def]
    row = connection.execute(
        "SELECT current_version_id FROM memory_items WHERE id = ?", (memory_id,)
    ).fetchone()
    assert row is not None
    return str(row["current_version_id"])


def test_semantic_hydration_applies_the_same_memory_filters(tmp_path) -> None:
    path = tmp_path / "semantic_filters.db"
    connection = open_database(path)
    try:
        provider = FakeEmbeddingProvider()
        embeddings = CachedEmbeddingService(provider, SqliteEmbeddingCacheRepository(connection))
        vectors = SqliteEmbeddingVectorStore(connection)
        indexer = EmbeddingIndexService(embeddings, vectors)
        keep = add_memory(
            connection,
            "wal mode keeps writes durable",
            reference="ref-keep",
            embedding_index=indexer,
        )
        add_memory(
            connection,
            "wal mode documented elsewhere",
            reference="ref-doc",
            source_type="documentation",
            embedding_index=indexer,
        )
        add_memory(
            connection,
            "wal mode observed long ago",
            reference="ref-old",
            observed_at=NOW - timedelta(days=30),
            embedding_index=indexer,
        )
        other = add_memory(
            connection,
            "wal mode foreign project copy",
            project_id=OTHER_PROJECT,
            reference="ref-other",
            embedding_index=indexer,
        )
        deleted = add_memory(
            connection,
            "wal mode deleted claim",
            state=MemoryState.DELETED,
            reference="ref-deleted",
            embedding_index=indexer,
        )
        profile_id = embeddings.get_profile().profile_id
        extra_hits = (
            VectorSearchHit(
                memory_id=other,
                memory_version_id=_version_id(connection, other),
                profile_id=profile_id,
                score=0.99,
            ),
            VectorSearchHit(
                memory_id=deleted,
                memory_version_id=_version_id(connection, deleted),
                profile_id=profile_id,
                score=0.98,
            ),
        )
        channel = SqliteSemanticMemoryChannel(
            connection, embeddings=embeddings, vectors=LeakyVectorStore(vectors, extra_hits)
        )
        request = ContextRequest(
            tenant_id=TENANT,
            project_id=PROJECT,
            query="wal mode",
            source_kinds=("session",),
            date_from=NOW - timedelta(days=1),
            date_to=NOW + timedelta(days=1),
            channels={"lexical": False, "semantic": True, "code": False},
        )

        results = channel.search(request, limit=10)

        assert [candidate.memory_id for candidate in results] == [keep]
    finally:
        connection.close()


def test_code_channel_merges_language_hits_by_score(tmp_path) -> None:
    root = tmp_path / "mixed"
    (root / "pkg").mkdir(parents=True)
    (root / "sync").mkdir(parents=True)
    (root / "pkg" / "sync.py").write_text("def sync_handler():\n    return 1\n", encoding="utf-8")
    (root / "sync" / "handler.ts").write_text(
        "export function sync_handler(): number {\n  return 2;\n}\n", encoding="utf-8"
    )
    path = tmp_path / "mixed.db"
    connection = open_database(path)
    try:
        project = register_project(
            root,
            project_id="mixed",
            languages=(Language.PYTHON, Language.TYPESCRIPT),
        )
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(project)
        channel = SqliteCodeSymbolChannel(connection, settings=settings_for(path))
        request = ContextRequest(
            tenant_id=TENANT,
            project_id="mixed",
            query="sync handler",
            languages=(Language.PYTHON, Language.TYPESCRIPT),
            channels={"lexical": False, "semantic": False, "code": True},
        )

        results = channel.search(request, limit=10)

        assert {candidate.language for candidate in results} == {
            Language.PYTHON,
            Language.TYPESCRIPT,
        }
        assert results[0].language is Language.TYPESCRIPT
        scores = [candidate.score for candidate in results]
        assert scores == sorted(scores, reverse=True)
        python_score = max(
            candidate.score for candidate in results if candidate.language is Language.PYTHON
        )
        assert results[0].score > python_score
    finally:
        connection.close()


class _CountingFileSystem(LocalFileSystem):
    """File system spy counting rooted file reads per relative path."""

    def __init__(self, counts: dict[str, int]) -> None:
        self._counts = counts

    def read_chunks_in_root(self, canonical_root: str, relative_path: str):  # type: ignore[no-untyped-def]
        self._counts[relative_path] = self._counts.get(relative_path, 0) + 1
        return super().read_chunks_in_root(canonical_root, relative_path)


def _bulk_symbol_project(tmp_path, *, count: int = 20):  # type: ignore[no-untyped-def]
    root = tmp_path / "bulk"
    (root / "app").mkdir(parents=True)
    source = "".join(
        f"def handler_{index:02d}():\n    return {index}\n\n" for index in range(count)
    )
    (root / "app" / "bulk.py").write_text(source, encoding="utf-8")
    path = tmp_path / "bulk.db"
    connection = open_database(path)
    project = register_project(root, project_id="bulk", languages=(Language.PYTHON,))
    indexer, _ = build_services(connection, clock=FixedClock())
    indexer.index(project)
    return path, connection


def test_code_channel_reads_each_file_once_per_build(tmp_path, monkeypatch) -> None:
    path, connection = _bulk_symbol_project(tmp_path)
    try:
        counts: dict[str, int] = {}
        monkeypatch.setattr(
            "mnemora.infra.sqlite.context_channels.LocalFileSystem",
            lambda: _CountingFileSystem(counts),
        )
        channel = SqliteCodeSymbolChannel(connection, settings=settings_for(path))
        request = ContextRequest(
            tenant_id=TENANT,
            project_id="bulk",
            query="handler",
            channels={"lexical": False, "semantic": False, "code": True},
        )

        results = channel.search(request, limit=25)

        assert len(results) == 20
        assert all(candidate.verified for candidate in results)
        assert all(candidate.stale is False for candidate in results)
        assert counts.get("app/bulk.py", 0) == 1
    finally:
        connection.close()


def test_code_channel_marks_hits_above_the_verification_budget_unverified(tmp_path) -> None:
    path, connection = _bulk_symbol_project(tmp_path)
    try:
        service = ContextEngineService(
            lexical=SqliteLexicalMemoryChannel(connection),
            provenance=SqliteMemoryProvenanceReader(connection),
            decisions=SqliteAcceptedDecisionReader(connection),
            profile=SqliteAdvisorProfileRepository(connection),
            code=SqliteCodeSymbolChannel(
                connection, settings=settings_for(path), max_verified_hits=2
            ),
        )
        request = ContextRequest(
            tenant_id=TENANT,
            project_id="bulk",
            query="handler",
            channels={"lexical": False, "semantic": False, "code": True},
        )

        result = service.build_detailed(request)

        symbols = result.package.items_by_section[ContextItemKind.CODE_SYMBOL]
        assert len(symbols) == 20
        assert result.diagnostics.code_hits_unverified == 18
        unverified = [item for item in symbols if item.text.startswith("[UNVERIFIED] ")]
        assert len(unverified) == 18
        assert all(item.provenance.stale is False for item in symbols)
        assert all("[STALE]" not in item.text for item in symbols)
        assert service.build_detailed(request).package == result.package
    finally:
        connection.close()
