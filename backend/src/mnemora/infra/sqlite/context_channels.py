"""SQLite read channels and composition for the Context Engine (S2, S3; D3).

The lexical channel pushes every memory filter (tenant, project, states, source
kinds, date range, limit) into one new read query; the existing
`SqliteMemoryRetrievalRepository.search` contract is left untouched. The code
channel wraps `CodeQueryService` through its existing read port and marks each
symbol stale when its file content no longer matches the indexed hash.
"""

from __future__ import annotations

import sqlite3
from typing import ClassVar

from mnemora.code_intel.extraction import SourceSpan
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.freshness import STALE, FreshnessService, FreshnessStatus
from mnemora.code_intel.index_ports import Clock, SystemClock
from mnemora.code_intel.kinds import Language
from mnemora.code_intel.queries import CodeQueryService
from mnemora.code_intel.query_ports import CodeSymbolView, QuerySymbol
from mnemora.code_intel.registration import RegisteredProject
from mnemora.config.settings import Settings
from mnemora.context_engine.models import ContextRequest
from mnemora.context_engine.ports import CodeSymbolCandidate, MemoryCandidate
from mnemora.context_engine.service import ContextEngineService
from mnemora.embeddings.ports import EmbeddingQueryService
from mnemora.embeddings.vector_store import VectorStore
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.code_queries import SqliteCodeQueryReadPort, load_registered_project
from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork
from mnemora.infra.sqlite.context_decisions import (
    SqliteAcceptedDecisionReader,
    utc_micros,
    utc_micros_sql,
)
from mnemora.infra.sqlite.context_provenance import SqliteMemoryProvenanceReader
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.repository import Repository
from mnemora.memory.enums import Confidence, MemoryKind, MemoryState
from mnemora.memory.kinds import applies_to_from_json
from mnemora.memory.validity import canonical_utc_text, parse_utc_text
from mnemora.retrieval.models import MAX_SEARCH_QUERY_LENGTH, SemanticSearchQuery
from mnemora.retrieval.query import build_memory_query, coverage_ranking
from mnemora.retrieval.semantic import SemanticSearchService

MAX_CODE_QUERY_LIMIT = 100
FOCUS_NAME_FALLBACK_LIMIT = 5
MAX_VERIFIED_CODE_HITS = 50

_CREATED_AT_MICROS_SQL = utc_micros_sql("memory_items.created_at")


def _allowed_states(request: ContextRequest) -> tuple[MemoryState, ...]:
    if request.state_filter in (MemoryState.DEPRECATED, MemoryState.DELETED):
        return ()
    return (request.state_filter,)


