"""SQLite read channels and composition for the Context Engine (S2, S3; D3).

The lexical channel pushes every memory filter (tenant, project, states, source
kinds, date range, limit) into one new read query; the existing
`SqliteMemoryRetrievalRepository.search` contract is left untouched. The code
channel wraps `CodeQueryService` through its existing read port and marks each
symbol stale when its file content no longer matches the indexed hash.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import ClassVar

from mnemora.code_intel.extraction import SourceSpan
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.freshness import STALE, FreshnessService
from mnemora.code_intel.index_ports import SystemClock
from mnemora.code_intel.kinds import Language
from mnemora.code_intel.queries import CodeQueryService
from mnemora.config.settings import Settings
from mnemora.context_engine.models import ContextRequest
from mnemora.context_engine.ports import CodeSymbolCandidate, MemoryCandidate
from mnemora.context_engine.service import ContextEngineService
from mnemora.embeddings.ports import EmbeddingQueryService
from mnemora.embeddings.vector_store import VectorStore
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.code_queries import SqliteCodeQueryReadPort, load_registered_project
from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork
from mnemora.infra.sqlite.context_decisions import SqliteAcceptedDecisionReader
from mnemora.infra.sqlite.context_provenance import SqliteMemoryProvenanceReader
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.repository import Repository
from mnemora.memory.enums import Confidence, MemoryState
from mnemora.retrieval.models import MAX_SEARCH_QUERY_LENGTH, SemanticSearchQuery
from mnemora.retrieval.query import sanitize_query
from mnemora.retrieval.semantic import SemanticSearchService

MAX_CODE_QUERY_LIMIT = 100


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC).isoformat()
    return value.astimezone(UTC).isoformat()


def _allowed_states(request: ContextRequest) -> tuple[MemoryState, ...]:
    if request.state_filter in (MemoryState.DEPRECATED, MemoryState.DELETED):
        return ()
    return (request.state_filter,)


def _memory_candidate(row: sqlite3.Row, *, score: float | None = None) -> MemoryCandidate:
    return MemoryCandidate(
        memory_id=str(row["memory_id"]),
        version_id=None if row["version_id"] is None else str(row["version_id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        state=MemoryState(str(row["state"])),
        confidence=Confidence(str(row["confidence"])),
        text=str(row["content"]),
        score=float(row["score"]) if score is None else score,
    )


def _filter_clauses(request: ContextRequest) -> tuple[list[str], list[object]]:
    clauses: list[str] = []
    params: list[object] = []
    if request.source_kinds:
        kinds = tuple(sorted(set(request.source_kinds)))
        placeholders = ", ".join("?" for _ in kinds)
        clauses.append(
            "EXISTS (SELECT 1 FROM memory_sources AS src "
            "WHERE src.memory_id = memory_items.id "
            "AND src.tenant_id = memory_items.tenant_id "
            "AND src.project_id = memory_items.project_id "
            f"AND src.source_type IN ({placeholders}))"
        )
        params.extend(kinds)
    if request.date_from is not None:
        clauses.append("memory_items.created_at >= ?")
        params.append(_utc_iso(request.date_from))
    if request.date_to is not None:
        clauses.append("memory_items.created_at <= ?")
        params.append(_utc_iso(request.date_to))
    return clauses, params


class SqliteLexicalMemoryChannel(Repository):
    """Read-only BM25 channel with every memory filter pushed into SQL."""

    tables: ClassVar[tuple[str, ...]] = ("memory_fts", "memory_items", "memory_sources")

    def search(self, request: ContextRequest, *, limit: int) -> tuple[MemoryCandidate, ...]:
        if limit < 1:
            return ()
        match = sanitize_query(request.query)
        states = _allowed_states(request)
        if not match or not states:
            return ()
        state_placeholders = ", ".join("?" for _ in states)
        clauses = [
            "memory_fts.tenant_id = ?",
            "memory_fts.project_id = ?",
            f"memory_fts.state IN ({state_placeholders})",
            "memory_fts.state <> 'DELETED'",
        ]
        params: list[object] = [
            match,
            request.tenant_id,
            request.project_id,
            *(state.value for state in states),
        ]
        extra_clauses, extra_params = _filter_clauses(request)
        clauses.extend(extra_clauses)
        params.extend(extra_params)
        params.append(limit)
        sql = f"""
            SELECT memory_fts.memory_id AS memory_id,
                   memory_items.current_version_id AS version_id,
                   memory_fts.tenant_id AS tenant_id,
                   memory_fts.project_id AS project_id,
                   memory_items.state AS state,
                   memory_items.confidence AS confidence,
                   memory_fts.content AS content,
                   -bm25(memory_fts) AS score
            FROM memory_fts
            JOIN memory_items
              ON memory_items.id = memory_fts.memory_id
             AND memory_items.tenant_id = memory_fts.tenant_id
             AND memory_items.project_id = memory_fts.project_id
            WHERE memory_fts MATCH ?
              AND {" AND ".join(clauses)}
            ORDER BY bm25(memory_fts), memory_fts.memory_id
            LIMIT ?
        """
        with translate_storage_errors():
            rows = self.connection.execute(sql, params).fetchall()
        return tuple(_memory_candidate(row) for row in rows)


class SqliteSemanticMemoryChannel(Repository):
    """Semantic channel over the vector store, then filter-checked in SQL."""

    tables: ClassVar[tuple[str, ...]] = (
        "memory_items",
        "memory_versions",
        "memory_sources",
        "embedding_vectors",
    )

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        embeddings: EmbeddingQueryService,
        vectors: VectorStore,
    ) -> None:
        super().__init__(connection)
        self._search = SemanticSearchService(embeddings, vectors)

    def search(self, request: ContextRequest, *, limit: int) -> tuple[MemoryCandidate, ...]:
        states = _allowed_states(request)
        if limit < 1 or not states or not request.query.strip():
            return ()
        query = request.query[:MAX_SEARCH_QUERY_LENGTH]
        response = self._search.search(
            SemanticSearchQuery(
                tenant_id=request.tenant_id,
                project_id=request.project_id,
                query=query,
                states=states,
                limit=limit,
            )
        )
        if not response.results:
            return ()
        ids = sorted({hit.memory_id for hit in response.results})
        placeholders = ", ".join("?" for _ in ids)
        extra_clauses, extra_params = _filter_clauses(request)
        clauses = [
            "memory_items.tenant_id = ?",
            "memory_items.project_id = ?",
            f"memory_items.id IN ({placeholders})",
        ]
        clauses.extend(extra_clauses)
        sql = f"""
            SELECT memory_items.id AS memory_id,
                   memory_items.current_version_id AS version_id,
                   memory_items.tenant_id AS tenant_id,
                   memory_items.project_id AS project_id,
                   memory_items.state AS state,
                   memory_items.confidence AS confidence,
                   memory_versions.content AS content
            FROM memory_items
            JOIN memory_versions ON memory_versions.id = memory_items.current_version_id
            WHERE {" AND ".join(clauses)}
            ORDER BY memory_items.id
        """
        with translate_storage_errors():
            rows = self.connection.execute(
                sql, [request.tenant_id, request.project_id, *ids, *extra_params]
            ).fetchall()
        by_id = {str(row["memory_id"]): row for row in rows}
        candidates: list[MemoryCandidate] = []
        for hit in response.results:
            row = by_id.get(hit.memory_id)
            if row is None:
                continue
            candidates.append(_memory_candidate(row, score=hit.score))
        return tuple(candidates)


class SqliteCodeSymbolChannel(Repository):
    """Code-symbol channel wrapping `CodeQueryService` over its read port."""

    tables: ClassVar[tuple[str, ...]] = (
        "code_projects",
        "code_symbols",
        "code_files",
        "code_symbol_fts",
    )

    def __init__(self, connection: sqlite3.Connection, *, settings: Settings) -> None:
        super().__init__(connection)
        file_system = LocalFileSystem()
        self._freshness = FreshnessService(
            file_system=file_system,
            repository=SqliteCodeUnitOfWork(connection),
            max_files_per_project=settings.code_max_files_per_project,
            max_walk_entries=settings.code_max_walk_entries,
            cache_ms=settings.code_freshness_cache_ms,
            clock=SystemClock(),
        )
        self._query = CodeQueryService(
            read_port=SqliteCodeQueryReadPort(connection),
            freshness=self._freshness,
        )

    def search(self, request: ContextRequest, *, limit: int) -> tuple[CodeSymbolCandidate, ...]:
        if limit < 1 or not request.query.strip():
            return ()
        project = load_registered_project(self.connection, request.tenant_id, request.project_id)
        if project is None:
            return ()
        languages: tuple[Language | None, ...] = tuple(request.languages) or (None,)
        query_limit = min(limit, MAX_CODE_QUERY_LIMIT)
        ordered: dict[str, CodeSymbolCandidate] = {}
        for language in languages:
            response = self._query.search(
                project,
                query=request.query,
                language=language,
                limit=query_limit,
            )
            status = response.freshness.status
            for hit in response.results:
                if hit.id in ordered:
                    continue
                span = SourceSpan(
                    start_line=hit.start_line,
                    start_column=hit.start_column,
                    end_line=hit.end_line,
                    end_column=hit.end_column,
                )
                stale = self._freshness.verify_span_text(project, hit.file_path, span) == STALE
                ordered[hit.id] = CodeSymbolCandidate(
                    symbol_id=hit.id,
                    tenant_id=hit.tenant_id,
                    project_id=hit.project_id,
                    qualified_name=hit.qualified_name,
                    name=hit.name,
                    file_path=hit.file_path,
                    language=hit.language,
                    start_line=hit.start_line,
                    start_column=hit.start_column,
                    end_line=hit.end_line,
                    end_column=hit.end_column,
                    signature=hit.signature,
                    score=hit.score,
                    freshness=status,
                    stale=stale,
                )
        return tuple(ordered.values())


def build_context_engine(
    connection: sqlite3.Connection,
    settings: Settings,
    embedding_provider: EmbeddingQueryService | None = None,
    vector_store: VectorStore | None = None,
) -> ContextEngineService:
    """Compose the Context Engine service over SQLite read adapters (D3)."""
    semantic: SqliteSemanticMemoryChannel | None = None
    if embedding_provider is not None and vector_store is not None:
        semantic = SqliteSemanticMemoryChannel(
            connection, embeddings=embedding_provider, vectors=vector_store
        )
    return ContextEngineService(
        lexical=SqliteLexicalMemoryChannel(connection),
        provenance=SqliteMemoryProvenanceReader(connection),
        decisions=SqliteAcceptedDecisionReader(connection),
        profile=SqliteAdvisorProfileRepository(connection),
        code=SqliteCodeSymbolChannel(connection, settings=settings),
        semantic=semantic,
    )


__all__ = [
    "SqliteCodeSymbolChannel",
    "SqliteLexicalMemoryChannel",
    "SqliteSemanticMemoryChannel",
    "build_context_engine",
]
