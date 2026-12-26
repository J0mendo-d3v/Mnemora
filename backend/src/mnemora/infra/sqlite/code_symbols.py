"""SQLite repository for symbols, derived replacement and FTS sync (S8, S9, D4, D6)."""

import sqlite3
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar

import structlog

from mnemora.code_intel.extraction import ExtractedSymbol
from mnemora.code_intel.identifier_segments import symbol_segment_text
from mnemora.code_intel.ids import symbol_id as compute_symbol_id
from mnemora.code_intel.kinds import SymbolKind
from mnemora.code_intel.resolution import ResolvedEdge, UnresolvedReference
from mnemora.infra.sqlite.code_edges import SqliteCodeEdgeRepository
from mnemora.infra.sqlite.code_unresolved import (
    SqliteCodeUnresolvedRefRepository,
    convert_removed_target_references,
)
from mnemora.infra.sqlite.repository import Repository
from mnemora.ingestion.sanitization import contains_secret_like
from mnemora.retrieval.query import sanitize_query

logger = structlog.get_logger("mnemora.infra.sqlite.code_symbols")

_FTS_SHADOW_INDEX = "idx_code_symbol_fts_content_symbol_id"
_FTS_CREATE_SQL = """
CREATE VIRTUAL TABLE code_symbol_fts USING fts5(
    symbol_id UNINDEXED,
    tenant_id UNINDEXED,
    project_id UNINDEXED,
    name,
    qualified_name,
    signature,
    docstring,
    path,
    tokenize = 'unicode61 remove_diacritics 2'
)
"""
_FTS_INSERT_SQL = """
INSERT INTO code_symbol_fts (
    rowid, symbol_id, tenant_id, project_id, name,
    qualified_name, signature, docstring, path
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
"""
_SEGMENT_FTS_SHADOW_INDEX = "idx_code_symbol_segment_fts_content_symbol_id"
_SEGMENT_FTS_CREATE_SQL = """
CREATE VIRTUAL TABLE code_symbol_segment_fts USING fts5(
    symbol_id UNINDEXED,
    tenant_id UNINDEXED,
    project_id UNINDEXED,
    segments,
    tokenize = 'unicode61 remove_diacritics 2'
)
"""
_SEGMENT_FTS_INSERT_SQL = """
INSERT INTO code_symbol_segment_fts (
    rowid, symbol_id, tenant_id, project_id, segments
) VALUES (?, ?, ?, ?, ?)
"""

_SYMBOL_COLUMNS = (
    "id, tenant_id, project_id, file_path, kind, name, qualified_name, "
    "signature, docstring, start_line, start_column, end_line, end_column, "
    "exported, parent_symbol_id"
)
_FTS_SHADOW_REPAIR_CACHE_LIMIT = 64
_FTS_SHADOW_REPAIR_FAILED: OrderedDict[int, tuple[object, bool]] = OrderedDict()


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
    duplicates_dropped: int


@dataclass(frozen=True, slots=True)
class SymbolFtsRebuildCounts:
    """Counts returned by rebuilding one project's FTS rows from its symbols."""

    symbols: int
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


