"""SQLite read adapter for bounded code queries and explore (S10, S11, D8)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import ClassVar

from mnemora.code_intel.kinds import (
    EdgeKind,
    Language,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionStrategy,
    SymbolKind,
    UnresolvedReason,
)
from mnemora.code_intel.query_ports import (
    DEFAULT_UNRESOLVED_LIMIT,
    QueryEdge,
    QuerySearchHit,
    QuerySymbol,
    QueryUnresolvedRef,
    QueryUnresolvedResult,
)
from mnemora.code_intel.registration import RegisteredProject
from mnemora.code_intel.search_ranking import (
    MAX_SEARCH_CANDIDATES,
    query_segment_match,
    query_segments,
    rank_score,
)
from mnemora.infra.sqlite.code_projects import SqliteCodeProjectRepository
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.repository import Repository
from mnemora.retrieval.query import sanitize_query

_SYMBOL_FIELDS = """
s.id, s.tenant_id, s.project_id, s.kind, s.name, s.qualified_name,
s.file_path, f.language AS language, s.start_line, s.start_column,
s.end_line, s.end_column, s.signature, s.exported, s.parent_symbol_id
"""

_SYMBOL_SELECT = f"""
SELECT {_SYMBOL_FIELDS}
FROM code_symbols s
JOIN code_files f
  ON f.tenant_id = s.tenant_id
 AND f.project_id = s.project_id
 AND f.relative_path = s.file_path
"""

_EDGE_SELECT = """
SELECT e.edge_kind, e.confidence, e.strategy, e.evidence_source,
       e.ref_start_line, e.ref_start_column, e.ref_end_line, e.ref_end_column,
       src.id AS source_id,
       src.qualified_name AS source_qualified_name,
       src.file_path AS source_file_path,
       src.kind AS source_kind,
       dst.id AS target_id,
       dst.qualified_name AS target_qualified_name,
       dst.file_path AS target_file_path,
       dst.kind AS target_kind
FROM code_edges e
JOIN code_symbols src
  ON src.id = e.source_symbol_id
 AND src.tenant_id = e.tenant_id
 AND src.project_id = e.project_id
JOIN code_symbols dst
  ON dst.id = e.target_symbol_id
 AND dst.tenant_id = e.tenant_id
 AND dst.project_id = e.project_id
