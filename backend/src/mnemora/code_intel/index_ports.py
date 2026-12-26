"""Ports and value objects for indexing and freshness services (S9, D7, D8)."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, cast

from mnemora.code_intel.discovery import DiscoveryResult
from mnemora.code_intel.extraction import ExtractedComment, ExtractedSymbol
from mnemora.code_intel.filesystem import RepositoryFileSystem
from mnemora.code_intel.kinds import (
    Language,
    ReferenceKind,
    ResolutionConfidence,
    UnresolvedReason,
)
from mnemora.code_intel.ports import LanguageExtractor, ReferenceResolver
from mnemora.code_intel.registration import RegisteredProject
from mnemora.code_intel.resolution import (
    ProjectIndex,
    ResolvedEdge,
    UnresolvedReference,
)


class Clock(Protocol):
    """Time source injected into services so run timestamps are deterministic."""

    def now(self) -> datetime: ...


class SystemClock:
    """UTC wall-clock implementation of `Clock` used by runtime wiring."""

    def now(self) -> datetime:
        return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class StoredFile:
    """Stored file metadata/fingerprint (never file content)."""

    relative_path: str
    language: Language
    size: int
    sha256: str
    status: str
    indexed_at: str
    error: str | None = None
    mtime_ns: int | None = None
    resolution_pending: bool = False
    # Extractor version that produced the stored symbols of this file (W9, B4).
    extractor_version: str = ""


@dataclass(frozen=True, slots=True)
class ReplaceCounts:
    """Counts from one atomic per-file derived-rows replacement."""

    symbols: int = 0
    edges: int = 0
    unresolved: int = 0
    fts_rows: int = 0
    fts_redacted: int = 0
    duplicates_dropped: int = 0


@dataclass(frozen=True, slots=True)
class RunCounts:
    """Counters reported by one index or sync run (S9, D7)."""

    discovered: int = 0
    created: int = 0
    modified: int = 0
    unchanged: int = 0
    deleted: int = 0
    moved: int = 0
    skipped: int = 0
    errors: int = 0
    symbols: int = 0
    edges: int = 0
    unresolved: int = 0
    duplicates_dropped: int = 0
    unsupported_constructs: int = 0


@dataclass(frozen=True, slots=True)
class StoredRun:
    """A persisted index/sync run row exposed to services."""

    id: str
    tenant_id: str
    project_id: str
    kind: str
    status: str
    started_at: str
    finished_at: str | None
    counts: RunCounts
    error_summary: str | None
    duration_ms: int = 0


class CodeDiscovery(Protocol):
    """Read-only discovery port (implemented by `FileDiscovery`)."""

    def discover(self, project: RegisteredProject) -> DiscoveryResult: ...


class ExtractorRegistry(Protocol):
    """Maps a language to its extractor (D1 composition boundary)."""

    def extractor_for(self, language: Language) -> LanguageExtractor: ...

    def extractor_version_for(self, language: Language) -> str:
        """Version key of the current extractor for a language (W9, B4)."""
        ...


class ResolverRegistry(Protocol):
    """Maps a language to its reference resolver (D1 composition boundary)."""

    def resolver_for(self, language: Language) -> ReferenceResolver: ...


class RationaleProposalSink(Protocol):
    """Receives marked rationale comments found during indexing (S9)."""

    def record_comments(
        self,
        *,
        tenant_id: str,
        project_id: str,
        relative_path: str,
        file_sha256: str,
        comments: Sequence[ExtractedComment],
    ) -> object: ...


class CodeProjectRepository(Protocol):
    """Persistence port for the authorized project row."""

    def ensure(self, project: RegisteredProject, *, now: str) -> None: ...


class CodeFileRepository(Protocol):
    """Persistence port for `code_files` metadata and fingerprints."""

    def list_files(self, tenant_id: str, project_id: str) -> tuple[StoredFile, ...]: ...

    def get_file(
        self, tenant_id: str, project_id: str, relative_path: str
    ) -> StoredFile | None: ...

    def save_file(self, tenant_id: str, project_id: str, record: StoredFile) -> None: ...

    def set_resolution_pending(
        self,
        tenant_id: str,
        project_id: str,
        relative_path: str,
        *,
        pending: bool,
    ) -> None: ...

    def delete_file(self, tenant_id: str, project_id: str, relative_path: str) -> bool: ...


class CodeSymbolRepository(Protocol):
    """Persistence port for symbols, edges and unresolved refs of a file."""

    def replace_file_derived(
        self,
        *,
        tenant_id: str,
        project_id: str,
        relative_path: str,
        symbols: Sequence[ExtractedSymbol],
        edges: Sequence[ResolvedEdge] = (),
        unresolved: Sequence[UnresolvedReference] = (),
    ) -> ReplaceCounts: ...


class CodeEdgeRepository(Protocol):
    """Read port for graph queries needed by incremental resolution."""

    def source_files_with_edges_into(
        self,
        tenant_id: str,
        project_id: str,
        target_paths: Sequence[str],
    ) -> tuple[str, ...]: ...


@dataclass(frozen=True, slots=True)
class RetryableUnresolvedReference:
    """A pending unresolved reference with its owner file for sync retry matching."""

    source_file_path: str
    reference_kind: ReferenceKind
    name: str
    confidence: ResolutionConfidence
    reason: UnresolvedReason
    candidates: tuple[str, ...] = ()


class CodeUnresolvedRepository(Protocol):
    """Read port for retryable unresolved references."""

    def retryable_unresolved_refs(
        self, tenant_id: str, project_id: str
    ) -> tuple[RetryableUnresolvedReference, ...]: ...


class CodeRunRepository(Protocol):
    """Persistence port for `code_index_runs`."""

    def list_running(self, tenant_id: str, project_id: str) -> tuple[StoredRun, ...]: ...

    def start_run(
        self,
        *,
        run_id: str,
        tenant_id: str,
        project_id: str,
        kind: str,
        started_at: str,
    ) -> None: ...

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
    ) -> None: ...

    def get_run(self, run_id: str, *, tenant_id: str, project_id: str) -> StoredRun | None: ...

    def list_runs(
        self, tenant_id: str, project_id: str, *, limit: int = 20
    ) -> tuple[StoredRun, ...]: ...


class ProjectIndexRepository(Protocol):
    """Builds a resolver `ProjectIndex` from stored rows (D7, D9)."""

    def build(self, tenant_id: str, project_id: str) -> ProjectIndex: ...

    def build_scoped(
        self,
        tenant_id: str,
        project_id: str,
        *,
        paths: Sequence[str],
        symbol_ids: Sequence[str] = (),
        include_known_paths: bool = True,
    ) -> ProjectIndex: ...


@dataclass(frozen=True, slots=True)
class CodeRepositories:
    """Repository set bound to one active code unit of work."""

    files: CodeFileRepository
    symbols: CodeSymbolRepository
    edges: CodeEdgeRepository
    unresolved: CodeUnresolvedRepository
    runs: CodeRunRepository
    projects: CodeProjectRepository
    project_index: ProjectIndexRepository


class CodeUnitOfWork(Protocol):
    """Transactional boundary for code intelligence persistence."""

    def transaction(self) -> AbstractContextManager[CodeRepositories]: ...

    def read(self) -> AbstractContextManager[CodeRepositories]: ...


def read_source_chunks(
    file_system: RepositoryFileSystem,
    canonical_root: str,
    relative_path: str,
    resolved_path: str,
) -> Iterator[bytes]:
    """Stream source bytes through the rooted port when it is available.

    The absolute-path method remains only as a fallback for older ports that do
    not implement the descriptor-relative rooted read.
    """
    rooted = getattr(file_system, "read_chunks_in_root", None)
    if callable(rooted):
        read_in_root = cast(Callable[[str, str], Iterator[bytes]], rooted)
        return read_in_root(canonical_root, relative_path)
    return file_system.read_chunks(resolved_path)
