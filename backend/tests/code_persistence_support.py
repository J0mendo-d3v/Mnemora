"""Shared builders for code intelligence persistence tests (S8, D4, D6)."""

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from mnemora.code_intel import (
    EdgeKind,
    ExtractedSymbol,
    ReferenceKind,
    ResolutionConfidence,
    ResolutionStrategy,
    ResolvedEdge,
    SourceSpan,
    SymbolKind,
    UnresolvedReason,
    UnresolvedReference,
    symbol_id,
)
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import apply_migrations

TENANT = "default"
PROJECT = "proj-1"

CODE_TABLES = (
    "code_projects",
    "code_files",
    "code_symbols",
    "code_edges",
    "code_unresolved_refs",
    "code_unresolved_candidates",
    "code_index_runs",
    "code_symbol_fts",
    "code_symbol_segment_fts",
)

NOW = "2026-02-03T00:00:00+00:00"


def open_database(path: Path) -> sqlite3.Connection:
    connection = connect(path, busy_timeout_ms=1000)
    apply_migrations(connection)
    return connection


def table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def index_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def span(
    start_line: int = 1,
    start_column: int = 1,
    end_line: int | None = None,
    end_column: int = 10,
) -> SourceSpan:
    return SourceSpan(
        start_line=start_line,
        start_column=start_column,
        end_line=start_line if end_line is None else end_line,
        end_column=end_column,
    )


def extracted_symbol(
    local_key: str,
    name: str,
    qualified_name: str,
    *,
    kind: SymbolKind = SymbolKind.FUNCTION,
    line: int = 1,
    signature: str | None = None,
    docstring: str | None = None,
    parent_key: str | None = None,
    exported: bool = False,
) -> ExtractedSymbol:
    return ExtractedSymbol(
        local_key=local_key,
        kind=kind,
        name=name,
        qualified_name=qualified_name,
        span=span(start_line=line),
        signature=signature,
        docstring=docstring,
        parent_key=parent_key,
        exported=exported,
    )


def resolved_edge(
    source_symbol_id: str,
    target_symbol_id: str,
    *,
    edge_kind: EdgeKind = EdgeKind.CALLS,
    confidence: ResolutionConfidence = ResolutionConfidence.RESOLVED_EXACT,
    strategy: ResolutionStrategy = ResolutionStrategy.IMPORT_RESOLUTION,
    evidence: str = "python:call_expression",
    reference_span: SourceSpan | None = None,
) -> ResolvedEdge:
    return ResolvedEdge(
        edge_kind=edge_kind,
        source_symbol_id=source_symbol_id,
        target_symbol_id=target_symbol_id,
        confidence=confidence,
        strategy=strategy,
        evidence=evidence,
        reference_span=reference_span or span(start_line=3, end_line=3, end_column=20),
    )


def unresolved_reference(
    source_symbol_id: str,
    target: str,
    *,
    confidence: ResolutionConfidence = ResolutionConfidence.UNRESOLVED,
    reason: UnresolvedReason = UnresolvedReason.EXTERNAL_DEPENDENCY,
    reference_kind: ReferenceKind = ReferenceKind.CALLS,
    strategy: ResolutionStrategy = ResolutionStrategy.NAME_ONLY,
    evidence: str = "python:call_expression",
    reference_span: SourceSpan | None = None,
    candidates: Sequence[str] = (),
) -> UnresolvedReference:
    return UnresolvedReference(
        reference_kind=reference_kind,
        source_symbol_id=source_symbol_id,
        target=target,
        confidence=confidence,
        reason=reason,
        strategy=strategy,
        evidence=evidence,
        reference_span=reference_span or span(start_line=4, end_line=4, end_column=20),
        candidates=tuple(candidates),
    )


def save_project(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    canonical_root: str = "/tmp/authorized-project",
    languages: Sequence[str] = ("python",),
    extra_ignores: Sequence[str] = (),
    created_at: str = NOW,
    updated_at: str = NOW,
) -> None:
    connection.execute(
        """
        INSERT INTO code_projects (
            tenant_id, project_id, canonical_root, languages, extra_ignores,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (tenant_id, project_id) DO UPDATE SET
            canonical_root = excluded.canonical_root,
            languages = excluded.languages,
            extra_ignores = excluded.extra_ignores,
            updated_at = excluded.updated_at
        """,
        (
            tenant_id,
            project_id,
            canonical_root,
            "[" + ", ".join(f'"{item}"' for item in languages) + "]",
            "[" + ", ".join(f'"{item}"' for item in extra_ignores) + "]",
            created_at,
            updated_at,
        ),
    )


def save_file(
    connection: sqlite3.Connection,
    relative_path: str,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    language: str = "python",
    size: int = 42,
    sha256: str = "a" * 64,
    status: str = "INDEXED",
    error: str | None = None,
    mtime_ns: int | None = 123,
    indexed_at: str = NOW,
    resolution_pending: bool = False,
) -> None:
    connection.execute(
        """
        INSERT INTO code_files (
            tenant_id, project_id, relative_path, language, size, sha256,
            status, error, mtime_ns, indexed_at, resolution_pending
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (tenant_id, project_id, relative_path) DO UPDATE SET
            language = excluded.language,
            size = excluded.size,
            sha256 = excluded.sha256,
            status = excluded.status,
            error = excluded.error,
            mtime_ns = excluded.mtime_ns,
            indexed_at = excluded.indexed_at,
            resolution_pending = excluded.resolution_pending
        """,
        (
            tenant_id,
            project_id,
            relative_path,
            language,
            size,
            sha256,
            status,
            error,
            mtime_ns,
            indexed_at,
            1 if resolution_pending else 0,
        ),
    )


