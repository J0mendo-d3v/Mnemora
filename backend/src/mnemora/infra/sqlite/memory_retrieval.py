"""SQLite FTS5 retrieval adapter with BM25 ranking and scoped filters (D6, D7)."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import ClassVar

from mnemora.code_intel.index_ports import Clock, SystemClock
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.memory_repository import (
    SqliteMemoryItemRepository,
    SqliteMemoryVersionRepository,
)
from mnemora.infra.sqlite.repository import Repository
from mnemora.memory.enums import Confidence, MemoryKind, MemoryScope, MemoryState, MemoryType
from mnemora.memory.kinds import applies_to_from_json, suggest_memory_kind
from mnemora.memory.validity import canonical_utc_text, parse_utc_text
from mnemora.retrieval.models import (
    MemoryHistoryEntry,
    MemorySearchResult,
    RetrievedMemory,
    SearchQuery,
    SessionIndexRow,
    SessionIndexSource,
)
from mnemora.retrieval.query import (
    build_memory_query,
    coverage_ranking,
    feedback_adjustment_sql,
    feedback_order_sql,
    feedback_preferred_sql,
)


@contextmanager
def _read_snapshot(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Hold one deferred read transaction so the index reads share a WAL snapshot."""
    if connection.in_transaction:
        yield connection
        return
    connection.execute("BEGIN")
    try:
        yield connection
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")


