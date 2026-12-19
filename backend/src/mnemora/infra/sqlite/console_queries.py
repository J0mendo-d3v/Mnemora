"""Narrow read-only SQLite queries for the console API (Phase 6, D1)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import ClassVar

from mnemora.code_intel.kinds import Language
from mnemora.console.limits import MAX_CONSOLE_SUMMARY_CHARS
from mnemora.embeddings.manifest import (
    DEFAULT_MANIFEST_PATH,
    DEFAULT_MODEL_ROOT,
    load_manifest,
    manifest_model_dir,
    verify_manifest_files_cached,
)
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.migrations import read_migration_state
from mnemora.infra.sqlite.repository import Repository
from mnemora.infra.sqlite.sqlite_vector import load_vector_extension, vector_version
from mnemora.memory.enums import Confidence, MemoryState, MemoryType


@dataclass(frozen=True, slots=True)
class OverviewCounts:
    """Tenant-scoped aggregate counters for the console overview."""

    by_state: dict[MemoryState, int]
    by_type: dict[MemoryType, int]
    total: int
    capture_sessions: int
    pending_verdicts: int


@dataclass(frozen=True, slots=True)
class ProjectSummaryRow:
    """One known project id with its per-project console counters."""

    project_id: str
    memories: int
    code_files: int
    code_symbols: int
    capture_sessions: int
    pending_verdicts: int


@dataclass(frozen=True, slots=True)
class LanguageFileCount:
    """Number of indexed files stored for one language."""

    language: Language
    files: int


@dataclass(frozen=True, slots=True)
class ProjectIndexData:
    """Stored code-index counters and last indexed timestamp for one project."""

    files: int
    symbols: int
    edges: int
    languages: tuple[LanguageFileCount, ...]
    last_indexed_at: str | None


@dataclass(frozen=True, slots=True)
class MemorySummaryRow:
    """Bounded read-only projection of one memory item."""

    id: str
    project_id: str
    memory_type: MemoryType
    state: MemoryState
    summary: str
    confidence: Confidence
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class ConsoleDiagnosticsData:
    """Safe diagnostics summary with no paths, errors or side effects."""

    sqlite_version: str
    journal_mode: str
    foreign_keys: bool
    integrity_ok: bool
    migrations_applied: int
    fts5_available: bool
    vector_extension_available: bool
    embedding_manifest_verified: bool


def _manifest_verified() -> bool:
    try:
        manifest = load_manifest(DEFAULT_MANIFEST_PATH)
    except (OSError, ValueError):
        return False
    directory = manifest_model_dir(manifest, DEFAULT_MODEL_ROOT)
    if not directory.is_dir():
        return False
    return not verify_manifest_files_cached(manifest, directory)


def _vector_extension_available() -> bool:
    connection = sqlite3.connect(":memory:")
    try:
        load_vector_extension(connection)
        vector_version(connection)
    except (sqlite3.Error, OSError, ModuleNotFoundError):
        return False
    finally:
        connection.close()
    return True


class SqliteConsoleQueries(Repository):
    """Parameterized, tenant-filtered read queries over existing tables."""

    tables: ClassVar[tuple[str, ...]] = (
        "memory_items",
        "memory_versions",
        "code_projects",
        "code_files",
        "code_symbols",
        "code_edges",
        "code_index_runs",
        "capture_sessions",
        "advisor_verdicts",
    )

    def diagnostics(self) -> ConsoleDiagnosticsData:
        """Probe safe SQLite settings without mutating the application database."""
        with translate_storage_errors():
            journal_row = self._connection.execute("PRAGMA journal_mode").fetchone()
            foreign_keys_row = self._connection.execute("PRAGMA foreign_keys").fetchone()
            integrity_rows = self._connection.execute("PRAGMA integrity_check").fetchall()
            compile_rows = self._connection.execute("PRAGMA compile_options").fetchall()
            migrations = read_migration_state(self._connection)
        integrity_check = "\n".join(str(row[0]) for row in integrity_rows)
        fts5_available = any(str(row[0]) == "ENABLE_FTS5" for row in compile_rows)
        return ConsoleDiagnosticsData(
            sqlite_version=sqlite3.sqlite_version,
            journal_mode="" if journal_row is None else str(journal_row[0]).lower(),
            foreign_keys=bool(foreign_keys_row is not None and foreign_keys_row[0]),
            integrity_ok=integrity_check == "ok",
            migrations_applied=migrations.applied_count,
            fts5_available=fts5_available,
            vector_extension_available=_vector_extension_available(),
            embedding_manifest_verified=_manifest_verified(),
        )

    def overview_counts(self, tenant_id: str) -> OverviewCounts:
        """Return tenant-scoped memory, capture and pending verdict counters."""
        with translate_storage_errors():
            state_rows = self._connection.execute(
                """
                SELECT state, COUNT(*) AS total
                FROM memory_items
                WHERE tenant_id = ?
                GROUP BY state
                """,
                (tenant_id,),
            ).fetchall()
            type_rows = self._connection.execute(
                """
                SELECT memory_type, COUNT(*) AS total
                FROM memory_items
                WHERE tenant_id = ?
                GROUP BY memory_type
                """,
                (tenant_id,),
            ).fetchall()
            capture_row = self._connection.execute(
                "SELECT COUNT(*) AS total FROM capture_sessions WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()
            verdict_row = self._connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM advisor_verdicts
                WHERE tenant_id = ? AND status = 'PROPOSED'
                """,
                (tenant_id,),
            ).fetchone()
        by_state: dict[MemoryState, int] = {state: 0 for state in MemoryState}
        for row in state_rows:
            by_state[MemoryState(str(row["state"]))] = int(row["total"])
        by_type: dict[MemoryType, int] = {memory_type: 0 for memory_type in MemoryType}
        for row in type_rows:
            by_type[MemoryType(str(row["memory_type"]))] = int(row["total"])
        return OverviewCounts(
            by_state=by_state,
            by_type=by_type,
            total=sum(by_state.values()),
            capture_sessions=0 if capture_row is None else int(capture_row["total"]),
            pending_verdicts=0 if verdict_row is None else int(verdict_row["total"]),
        )

    def list_projects(
        self, tenant_id: str, *, limit: int, offset: int
    ) -> tuple[ProjectSummaryRow, ...]:
        """List known projects from memory, code and capture with counts."""
        sql = """
            WITH project_ids(project_id) AS (
                SELECT DISTINCT project_id FROM memory_items WHERE tenant_id = ?
                UNION
                SELECT project_id FROM code_projects WHERE tenant_id = ?
                UNION
                SELECT DISTINCT project_id FROM capture_sessions WHERE tenant_id = ?
            ),
            memory_counts AS (
                SELECT project_id, COUNT(*) AS total
                FROM memory_items
                WHERE tenant_id = ?
                GROUP BY project_id
            ),
            file_counts AS (
                SELECT project_id, COUNT(*) AS total
                FROM code_files
                WHERE tenant_id = ?
                GROUP BY project_id
            ),
            symbol_counts AS (
                SELECT project_id, COUNT(*) AS total
                FROM code_symbols
                WHERE tenant_id = ?
                GROUP BY project_id
            ),
            capture_counts AS (
                SELECT project_id, COUNT(*) AS total
                FROM capture_sessions
                WHERE tenant_id = ?
                GROUP BY project_id
            ),
            verdict_counts AS (
                SELECT project_id, COUNT(*) AS total
                FROM advisor_verdicts
                WHERE tenant_id = ? AND status = 'PROPOSED'
                GROUP BY project_id
            )
            SELECT p.project_id,
                   COALESCE(m.total, 0) AS memories,
                   COALESCE(f.total, 0) AS code_files,
                   COALESCE(s.total, 0) AS code_symbols,
                   COALESCE(c.total, 0) AS capture_sessions,
                   COALESCE(v.total, 0) AS pending_verdicts
            FROM project_ids p
            LEFT JOIN memory_counts m ON m.project_id = p.project_id
            LEFT JOIN file_counts f ON f.project_id = p.project_id
            LEFT JOIN symbol_counts s ON s.project_id = p.project_id
            LEFT JOIN capture_counts c ON c.project_id = p.project_id
            LEFT JOIN verdict_counts v ON v.project_id = p.project_id
            ORDER BY p.project_id ASC
            LIMIT ? OFFSET ?
        """
        params: tuple[object, ...] = (
            tenant_id,
            tenant_id,
            tenant_id,
            tenant_id,
            tenant_id,
            tenant_id,
            tenant_id,
            tenant_id,
            limit,
            offset,
        )
        with translate_storage_errors():
            rows = self._connection.execute(sql, params).fetchall()
        return tuple(
            ProjectSummaryRow(
                project_id=str(row["project_id"]),
                memories=int(row["memories"]),
                code_files=int(row["code_files"]),
                code_symbols=int(row["code_symbols"]),
                capture_sessions=int(row["capture_sessions"]),
                pending_verdicts=int(row["pending_verdicts"]),
            )
            for row in rows
        )

    def project_exists(self, tenant_id: str, project_id: str) -> bool:
        """Return whether a project id is known in memory, code or capture."""
        sql = """
            SELECT 1 FROM memory_items
            WHERE tenant_id = ? AND project_id = ?
            UNION ALL
            SELECT 1 FROM code_projects
            WHERE tenant_id = ? AND project_id = ?
            UNION ALL
            SELECT 1 FROM capture_sessions
            WHERE tenant_id = ? AND project_id = ?
            LIMIT 1
        """
        with translate_storage_errors():
            row = self._connection.execute(
                sql,
                (
                    tenant_id,
                    project_id,
                    tenant_id,
                    project_id,
                    tenant_id,
                    project_id,
                ),
            ).fetchone()
        return row is not None

    def project_index(self, tenant_id: str, project_id: str) -> ProjectIndexData:
        """Return stored code index counts, languages and last indexed time."""
        with translate_storage_errors():
            files_row = self._connection.execute(
                "SELECT COUNT(*) AS total FROM code_files WHERE tenant_id = ? AND project_id = ?",
                (tenant_id, project_id),
            ).fetchone()
            symbols_row = self._connection.execute(
                "SELECT COUNT(*) AS total FROM code_symbols WHERE tenant_id = ? AND project_id = ?",
                (tenant_id, project_id),
            ).fetchone()
            edges_row = self._connection.execute(
                "SELECT COUNT(*) AS total FROM code_edges WHERE tenant_id = ? AND project_id = ?",
                (tenant_id, project_id),
            ).fetchone()
            language_rows = self._connection.execute(
                """
                SELECT language, COUNT(*) AS total
                FROM code_files
                WHERE tenant_id = ? AND project_id = ?
                GROUP BY language
                ORDER BY language ASC
                """,
                (tenant_id, project_id),
            ).fetchall()
            run_row = self._connection.execute(
                """
                SELECT started_at, finished_at
                FROM code_index_runs
                WHERE tenant_id = ? AND project_id = ?
                ORDER BY started_at DESC, id DESC
                LIMIT 1
                """,
                (tenant_id, project_id),
            ).fetchone()
            last_indexed_at: str | None = None
            if run_row is not None:
                raw_time = run_row["finished_at"] or run_row["started_at"]
                last_indexed_at = str(raw_time)
            else:
                fallback = self._connection.execute(
                    """
                    SELECT MAX(indexed_at) AS last_indexed_at
                    FROM code_files
                    WHERE tenant_id = ? AND project_id = ?
                    """,
                    (tenant_id, project_id),
                ).fetchone()
                if fallback is not None and fallback["last_indexed_at"] is not None:
                    last_indexed_at = str(fallback["last_indexed_at"])
        return ProjectIndexData(
            files=0 if files_row is None else int(files_row["total"]),
            symbols=0 if symbols_row is None else int(symbols_row["total"]),
            edges=0 if edges_row is None else int(edges_row["total"]),
            languages=tuple(
                LanguageFileCount(
                    language=Language(str(row["language"])),
                    files=int(row["total"]),
                )
                for row in language_rows
            ),
            last_indexed_at=last_indexed_at,
        )

    def list_memories(
        self,
        tenant_id: str,
        *,
        project_id: str | None,
        state: MemoryState | None,
        memory_type: MemoryType | None,
        limit: int,
        offset: int,
    ) -> tuple[MemorySummaryRow, ...]:
        """List bounded memory summaries with optional project/state/type filters."""
        clauses = ["m.tenant_id = ?"]
        params: list[object] = [MAX_CONSOLE_SUMMARY_CHARS, tenant_id]
        if project_id is not None:
            clauses.append("m.project_id = ?")
            params.append(project_id)
        if state is not None:
            clauses.append("m.state = ?")
            params.append(state.value)
        if memory_type is not None:
            clauses.append("m.memory_type = ?")
            params.append(memory_type.value)
        params.extend((limit, offset))
        sql = f"""
            SELECT m.id, m.project_id, m.memory_type, m.state, m.confidence,
                   m.created_at, m.updated_at,
                   COALESCE(substr(v.content, 1, ?), '') AS summary
            FROM memory_items m
            LEFT JOIN memory_versions v
              ON v.id = m.current_version_id
             AND v.tenant_id = m.tenant_id
             AND v.project_id = m.project_id
             AND v.memory_id = m.id
            WHERE {" AND ".join(clauses)}
            ORDER BY m.updated_at DESC, m.id DESC
            LIMIT ? OFFSET ?
        """
        with translate_storage_errors():
            rows = self._connection.execute(sql, params).fetchall()
        return tuple(
            MemorySummaryRow(
                id=str(row["id"]),
                project_id=str(row["project_id"]),
                memory_type=MemoryType(str(row["memory_type"])),
                state=MemoryState(str(row["state"])),
                summary=str(row["summary"])[:MAX_CONSOLE_SUMMARY_CHARS],
                confidence=Confidence(str(row["confidence"])),
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
            )
            for row in rows
        )