"""


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _symbol_from_row(row: sqlite3.Row) -> QuerySymbol:
    return QuerySymbol(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        kind=SymbolKind(str(row["kind"])),
        name=str(row["name"]),
        qualified_name=str(row["qualified_name"]),
        file_path=str(row["file_path"]),
        language=Language(str(row["language"])),
        start_line=int(row["start_line"]),
        start_column=int(row["start_column"]),
        end_line=int(row["end_line"]),
        end_column=int(row["end_column"]),
        signature=None if row["signature"] is None else str(row["signature"]),
        exported=bool(int(row["exported"])),
        parent_symbol_id=(
            None if row["parent_symbol_id"] is None else str(row["parent_symbol_id"])
        ),
    )


def _edge_from_row(row: sqlite3.Row) -> QueryEdge:
    return QueryEdge(
        edge_kind=EdgeKind(str(row["edge_kind"])),
        source_id=str(row["source_id"]),
        source_qualified_name=str(row["source_qualified_name"]),
        source_file_path=str(row["source_file_path"]),
        source_kind=SymbolKind(str(row["source_kind"])),
        target_id=str(row["target_id"]),
        target_qualified_name=str(row["target_qualified_name"]),
        target_file_path=str(row["target_file_path"]),
        target_kind=SymbolKind(str(row["target_kind"])),
        confidence=ResolutionConfidence(str(row["confidence"])),
        strategy=ResolutionStrategy(str(row["strategy"])),
        evidence_source=str(row["evidence_source"]),
        ref_start_line=int(row["ref_start_line"]),
        ref_start_column=int(row["ref_start_column"]),
        ref_end_line=int(row["ref_end_line"]),
        ref_end_column=int(row["ref_end_column"]),
    )


def _search_filters(
    kinds: Sequence[SymbolKind],
    language: Language | None,
    path_prefix: str | None,
) -> tuple[list[str], list[object]]:
    clauses: list[str] = []
    params: list[object] = []
    bare_kinds = sorted({kind.value for kind in kinds})
    if bare_kinds:
        placeholders = ", ".join("?" for _ in bare_kinds)
        clauses.append(f"s.kind IN ({placeholders})")
        params.extend(bare_kinds)
    if language is not None:
        clauses.append("f.language = ?")
        params.append(language.value)
    if path_prefix is not None:
        clauses.append("s.file_path LIKE ? ESCAPE '\\'")
        params.append(f"{_escape_like(path_prefix)}%")
    return clauses, params


def load_registered_project(
    connection: sqlite3.Connection, tenant_id: str, project_id: str
) -> RegisteredProject | None:
    """Load a stored authorized project row as a domain `RegisteredProject`."""
    with translate_storage_errors():
        record = SqliteCodeProjectRepository(connection).get_project(tenant_id, project_id)
    if record is None:
        return None
    return RegisteredProject(
        tenant_id=record.tenant_id,
        project_id=record.project_id,
        canonical_root=record.canonical_root,
        languages=record.languages,
        extra_ignores=record.extra_ignores,
    )


class SqliteCodeQueryReadPort(Repository):
    """SQLite implementation of `CodeQueryReadPort` scoped by tenant/project."""

    tables: ClassVar[tuple[str, ...]] = (
        "code_symbols",
        "code_edges",
        "code_unresolved_refs",
        "code_unresolved_candidates",
        "code_files",
        "code_symbol_fts",
        "code_symbol_segment_fts",
    )

    def search_symbols(
        self,
        query: str,
        *,
        tenant_id: str,
        project_id: str,
        kinds: Sequence[SymbolKind] = (),
        language: Language | None = None,
        path_prefix: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[QuerySearchHit, ...]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        if offset < 0:
            raise ValueError("offset must be non-negative")
        cleaned = query.strip()
        segments = query_segments(cleaned)
        segment_match = query_segment_match(segments) if segments else ""
        legacy_match = sanitize_query(cleaned)
        if not segment_match and not legacy_match:
            return ()
        filter_clauses, filter_params = _search_filters(kinds, language, path_prefix)
        filters_sql = "".join(f" AND {clause}" for clause in filter_clauses)
        candidates: dict[str, tuple[QuerySymbol, float, float]] = {}

        def merge_rows(rows: Sequence[sqlite3.Row], *, segment: bool) -> None:
            for row in rows:
                symbol = _symbol_from_row(row)
                bm25_score = max(float(row["bm25"]), 0.0)
                existing = candidates.get(symbol.id)
                if existing is None:
                    candidates[symbol.id] = (
                        symbol,
                        bm25_score if segment else 0.0,
                        0.0 if segment else bm25_score,
                    )
                    continue
                old_symbol, segment_score, legacy_score = existing
                if segment:
                    segment_score = max(segment_score, bm25_score)
                else:
                    legacy_score = max(legacy_score, bm25_score)
                candidates[symbol.id] = (old_symbol, segment_score, legacy_score)

        with translate_storage_errors():
            exact_rows = self.connection.execute(
                f"""
                SELECT {_SYMBOL_FIELDS}, 0.0 AS bm25
                FROM code_symbols s
                JOIN code_files f
                  ON f.tenant_id = s.tenant_id
                 AND f.project_id = s.project_id
                 AND f.relative_path = s.file_path
                JOIN code_symbol_segment_fts_content seg
                  ON seg.id = s.rowid
                 AND seg.c0 = s.id
                WHERE s.tenant_id = ? AND s.project_id = ?
                  AND (lower(s.name) = lower(?) OR lower(s.qualified_name) = lower(?))
                  {filters_sql}
                ORDER BY s.qualified_name, s.id
                LIMIT ?
                """,
                (
                    tenant_id,
                    project_id,
                    cleaned,
                    cleaned,
                    *filter_params,
                    MAX_SEARCH_CANDIDATES,
                ),
            ).fetchall()
            merge_rows(exact_rows, segment=False)

            if segment_match:
                segment_rows = self.connection.execute(
                    f"""
                    SELECT {_SYMBOL_FIELDS},
                           -bm25(code_symbol_segment_fts) AS bm25
                    FROM code_symbol_segment_fts
                    JOIN code_symbols s
                      ON s.rowid = code_symbol_segment_fts.rowid
                     AND s.id = code_symbol_segment_fts.symbol_id
                     AND s.tenant_id = code_symbol_segment_fts.tenant_id
                     AND s.project_id = code_symbol_segment_fts.project_id
                    JOIN code_files f
                      ON f.tenant_id = s.tenant_id
                     AND f.project_id = s.project_id
                     AND f.relative_path = s.file_path
                    WHERE code_symbol_segment_fts MATCH ?
                      AND code_symbol_segment_fts.tenant_id = ?
                      AND code_symbol_segment_fts.project_id = ?
                      {filters_sql}
                    ORDER BY bm25(code_symbol_segment_fts), s.qualified_name, s.id
                    LIMIT ?
                    """,
                    (
                        segment_match,
                        tenant_id,
                        project_id,
                        *filter_params,
                        MAX_SEARCH_CANDIDATES,
                    ),
                ).fetchall()
                merge_rows(segment_rows, segment=True)

            if legacy_match:
                legacy_rows = self.connection.execute(
                    f"""
                    SELECT {_SYMBOL_FIELDS},
                           -bm25(code_symbol_fts) AS bm25
                    FROM code_symbol_fts
                    JOIN code_symbols s
                      ON s.rowid = code_symbol_fts.rowid
                     AND s.id = code_symbol_fts.symbol_id
                     AND s.tenant_id = code_symbol_fts.tenant_id
                     AND s.project_id = code_symbol_fts.project_id
                    JOIN code_files f
                      ON f.tenant_id = s.tenant_id
                     AND f.project_id = s.project_id
                     AND f.relative_path = s.file_path
                    WHERE code_symbol_fts MATCH ?
                      AND code_symbol_fts.tenant_id = ?
                      AND code_symbol_fts.project_id = ?
                      {filters_sql}
                    ORDER BY bm25(code_symbol_fts), s.qualified_name, s.id
                    LIMIT ?
                    """,
                    (
                        legacy_match,
                        tenant_id,
                        project_id,
                        *filter_params,
                        MAX_SEARCH_CANDIDATES,
                    ),
                ).fetchall()
                merge_rows(legacy_rows, segment=False)

        scored: list[tuple[QuerySymbol, float, str, str]] = []
        for symbol, segment_score, legacy_score in candidates.values():
            score = rank_score(
                query=cleaned,
                name=symbol.name,
                qualified_name=symbol.qualified_name,
                file_path=symbol.file_path,
                kind=symbol.kind.value,
                segment_bm25=segment_score,
                legacy_bm25=legacy_score,
            )
            scored.append((symbol, score, symbol.qualified_name, symbol.id))
        scored.sort(key=lambda item: (-item[1], item[2], item[3]))
        page = scored[offset : offset + limit]
        return tuple(QuerySearchHit(symbol=symbol, score=score) for symbol, score, _, _ in page)

    def get_symbol(self, symbol_id: str, *, tenant_id: str, project_id: str) -> QuerySymbol | None:
        with translate_storage_errors():
            row = self.connection.execute(
                f"{_SYMBOL_SELECT} WHERE s.id = ? AND s.tenant_id = ? AND s.project_id = ?",
                (symbol_id, tenant_id, project_id),
            ).fetchone()
        return None if row is None else _symbol_from_row(row)

    def find_symbols_by_qualified_name(
        self, qualified_name: str, *, tenant_id: str, project_id: str
    ) -> tuple[QuerySymbol, ...]:
        with translate_storage_errors():
            rows = self.connection.execute(
                f"""
                {_SYMBOL_SELECT}
                WHERE s.tenant_id = ? AND s.project_id = ? AND s.qualified_name = ?
                ORDER BY s.file_path, s.id
                """,
                (tenant_id, project_id, qualified_name),
            ).fetchall()
        return tuple(_symbol_from_row(row) for row in rows)

    def find_symbols_by_name(
        self, name: str, *, tenant_id: str, project_id: str, limit: int = 20
    ) -> tuple[QuerySymbol, ...]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        with translate_storage_errors():
            rows = self.connection.execute(
                f"""
                {_SYMBOL_SELECT}
                WHERE s.tenant_id = ? AND s.project_id = ? AND s.name = ?
                ORDER BY s.file_path, s.start_line, s.id
                LIMIT ?
                """,
                (tenant_id, project_id, name, limit),
            ).fetchall()
        return tuple(_symbol_from_row(row) for row in rows)

    def get_module_for_file(
        self, relative_path: str, *, tenant_id: str, project_id: str
    ) -> QuerySymbol | None:
        with translate_storage_errors():
            row = self.connection.execute(
                f"""
                {_SYMBOL_SELECT}
                WHERE s.tenant_id = ? AND s.project_id = ?
                  AND s.file_path = ? AND s.kind = 'module'
                ORDER BY s.id
                LIMIT 1
                """,
                (tenant_id, project_id, relative_path),
            ).fetchone()
        return None if row is None else _symbol_from_row(row)

    def get_file_sha256(self, relative_path: str, *, tenant_id: str, project_id: str) -> str | None:
        with translate_storage_errors():
            row = self.connection.execute(
                "SELECT sha256 FROM code_files "
                "WHERE tenant_id = ? AND project_id = ? AND relative_path = ?",
                (tenant_id, project_id, relative_path),
            ).fetchone()
        return None if row is None else str(row["sha256"])

    def list_symbols_by_path_prefix(
        self,
        path_prefix: str,
        *,
        tenant_id: str,
        project_id: str,
        limit: int = 50,
    ) -> tuple[QuerySymbol, ...]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        with translate_storage_errors():
            rows = self.connection.execute(
                f"""
                {_SYMBOL_SELECT}
                WHERE s.tenant_id = ? AND s.project_id = ?
                  AND s.file_path LIKE ? ESCAPE '\\'
                ORDER BY s.file_path, s.start_line, s.start_column, s.id
                LIMIT ?
                """,
                (tenant_id, project_id, f"{_escape_like(path_prefix)}%", limit),
            ).fetchall()
        return tuple(_symbol_from_row(row) for row in rows)

    def _list_edges(
        self,
        symbol_id: str,
        *,
        tenant_id: str,
        project_id: str,
        edge_kinds: Sequence[EdgeKind],
        incoming: bool,
    ) -> tuple[QueryEdge, ...]:
        kind_values = sorted({kind.value for kind in edge_kinds})
        clauses = ["e.tenant_id = ?", "e.project_id = ?"]
        params: list[object] = [tenant_id, project_id]
        if incoming:
            clauses.append("e.target_symbol_id = ?")
            params.append(symbol_id)
            order = (
                "e.edge_kind, src.qualified_name, src.id, e.ref_start_line, "
                "e.ref_start_column, e.ref_end_line, e.ref_end_column, "
                "dst.id, src.id"
            )
        else:
            clauses.append("e.source_symbol_id = ?")
            params.append(symbol_id)
            order = (
                "e.edge_kind, dst.qualified_name, dst.id, e.ref_start_line, "
                "e.ref_start_column, e.ref_end_line, e.ref_end_column, "
                "src.id, dst.id"
            )
        if kind_values:
            placeholders = ", ".join("?" for _ in kind_values)
            clauses.append(f"e.edge_kind IN ({placeholders})")
            params.extend(kind_values)
        sql = f"""
            {_EDGE_SELECT}
            WHERE {" AND ".join(clauses)}
            ORDER BY {order}
        """
        with translate_storage_errors():
            rows = self.connection.execute(sql, params).fetchall()
        return tuple(_edge_from_row(row) for row in rows)

    def outgoing_edges(
        self,
        symbol_id: str,
        *,
        tenant_id: str,
        project_id: str,
        edge_kinds: Sequence[EdgeKind] = (),
    ) -> tuple[QueryEdge, ...]:
        return self._list_edges(
            symbol_id,
            tenant_id=tenant_id,
            project_id=project_id,
            edge_kinds=edge_kinds,
            incoming=False,
        )

    def incoming_edges(
        self,
        symbol_id: str,
        *,
        tenant_id: str,
        project_id: str,
        edge_kinds: Sequence[EdgeKind] = (),
    ) -> tuple[QueryEdge, ...]:
        return self._list_edges(
            symbol_id,
            tenant_id=tenant_id,
            project_id=project_id,
            edge_kinds=edge_kinds,
            incoming=True,
        )

    def _candidate_names(
        self,
        raw_candidates: Sequence[str],
        *,
        tenant_id: str,
        project_id: str,
    ) -> dict[str, str]:
        identifiers = sorted({item for item in raw_candidates if item})
        if not identifiers:
            return {}
        mapping: dict[str, str] = {}
        chunk_size = 400
        with translate_storage_errors():
            for offset in range(0, len(identifiers), chunk_size):
                chunk = identifiers[offset : offset + chunk_size]
                placeholders = ", ".join("?" for _ in chunk)
                rows = self.connection.execute(
                    f"""
                    SELECT id, qualified_name FROM code_symbols
                    WHERE tenant_id = ? AND project_id = ?
                      AND id IN ({placeholders})
                    """,
                    (tenant_id, project_id, *chunk),
                ).fetchall()
                for row in rows:
                    mapping[str(row["id"])] = str(row["qualified_name"])
        return mapping

    def unresolved_refs(
        self,
        *,
        tenant_id: str,
        project_id: str,
        source_symbol_ids: Sequence[str] = (),
        candidate_symbol_ids: Sequence[str] = (),
        target_names: Sequence[str] = (),
        target_suffixes: Sequence[str] = (),
        limit: int = DEFAULT_UNRESOLVED_LIMIT,
    ) -> QueryUnresolvedResult:
        if limit <= 0:
            raise ValueError("limit must be positive")
        source_ids = sorted(set(source_symbol_ids))
        candidate_ids = sorted(set(candidate_symbol_ids))
        names = sorted(set(target_names))
        suffixes = sorted({item for item in target_suffixes if item})
        if not source_ids and not candidate_ids and not names and not suffixes:
            return QueryUnresolvedResult()
        chunk_size = 400
        branches: list[str] = []
        branch_params: list[object] = []
        for offset in range(0, len(source_ids), chunk_size):
            chunk = source_ids[offset : offset + chunk_size]
            placeholders = ", ".join("?" for _ in chunk)
            branches.append(
                "SELECT id FROM code_unresolved_refs "
                "WHERE tenant_id = ? AND project_id = ? "
                f"AND source_symbol_id IN ({placeholders})"
            )
            branch_params.extend((tenant_id, project_id, *chunk))
        for offset in range(0, len(candidate_ids), chunk_size):
            chunk = candidate_ids[offset : offset + chunk_size]
            placeholders = ", ".join("?" for _ in chunk)
            branches.append(
                "SELECT unresolved_ref_id AS id FROM code_unresolved_candidates "
                "WHERE tenant_id = ? AND project_id = ? "
                f"AND candidate_symbol_id IN ({placeholders})"
            )
            branch_params.extend((tenant_id, project_id, *chunk))
        for offset in range(0, len(names), chunk_size):
            chunk = names[offset : offset + chunk_size]
            placeholders = ", ".join("?" for _ in chunk)
            branches.append(
                "SELECT id FROM code_unresolved_refs "
                "WHERE tenant_id = ? AND project_id = ? "
                f"AND name IN ({placeholders})"
            )
            branch_params.extend((tenant_id, project_id, *chunk))
        for suffix in suffixes:
            branches.append(
                "SELECT id FROM code_unresolved_refs "
                "WHERE tenant_id = ? AND project_id = ? "
                "AND substr(name, -?) = ?"
            )
            branch_params.extend((tenant_id, project_id, len(suffix), suffix))
        cte = "WITH matched AS (" + " UNION ".join(branches) + ")"
        sql = f"""
            {cte}
            SELECT u.source_symbol_id, u.kind, u.name, u.confidence, u.reason,
                   u.candidates, u.evidence_source, u.strategy,
                   u.ref_start_line, u.ref_start_column, u.ref_end_line,
                   u.ref_end_column, u.retry_state,
                   s.qualified_name AS source_qualified_name,
                   s.file_path AS source_file_path
            FROM code_unresolved_refs u
            JOIN code_symbols s
              ON s.id = u.source_symbol_id
             AND s.tenant_id = u.tenant_id
             AND s.project_id = u.project_id
            JOIN matched m ON m.id = u.id
            WHERE u.tenant_id = ? AND u.project_id = ?
            ORDER BY s.qualified_name, u.kind, u.name, u.confidence, u.reason,
                     u.ref_start_line, u.ref_start_column, u.ref_end_line,
                     u.ref_end_column, u.source_symbol_id
            LIMIT ?
        """
        count_sql = f"{cte} SELECT COUNT(*) AS total FROM matched"
        with translate_storage_errors():
            total_row = self.connection.execute(count_sql, branch_params).fetchone()
            total = 0 if total_row is None else int(total_row["total"])
            rows = self.connection.execute(
                sql, [*branch_params, tenant_id, project_id, limit]
            ).fetchall()
        raw_candidate_lists: list[tuple[str, ...]] = []
        for row in rows:
            loaded = json.loads(str(row["candidates"]))
            assert isinstance(loaded, list)
            raw_candidate_lists.append(tuple(str(item) for item in loaded))
        mapping = self._candidate_names(
            [item for candidates in raw_candidate_lists for item in candidates],
            tenant_id=tenant_id,
            project_id=project_id,
        )
        result: list[QueryUnresolvedRef] = []
        for row, raw_candidates in zip(rows, raw_candidate_lists, strict=True):
            mapped = tuple(sorted({mapping.get(item, item) for item in raw_candidates}))
            result.append(
                QueryUnresolvedRef(
                    source_id=str(row["source_symbol_id"]),
                    source_qualified_name=str(row["source_qualified_name"]),
                    source_file_path=str(row["source_file_path"]),
                    kind=ReferenceKind(str(row["kind"])),
                    name=str(row["name"]),
                    confidence=ResolutionConfidence(str(row["confidence"])),
                    reason=UnresolvedReason(str(row["reason"])),
                    candidates=mapped,
                    evidence_source=str(row["evidence_source"]),
                    strategy=ResolutionStrategy(str(row["strategy"])),
                    ref_start_line=int(row["ref_start_line"]),
                    ref_start_column=int(row["ref_start_column"]),
                    ref_end_line=int(row["ref_end_line"]),
                    ref_end_column=int(row["ref_end_column"]),
                    retry_state=str(row["retry_state"]),
                )
            )
        return QueryUnresolvedResult(references=tuple(result), total=total)