def _memory_candidate(row: sqlite3.Row, *, score: float | None = None) -> MemoryCandidate:
    raw_valid_from = row["valid_from"]
    raw_supersedes = row["supersedes_text"]
    applies_to = applies_to_from_json(row["applies_to"])
    return MemoryCandidate(
        memory_id=str(row["memory_id"]),
        version_id=None if row["version_id"] is None else str(row["version_id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        state=MemoryState(str(row["state"])),
        confidence=Confidence(str(row["confidence"])),
        text=str(row["content"]),
        score=float(row["score"]) if score is None else score,
        kind=MemoryKind(str(row["kind"])),
        valid_from=None if raw_valid_from is None else parse_utc_text(str(raw_valid_from)),
        supersedes_text=None if raw_supersedes is None else str(raw_supersedes),
        applies_to=applies_to or (),
    )


def _filter_clauses(request: ContextRequest) -> tuple[list[str], list[object]]:
    """Build source and inclusive created_at date bounds as parameterized SQL."""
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
        clauses.append(f"{_CREATED_AT_MICROS_SQL} >= ?")
        params.append(utc_micros(request.date_from))
    if request.date_to is not None:
        clauses.append(f"{_CREATED_AT_MICROS_SQL} <= ?")
        params.append(utc_micros(request.date_to))
    return clauses, params


class SqliteLexicalMemoryChannel(Repository):
    """Read-only BM25 channel with every memory filter pushed into SQL."""

    tables: ClassVar[tuple[str, ...]] = ("memory_fts", "memory_items", "memory_sources")

    def __init__(self, connection: sqlite3.Connection, *, clock: Clock | None = None) -> None:
        super().__init__(connection)
        self._clock: Clock = clock if clock is not None else SystemClock()

    def search(self, request: ContextRequest, *, limit: int) -> tuple[MemoryCandidate, ...]:
        if limit < 1:
            return ()
        search_terms = build_memory_query(request.query)
        match = search_terms.match
        states = _allowed_states(request)
        if not match or not states:
            return ()
        coverage_sql, coverage_params = coverage_ranking(search_terms, "memory_fts.content")
        state_placeholders = ", ".join("?" for _ in states)
        now_text = canonical_utc_text(self._clock.now())
        clauses = [
            "memory_fts.tenant_id = ?",
            "(memory_fts.project_id = ? OR (memory_fts.project_id = '*' "
            "AND memory_fts.state = 'ACTIVE'))",
            f"memory_fts.state IN ({state_placeholders})",
            "memory_fts.state <> 'DELETED'",
            "(memory_items.valid_from IS NULL OR memory_items.valid_from <= ?)",
            "(memory_items.valid_to IS NULL OR memory_items.valid_to > ?)",
        ]
        params: list[object] = [
            match,
            request.tenant_id,
            request.project_id,
            *(state.value for state in states),
            now_text,
            now_text,
        ]
        extra_clauses, extra_params = _filter_clauses(request)
        clauses.extend(extra_clauses)
        params.extend(extra_params)
        params.extend(coverage_params)
        params.append(limit)
        supersedes_sql = """(SELECT pv.content
                      FROM memory_items AS prev
                      JOIN memory_versions AS pv ON pv.id = prev.current_version_id
                     WHERE prev.superseded_by = memory_items.id
                       AND prev.tenant_id = memory_items.tenant_id
                       AND prev.project_id = memory_items.project_id
                     ORDER BY prev.valid_to DESC, prev.id LIMIT 1)"""
        sql = f"""
            SELECT memory_fts.memory_id AS memory_id,
                   memory_items.current_version_id AS version_id,
                   memory_fts.tenant_id AS tenant_id,
                   memory_fts.project_id AS project_id,
                   memory_items.state AS state,
                   memory_items.confidence AS confidence,
                   memory_fts.content AS content,
                   -bm25(memory_fts) AS score,
                   memory_items.kind AS kind,
                   memory_items.valid_from AS valid_from,
                   memory_items.applies_to AS applies_to,
                   {supersedes_sql} AS supersedes_text
            FROM memory_fts
            JOIN memory_items
              ON memory_items.id = memory_fts.memory_id
             AND memory_items.tenant_id = memory_fts.tenant_id
             AND memory_items.project_id = memory_fts.project_id
            WHERE memory_fts MATCH ?
              AND {" AND ".join(clauses)}
            ORDER BY bm25(memory_fts), {coverage_sql} DESC, memory_fts.memory_id
            LIMIT ?
        """
        with translate_storage_errors():
            rows = self.connection.execute(sql, params).fetchall()
            if not rows and search_terms.fallback_eligible:
                fallback_params: list[object] = [
                    request.tenant_id,
                    request.project_id,
                    *(state.value for state in states),
                    now_text,
                    now_text,
                    *extra_params,
                    limit,
                ]
                rows = self.connection.execute(
                    f"""
                    SELECT memory_fts.memory_id AS memory_id,
                           memory_items.current_version_id AS version_id,
                           memory_fts.tenant_id AS tenant_id,
                           memory_fts.project_id AS project_id,
                           memory_items.state AS state,
                           memory_items.confidence AS confidence,
                           memory_fts.content AS content,
                           0.0 AS score,
                           memory_items.kind AS kind,
                           memory_items.valid_from AS valid_from,
                           memory_items.applies_to AS applies_to,
                           {supersedes_sql} AS supersedes_text
                    FROM memory_fts
                    JOIN memory_items
                      ON memory_items.id = memory_fts.memory_id
                     AND memory_items.tenant_id = memory_fts.tenant_id
                     AND memory_items.project_id = memory_fts.project_id
                    WHERE {" AND ".join(clauses)}
                    ORDER BY memory_items.created_at, memory_fts.memory_id
                    LIMIT ?
                    """,
                    fallback_params,
                ).fetchall()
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
        clock: Clock | None = None,
    ) -> None:
        super().__init__(connection)
        self._search = SemanticSearchService(embeddings, vectors)
        self._clock: Clock = clock if clock is not None else SystemClock()

    def search(self, request: ContextRequest, *, limit: int) -> tuple[MemoryCandidate, ...]:
        states = _allowed_states(request)
        if limit < 1 or not states or not request.query.strip():
            return ()
        query = request.query[:MAX_SEARCH_QUERY_LENGTH]
        responses = [
            self._search.search(
                SemanticSearchQuery(
                    tenant_id=request.tenant_id,
                    project_id=request.project_id,
                    query=query,
                    states=states,
                    limit=limit,
                )
            )
        ]
        if MemoryState.ACTIVE in states:
            responses.append(
                self._search.search(
                    SemanticSearchQuery(
                        tenant_id=request.tenant_id,
                        project_id="*",
                        query=query,
                        states=(MemoryState.ACTIVE,),
                        limit=limit,
                    )
                )
            )
        hits = sorted(
            (hit for response in responses for hit in response.results),
            key=lambda hit: (-hit.score, hit.memory_id),
        )
        if not hits:
            return ()
        ids = sorted({hit.memory_id for hit in hits})
        placeholders = ", ".join("?" for _ in ids)
        state_placeholders = ", ".join("?" for _ in states)
        extra_clauses, extra_params = _filter_clauses(request)
        now_text = canonical_utc_text(self._clock.now())
        clauses = [
            "memory_items.tenant_id = ?",
            "(memory_items.project_id = ? OR (memory_items.project_id = '*' "
            "AND memory_items.state = 'ACTIVE'))",
            f"memory_items.id IN ({placeholders})",
            f"memory_items.state IN ({state_placeholders})",
            "memory_items.state <> 'DELETED'",
            "(memory_items.valid_from IS NULL OR memory_items.valid_from <= ?)",
            "(memory_items.valid_to IS NULL OR memory_items.valid_to > ?)",
        ]
        clauses.extend(extra_clauses)
        supersedes_sql = """(SELECT pv.content
                      FROM memory_items AS prev
                      JOIN memory_versions AS pv ON pv.id = prev.current_version_id
                     WHERE prev.superseded_by = memory_items.id
                       AND prev.tenant_id = memory_items.tenant_id
                       AND prev.project_id = memory_items.project_id
                     ORDER BY prev.valid_to DESC, prev.id LIMIT 1)"""
        sql = f"""
            SELECT memory_items.id AS memory_id,
                   memory_items.current_version_id AS version_id,
                   memory_items.tenant_id AS tenant_id,
                   memory_items.project_id AS project_id,
                   memory_items.state AS state,
                   memory_items.confidence AS confidence,
                   memory_versions.content AS content,
                   memory_items.kind AS kind,
                   memory_items.valid_from AS valid_from,
                   memory_items.applies_to AS applies_to,
                   {supersedes_sql} AS supersedes_text
            FROM memory_items
            JOIN memory_versions ON memory_versions.id = memory_items.current_version_id
            WHERE {" AND ".join(clauses)}
            ORDER BY memory_items.id
            LIMIT ?
        """
        with translate_storage_errors():
            rows = self.connection.execute(
                sql,
                [
                    request.tenant_id,
                    request.project_id,
                    *ids,
                    *(state.value for state in states),
                    now_text,
                    now_text,
                    *extra_params,
                    len(ids),
                ],
            ).fetchall()
        by_id = {str(row["memory_id"]): row for row in rows}
        candidates: list[MemoryCandidate] = []
        seen: set[str] = set()
        for hit in hits:
            if hit.memory_id in seen:
                continue
            seen.add(hit.memory_id)
            row = by_id.get(hit.memory_id)
            if row is None:
                continue
            candidates.append(_memory_candidate(row, score=hit.score))
        return tuple(candidates)


class _SpanVerifier:
    """Checks code spans with one freshness check per file per build.

    Every candidate hit consumes one unit of the verification budget so the
    channel never verifies more than `max_verified_hits` hits per build; a file
    already checked in the same build is reused instead of read again. Spans of
    a file whose content still matches the indexed hash are inside the indexed
    line range, so the first hit decides staleness for the rest of the file.
    Once the budget is spent the remaining hits are marked unverified.
    """

    def __init__(
        self,
        freshness: FreshnessService,
        project: RegisteredProject,
        max_verified_hits: int,
    ) -> None:
        self._freshness = freshness
        self._project = project
        self._budget = max_verified_hits
        self._stale_by_path: dict[str, bool] = {}

    def staleness(self, file_path: str, span: SourceSpan) -> bool | None:
        """Return True when stale, False when fresh, None when unverified."""
        if self._budget < 1:
            return None
        self._budget -= 1
        cached = self._stale_by_path.get(file_path)
        if cached is None:
            cached = self._freshness.verify_span_text(self._project, file_path, span) == STALE
            self._stale_by_path[file_path] = cached
        return cached


class SqliteCodeSymbolChannel(Repository):
    """Code-symbol channel wrapping `CodeQueryService` over its read port."""

    tables: ClassVar[tuple[str, ...]] = (
        "code_projects",
        "code_symbols",
        "code_files",
        "code_symbol_fts",
    )

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        settings: Settings,
        max_verified_hits: int = MAX_VERIFIED_CODE_HITS,
    ) -> None:
        super().__init__(connection)
        self._max_verified_hits = max(0, max_verified_hits)
        file_system = LocalFileSystem()
        self._freshness = FreshnessService(
            file_system=file_system,
            repository=SqliteCodeUnitOfWork(connection),
            max_files_per_project=settings.code_max_files_per_project,
            max_walk_entries=settings.code_max_walk_entries,
            cache_ms=settings.code_freshness_cache_ms,
            clock=SystemClock(),
        )
        self._read_port = SqliteCodeQueryReadPort(connection)
        self._query = CodeQueryService(
            read_port=self._read_port,
            freshness=self._freshness,
        )

    def _resolve_focus_symbols(
        self, project: RegisteredProject, focus_symbols: tuple[str, ...]
    ) -> list[QuerySymbol]:
        """Resolve focus ids or qualified names, then names, deterministically."""
        resolved: dict[str, QuerySymbol] = {}
        for focus in focus_symbols:
            cleaned = focus.strip()
            if not cleaned:
                continue
            direct = self._read_port.get_symbol(
                cleaned,
                tenant_id=project.tenant_id,
                project_id=project.project_id,
            )
            if direct is not None:
                resolved.setdefault(direct.id, direct)
                continue
            matches = self._read_port.find_symbols_by_qualified_name(
                cleaned,
                tenant_id=project.tenant_id,
                project_id=project.project_id,
            )
            if not matches:
                matches = self._read_port.find_symbols_by_name(
                    cleaned,
                    tenant_id=project.tenant_id,
                    project_id=project.project_id,
                    limit=FOCUS_NAME_FALLBACK_LIMIT,
                )
            for symbol in matches:
                resolved.setdefault(symbol.id, symbol)
        return sorted(
            resolved.values(), key=lambda item: (item.qualified_name, item.file_path, item.id)
        )

    def _candidate_from_symbol(
        self,
        project: RegisteredProject,
        symbol: QuerySymbol | CodeSymbolView,
        *,
        score: float,
        freshness_status: FreshnessStatus,
        verifier: _SpanVerifier,
    ) -> CodeSymbolCandidate:
        span = SourceSpan(
            start_line=symbol.start_line,
            start_column=symbol.start_column,
            end_line=symbol.end_line,
            end_column=symbol.end_column,
        )
        staleness = verifier.staleness(symbol.file_path, span)
        return CodeSymbolCandidate(
            symbol_id=symbol.id,
            tenant_id=symbol.tenant_id,
            project_id=symbol.project_id,
            qualified_name=symbol.qualified_name,
            name=symbol.name,
            file_path=symbol.file_path,
            language=symbol.language,
            start_line=symbol.start_line,
            start_column=symbol.start_column,
            end_line=symbol.end_line,
            end_column=symbol.end_column,
            signature=symbol.signature,
            score=score,
            freshness=freshness_status,
            stale=staleness is True,
            verified=staleness is not None,
        )

    def search(self, request: ContextRequest, *, limit: int) -> tuple[CodeSymbolCandidate, ...]:
        if limit < 1 or not request.query.strip():
            return ()
        project = load_registered_project(self.connection, request.tenant_id, request.project_id)
        if project is None:
            return ()
        languages: tuple[Language | None, ...] = tuple(request.languages) or (None,)
        allowed_languages = set(request.languages)
        query_limit = min(limit, MAX_CODE_QUERY_LIMIT)
        freshness_status = self._freshness.check(project).status
        verifier = _SpanVerifier(self._freshness, project, self._max_verified_hits)
        focus_paths: tuple[str | None, ...] = tuple(request.focus_paths) or (None,)
        focus_symbols = self._resolve_focus_symbols(project, request.focus_symbols)
        focus_ids = {symbol.id for symbol in focus_symbols}
        collected: dict[str, tuple[CodeSymbolCandidate, bool]] = {}
        for symbol in focus_symbols:
            if allowed_languages and symbol.language not in allowed_languages:
                continue
            collected[symbol.id] = (
                self._candidate_from_symbol(
                    project,
                    symbol,
                    score=0.0,
                    freshness_status=freshness_status,
                    verifier=verifier,
                ),
                True,
            )
        query = request.query[:MAX_SEARCH_QUERY_LENGTH]
        for language in languages:
            for path_prefix in focus_paths:
                response = self._query.search(
                    project,
                    query=query,
                    language=language,
                    path_prefix=path_prefix,
                    limit=query_limit,
                )
                for hit in response.results:
                    focused = hit.id in focus_ids or (
                        bool(request.focus_paths)
                        and any(hit.file_path.startswith(path) for path in request.focus_paths)
                    )
                    existing = collected.get(hit.id)
                    if existing is not None:
                        candidate, existing_focus = existing
                        if existing_focus and hit.score > candidate.score:
                            collected[hit.id] = (
                                self._candidate_from_symbol(
                                    project,
                                    hit,
                                    score=hit.score,
                                    freshness_status=response.freshness.status,
                                    verifier=verifier,
                                ),
                                True,
                            )
                        continue
                    collected[hit.id] = (
                        self._candidate_from_symbol(
                            project,
                            hit,
                            score=hit.score,
                            freshness_status=response.freshness.status,
                            verifier=verifier,
                        ),
                        focused,
                    )
        ordered = sorted(
            collected.values(),
            key=lambda pair: (
                0 if pair[1] else 1,
                -pair[0].score,
                pair[0].symbol_id,
            ),
        )
        return tuple(candidate for candidate, _ in ordered[:limit])


def build_context_engine(
    connection: sqlite3.Connection,
    settings: Settings,
    embedding_provider: EmbeddingQueryService | None = None,
    vector_store: VectorStore | None = None,
    *,
    clock: Clock | None = None,
) -> ContextEngineService:
    """Compose the Context Engine service over SQLite read adapters (D3)."""
    semantic: SqliteSemanticMemoryChannel | None = None
    if embedding_provider is not None and vector_store is not None:
        semantic = SqliteSemanticMemoryChannel(
            connection,
            embeddings=embedding_provider,
            vectors=vector_store,
            clock=clock,
        )
    return ContextEngineService(
        lexical=SqliteLexicalMemoryChannel(connection, clock=clock),
        provenance=SqliteMemoryProvenanceReader(connection),
        decisions=SqliteAcceptedDecisionReader(connection),
        profile=SqliteAdvisorProfileRepository(connection),
        code=SqliteCodeSymbolChannel(connection, settings=settings),
        semantic=semantic,
    )


__all__ = [
    "MAX_VERIFIED_CODE_HITS",
    "SqliteCodeSymbolChannel",
    "SqliteLexicalMemoryChannel",
    "SqliteSemanticMemoryChannel",
    "build_context_engine",
]
