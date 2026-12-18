"""Builds the resolver `ProjectIndex` from the SQLite code repositories (D7, D9)."""

from __future__ import annotations

import sqlite3
from typing import ClassVar

from mnemora.code_intel.kinds import Language
from mnemora.code_intel.resolution import IndexedFile, IndexedSymbol, ProjectIndex
from mnemora.infra.sqlite.code_files import SqliteCodeFileRepository
from mnemora.infra.sqlite.code_symbols import SqliteCodeSymbolRepository
from mnemora.infra.sqlite.repository import Repository


def build_project_index(
    connection: sqlite3.Connection, tenant_id: str, project_id: str
) -> ProjectIndex:
    """Read files and symbols of one project into a resolver `ProjectIndex`."""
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


class SqliteCodeProjectIndexBuilder(Repository):
    """Repository adapter exposing `build` over one SQLite connection."""

    tables: ClassVar[tuple[str, ...]] = ("code_files", "code_symbols")

    def build(self, tenant_id: str, project_id: str) -> ProjectIndex:
        return build_project_index(self.connection, tenant_id, project_id)
