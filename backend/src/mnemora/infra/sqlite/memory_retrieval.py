"""SQLite FTS5 retrieval adapter with BM25 ranking and scoped filters (D6, D7)."""

import sqlite3
from typing import ClassVar

from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.memory_repository import (
    SqliteMemoryItemRepository,
    SqliteMemoryVersionRepository,
)
from mnemora.infra.sqlite.repository import Repository
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.retrieval.models import MemorySearchResult, RetrievedMemory, SearchQuery
from mnemora.retrieval.query import build_memory_query, coverage_ranking


class SqliteMemoryRetrievalRepository(Repository):
    """Read-only FTS5 search and memory hydration over the memory tables."""

    tables: ClassVar[tuple[str, ...]] = ("memory_fts", "memory_items", "memory_versions")

    def search(self, query: SearchQuery) -> list[MemorySearchResult]:
        states = tuple(state for state in query.states if state is not MemoryState.DELETED)
        search_terms = build_memory_query(query.query)
        match = search_terms.match
        if not match or not states:
            return []
        coverage_sql, coverage_params = coverage_ranking(search_terms, "memory_fts.content")
        placeholders = ", ".join("?" for _ in states)
        with translate_storage_errors():
            rows = self.connection.execute(
                f"""
                SELECT
                    memory_fts.memory_id AS memory_id,
                    memory_fts.tenant_id AS tenant_id,
                    memory_fts.project_id AS project_id,
                    memory_items.memory_type AS memory_type,
                    memory_fts.state AS state,
                    memory_items.confidence AS confidence,
                    memory_fts.content AS content,
                    -bm25(memory_fts) AS score
                FROM memory_fts
                JOIN memory_items ON memory_items.id = memory_fts.memory_id
                WHERE memory_fts MATCH ?
                  AND memory_fts.tenant_id = ?
                  AND memory_fts.project_id = ?
                  AND memory_fts.state IN ({placeholders})
                  AND memory_fts.state <> 'DELETED'
                ORDER BY bm25(memory_fts), {coverage_sql} DESC, memory_fts.memory_id
                LIMIT ? OFFSET ?
                """,
                (
                    match,
                    query.tenant_id,
                    query.project_id,
                    *(state.value for state in states),
                    *coverage_params,
                    query.limit,
                    query.offset,
                ),
            ).fetchall()
        return [_result_from_row(row) for row in rows]

    def get_by_id(self, memory_id: str) -> RetrievedMemory | None:
        with translate_storage_errors():
            item = SqliteMemoryItemRepository(self.connection).get(memory_id)
            if item is None or item.state is MemoryState.DELETED or item.current_version_id is None:
                return None
            version = SqliteMemoryVersionRepository(self.connection).get(item.current_version_id)
        if version is None:
            return None
        return RetrievedMemory(item=item, version=version)


def _result_from_row(row: sqlite3.Row) -> MemorySearchResult:
    return MemorySearchResult(
        memory_id=str(row["memory_id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        memory_type=MemoryType(str(row["memory_type"])),
        state=MemoryState(str(row["state"])),
        confidence=Confidence(str(row["confidence"])),
        content=str(row["content"]),
        score=float(row["score"]),
    )
