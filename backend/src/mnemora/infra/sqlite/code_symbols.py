"""SQLite repository for symbols, derived replacement and FTS sync (S8, S9, D4, D6)."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar

from mnemora.code_intel.extraction import ExtractedSymbol
from mnemora.code_intel.ids import symbol_id as compute_symbol_id
from mnemora.code_intel.kinds import SymbolKind
from mnemora.code_intel.resolution import ResolvedEdge, UnresolvedReference
from mnemora.infra.sqlite.code_edges import SqliteCodeEdgeRepository
from mnemora.infra.sqlite.code_unresolved import SqliteCodeUnresolvedRefRepository
from mnemora.infra.sqlite.repository import Repository
from mnemora.ingestion.sanitization import contains_secret_like
from mnemora.retrieval.query import sanitize_query

_SYMBOL_COLUMNS = (
    "id, tenant_id, project_id, file_path, kind, name, qualified_name, "
    "signature, docstring, start_line, start_column, end_line, end_column, "
    "exported, parent_symbol_id"
)


@dataclass(frozen=True, slots=True)
class StoredCodeSymbol:
    """A persisted symbol row with its source span (S5, S8)."""

    id: str
    tenant_id: str
    project_id: str
    file_path: str
    kind: SymbolKind
    name: str
    qualified_name: str
    signature: str | None
    docstring: str | None
    start_line: int
    start_column: int
    end_line: int
    end_column: int
    exported: bool
    parent_symbol_id: str | None


@dataclass(frozen=True, slots=True)
class SymbolSearchHit:
    """One BM25-ranked FTS5 result scoped to a tenant and project."""

    symbol_id: str
    tenant_id: str
    project_id: str
    kind: SymbolKind
    name: str
    qualified_name: str
    signature: str | None
    docstring: str | None
    path: str
    score: float


@dataclass(frozen=True, slots=True)
class FileReplaceCounts:
    """Counts returned by one atomic derived-rows replacement for a file."""

    symbols: int
    edges: int
    unresolved: int
    fts_rows: int
    fts_redacted: int


def _symbol_from_row(row: sqlite3.Row) -> StoredCodeSymbol:
    return StoredCodeSymbol(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        file_path=str(row["file_path"]),
        kind=SymbolKind(str(row["kind"])),
        name=str(row["name"]),
        qualified_name=str(row["qualified_name"]),
        signature=None if row["signature"] is None else str(row["signature"]),
        docstring=None if row["docstring"] is None else str(row["docstring"]),
        start_line=int(row["start_line"]),
        start_column=int(row["start_column"]),
        end_line=int(row["end_line"]),
        end_column=int(row["end_column"]),
        exported=bool(int(row["exported"])),
        parent_symbol_id=(
            None if row["parent_symbol_id"] is None else str(row["parent_symbol_id"])
        ),
    )


def _ordered_symbols(symbols: Sequence[ExtractedSymbol]) -> list[ExtractedSymbol]:
    """Order symbols parents-first and reject missing parents or cycles."""
    by_key: dict[str, ExtractedSymbol] = {}
    for symbol in symbols:
        if symbol.local_key in by_key:
            raise ValueError(f"duplicate symbol local_key {symbol.local_key!r}")
        by_key[symbol.local_key] = symbol
    for symbol in symbols:
        if symbol.parent_key is not None and symbol.parent_key not in by_key:
            raise ValueError(
                f"symbol {symbol.qualified_name!r} has unknown parent_key {symbol.parent_key!r}"
            )
    depths: dict[str, int] = {}

    def depth(key: str, visiting: frozenset[str]) -> int:
        if key in depths:
            return depths[key]
        if key in visiting:
            raise ValueError("symbol parent_key cycle detected")
        parent_key = by_key[key].parent_key
        value = 0 if parent_key is None else depth(parent_key, visiting | {key}) + 1
        depths[key] = value
        return value

    return sorted(
        symbols,
        key=lambda symbol: (
            depth(symbol.local_key, frozenset()),
            symbol.qualified_name,
            symbol.kind.value,
            symbol.local_key,
        ),
    )


def _fts_redacted(symbol: ExtractedSymbol) -> bool:
    values: tuple[str | None, ...] = (
        symbol.name,
        symbol.qualified_name,
        symbol.signature,
        symbol.docstring,
    )
    return any(value is not None and contains_secret_like(value) for value in values)


class SqliteCodeSymbolRepository(Repository):
    """Symbol persistence with atomic per-file replacement and FTS5 sync."""

    tables: ClassVar[tuple[str, ...]] = (
        "code_symbols",
        "code_edges",
        "code_unresolved_refs",
        "code_symbol_fts",
    )

    def replace_file_derived(
        self,
        *,
        tenant_id: str,
        project_id: str,
        relative_path: str,
        symbols: Sequence[ExtractedSymbol],
        edges: Sequence[ResolvedEdge] = (),
        unresolved: Sequence[UnresolvedReference] = (),
    ) -> FileReplaceCounts:
        """Replace all derived rows of one file inside the caller's transaction.

        A SAVEPOINT makes the replacement atomic even if a later insert fails
        mid-way: old symbols, edges, unresolved refs and FTS rows stay intact.
        """
        ordered = _ordered_symbols(symbols)
        ids_by_key = {
            symbol.local_key: compute_symbol_id(
                tenant_id,
                project_id,
                relative_path,
                symbol.kind,
                symbol.qualified_name,
            )
            for symbol in ordered
        }
        edge_count = 0
        unresolved_count = 0
        fts_rows = 0
        fts_redacted = 0
        with self.savepoint():
            old_ids = [
                str(row[0])
                for row in self.connection.execute(
                    """
                    SELECT id FROM code_symbols
                    WHERE tenant_id = ? AND project_id = ? AND file_path = ?
                    """,
                    (tenant_id, project_id, relative_path),
                ).fetchall()
            ]
            for identifier in old_ids:
                self.connection.execute(
                    "DELETE FROM code_symbol_fts WHERE symbol_id = ?", (identifier,)
                )
            self.connection.execute(
                """
                DELETE FROM code_symbols
                WHERE tenant_id = ? AND project_id = ? AND file_path = ?
                """,
                (tenant_id, project_id, relative_path),
            )
            for symbol in ordered:
                identifier = ids_by_key[symbol.local_key]
                parent_identifier = (
                    None if symbol.parent_key is None else ids_by_key[symbol.parent_key]
                )
                self.connection.execute(
                    """
                    INSERT INTO code_symbols (
                        id, tenant_id, project_id, file_path, kind, name,
                        qualified_name, signature, docstring, start_line,
                        start_column, end_line, end_column, exported,
                        parent_symbol_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identifier,
                        tenant_id,
                        project_id,
                        relative_path,
                        symbol.kind.value,
                        symbol.name,
                        symbol.qualified_name,
                        symbol.signature,
                        symbol.docstring,
                        symbol.span.start_line,
                        symbol.span.start_column,
                        symbol.span.end_line,
                        symbol.span.end_column,
                        1 if symbol.exported else 0,
                        parent_identifier,
                    ),
                )
            edge_count = SqliteCodeEdgeRepository(self.connection).add_many(
                tenant_id, project_id, edges
            )
            unresolved_count = SqliteCodeUnresolvedRefRepository(self.connection).add_many(
                tenant_id, project_id, unresolved
            )
            for symbol in ordered:
                identifier = ids_by_key[symbol.local_key]
                if _fts_redacted(symbol):
                    fts_redacted += 1
                    continue
                self.connection.execute(
                    """
                    INSERT INTO code_symbol_fts (
                        symbol_id, tenant_id, project_id, name, qualified_name,
                        signature, docstring, path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identifier,
                        tenant_id,
                        project_id,
                        symbol.name,
                        symbol.qualified_name,
                        symbol.signature,
                        symbol.docstring,
                        relative_path,
                    ),
                )
                fts_rows += 1
        return FileReplaceCounts(
            symbols=len(ordered),
            edges=edge_count,
            unresolved=unresolved_count,
            fts_rows=fts_rows,
            fts_redacted=fts_redacted,
        )

    def get_symbol(
        self, identifier: str, *, tenant_id: str, project_id: str
    ) -> StoredCodeSymbol | None:
        row = self.connection.execute(
            f"""
            SELECT {_SYMBOL_COLUMNS} FROM code_symbols
            WHERE id = ? AND tenant_id = ? AND project_id = ?
            """,
            (identifier, tenant_id, project_id),
        ).fetchone()
        return None if row is None else _symbol_from_row(row)

    def find_symbols_by_qualified_name(
        self, qualified_name: str, *, tenant_id: str, project_id: str
    ) -> tuple[StoredCodeSymbol, ...]:
        rows = self.connection.execute(
            f"""
            SELECT {_SYMBOL_COLUMNS} FROM code_symbols
            WHERE tenant_id = ? AND project_id = ? AND qualified_name = ?
            ORDER BY file_path, id
            """,
            (tenant_id, project_id, qualified_name),
        ).fetchall()
        return tuple(_symbol_from_row(row) for row in rows)

    def search_symbols(
        self,
        query: str,
        *,
        tenant_id: str,
        project_id: str,
        limit: int = 20,
    ) -> tuple[SymbolSearchHit, ...]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        match = sanitize_query(query)
        if not match:
            return ()
        rows = self.connection.execute(
            """
            SELECT
                code_symbol_fts.symbol_id AS symbol_id,
                code_symbol_fts.tenant_id AS tenant_id,
                code_symbol_fts.project_id AS project_id,
                code_symbols.kind AS kind,
                code_symbol_fts.name AS name,
                code_symbol_fts.qualified_name AS qualified_name,
                code_symbol_fts.signature AS signature,
                code_symbol_fts.docstring AS docstring,
                code_symbol_fts.path AS path,
                -bm25(code_symbol_fts) AS score
            FROM code_symbol_fts
            JOIN code_symbols ON code_symbols.id = code_symbol_fts.symbol_id
            WHERE code_symbol_fts MATCH ?
              AND code_symbol_fts.tenant_id = ?
              AND code_symbol_fts.project_id = ?
            ORDER BY bm25(code_symbol_fts), code_symbol_fts.symbol_id
            LIMIT ?
            """,
            (match, tenant_id, project_id, limit),
        ).fetchall()
        return tuple(
            SymbolSearchHit(
                symbol_id=str(row["symbol_id"]),
                tenant_id=str(row["tenant_id"]),
                project_id=str(row["project_id"]),
                kind=SymbolKind(str(row["kind"])),
                name=str(row["name"]),
                qualified_name=str(row["qualified_name"]),
                signature=None if row["signature"] is None else str(row["signature"]),
                docstring=None if row["docstring"] is None else str(row["docstring"]),
                path=str(row["path"]),
                score=float(row["score"]),
            )
            for row in rows
        )