class SqliteMemoryRetrievalRepository(Repository):
    """Read-only FTS5 search and memory hydration over the memory tables."""

    tables: ClassVar[tuple[str, ...]] = (
        "memory_fts",
        "memory_items",
        "memory_versions",
        "memory_feedback",
    )

    def __init__(self, connection: sqlite3.Connection, *, clock: Clock | None = None) -> None:
        super().__init__(connection)
        self._clock: Clock = clock if clock is not None else SystemClock()

    def search(self, query: SearchQuery) -> list[MemorySearchResult]:
        states = tuple(state for state in query.states if state is not MemoryState.DELETED)
        search_terms = build_memory_query(query.query)
        match = search_terms.match
        if not match or not states:
            return []
        coverage_sql, coverage_params = coverage_ranking(search_terms, "memory_fts.content")
        now_text = canonical_utc_text(self._clock.now())
        adjustment_sql, adjustment_params = feedback_adjustment_sql(now_text)
        preferred_sql = feedback_preferred_sql()
        order_sql = feedback_order_sql()
        placeholders = ", ".join("?" for _ in states)
        if query.as_of is not None:
            as_of_text = canonical_utc_text(query.as_of)
            validity_clause = (
                "memory_items.state = 'ACTIVE' "
                "AND (memory_items.valid_from IS NULL OR memory_items.valid_from <= ?) "
                "AND (memory_items.valid_to IS NULL OR memory_items.valid_to > ?)"
            )
            validity_params: tuple[object, ...] = (as_of_text, as_of_text)
        else:
            validity_clause = (
                "(memory_items.valid_from IS NULL OR memory_items.valid_from <= ?) "
                "AND (memory_items.valid_to IS NULL OR memory_items.valid_to > ?)"
            )
            validity_params = (now_text, now_text)
        with translate_storage_errors():
            rows = self.connection.execute(
                f"""
                WITH scored AS (
                    SELECT
                        memory_fts.memory_id AS memory_id,
                        memory_fts.tenant_id AS tenant_id,
                        memory_fts.project_id AS project_id,
                        memory_items.memory_type AS memory_type,
                        memory_fts.state AS state,
                        memory_items.confidence AS confidence,
                        memory_fts.content AS content,
                        -bm25(memory_fts) AS score,
                        CASE WHEN memory_items.kind = 'constraint' THEN 0 ELSE 1 END
                            AS kind_group,
                        {coverage_sql} AS coverage,
                        {adjustment_sql} AS adjustment,
                        {preferred_sql} AS preferred
                    FROM memory_fts
                    JOIN memory_items ON memory_items.id = memory_fts.memory_id
                    WHERE memory_fts MATCH ?
                      AND memory_fts.tenant_id = ?
                      AND (
                          memory_fts.project_id = ?
                          OR (memory_fts.project_id = '*' AND memory_fts.state = 'ACTIVE')
                      )
                      AND memory_fts.state IN ({placeholders})
                      AND memory_fts.state <> 'DELETED'
                      AND {validity_clause}
                ),
                ranked AS (
                    SELECT
                        scored.*,
                        ROW_NUMBER() OVER (
                            PARTITION BY scored.kind_group
                            ORDER BY scored.score DESC, scored.coverage DESC, scored.memory_id
                        ) AS group_rank
                    FROM scored
                )
                SELECT
                    memory_id, tenant_id, project_id, memory_type, state,
                    confidence, content, score, preferred,
                    kind_group, group_rank, adjustment
                FROM ranked
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                (
                    *coverage_params,
                    *adjustment_params,
                    match,
                    query.tenant_id,
                    query.project_id,
                    *(state.value for state in states),
                    *validity_params,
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

    def resolve_session_index_ref(
        self,
        *,
        tenant_id: str,
        project_id: str,
        kind_initial: str,
        prefix: str,
    ) -> str | None:
        now_text = canonical_utc_text(self._clock.now())
        with translate_storage_errors():
            rows = self.connection.execute(
                """
                SELECT m.id AS memory_id
                FROM memory_items AS m
                WHERE m.tenant_id = ?
                  AND (m.project_id = ? OR m.project_id = '*')
                  AND m.state = 'ACTIVE'
                  AND m.valid_to IS NULL
                  AND (m.valid_from IS NULL OR m.valid_from <= ?)
                  AND m.current_version_id IS NOT NULL
                  AND substr(m.kind, 1, 1) = ?
                  AND substr(m.id, 1, ?) = ?
                LIMIT 2
                """,
                (tenant_id, project_id, now_text, kind_initial, len(prefix), prefix),
            ).fetchall()
        if len(rows) != 1:
            return None
        return str(rows[0]["memory_id"])

    def session_index(self, *, tenant_id: str, project_id: str) -> SessionIndexSource:
        now_text = canonical_utc_text(self._clock.now())
        with translate_storage_errors(), _read_snapshot(self.connection):
            current_row = self.connection.execute(
                """
                SELECT COUNT(*) FROM memory_items
                WHERE tenant_id = ?
                  AND (project_id = ? OR project_id = '*')
                  AND state = 'ACTIVE'
                  AND valid_to IS NULL
                  AND (valid_from IS NULL OR valid_from <= ?)
                  AND current_version_id IS NOT NULL
                """,
                (tenant_id, project_id, now_text),
            ).fetchone()
            candidate_row = self.connection.execute(
                """
                SELECT COUNT(*) FROM memory_items
                WHERE tenant_id = ? AND project_id = ? AND state = 'CANDIDATE'
                  AND valid_to IS NULL
                  AND (valid_from IS NULL OR valid_from <= ?)
                  AND current_version_id IS NOT NULL
                """,
                (tenant_id, project_id, now_text),
            ).fetchone()
            rows = self.connection.execute(
                """
                SELECT m.id AS memory_id,
                       m.kind AS kind,
                       m.valid_from AS valid_from,
                       m.project_id AS project_id,
                       v.content AS content
                FROM memory_items AS m
                JOIN memory_versions AS v ON v.id = m.current_version_id
                WHERE m.tenant_id = ?
                  AND (m.project_id = ? OR m.project_id = '*')
                  AND m.state = 'ACTIVE'
                  AND m.valid_to IS NULL
                  AND (m.valid_from IS NULL OR m.valid_from <= ?)
                  AND m.current_version_id IS NOT NULL
                ORDER BY CASE m.kind
                             WHEN 'constraint' THEN 0
                             WHEN 'decision' THEN 1
                             WHEN 'gotcha' THEN 2
                             ELSE 3
                         END,
                         m.created_at, m.rowid
                LIMIT 250
                """,
                (tenant_id, project_id, now_text),
            ).fetchall()
            visible_rows = self.connection.execute(
                """
                SELECT id FROM memory_items
                WHERE tenant_id = ?
                  AND (project_id = ? OR project_id = '*')
                  AND state = 'ACTIVE'
                  AND valid_to IS NULL
                  AND (valid_from IS NULL OR valid_from <= ?)
                  AND current_version_id IS NOT NULL
                ORDER BY id
                """,
                (tenant_id, project_id, now_text),
            ).fetchall()
        return SessionIndexSource(
            current_count=0 if current_row is None else int(current_row[0]),
            candidate_count=0 if candidate_row is None else int(candidate_row[0]),
            rows=tuple(
                SessionIndexRow(
                    memory_id=str(row["memory_id"]),
                    kind=MemoryKind(str(row["kind"])),
                    content=str(row["content"]),
                    valid_from=(
                        None
                        if row["valid_from"] is None
                        else parse_utc_text(str(row["valid_from"]))
                    ),
                    scope=(
                        MemoryScope.GLOBAL if str(row["project_id"]) == "*" else MemoryScope.PROJECT
                    ),
                )
                for row in rows
            ),
            visible_ids=tuple(str(row["id"]) for row in visible_rows),
        )

    def history_by_topic_key(
        self, *, tenant_id: str, project_id: str, topic_key: str
    ) -> list[MemoryHistoryEntry]:
        with translate_storage_errors():
            rows = self.connection.execute(
                """
                SELECT m.id AS memory_id,
                       m.tenant_id AS tenant_id,
                       m.project_id AS project_id,
                       m.kind AS kind,
                       m.topic_key AS topic_key,
                       m.state AS state,
                       v.content AS content,
                       m.valid_from AS valid_from,
                       m.valid_to AS valid_to,
                       m.superseded_by AS superseded_by,
                       m.applies_to AS applies_to
                FROM memory_items AS m
                LEFT JOIN memory_versions AS v ON v.id = m.current_version_id
                WHERE m.tenant_id = ? AND m.project_id = ? AND m.topic_key = ?
                  AND m.state <> 'DELETED'
                ORDER BY COALESCE(m.valid_from, m.created_at), m.created_at, m.id
                """,
                (tenant_id, project_id, topic_key),
            ).fetchall()
        return [_history_entry_from_row(row) for row in rows]


def _history_entry_from_row(row: sqlite3.Row) -> MemoryHistoryEntry:
    raw_from = row["valid_from"]
    raw_to = row["valid_to"]
    content = None if row["content"] is None else str(row["content"])
    return MemoryHistoryEntry(
        memory_id=str(row["memory_id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        kind=MemoryKind(str(row["kind"])),
        topic_key=None if row["topic_key"] is None else str(row["topic_key"]),
        state=MemoryState(str(row["state"])),
        content=content,
        valid_from=None if raw_from is None else parse_utc_text(str(raw_from)),
        valid_to=None if raw_to is None else parse_utc_text(str(raw_to)),
        superseded_by=None if row["superseded_by"] is None else str(row["superseded_by"]),
        applies_to=applies_to_from_json(row["applies_to"]),
        suggested_kind=None if content is None else suggest_memory_kind(content),
    )


def _result_from_row(row: sqlite3.Row) -> MemorySearchResult:
    project_id = str(row["project_id"])
    return MemorySearchResult(
        memory_id=str(row["memory_id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=project_id,
        memory_type=MemoryType(str(row["memory_type"])),
        state=MemoryState(str(row["state"])),
        confidence=Confidence(str(row["confidence"])),
        content=str(row["content"]),
        score=float(row["score"]),
        scope=MemoryScope.GLOBAL if project_id == "*" else MemoryScope.PROJECT,
        preferred=bool(int(row["preferred"])),
    )
