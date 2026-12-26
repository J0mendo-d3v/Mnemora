"""Shared wiring and spies for code indexer / freshness tests (S9, S14, D7, D8)."""

from __future__ import annotations

import hashlib
import os
import sqlite3
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from mnemora.code_intel.discovery import FileDiscovery
from mnemora.code_intel.filesystem import DirectoryEntry, LocalFileSystem
from mnemora.code_intel.freshness import FreshnessService
from mnemora.code_intel.index_ports import (
    CodeDiscovery,
    CodeUnitOfWork,
    ExtractorRegistry,
    ResolverRegistry,
)
from mnemora.code_intel.indexer import CodeIndexerService
from mnemora.code_intel.registration import ProjectRegistration, RegisteredProject
from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry
from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import apply_migrations

TENANT = "default"
DEFAULT_TIMEOUT = timedelta(minutes=30)

INDEX_TABLES = (
    "code_files",
    "code_symbols",
    "code_edges",
    "code_unresolved_refs",
    "code_unresolved_candidates",
    "code_symbol_fts",
    "code_symbol_segment_fts",
)


class FixedClock:
    """Deterministic UTC clock injected into indexing and freshness tests."""

    def __init__(self, start: datetime | None = None) -> None:
        self.current = start or datetime(2026, 3, 1, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current = self.current + timedelta(seconds=seconds)


class SpyFileSystem:
    """Delegating filesystem that records reads and can fail selected paths."""

    def __init__(self, delegate: LocalFileSystem | None = None) -> None:
        self._inner = delegate or LocalFileSystem()
        self.reads: list[str] = []
        self.absolute_reads: list[str] = []
        self.rooted_reads: list[tuple[str, str]] = []
        self.absolute_lists: list[str] = []
        self.rooted_lists: list[tuple[str, str]] = []
        self.fail_on_read_number: dict[str, int] = {}
        self.fail_errors: dict[str, BaseException] = {}
        self._read_counts: dict[str, int] = {}

    def canonicalize(self, path: str) -> str:
        return self._inner.canonicalize(path)

    def is_directory(self, path: str) -> bool:
        return self._inner.is_directory(path)

    def is_symlink(self, path: str) -> bool:
        return self._inner.is_symlink(path)

    def list_directory(self, path: str) -> tuple[DirectoryEntry, ...]:
        self.absolute_lists.append(path)
        return self._inner.list_directory(path)

    def _prepare_read(self, path: str) -> None:
        self.reads.append(path)
        count = self._read_counts.get(path, 0) + 1
        self._read_counts[path] = count
        if self.fail_on_read_number.get(path) == count:
            error = self.fail_errors.get(path)
            if error is not None:
                raise error
            raise FileNotFoundError(f"simulated vanished file: {path}")

    def read_chunks(self, path: str) -> Iterator[bytes]:
        self.absolute_reads.append(path)
        self._prepare_read(path)
        return self._inner.read_chunks(path)

    def list_directory_in_root(
        self, canonical_root: str, relative_path: str
    ) -> Sequence[DirectoryEntry]:
        self.rooted_lists.append((canonical_root, relative_path))
        return self._inner.list_directory_in_root(canonical_root, relative_path)

    def read_chunks_in_root(self, canonical_root: str, relative_path: str) -> Iterator[bytes]:
        self.rooted_reads.append((canonical_root, relative_path))
        rooted_path = os.path.join(canonical_root, *relative_path.split("/"))
        self._prepare_read(rooted_path)
        return self._inner.read_chunks_in_root(canonical_root, relative_path)


def open_database(path: Path) -> sqlite3.Connection:
    connection = connect(path, busy_timeout_ms=1000)
    apply_migrations(connection)
    return connection


def register_project(
    root: Path,
    *,
    project_id: str,
    tenant_id: str = TENANT,
    languages: tuple[Any, ...] = (),
    extra_ignores: tuple[str, ...] = (),
    file_system: LocalFileSystem | None = None,
) -> RegisteredProject:
    registry = ProjectRegistration(file_system or LocalFileSystem())
    return registry.register(
        tenant_id=tenant_id,
        project_id=project_id,
        root=str(root),
        languages=languages,
        extra_ignores=extra_ignores,
    )


def build_services(
    connection: sqlite3.Connection,
    *,
    file_system: SpyFileSystem | LocalFileSystem | None = None,
    clock: FixedClock | None = None,
    stale_run_timeout: timedelta = DEFAULT_TIMEOUT,
    discovery: CodeDiscovery | None = None,
    unit_of_work: CodeUnitOfWork | None = None,
    extractors: ExtractorRegistry | None = None,
    resolvers: ResolverRegistry | None = None,
    freshness_cache_ms: int = 0,
) -> tuple[CodeIndexerService, FreshnessService]:
    fs = file_system or LocalFileSystem()
    registry = DefaultCodeLanguageRegistry()
    uow = unit_of_work or SqliteCodeUnitOfWork(connection)
    resolved_clock = clock or FixedClock()
    indexer = CodeIndexerService(
        discovery=discovery or FileDiscovery(fs),
        extractors=extractors or registry,
        resolvers=resolvers or registry,
        unit_of_work=uow,
        file_system=fs,
        clock=resolved_clock,
        stale_run_timeout=stale_run_timeout,
    )
    freshness = FreshnessService(
        file_system=fs,
        repository=uow,
        cache_ms=freshness_cache_ms,
        clock=resolved_clock,
    )
    return indexer, freshness


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def table_snapshot(
    connection: sqlite3.Connection, tables: tuple[str, ...] = INDEX_TABLES
) -> dict[str, list[tuple[object, ...]]]:
    return {
        table: sorted(tuple(row) for row in connection.execute(f"SELECT * FROM {table}").fetchall())
        for table in tables
    }


def count_rows(connection: sqlite3.Connection, table: str) -> int:
    row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


def foreign_key_check(connection: sqlite3.Connection) -> list[tuple[object, ...]]:
    return [tuple(row) for row in connection.execute("PRAGMA foreign_key_check").fetchall()]


def symbol_id_to_name(connection: sqlite3.Connection) -> dict[str, str]:
    return {
        str(row["id"]): str(row["qualified_name"])
        for row in connection.execute("SELECT id, qualified_name FROM code_symbols").fetchall()
    }


def indexed_symbol_rows(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    names = symbol_id_to_name(connection)
    rows = connection.execute(
        """
        SELECT kind, qualified_name, name, file_path, start_line, parent_symbol_id
        FROM code_symbols
        ORDER BY file_path, qualified_name, kind
        """
    ).fetchall()
    return [
        {
            "kind": str(row["kind"]),
            "qualified_name": str(row["qualified_name"]),
            "name": str(row["name"]),
            "file": str(row["file_path"]),
            "start_line": int(row["start_line"]),
            "parent": (
                None if row["parent_symbol_id"] is None else names.get(str(row["parent_symbol_id"]))
            ),
        }
        for row in rows
    ]


def indexed_edge_rows(connection: sqlite3.Connection) -> list[dict[str, str]]:
    names = symbol_id_to_name(connection)
    rows = connection.execute(
        """
        SELECT edge_kind, source_symbol_id, target_symbol_id, confidence
        FROM code_edges
        ORDER BY edge_kind, source_symbol_id, target_symbol_id, confidence
        """
    ).fetchall()
    return [
        {
            "kind": str(row["edge_kind"]),
            "source": names[str(row["source_symbol_id"])],
            "target": names[str(row["target_symbol_id"])],
            "confidence": str(row["confidence"]),
        }
        for row in rows
    ]


def indexed_unresolved_rows(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    names = symbol_id_to_name(connection)
    rows = connection.execute(
        """
        SELECT kind, source_symbol_id, name, confidence, reason, candidates
        FROM code_unresolved_refs
        ORDER BY kind, source_symbol_id, name, confidence, reason
        """
    ).fetchall()
    import json

    result: list[dict[str, Any]] = []
    for row in rows:
        raw = json.loads(str(row["candidates"]))
        result.append(
            {
                "kind": str(row["kind"]),
                "source": names[str(row["source_symbol_id"])],
                "name": str(row["name"]),
                "confidence": str(row["confidence"]),
                "reason": str(row["reason"]),
                "candidates": sorted(
                    names.get(str(candidate), str(candidate)) for candidate in raw
                ),
            }
        )
    return result