def _plan_symbols(
    symbols: Sequence[ExtractedSymbol],
    *,
    tenant_id: str,
    project_id: str,
    relative_path: str,
) -> "_SymbolPlan":
    """Deduplicate by identity and order kept symbols parents-first.

    D4 symbol ids depend only on `(kind, qualified_name)` inside a file, so two
    symbols with the same identity (property getter/setter, conditional
    redefinition, TS overload) would collide on the primary key. The FIRST
    occurrence by source order is kept deterministically and later duplicates
    are dropped and counted. A dropped duplicate shares the kept symbol's id,
    so any edge or reference the caller already bound to that identity resolves
    to the kept symbol; nothing is re-pointed here.
    """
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

    winner_by_identity: dict[tuple[SymbolKind, str], str] = {}
    rank_by_identity: dict[tuple[SymbolKind, str], tuple[int, int, int]] = {}
    for index, symbol in enumerate(symbols):
        identity = (symbol.kind, symbol.qualified_name)
        rank = (symbol.span.start_line, symbol.span.start_column, index)
        current = rank_by_identity.get(identity)
        if current is None or rank < current:
            rank_by_identity[identity] = rank
            winner_by_identity[identity] = symbol.local_key
    winner_key = {
        symbol.local_key: winner_by_identity[(symbol.kind, symbol.qualified_name)]
        for symbol in symbols
    }
    kept = [symbol for symbol in symbols if winner_key[symbol.local_key] == symbol.local_key]
    kept_by_key = {symbol.local_key: symbol for symbol in kept}
    ids_by_key = {
        symbol.local_key: compute_symbol_id(
            tenant_id,
            project_id,
            relative_path,
            symbol.kind,
            symbol.qualified_name,
        )
        for symbol in symbols
    }

    depths: dict[str, int] = {}

    def depth(key: str, visiting: frozenset[str]) -> int:
        if key in depths:
            return depths[key]
        if key in visiting:
            raise ValueError("symbol parent_key cycle detected")
        symbol = kept_by_key[key]
        if symbol.parent_key is None:
            value = 0
        else:
            value = depth(winner_key[symbol.parent_key], visiting | {key}) + 1
        depths[key] = value
        return value

    ordered = tuple(
        sorted(
            kept,
            key=lambda symbol: (
                depth(symbol.local_key, frozenset()),
                symbol.qualified_name,
                symbol.kind.value,
                symbol.local_key,
            ),
        )
    )
    return _SymbolPlan(
        ordered=ordered,
        ids_by_key=ids_by_key,
        duplicates_dropped=len(symbols) - len(kept),
    )


@dataclass(frozen=True, slots=True)
class _SymbolPlan:
    ordered: tuple[ExtractedSymbol, ...]
    ids_by_key: dict[str, str]
    duplicates_dropped: int


def _fts_redacted_values(
    name: str,
    qualified_name: str,
    signature: str | None,
    docstring: str | None,
) -> bool:
    values: tuple[str | None, ...] = (name, qualified_name, signature, docstring)
    return any(value is not None and contains_secret_like(value) for value in values)


def _fts_redacted(symbol: ExtractedSymbol) -> bool:
    return _fts_redacted_values(
        symbol.name,
        symbol.qualified_name,
        symbol.signature,
        symbol.docstring,
    )


def _fts_objects(connection: sqlite3.Connection) -> tuple[set[str], set[str]]:
    table_rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    index_rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index'"
    ).fetchall()
    return (
        {str(row[0]) for row in table_rows},
        {str(row[0]) for row in index_rows},
    )


def _repopulate_fts_rows(
    connection: sqlite3.Connection,
    *,
    tenant_id: str | None = None,
    project_id: str | None = None,
) -> int:
    """Insert FTS rows from `code_symbols` for one explicit tenant/project scope."""
    if (tenant_id is None) != (project_id is None):
        raise ValueError("tenant_id and project_id must be provided together")
    if tenant_id is not None and project_id is not None:
        clause = "WHERE tenant_id = ? AND project_id = ?"
        parameters: tuple[object, ...] = (tenant_id, project_id)
    else:
        clause = ""
        parameters = ()
    rows = connection.execute(
        f"""
        SELECT rowid, id, tenant_id, project_id, name, qualified_name,
               signature, docstring, file_path
        FROM code_symbols
        {clause}
        ORDER BY rowid
        """,
        parameters,
    ).fetchall()
    inserted = 0
    for row in rows:
        name = str(row["name"])
        qualified_name = str(row["qualified_name"])
        signature = None if row["signature"] is None else str(row["signature"])
        docstring = None if row["docstring"] is None else str(row["docstring"])
        if _fts_redacted_values(name, qualified_name, signature, docstring):
            continue
        connection.execute(
            _FTS_INSERT_SQL,
            (
                int(row["rowid"]),
                str(row["id"]),
                str(row["tenant_id"]),
                str(row["project_id"]),
                name,
                qualified_name,
                signature,
                docstring,
                str(row["file_path"]),
            ),
        )
        inserted += 1
    return inserted


