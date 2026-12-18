"""SQLite repository for index run logs (`code_index_runs`, S9, D7)."""

import sqlite3
from dataclasses import dataclass
from typing import ClassVar

from mnemora.infra.sqlite.repository import Repository


@dataclass(frozen=True, slots=True)
class CodeIndexRunCounts:
    """Counters recorded for one index or sync run."""

    files_seen: int = 0
    files_created: int = 0
    files_modified: int = 0
    files_unchanged: int = 0
    files_deleted: int = 0
    files_moved: int = 0
    files_skipped: int = 0
    files_errored: int = 0
    symbols_indexed: int = 0
    edges_indexed: int = 0
    unresolved_indexed: int = 0
    duplicates_dropped: int = 0
    unsupported_constructs: int = 0


@dataclass(frozen=True, slots=True)
class StoredCodeIndexRun:
    """A persisted index/sync run row."""

    id: str
    tenant_id: str
    project_id: str
    kind: str
    status: str
    started_at: str
    finished_at: str | None
    counts: CodeIndexRunCounts
    error_summary: str | None
    duration_ms: int = 0


def _run_from_row(row: sqlite3.Row) -> StoredCodeIndexRun:
    return StoredCodeIndexRun(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        kind=str(row["kind"]),
        status=str(row["status"]),
        started_at=str(row["started_at"]),
        finished_at=None if row["finished_at"] is None else str(row["finished_at"]),
        counts=CodeIndexRunCounts(
            files_seen=int(row["files_seen"]),
            files_created=int(row["files_created"]),
            files_modified=int(row["files_modified"]),
            files_unchanged=int(row["files_unchanged"]),
            files_deleted=int(row["files_deleted"]),
            files_moved=int(row["files_moved"]),
            files_skipped=int(row["files_skipped"]),
            files_errored=int(row["files_errored"]),
            symbols_indexed=int(row["symbols_indexed"]),
            edges_indexed=int(row["edges_indexed"]),
            unresolved_indexed=int(row["unresolved_indexed"]),
            duplicates_dropped=int(row["duplicates_dropped"]),
            unsupported_constructs=int(row["unsupported_constructs"]),
        ),
        error_summary=(None if row["error_summary"] is None else str(row["error_summary"])),
        duration_ms=int(row["duration_ms"]),
    )


_RUN_COLUMNS = (
    "id, tenant_id, project_id, kind, status, started_at, finished_at, "
    "files_seen, files_created, files_modified, files_unchanged, files_deleted, "
    "files_moved, files_skipped, files_errored, symbols_indexed, edges_indexed, "
    "unresolved_indexed, duplicates_dropped, unsupported_constructs, duration_ms, "
    "error_summary"
)


class SqliteCodeIndexRunRepository(Repository):
    """Starts, finishes and lists `code_index_runs` rows."""

    tables: ClassVar[tuple[str, ...]] = ("code_index_runs",)

    def start_run(
        self,
        *,
        run_id: str,
        tenant_id: str,
        project_id: str,
        kind: str,
        started_at: str,
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO code_index_runs (
                id, tenant_id, project_id, kind, status, started_at
            ) VALUES (?, ?, ?, ?, 'RUNNING', ?)
            """,
            (run_id, tenant_id, project_id, kind, started_at),
        )

    def finish_run(
        self,
        run_id: str,
        *,
        tenant_id: str,
        project_id: str,
        status: str,
        finished_at: str,
        counts: CodeIndexRunCounts | None = None,
        error_summary: str | None = None,
        duration_ms: int = 0,
    ) -> None:
        effective = counts if counts is not None else CodeIndexRunCounts()
        self.connection.execute(
            """
            UPDATE code_index_runs SET
                status = ?,
                finished_at = ?,
                files_seen = ?,
                files_created = ?,
                files_modified = ?,
                files_unchanged = ?,
                files_deleted = ?,
                files_moved = ?,
                files_skipped = ?,
                files_errored = ?,
                symbols_indexed = ?,
                edges_indexed = ?,
                unresolved_indexed = ?,
                duplicates_dropped = ?,
                unsupported_constructs = ?,
                duration_ms = ?,
                error_summary = ?
            WHERE id = ? AND tenant_id = ? AND project_id = ?
            """,
            (
                status,
                finished_at,
                effective.files_seen,
                effective.files_created,
                effective.files_modified,
                effective.files_unchanged,
                effective.files_deleted,
                effective.files_moved,
                effective.files_skipped,
                effective.files_errored,
                effective.symbols_indexed,
                effective.edges_indexed,
                effective.unresolved_indexed,
                effective.duplicates_dropped,
                effective.unsupported_constructs,
                duration_ms,
                error_summary,
                run_id,
                tenant_id,
                project_id,
            ),
        )

    def list_running(self, tenant_id: str, project_id: str) -> tuple[StoredCodeIndexRun, ...]:
        """List RUNNING runs of one project ordered by start time and id."""
        rows = self.connection.execute(
            f"""
            SELECT {_RUN_COLUMNS} FROM code_index_runs
            WHERE tenant_id = ? AND project_id = ? AND status = 'RUNNING'
            ORDER BY started_at, id
            """,
            (tenant_id, project_id),
        ).fetchall()
        return tuple(_run_from_row(row) for row in rows)

    def get_run(self, run_id: str, *, tenant_id: str, project_id: str) -> StoredCodeIndexRun | None:
        row = self.connection.execute(
            f"""
            SELECT {_RUN_COLUMNS} FROM code_index_runs
            WHERE id = ? AND tenant_id = ? AND project_id = ?
            """,
            (run_id, tenant_id, project_id),
        ).fetchone()
        return None if row is None else _run_from_row(row)

    def list_runs(
        self, tenant_id: str, project_id: str, *, limit: int = 20
    ) -> tuple[StoredCodeIndexRun, ...]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        rows = self.connection.execute(
            f"""
            SELECT {_RUN_COLUMNS} FROM code_index_runs
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY started_at DESC, id DESC
            LIMIT ?
            """,
            (tenant_id, project_id, limit),
        ).fetchall()
        return tuple(_run_from_row(row) for row in rows)
