"""SQLite unit of work and repository adapters for the code context (S8, S9, D1)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from typing import ClassVar

from mnemora.code_intel.extraction import ExtractedSymbol
from mnemora.code_intel.index_ports import (
    CodeRepositories,
    ReplaceCounts,
    RetryableUnresolvedReference,
    RunCounts,
    StoredFile,
    StoredRun,
)
from mnemora.code_intel.kinds import (
    Language,
    ReferenceKind,
    ResolutionConfidence,
    UnresolvedReason,
)
from mnemora.code_intel.registration import RegisteredProject
from mnemora.code_intel.resolution import (
    ProjectIndex,
    ResolvedEdge,
    UnresolvedReference,
)
from mnemora.infra.sqlite.code_files import (
    CodeFileRecord,
    SqliteCodeFileRepository,
)
from mnemora.infra.sqlite.code_project_index import SqliteCodeProjectIndexBuilder
from mnemora.infra.sqlite.code_projects import (
    CodeProjectRecord,
    SqliteCodeProjectRepository,
)
from mnemora.infra.sqlite.code_runs import (
    CodeIndexRunCounts,
    SqliteCodeIndexRunRepository,
    StoredCodeIndexRun,
)
from mnemora.infra.sqlite.code_symbols import (
    SqliteCodeSymbolRepository,
)
from mnemora.infra.sqlite.connection import transaction
from mnemora.infra.sqlite.error_translation import translate_storage_errors


def _stored_file_from_record(record: CodeFileRecord) -> StoredFile:
    return StoredFile(
        relative_path=record.relative_path,
        language=record.language,
        size=record.size,
        sha256=record.sha256,
        status=record.status,
        indexed_at=record.indexed_at,
        error=record.error,
        mtime_ns=record.mtime_ns,
        resolution_pending=record.resolution_pending,
        extractor_version=record.extractor_version,
    )


def _record_from_stored_file(tenant_id: str, project_id: str, record: StoredFile) -> CodeFileRecord:
    return CodeFileRecord(
        tenant_id=tenant_id,
        project_id=project_id,
        relative_path=record.relative_path,
        language=Language(record.language),
        size=record.size,
        sha256=record.sha256,
        status=record.status,
        indexed_at=record.indexed_at,
        error=record.error,
        mtime_ns=record.mtime_ns,
        resolution_pending=record.resolution_pending,
        extractor_version=record.extractor_version,
    )


class _SqliteFileRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._repository = SqliteCodeFileRepository(connection)

    def list_files(self, tenant_id: str, project_id: str) -> tuple[StoredFile, ...]:
        fingerprints = self._repository.list_fingerprints(tenant_id, project_id)
        return tuple(
            StoredFile(
                relative_path=item.relative_path,
                language=item.language,
                size=item.size,
                sha256=item.sha256,
                status=item.status,
                indexed_at=item.indexed_at,
                error=item.error,
                mtime_ns=item.mtime_ns,
                resolution_pending=item.resolution_pending,
                extractor_version=item.extractor_version,
            )
            for item in fingerprints
        )

    def get_file(self, tenant_id: str, project_id: str, relative_path: str) -> StoredFile | None:
        record = self._repository.get_file(tenant_id, project_id, relative_path)
        return None if record is None else _stored_file_from_record(record)

    def save_file(self, tenant_id: str, project_id: str, record: StoredFile) -> None:
        self._repository.save_file(_record_from_stored_file(tenant_id, project_id, record))

    def set_resolution_pending(
        self,
        tenant_id: str,
        project_id: str,
        relative_path: str,
        *,
        pending: bool,
    ) -> None:
        self._repository.set_resolution_pending(
            tenant_id, project_id, relative_path, pending=pending
        )

    def delete_file(self, tenant_id: str, project_id: str, relative_path: str) -> bool:
        return self._repository.delete_file(tenant_id, project_id, relative_path)


class _SqliteSymbolRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._repository = SqliteCodeSymbolRepository(connection)

    def replace_file_derived(
        self,
        *,
        tenant_id: str,
        project_id: str,
        relative_path: str,
        symbols: Sequence[ExtractedSymbol],
        edges: Sequence[ResolvedEdge] = (),
        unresolved: Sequence[UnresolvedReference] = (),
    ) -> ReplaceCounts:
        counts = self._repository.replace_file_derived(
            tenant_id=tenant_id,
            project_id=project_id,
            relative_path=relative_path,
            symbols=symbols,
            edges=edges,
            unresolved=unresolved,
        )
        return ReplaceCounts(
            symbols=counts.symbols,
            edges=counts.edges,
            unresolved=counts.unresolved,
            fts_rows=counts.fts_rows,
            fts_redacted=counts.fts_redacted,
            duplicates_dropped=counts.duplicates_dropped,
        )


class _SqliteEdgeRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def source_files_with_edges_into(
        self,
        tenant_id: str,
        project_id: str,
        target_paths: Sequence[str],
    ) -> tuple[str, ...]:
        paths = sorted(set(target_paths))
        if not paths:
            return ()
        placeholders = ", ".join("?" for _ in paths)
        rows = self._connection.execute(
            f"""
            SELECT DISTINCT source.file_path AS source_path
            FROM code_edges e
            JOIN code_symbols target
              ON target.id = e.target_symbol_id
             AND target.tenant_id = e.tenant_id
             AND target.project_id = e.project_id
            JOIN code_symbols source
              ON source.id = e.source_symbol_id
             AND source.tenant_id = e.tenant_id
             AND source.project_id = e.project_id
            WHERE e.tenant_id = ? AND e.project_id = ?
              AND target.file_path IN ({placeholders})
            ORDER BY source_path
            """,
            (tenant_id, project_id, *paths),
        ).fetchall()
        return tuple(str(row["source_path"]) for row in rows)


class _SqliteUnresolvedRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def retryable_unresolved_refs(
        self, tenant_id: str, project_id: str
    ) -> tuple[RetryableUnresolvedReference, ...]:
        rows = self._connection.execute(
            """
            SELECT source.file_path AS source_path, u.kind, u.name,
                   u.confidence, u.reason, u.candidates
            FROM code_unresolved_refs u
            JOIN code_symbols source
              ON source.id = u.source_symbol_id
             AND source.tenant_id = u.tenant_id
             AND source.project_id = u.project_id
            WHERE u.tenant_id = ? AND u.project_id = ?
              AND u.retry_state = 'PENDING'
              AND u.confidence IN ('UNRESOLVED', 'AMBIGUOUS')
              AND u.reason NOT IN (
                  'dynamic_dispatch', 'unsupported_syntax'
              )
            ORDER BY source_path, u.kind, u.name, u.confidence, u.reason, u.candidates
            """,
            (tenant_id, project_id),
        ).fetchall()
        result: list[RetryableUnresolvedReference] = []
        for row in rows:
            loaded = json.loads(str(row["candidates"]))
            candidates = tuple(str(item) for item in loaded) if isinstance(loaded, list) else ()
            result.append(
                RetryableUnresolvedReference(
                    source_file_path=str(row["source_path"]),
                    reference_kind=ReferenceKind(str(row["kind"])),
                    name=str(row["name"]),
                    confidence=ResolutionConfidence(str(row["confidence"])),
                    reason=UnresolvedReason(str(row["reason"])),
                    candidates=candidates,
                )
            )
        return tuple(result)


def _stored_run_from_row(run: StoredCodeIndexRun) -> StoredRun:
    return StoredRun(
        id=run.id,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        kind=run.kind,
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        counts=RunCounts(
            discovered=run.counts.files_seen,
            created=run.counts.files_created,
            modified=run.counts.files_modified,
            unchanged=run.counts.files_unchanged,
            deleted=run.counts.files_deleted,
            moved=run.counts.files_moved,
            skipped=run.counts.files_skipped,
            errors=run.counts.files_errored,
            symbols=run.counts.symbols_indexed,
            edges=run.counts.edges_indexed,
            unresolved=run.counts.unresolved_indexed,
            duplicates_dropped=run.counts.duplicates_dropped,
            unsupported_constructs=run.counts.unsupported_constructs,
        ),
        error_summary=run.error_summary,
        duration_ms=run.duration_ms,
    )


def _persisted_run_counts(counts: RunCounts) -> CodeIndexRunCounts:
    return CodeIndexRunCounts(
        files_seen=counts.discovered,
        files_created=counts.created,
        files_modified=counts.modified,
        files_unchanged=counts.unchanged,
        files_deleted=counts.deleted,
        files_moved=counts.moved,
        files_skipped=counts.skipped,
        files_errored=counts.errors,
        symbols_indexed=counts.symbols,
        edges_indexed=counts.edges,
        unresolved_indexed=counts.unresolved,
        duplicates_dropped=counts.duplicates_dropped,
        unsupported_constructs=counts.unsupported_constructs,
    )


class _SqliteRunRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._repository = SqliteCodeIndexRunRepository(connection)

    def list_running(self, tenant_id: str, project_id: str) -> tuple[StoredRun, ...]:
        return tuple(
            _stored_run_from_row(run)
            for run in self._repository.list_running(tenant_id, project_id)
        )

    def start_run(
        self,
        *,
        run_id: str,
        tenant_id: str,
        project_id: str,
        kind: str,
        started_at: str,
    ) -> None:
        self._repository.start_run(
            run_id=run_id,
            tenant_id=tenant_id,
            project_id=project_id,
            kind=kind,
            started_at=started_at,
        )

    def finish_run(
        self,
        *,
        run_id: str,
        tenant_id: str,
        project_id: str,
        status: str,
        finished_at: str,
        counts: RunCounts,
        error_summary: str | None,
        duration_ms: int = 0,
    ) -> None:
        self._repository.finish_run(
            run_id,
            tenant_id=tenant_id,
            project_id=project_id,
            status=status,
            finished_at=finished_at,
            counts=_persisted_run_counts(counts),
            error_summary=error_summary,
            duration_ms=duration_ms,
        )

    def get_run(self, run_id: str, *, tenant_id: str, project_id: str) -> StoredRun | None:
        run = self._repository.get_run(run_id, tenant_id=tenant_id, project_id=project_id)
        return None if run is None else _stored_run_from_row(run)

    def list_runs(
        self, tenant_id: str, project_id: str, *, limit: int = 20
    ) -> tuple[StoredRun, ...]:
        return tuple(
            _stored_run_from_row(run)
            for run in self._repository.list_runs(tenant_id, project_id, limit=limit)
        )


class _SqliteProjectRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._repository = SqliteCodeProjectRepository(connection)

    def ensure(self, project: RegisteredProject, *, now: str) -> None:
        existing = self._repository.get_project(project.tenant_id, project.project_id)
        if (
            existing is not None
            and existing.canonical_root == project.canonical_root
            and existing.languages == project.languages
            and existing.extra_ignores == project.extra_ignores
        ):
            return
        record = CodeProjectRecord(
            tenant_id=project.tenant_id,
            project_id=project.project_id,
            canonical_root=project.canonical_root,
            languages=project.languages,
            extra_ignores=project.extra_ignores,
            created_at=existing.created_at if existing is not None else now,
            updated_at=now,
        )
        self._repository.upsert_project(record)


class _SqliteProjectIndexRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._builder = SqliteCodeProjectIndexBuilder(connection)

    def build(self, tenant_id: str, project_id: str) -> ProjectIndex:
        return self._builder.build(tenant_id, project_id)

    def build_scoped(
        self,
        tenant_id: str,
        project_id: str,
        *,
        paths: Sequence[str],
        symbol_ids: Sequence[str] = (),
        include_known_paths: bool = True,
    ) -> ProjectIndex:
        return self._builder.build_scoped(
            tenant_id,
            project_id,
            paths=paths,
            symbol_ids=symbol_ids,
            include_known_paths=include_known_paths,
        )


class SqliteCodeUnitOfWork:
    """Opens explicit code transactions and binds repositories to one connection."""

    tables: ClassVar[tuple[str, ...]] = (
        "code_projects",
        "code_files",
        "code_symbols",
        "code_edges",
        "code_unresolved_refs",
        "code_unresolved_candidates",
        "code_index_runs",
        "code_symbol_fts",
    )

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def _repositories(self) -> CodeRepositories:
        return CodeRepositories(
            files=_SqliteFileRepository(self._connection),
            symbols=_SqliteSymbolRepository(self._connection),
            edges=_SqliteEdgeRepository(self._connection),
            unresolved=_SqliteUnresolvedRepository(self._connection),
            runs=_SqliteRunRepository(self._connection),
            projects=_SqliteProjectRepository(self._connection),
            project_index=_SqliteProjectIndexRepository(self._connection),
        )

    @contextmanager
    def _transaction(self) -> Iterator[CodeRepositories]:
        with translate_storage_errors(), transaction(self._connection):
            yield self._repositories()

    @contextmanager
    def _read(self) -> Iterator[CodeRepositories]:
        with translate_storage_errors():
            yield self._repositories()

    def transaction(self) -> AbstractContextManager[CodeRepositories]:
        return self._transaction()

    def read(self) -> AbstractContextManager[CodeRepositories]:
        return self._read()