def _repopulate_all_fts(connection: sqlite3.Connection) -> int:
    """Repopulate every tenant/project after global FTS storage is rebuilt."""
    return _repopulate_fts_rows(connection)


def _recreate_fts_storage(
    connection: sqlite3.Connection,
    *,
    tenant_id: str | None = None,
    project_id: str | None = None,
) -> int:
    """Recreate global FTS storage, repopulating the selected scope.

    With no scope every tenant/project is repopulated (used when a per-file
    replace repairs missing global storage so other projects keep their search
    rows). With an explicit tenant/project only that scope is repopulated.
    """
    connection.execute("DROP TABLE IF EXISTS code_symbol_fts")
    connection.execute(_FTS_CREATE_SQL)
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS {_FTS_SHADOW_INDEX} ON code_symbol_fts_content (c0)"
    )
    if tenant_id is None and project_id is None:
        return _repopulate_all_fts(connection)
    return _repopulate_fts_rows(connection, tenant_id=tenant_id, project_id=project_id)


def _ensure_fts_shadow_index(connection: sqlite3.Connection) -> None:
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS {_FTS_SHADOW_INDEX} ON code_symbol_fts_content (c0)"
    )


def _ensure_segment_fts_storage(connection: sqlite3.Connection) -> bool:
    """Create the segment FTS table when missing; return True when created."""
    tables, _indexes = _fts_objects(connection)
    created = False
    if "code_symbol_segment_fts" not in tables or "code_symbol_segment_fts_content" not in tables:
        connection.execute("DROP TABLE IF EXISTS code_symbol_segment_fts")
        connection.execute(_SEGMENT_FTS_CREATE_SQL)
        created = True
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS {_SEGMENT_FTS_SHADOW_INDEX}"
        " ON code_symbol_segment_fts_content (c0)"
    )
    return created


def _repopulate_segment_rows(
    connection: sqlite3.Connection,
    *,
    tenant_id: str | None = None,
    project_id: str | None = None,
) -> int:
    """Insert segment rows from `code_symbols` for one scope or every scope."""
    if (tenant_id is None) != (project_id is None):
        raise ValueError("tenant_id and project_id must be provided together")
    if tenant_id is not None and project_id is not None:
        clause = "WHERE tenant_id = ? AND project_id = ?"
        parameters: tuple[object, ...] = (tenant_id, project_id)
    else:
        clause = ""
        parameters = ()
    rows = connection.execute(
        f"""
        SELECT rowid, id, tenant_id, project_id, name, qualified_name,
               signature, docstring
        FROM code_symbols
        {clause}
        ORDER BY rowid
        """,
        parameters,
    ).fetchall()
    inserted = 0
    for row in rows:
        name = str(row["name"])
        qualified_name = str(row["qualified_name"])
        signature = None if row["signature"] is None else str(row["signature"])
        docstring = None if row["docstring"] is None else str(row["docstring"])
        if _fts_redacted_values(name, qualified_name, signature, docstring):
            continue
        connection.execute(
            _SEGMENT_FTS_INSERT_SQL,
            (
                int(row["rowid"]),
                str(row["id"]),
                str(row["tenant_id"]),
                str(row["project_id"]),
                symbol_segment_text(name, qualified_name),
            ),
        )
        inserted += 1
    return inserted


def _replace_project_segment_rows(
    connection: sqlite3.Connection,
    rows: Sequence[sqlite3.Row],
    *,
    tenant_id: str,
    project_id: str,
) -> None:
    """Replace one project's segment rows from its stored `code_symbols` rows."""
    if _ensure_segment_fts_storage(connection):
        _repopulate_segment_rows(connection)
        return
    connection.execute(
        "DELETE FROM code_symbol_segment_fts WHERE tenant_id = ? AND project_id = ?",
        (tenant_id, project_id),
    )
    for row in rows:
        name = str(row["name"])
        qualified_name = str(row["qualified_name"])
        signature = None if row["signature"] is None else str(row["signature"])
        docstring = None if row["docstring"] is None else str(row["docstring"])
        if _fts_redacted_values(name, qualified_name, signature, docstring):
            continue
        connection.execute(
            _SEGMENT_FTS_INSERT_SQL,
            (
                int(row["rowid"]),
                str(row["id"]),
                tenant_id,
                project_id,
                symbol_segment_text(name, qualified_name),
            ),
        )


