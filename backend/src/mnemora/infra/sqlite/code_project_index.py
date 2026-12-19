"""Builds the resolver `ProjectIndex` from the SQLite code repositories (D7, D9)."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import ClassVar

from mnemora.code_intel.kinds import Language, SymbolKind
from mnemora.code_intel.resolution import IndexedFile, IndexedSymbol, ProjectIndex
from mnemora.infra.sqlite.code_files import SqliteCodeFileRepository
from mnemora.infra.sqlite.code_symbols import SqliteCodeSymbolRepository
from mnemora.infra.sqlite.repository import Repository

_CHUNK = 400


def build_project_index(
    connection: sqlite3.Connection,
    tenant_id: str,
    project_id: str,
    *,
    paths: Sequence[str] | None = None,
    symbol_ids: Sequence[str] = (),
    include_known_paths: bool = True,
) -> ProjectIndex:
    """Read files and symbols of one project into a resolver `ProjectIndex`.

    With `paths` supplied only those files (plus any `symbol_ids` and their
    files) contribute symbols; `include_known_paths` still exposes every known
    file path to resolvers for path/module classification, which keeps scoped
    sync resolution identical to a full project index.
    """
    if paths is None and not symbol_ids:
        file_repository = SqliteCodeFileRepository(connection)
        symbol_repository = SqliteCodeSymbolRepository(connection)
        fingerprints = file_repository.list_fingerprints(tenant_id, project_id)
        files = tuple(
            IndexedFile(
                relative_path=fingerprint.relative_path,
                language=Language(fingerprint.language),
            )
            for fingerprint in fingerprints
            if not fingerprint.status.startswith("SKIPPED_")
        )
        known_paths = {item.relative_path for item in files}
        symbols = tuple(
            IndexedSymbol(
                symbol_id=symbol.id,
                relative_path=symbol.file_path,
                kind=symbol.kind,
                name=symbol.name,
                qualified_name=symbol.qualified_name,
                parent_symbol_id=symbol.parent_symbol_id,
                exported=symbol.exported,
            )
            for symbol in symbol_repository.list_symbols(tenant_id, project_id)
            if symbol.file_path in known_paths
        )
        return ProjectIndex(
            tenant_id=tenant_id,
            project_id=project_id,
            files=files,
            symbols=symbols,
        )

    selected = set(paths or ())
    extra_symbols: dict[str, IndexedSymbol] = {}
    unique_symbol_ids = sorted({item for item in symbol_ids if item})
    for offset in range(0, len(unique_symbol_ids), _CHUNK):
        chunk = unique_symbol_ids[offset : offset + _CHUNK]
        placeholders = ", ".join("?" for _ in chunk)
        rows = connection.execute(
            f"""
            SELECT id, file_path, kind, name, qualified_name, parent_symbol_id,
                   exported
            FROM code_symbols
            WHERE tenant_id = ? AND project_id = ?
              AND id IN ({placeholders})
            """,
            (tenant_id, project_id, *chunk),
        ).fetchall()
        for row in rows:
            selected.add(str(row["file_path"]))
            extra_symbols[str(row["id"])] = IndexedSymbol(
                symbol_id=str(row["id"]),
                relative_path=str(row["file_path"]),
                kind=SymbolKind(str(row["kind"])),
                name=str(row["name"]),
                qualified_name=str(row["qualified_name"]),
                parent_symbol_id=(
                    None if row["parent_symbol_id"] is None else str(row["parent_symbol_id"])
                ),
                exported=bool(int(row["exported"])),
            )

    all_files: list[IndexedFile] = []
    if include_known_paths:
        known_rows = connection.execute(
            """
            SELECT relative_path, language FROM code_files
            WHERE tenant_id = ? AND project_id = ?
              AND status NOT LIKE 'SKIPPED_%'
            ORDER BY relative_path
            """,
            (tenant_id, project_id),
        ).fetchall()
        all_files = [
            IndexedFile(
                relative_path=str(row["relative_path"]),
                language=Language(str(row["language"])),
            )
            for row in known_rows
        ]
        known_paths = {item.relative_path for item in all_files}
    else:
        known_paths = set()
        selected_sorted = sorted(selected)
        for offset in range(0, len(selected_sorted), _CHUNK):
            chunk = selected_sorted[offset : offset + _CHUNK]
            placeholders = ", ".join("?" for _ in chunk)
            rows = connection.execute(
                f"""
                SELECT relative_path, language FROM code_files
                WHERE tenant_id = ? AND project_id = ?
                  AND status NOT LIKE 'SKIPPED_%'
                  AND relative_path IN ({placeholders})
                ORDER BY relative_path
                """,
                (tenant_id, project_id, *chunk),
            ).fetchall()
            for row in rows:
                all_files.append(
                    IndexedFile(
                        relative_path=str(row["relative_path"]),
                        language=Language(str(row["language"])),
                    )
                )
        known_paths = {item.relative_path for item in all_files}

    selected &= known_paths
    selected_sorted = sorted(selected)
    symbol_by_id: dict[str, IndexedSymbol] = {}
    for offset in range(0, len(selected_sorted), _CHUNK):
        chunk = selected_sorted[offset : offset + _CHUNK]
        placeholders = ", ".join("?" for _ in chunk)
        rows = connection.execute(
            f"""
            SELECT id, file_path, kind, name, qualified_name, parent_symbol_id,
                   exported
            FROM code_symbols
            WHERE tenant_id = ? AND project_id = ?
              AND file_path IN ({placeholders})
            ORDER BY id
            """,
            (tenant_id, project_id, *chunk),
        ).fetchall()
        for row in rows:
            identifier = str(row["id"])
            symbol_by_id[identifier] = IndexedSymbol(
                symbol_id=identifier,
                relative_path=str(row["file_path"]),
                kind=SymbolKind(str(row["kind"])),
                name=str(row["name"]),
                qualified_name=str(row["qualified_name"]),
                parent_symbol_id=(
                    None if row["parent_symbol_id"] is None else str(row["parent_symbol_id"])
                ),
                exported=bool(int(row["exported"])),
            )
    for identifier, symbol in extra_symbols.items():
        if symbol.relative_path in known_paths:
            symbol_by_id.setdefault(identifier, symbol)
    return ProjectIndex(
        tenant_id=tenant_id,
        project_id=project_id,
        files=tuple(all_files),
        symbols=tuple(symbol_by_id[identifier] for identifier in sorted(symbol_by_id)),
    )


class SqliteCodeProjectIndexBuilder(Repository):
    """Repository adapter exposing `build` over one SQLite connection."""

    tables: ClassVar[tuple[str, ...]] = ("code_files", "code_symbols")

    def build(self, tenant_id: str, project_id: str) -> ProjectIndex:
        return build_project_index(self.connection, tenant_id, project_id)

    def build_scoped(
        self,
        tenant_id: str,
        project_id: str,
        *,
        paths: Sequence[str],
        symbol_ids: Sequence[str] = (),
        include_known_paths: bool = True,
    ) -> ProjectIndex:
        return build_project_index(
            self.connection,
            tenant_id,
            project_id,
            paths=paths,
            symbol_ids=symbol_ids,
            include_known_paths=include_known_paths,
        )