def save_symbol(
    connection: sqlite3.Connection,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    relative_path: str = "app/main.py",
    kind: SymbolKind = SymbolKind.FUNCTION,
    name: str = "main",
    qualified_name: str = "app.main.main",
    signature: str | None = None,
    docstring: str | None = None,
    line: int = 1,
    parent_symbol_id: str | None = None,
    exported: bool = False,
) -> str:
    identifier = symbol_id(tenant_id, project_id, relative_path, kind, qualified_name)
    connection.execute(
        """
        INSERT INTO code_symbols (
            id, tenant_id, project_id, file_path, kind, name, qualified_name,
            signature, docstring, start_line, start_column, end_line, end_column,
            exported, parent_symbol_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 10, ?, ?)
        """,
        (
            identifier,
            tenant_id,
            project_id,
            relative_path,
            kind.value,
            name,
            qualified_name,
            signature,
            docstring,
            line,
            line,
            1 if exported else 0,
            parent_symbol_id,
        ),
    )
    return identifier


def save_edge(
    connection: sqlite3.Connection,
    source_symbol_id: str,
    target_symbol_id: str,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    edge_kind: str = "CALLS",
    confidence: str = "RESOLVED_EXACT",
    strategy: str = "import_resolution",
    evidence: str = "python:call_expression",
    line: int = 3,
) -> None:
    connection.execute(
        """
        INSERT INTO code_edges (
            tenant_id, project_id, source_symbol_id, target_symbol_id, edge_kind,
            confidence, evidence_source, ref_start_line, ref_start_column,
            ref_end_line, ref_end_column, strategy
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 20, ?)
        """,
        (
            tenant_id,
            project_id,
            source_symbol_id,
            target_symbol_id,
            edge_kind,
            confidence,
            evidence,
            line,
            line,
            strategy,
        ),
    )


def save_unresolved(
    connection: sqlite3.Connection,
    source_symbol_id: str,
    name: str,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    kind: str = "CALLS",
    confidence: str = "UNRESOLVED",
    reason: str = "external_dependency",
    candidates: str = "[]",
    strategy: str = "name_only",
    evidence: str = "python:call_expression",
    line: int = 4,
) -> None:
    connection.execute(
        """
        INSERT INTO code_unresolved_refs (
            tenant_id, project_id, source_symbol_id, kind, name, confidence,
            reason, candidates, evidence_source, strategy,
            ref_start_line, ref_start_column, ref_end_line, ref_end_column
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 20)
        """,
        (
            tenant_id,
            project_id,
            source_symbol_id,
            kind,
            name,
            confidence,
            reason,
            candidates,
            evidence,
            strategy,
            line,
            line,
        ),
    )


def save_fts_row(
    connection: sqlite3.Connection,
    symbol_id_value: str,
    *,
    tenant_id: str = TENANT,
    project_id: str = PROJECT,
    name: str = "main",
    qualified_name: str = "app.main.main",
    path: str = "app/main.py",
) -> None:
    symbol_row = connection.execute(
        "SELECT rowid FROM code_symbols WHERE id = ?", (symbol_id_value,)
    ).fetchone()
    if symbol_row is None:
        connection.execute(
            """
            INSERT INTO code_symbol_fts (
                symbol_id, tenant_id, project_id, name, qualified_name,
                signature, docstring, path
            ) VALUES (?, ?, ?, ?, ?, NULL, NULL, ?)
            """,
            (symbol_id_value, tenant_id, project_id, name, qualified_name, path),
        )
        return
    connection.execute(
        """
        INSERT INTO code_symbol_fts (
            rowid, symbol_id, tenant_id, project_id, name, qualified_name,
            signature, docstring, path
        ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?)
        """,
        (int(symbol_row[0]), symbol_id_value, tenant_id, project_id, name, qualified_name, path),
    )


class FailingConnection:
    """Connection proxy that raises before executing a matching SQL statement."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        should_fail: Callable[[str, Sequence[object] | Mapping[str, object]], bool],
    ) -> None:
        self._connection = connection
        self._should_fail = should_fail
        self.injected = 0

    def execute(
        self,
        sql: str,
        parameters: Sequence[object] | Mapping[str, object] = (),
    ) -> sqlite3.Cursor:
        if self._should_fail(sql, parameters):
            self.injected += 1
            raise sqlite3.OperationalError("injected failure")
        return self._connection.execute(sql, parameters)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)


def count_rows(connection: sqlite3.Connection, table: str) -> int:
    row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


def snapshot(
    connection: sqlite3.Connection, tables: Sequence[str] = CODE_TABLES
) -> dict[str, list[tuple[object, ...]]]:
    result: dict[str, list[tuple[object, ...]]] = {}
    for table in tables:
        rows = connection.execute(f"SELECT * FROM {table}").fetchall()
        result[table] = sorted(tuple(row) for row in rows)
    return result