def _shadow_repair_failed(connection: object) -> bool:
    key = id(connection)
    entry = _FTS_SHADOW_REPAIR_FAILED.get(key)
    if entry is None or entry[0] is not connection:
        return False
    _FTS_SHADOW_REPAIR_FAILED.move_to_end(key)
    return entry[1]


def _mark_shadow_repair_failed(connection: object) -> None:
    key = id(connection)
    _FTS_SHADOW_REPAIR_FAILED[key] = (connection, True)
    _FTS_SHADOW_REPAIR_FAILED.move_to_end(key)
    while len(_FTS_SHADOW_REPAIR_FAILED) > _FTS_SHADOW_REPAIR_CACHE_LIMIT:
        _FTS_SHADOW_REPAIR_FAILED.popitem(last=False)


class SqliteCodeSymbolRepository(Repository):
    """Symbol persistence with atomic per-file replacement and FTS5 sync."""

    tables: ClassVar[tuple[str, ...]] = (
        "code_symbols",
        "code_edges",
        "code_unresolved_refs",
        "code_unresolved_candidates",
        "code_symbol_fts",
        "code_symbol_segment_fts",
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

        Symbols are upserted by their deterministic D4 id, so incoming edges
        owned by OTHER files stay attached whenever the target symbol id still
        exists. Only symbols that disappeared are deleted, only edges and
        unresolved refs whose SOURCE is owned by this file are replaced, and
        incoming edges to a removed target are converted into pending
        `target_removed` unresolved refs in the same transaction. A SAVEPOINT
        makes the replacement atomic even if a later insert fails mid-way.
        """
        plan = _plan_symbols(
            symbols,
            tenant_id=tenant_id,
            project_id=project_id,
            relative_path=relative_path,
        )
        new_ids = {plan.ids_by_key[symbol.local_key] for symbol in plan.ordered}
        edge_count = 0
        unresolved_count = 0
        fts_rows = 0
        fts_redacted = 0
        edges_repo = SqliteCodeEdgeRepository(self.connection)
        unresolved_repo = SqliteCodeUnresolvedRefRepository(self.connection)
        with self.savepoint():
            existing_rows = self.connection.execute(
                """
                SELECT id, rowid, qualified_name FROM code_symbols
                WHERE tenant_id = ? AND project_id = ? AND file_path = ?
                ORDER BY id
                """,
                (tenant_id, project_id, relative_path),
            ).fetchall()
            existing = {
                str(row["id"]): (int(row["rowid"]), str(row["qualified_name"]))
                for row in existing_rows
            }
            owned_ids = set(existing) | new_ids
            removed = {
                identifier: qualified_name
                for identifier, (_, qualified_name) in existing.items()
                if identifier not in new_ids
            }
            tables, indexes = _fts_objects(self.connection)
            if "code_symbol_fts" not in tables or "code_symbol_fts_content" not in tables:
                reason = (
                    "shadow_table_missing" if "code_symbol_fts" in tables else "fts_table_missing"
                )
                _recreate_fts_storage(self.connection)
                logger.warning(
                    "code_fts_shadow_lookup_fallback",
                    tenant_id=tenant_id,
                    project_id=project_id,
                    relative_path=relative_path,
                    reason=reason,
                    lookup="code_symbols_rebuild",
                )
                _, indexes = _fts_objects(self.connection)
            if _ensure_segment_fts_storage(self.connection):
                _repopulate_segment_rows(self.connection)
            shadow_index_available = _FTS_SHADOW_INDEX in indexes
            if not shadow_index_available and not _shadow_repair_failed(self.connection):
                try:
                    with self.savepoint("code_fts_shadow_repair"):
                        _ensure_fts_shadow_index(self.connection)
                except sqlite3.Error as exc:
                    _mark_shadow_repair_failed(self.connection)
                    logger.warning(
                        "code_fts_shadow_lookup_fallback",
                        tenant_id=tenant_id,
                        project_id=project_id,
                        relative_path=relative_path,
                        reason="shadow_index_missing",
                        lookup="public_table",
                        error_type=type(exc).__name__,
                    )
                else:
                    shadow_index_available = True
                    logger.warning(
                        "code_fts_shadow_index_recreated",
                        tenant_id=tenant_id,
                        project_id=project_id,
                        relative_path=relative_path,
                        reason="shadow_index_missing",
                        lookup="shadow_content_index",
                    )
            # FTS rows mirror the code_symbols integer rowid; drop this file's
            # old rows only when the id also matches (updated symbols are
            # reinserted below).
            for identifier, (rowid_value, _) in existing.items():
                self.connection.execute(
                    """
                    DELETE FROM code_symbol_fts
                    WHERE rowid = ? AND symbol_id = ?
                    """,
                    (rowid_value, identifier),
                )
                self.connection.execute(
                    """
                    DELETE FROM code_symbol_segment_fts
                    WHERE rowid = ? AND symbol_id = ?
                    """,
                    (rowid_value, identifier),
                )
            if removed:
                convert_removed_target_references(
                    self.connection,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    removed_symbols=removed,
                    owned_symbol_ids=owned_ids,
                )
            if existing:
                placeholders = ", ".join("?" for _ in existing)
                self.connection.execute(
                    f"""
                    DELETE FROM code_edges
                    WHERE tenant_id = ? AND project_id = ?
                      AND source_symbol_id IN ({placeholders})
                    """,
                    (tenant_id, project_id, *existing.keys()),
                )
                self.connection.execute(
                    f"""
                    DELETE FROM code_unresolved_refs
                    WHERE tenant_id = ? AND project_id = ?
                      AND source_symbol_id IN ({placeholders})
                    """,
                    (tenant_id, project_id, *existing.keys()),
                )
            for symbol in plan.ordered:
                identifier = plan.ids_by_key[symbol.local_key]
                parent_identifier = (
                    None if symbol.parent_key is None else plan.ids_by_key[symbol.parent_key]
                )
                self.connection.execute(
                    """
                    INSERT INTO code_symbols (
                        id, tenant_id, project_id, file_path, kind, name,
                        qualified_name, signature, docstring, start_line,
                        start_column, end_line, end_column, exported,
                        parent_symbol_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (id) DO UPDATE SET
                        file_path = excluded.file_path,
                        kind = excluded.kind,
                        name = excluded.name,
                        qualified_name = excluded.qualified_name,
                        signature = excluded.signature,
                        docstring = excluded.docstring,
                        start_line = excluded.start_line,
                        start_column = excluded.start_column,
                        end_line = excluded.end_line,
                        end_column = excluded.end_column,
                        exported = excluded.exported,
                        parent_symbol_id = excluded.parent_symbol_id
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
            for identifier in removed:
                self.connection.execute(
                    """
                    DELETE FROM code_symbols
                    WHERE tenant_id = ? AND project_id = ? AND id = ?
                    """,
                    (tenant_id, project_id, identifier),
                )
            rowid_by_id = {
                str(row["id"]): int(row["rowid"])
                for row in self.connection.execute(
                    """
                    SELECT id, rowid FROM code_symbols
                    WHERE tenant_id = ? AND project_id = ? AND file_path = ?
                    """,
                    (tenant_id, project_id, relative_path),
                ).fetchall()
            }
            edge_count = edges_repo.add_many(tenant_id, project_id, edges)
            unresolved_count = unresolved_repo.add_many(tenant_id, project_id, unresolved)
            live_ids = [plan.ids_by_key[symbol.local_key] for symbol in plan.ordered]
            stale_rowids: set[int] = set()
            chunk_size = 400
            fallback_logged = not shadow_index_available
            for offset in range(0, len(live_ids), chunk_size):
                chunk = live_ids[offset : offset + chunk_size]
                placeholders = ", ".join("?" for _ in chunk)
                if shadow_index_available:
                    # FTS5 exposes UNINDEXED columns only through its content
                    # shadow table (`c0` is symbol_id, `id` mirrors the FTS
                    # rowid); the index on `c0` keeps this lookup per-symbol
                    # instead of a full virtual-table scan per file.
                    try:
                        stale_rows = self.connection.execute(
                            f"""
                            SELECT id FROM code_symbol_fts_content
                            WHERE c0 IN ({placeholders})
                            """,
                            chunk,
                        ).fetchall()
                    except sqlite3.OperationalError as exc:
                        shadow_index_available = False
                        logger.warning(
                            "code_fts_shadow_lookup_fallback",
                            tenant_id=tenant_id,
                            project_id=project_id,
                            relative_path=relative_path,
                            reason="shadow_query_failed",
                            lookup="public_table",
                            error_type=type(exc).__name__,
                        )
                        fallback_logged = True
                if not shadow_index_available:
                    if not fallback_logged:
                        logger.warning(
                            "code_fts_shadow_lookup_fallback",
                            tenant_id=tenant_id,
                            project_id=project_id,
                            relative_path=relative_path,
                            reason="shadow_index_missing",
                            lookup="public_table",
                        )
                        fallback_logged = True
                    stale_rows = self.connection.execute(
                        f"""
                        SELECT rowid FROM code_symbol_fts
                        WHERE symbol_id IN ({placeholders})
                        """,
                        chunk,
                    ).fetchall()
                    stale_rowids.update(int(row["rowid"]) for row in stale_rows)
                    continue
                stale_rowids.update(int(row["id"]) for row in stale_rows)
            stale_segment_rowids: set[int] = set()
            for offset in range(0, len(live_ids), chunk_size):
                chunk = live_ids[offset : offset + chunk_size]
                placeholders = ", ".join("?" for _ in chunk)
                try:
                    segment_rows = self.connection.execute(
                        f"""
                        SELECT id FROM code_symbol_segment_fts_content
                        WHERE c0 IN ({placeholders})
                        """,
                        chunk,
                    ).fetchall()
                    stale_segment_rowids.update(int(row["id"]) for row in segment_rows)
                except sqlite3.OperationalError:
                    segment_rows = self.connection.execute(
                        f"""
                        SELECT rowid FROM code_symbol_segment_fts
                        WHERE symbol_id IN ({placeholders})
                        """,
                        chunk,
                    ).fetchall()
                    stale_segment_rowids.update(int(row["rowid"]) for row in segment_rows)
            fts_rowids_to_replace = {
                rowid_by_id[identifier] for identifier in live_ids
            } | stale_rowids
            for rowid_value in sorted(fts_rowids_to_replace):
                self.connection.execute(
                    """
                    DELETE FROM code_symbol_fts
                    WHERE rowid = ?
                    """,
                    (rowid_value,),
                )
            segment_rowids_to_replace = {
                rowid_by_id[identifier] for identifier in live_ids
            } | stale_segment_rowids
            for rowid_value in sorted(segment_rowids_to_replace):
                self.connection.execute(
                    """
                    DELETE FROM code_symbol_segment_fts
                    WHERE rowid = ?
                    """,
                    (rowid_value,),
                )
            for symbol in plan.ordered:
                identifier = plan.ids_by_key[symbol.local_key]
                if _fts_redacted(symbol):
                    fts_redacted += 1
                    continue
                self.connection.execute(
                    _FTS_INSERT_SQL,
                    (
                        rowid_by_id[identifier],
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
                self.connection.execute(
                    _SEGMENT_FTS_INSERT_SQL,
                    (
                        rowid_by_id[identifier],
                        identifier,
                        tenant_id,
                        project_id,
                        symbol_segment_text(symbol.name, symbol.qualified_name),
                    ),
                )
                fts_rows += 1
        return FileReplaceCounts(
            symbols=len(plan.ordered),
            edges=edge_count,
            unresolved=unresolved_count,
            fts_rows=fts_rows,
            fts_redacted=fts_redacted,
            duplicates_dropped=plan.duplicates_dropped,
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

    def list_symbols(self, tenant_id: str, project_id: str) -> tuple[StoredCodeSymbol, ...]:
        """List every stored symbol of one project in deterministic order."""
        rows = self.connection.execute(
            f"""
            SELECT {_SYMBOL_COLUMNS} FROM code_symbols
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY file_path, id
            """,
            (tenant_id, project_id),
        ).fetchall()
        return tuple(_symbol_from_row(row) for row in rows)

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

    def rebuild_symbol_fts(self, tenant_id: str, project_id: str) -> SymbolFtsRebuildCounts:
        """Rebuild one project's FTS rows from `code_symbols` atomically.

        Missing FTS storage is recreated in the same savepoint and repopulated
        only for the requested tenant/project; other projects' `code_symbols`
        rows are untouched and keep no implicit FTS rows (each project must
        call its own rebuild once the shared FTS table exists).
        """
        with self.savepoint():
            rows = self.connection.execute(
                """
                SELECT rowid, id, name, qualified_name, signature, docstring,
                       file_path
                FROM code_symbols
                WHERE tenant_id = ? AND project_id = ?
                ORDER BY rowid
                """,
                (tenant_id, project_id),
            ).fetchall()
            tables, _indexes = _fts_objects(self.connection)
            if "code_symbol_fts" not in tables or "code_symbol_fts_content" not in tables:
                fts_rows = _recreate_fts_storage(
                    self.connection,
                    tenant_id=tenant_id,
                    project_id=project_id,
                )
                logger.info(
                    "code_fts_storage_repaired",
                    tenant_id=tenant_id,
                    project_id=project_id,
                )
                fts_redacted = len(rows) - fts_rows
            else:
                self.connection.execute(
                    """
                    DELETE FROM code_symbol_fts
                    WHERE (tenant_id = ? AND project_id = ?)
                       OR rowid IN (
                           SELECT rowid FROM code_symbols
                           WHERE tenant_id = ? AND project_id = ?
                       )
                       OR symbol_id IN (
                           SELECT id FROM code_symbols
                           WHERE tenant_id = ? AND project_id = ?
                       )
                    """,
                    (tenant_id, project_id) * 3,
                )
                fts_rows = 0
                fts_redacted = 0
                for row in rows:
                    name = str(row["name"])
                    qualified_name = str(row["qualified_name"])
                    signature = None if row["signature"] is None else str(row["signature"])
                    docstring = None if row["docstring"] is None else str(row["docstring"])
                    if _fts_redacted_values(name, qualified_name, signature, docstring):
                        fts_redacted += 1
                        continue
                    self.connection.execute(
                        _FTS_INSERT_SQL,
                        (
                            int(row["rowid"]),
                            str(row["id"]),
                            tenant_id,
                            project_id,
                            name,
                            qualified_name,
                            signature,
                            docstring,
                            str(row["file_path"]),
                        ),
                    )
                    fts_rows += 1
                _ensure_fts_shadow_index(self.connection)
            _replace_project_segment_rows(
                self.connection,
                rows,
                tenant_id=tenant_id,
                project_id=project_id,
            )
        return SymbolFtsRebuildCounts(
            symbols=len(rows), fts_rows=fts_rows, fts_redacted=fts_redacted
        )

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
                code_symbols.id AS symbol_id,
                code_symbols.tenant_id AS tenant_id,
                code_symbols.project_id AS project_id,
                code_symbols.kind AS kind,
                code_symbols.name AS name,
                code_symbols.qualified_name AS qualified_name,
                code_symbols.signature AS signature,
                code_symbols.docstring AS docstring,
                code_symbols.file_path AS path,
                -bm25(code_symbol_fts) AS score
            FROM code_symbol_fts
            JOIN code_symbols
              ON code_symbols.rowid = code_symbol_fts.rowid
             AND code_symbols.id = code_symbol_fts.symbol_id
             AND code_symbols.tenant_id = code_symbol_fts.tenant_id
             AND code_symbols.project_id = code_symbol_fts.project_id
            WHERE code_symbol_fts MATCH ?
              AND code_symbol_fts.tenant_id = ?
              AND code_symbol_fts.project_id = ?
            ORDER BY bm25(code_symbol_fts), code_symbols.id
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
