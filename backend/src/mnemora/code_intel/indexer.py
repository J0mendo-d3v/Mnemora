"""Code indexer service: full `index` and incremental `sync` (S9, S14, D7)."""

from __future__ import annotations

import errno
import hashlib
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import PurePosixPath

import structlog

from mnemora.code_intel.discovery import (
    DiscoveredFile,
    DiscoveryResult,
    ProjectTooLargeError,
    ReadPathRejected,
    SkippedEntry,
    SkipReason,
    resolve_source_path,
)
from mnemora.code_intel.extraction import (
    ExtractedSymbol,
    ExtractionError,
    ExtractionResult,
)
from mnemora.code_intel.filesystem import RepositoryFileSystem
from mnemora.code_intel.freshness import invalidate_freshness_cache
from mnemora.code_intel.ids import symbol_id
from mnemora.code_intel.index_ports import (
    Clock,
    CodeDiscovery,
    CodeUnitOfWork,
    ExtractorRegistry,
    ResolverRegistry,
    RetryableUnresolvedReference,
    RunCounts,
    StoredFile,
    read_source_chunks,
)
from mnemora.code_intel.kinds import (
    Language,
    ReferenceKind,
    ResolutionConfidence,
    SymbolKind,
    UnresolvedReason,
)
from mnemora.code_intel.ports import ReferenceResolver
from mnemora.code_intel.registration import RegisteredProject
from mnemora.code_intel.resolution import (
    IndexedSymbol,
    ProjectIndex,
    ResolutionResult,
    ResolvedEdge,
    UnresolvedReference,
)

logger = structlog.get_logger("mnemora.code_intel.indexer")

_RETRYABLE_REASONS = frozenset(
    {
        UnresolvedReason.TARGET_REMOVED,
        UnresolvedReason.MODULE_NOT_FOUND,
        UnresolvedReason.NO_DEFINITION,
        UnresolvedReason.MULTIPLE_CANDIDATES,
    }
)


def _name_tokens(value: str) -> frozenset[str]:
    raw = value.strip()
    if not raw:
        return frozenset()
    tokens = {raw}
    slash_parts = [
        part for part in raw.replace("\\", "/").split("/") if part and part not in (".", "..")
    ]
    if slash_parts:
        tokens.add(slash_parts[-1])
    dot_parts = [part for part in raw.split(".") if part]
    if dot_parts:
        tokens.add(dot_parts[-1])
    return frozenset(tokens)


def _path_tokens(relative_path: str) -> frozenset[str]:
    path = PurePosixPath(relative_path)
    tokens = set(_name_tokens(path.with_suffix("").as_posix()))
    if path.stem in {"__init__", "index"}:
        parent = path.parent.as_posix()
        if parent not in {"", "."}:
            tokens.update(_name_tokens(parent))
    return frozenset(tokens)


_TS_SOURCE_EXTENSIONS = (
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
)
_TS_EMITTED_TO_SOURCE_EXTENSION = {
    ".js": ".ts",
    ".jsx": ".tsx",
    ".mjs": ".mts",
    ".cjs": ".cts",
}


def _python_module_name(relative_path: str) -> str:
    parts = tuple(relative_path.split("/"))
    if len(parts) > 1 and parts[0] == "src":
        parts = parts[1:]
    file_name = parts[-1]
    stem = PurePosixPath(file_name).stem
    directories = parts[:-1]
    module_parts = directories if stem == "__init__" else (*directories, stem)
    if not module_parts:
        return stem
    return ".".join(module_parts)


def _python_package_parts(relative_path: str) -> tuple[str, ...]:
    parts = tuple(relative_path.split("/"))
    if len(parts) > 1 and parts[0] == "src":
        parts = parts[1:]
    return parts[:-1]


def _typescript_relative_target(
    importer_path: str,
    specifier: str,
    known_paths: set[str],
) -> str | None:
    segments = list(importer_path.split("/")[:-1])
    for part in specifier.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not segments:
                return None
            segments.pop()
        else:
            segments.append(part)
    if not segments:
        return None
    base = "/".join(segments)
    lowered = base.lower()
    for emitted, source in _TS_EMITTED_TO_SOURCE_EXTENSION.items():
        if lowered.endswith(emitted):
            stem = base[: -len(emitted)]
            candidates = [stem + source, stem + ".d" + source]
            candidates.extend(stem + ext for ext in _TS_SOURCE_EXTENSIONS)
            for candidate in candidates:
                if candidate in known_paths:
                    return candidate
            return None
    if base in known_paths:
        return base
    if any(lowered.endswith(ext) for ext in _TS_SOURCE_EXTENSIONS):
        return None
    for ext in _TS_SOURCE_EXTENSIONS:
        candidate = base + ext
        if candidate in known_paths:
            return candidate
    for ext in _TS_SOURCE_EXTENSIONS:
        candidate = f"{base}/index{ext}"
        if candidate in known_paths:
            return candidate
    return None


def _scoped_dependency_paths(
    context: Mapping[str, ExtractionResult],
    known_languages: Mapping[str, Language],
) -> set[str]:
    """Select context files plus importing/exporting modules reachable from them."""
    selected = set(context)
    known_paths = set(known_languages)
    python_modules: dict[str, set[str]] = {}
    for path, language in known_languages.items():
        if language is Language.PYTHON:
            python_modules.setdefault(_python_module_name(path), set()).add(path)
    for path, extraction in context.items():
        for reference in extraction.references:
            if extraction.language is Language.PYTHON:
                qnames: set[str] = set()
                extra = reference.extra
                module = extra.get("module", "")
                try:
                    level = max(int(extra.get("level", "0") or 0), 0)
                except ValueError:
                    level = 0
                parts = [part for part in module.split(".") if part]
                if level > 0:
                    package = list(_python_package_parts(path))
                    drop = level - 1
                    if drop <= len(package):
                        base = package[: len(package) - drop] if drop else package
                        parts = [*base, *parts]
                if parts:
                    qualified = ".".join(parts)
                    qnames.add(qualified)
                    imported = extra.get("imported")
                    if imported and imported != "*":
                        qnames.add(f"{qualified}.{imported}")
                target = reference.target
                if target:
                    target_parts = [part for part in target.split(".") if part]
                    for size in range(1, len(target_parts) + 1):
                        qnames.add(".".join(target_parts[:size]))
                for qname in qnames:
                    selected.update(python_modules.get(qname, ()))
            elif reference.kind in (
                ReferenceKind.IMPORTS,
                ReferenceKind.EXPORTS,
            ) and reference.target.startswith("."):
                target_path = _typescript_relative_target(path, reference.target, known_paths)
                if target_path is not None:
                    selected.add(target_path)
    return selected & known_paths


def _symbol_tokens(symbols: Iterable[IndexedSymbol | ExtractedSymbol]) -> frozenset[str]:
    tokens: set[str] = set()
    for symbol in symbols:
        tokens.update(_name_tokens(symbol.name))
        tokens.update(_name_tokens(symbol.qualified_name))
    return frozenset(tokens)


def _exported_extraction_symbols(extraction: ExtractionResult) -> list[ExtractedSymbol]:
    module_keys = {
        symbol.local_key for symbol in extraction.symbols if symbol.kind is SymbolKind.MODULE
    }
    if extraction.language is Language.PYTHON:
        return [
            symbol
            for symbol in extraction.symbols
            if symbol.kind is SymbolKind.MODULE
            or symbol.parent_key is None
            or symbol.parent_key in module_keys
        ]
    return [
        symbol
        for symbol in extraction.symbols
        if symbol.kind is SymbolKind.MODULE or symbol.exported
    ]


def _old_exported_symbols(
    path: str,
    symbols: Iterable[IndexedSymbol],
    old_symbol_by_id: dict[str, IndexedSymbol],
    old_language_by_path: dict[str, Language],
) -> list[IndexedSymbol]:
    language = old_language_by_path.get(path, Language.PYTHON)
    selected: list[IndexedSymbol] = []
    for symbol in symbols:
        if symbol.kind is SymbolKind.MODULE:
            selected.append(symbol)
            continue
        if language is Language.PYTHON:
            parent = (
                old_symbol_by_id.get(symbol.parent_symbol_id)
                if symbol.parent_symbol_id is not None
                else None
            )
            if parent is None or parent.kind is SymbolKind.MODULE:
                selected.append(symbol)
            continue
        if symbol.exported:
            selected.append(symbol)
    return selected


def _module_specifier_tokens(value: str) -> frozenset[str]:
    tokens = set(_name_tokens(value))
    raw = value.strip()
    if raw and not raw.startswith("."):
        first_dot = raw.split(".", 1)[0]
        if first_dot:
            tokens.add(first_dot)
        slash_parts = [part for part in raw.replace("\\", "/").split("/") if part]
        if slash_parts:
            tokens.add(slash_parts[0])
    return frozenset(tokens)


def _retryable_reference_affected(
    reference: RetryableUnresolvedReference,
    changed_tokens: frozenset[str],
    new_module_tokens: frozenset[str],
    old_symbol_by_id: dict[str, IndexedSymbol],
) -> bool:
    if reference.reason is UnresolvedReason.EXTERNAL_DEPENDENCY:
        if reference.reference_kind is not ReferenceKind.IMPORTS or not new_module_tokens:
            return False
        return bool(_module_specifier_tokens(reference.name) & new_module_tokens)
    if reference.reason not in _RETRYABLE_REASONS:
        return False
    tokens = set(_name_tokens(reference.name))
    for candidate in reference.candidates:
        tokens.update(_name_tokens(candidate))
        indexed = old_symbol_by_id.get(candidate)
        if indexed is not None:
            tokens.update(_name_tokens(indexed.name))
            tokens.update(_name_tokens(indexed.qualified_name))
    if tokens & changed_tokens:
        return True
    return reference.confidence is ResolutionConfidence.AMBIGUOUS and any(
        _name_tokens(candidate) & changed_tokens for candidate in reference.candidates
    )


class IndexRunKind(StrEnum):
    """Run kind persisted in `code_index_runs`."""

    INDEX = "index"
    SYNC = "sync"


class IndexRunStatus(StrEnum):
    """Terminal status reported for one run (FAILED/PARTIAL/SUCCEEDED)."""

    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


class IndexRunBusyError(RuntimeError):
    """Raised when another non-stale RUNNING run exists for the project."""

    def __init__(self, project_id: str, active_run_id: str) -> None:
        self.project_id = project_id
        self.active_run_id = active_run_id
        super().__init__(
            f"code index run already active for project {project_id!r}: {active_run_id}"
        )


class IndexRootDiscoveryError(RuntimeError):
    """Raised when discovery of the authorized project root itself fails."""

    def __init__(self, message: str, *, run_id: str) -> None:
        self.run_id = run_id
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class IndexRunResult:
    """Result of one `index` or `sync` run."""

    run_id: str
    tenant_id: str
    project_id: str
    kind: IndexRunKind
    status: IndexRunStatus
    started_at: str
    finished_at: str
    duration_seconds: float
    counts: RunCounts
    error_summary: str | None = None
    skipped_entries: tuple[SkippedEntry, ...] = ()
    error_files: tuple[tuple[str, str], ...] = ()

    @property
    def duration_ms(self) -> float:
        return self.duration_seconds * 1000.0


@dataclass(frozen=True, slots=True)
class _Classification:
    created: tuple[str, ...]
    modified: tuple[str, ...]
    unchanged: tuple[str, ...]
    deleted: tuple[str, ...]
    moved: tuple[tuple[str, str], ...]
    pending_resolution: tuple[str, ...] = ()

    @property
    def moved_old(self) -> tuple[str, ...]:
        return tuple(old for old, _ in self.moved)

    @property
    def moved_new(self) -> tuple[str, ...]:
        return tuple(new for _, new in self.moved)

    @property
    def changed(self) -> tuple[str, ...]:
        return tuple(sorted((*self.created, *self.modified, *self.moved_new)))

    @property
    def deleted_all(self) -> tuple[str, ...]:
        return tuple(sorted((*self.deleted, *self.moved_old)))

    @property
    def has_changes(self) -> bool:
        return bool(self.created or self.modified or self.deleted or self.moved)

    @property
    def has_work(self) -> bool:
        return self.has_changes or bool(self.pending_resolution)


@dataclass(frozen=True, slots=True)
class _ReadOutcome:
    source: bytes | None
    skip_reason: SkipReason | None = None
    error: str | None = None


@dataclass
class _Counters:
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
    mid_run_skips: int = 0

    def freeze(self) -> RunCounts:
        return RunCounts(
            discovered=self.discovered,
            created=self.created,
            modified=self.modified,
            unchanged=self.unchanged,
            deleted=self.deleted,
            moved=self.moved,
            skipped=self.skipped,
            errors=self.errors,
            symbols=self.symbols,
            edges=self.edges,
            unresolved=self.unresolved,
            duplicates_dropped=self.duplicates_dropped,
            unsupported_constructs=self.unsupported_constructs,
        )


def _iso(value: datetime) -> str:
    return value.isoformat()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_timestamp(value: str) -> datetime:
    return _as_utc(datetime.fromisoformat(value))


def _error_text(extraction: ExtractionResult) -> str | None:
    if not extraction.errors:
        return None
    return "; ".join(error.message for error in extraction.errors)


def _file_status(extraction: ExtractionResult) -> tuple[str, str | None]:
    if extraction.errors:
        status = "PARTIAL" if extraction.symbols else "PARSE_ERROR"
        return status, _error_text(extraction) or "extraction error"
    return "INDEXED", None


def _classify(
    discovered: dict[str, DiscoveredFile],
    stored: dict[str, StoredFile],
) -> _Classification:
    created_candidates = sorted(set(discovered) - set(stored))
    deleted_candidates = sorted(set(stored) - set(discovered))
    deleted_by_key: dict[tuple[str, str], list[str]] = {}
    for path in deleted_candidates:
        item = stored[path]
        deleted_by_key.setdefault((item.sha256, item.language.value), []).append(path)
    moved: list[tuple[str, str]] = []
    moved_new: set[str] = set()
    moved_old: set[str] = set()
    for new_path in created_candidates:
        file = discovered[new_path]
        bucket = deleted_by_key.get((file.sha256, file.language.value))
        if bucket:
            old_path = bucket.pop(0)
            moved.append((old_path, new_path))
            moved_old.add(old_path)
            moved_new.add(new_path)
    created = tuple(path for path in created_candidates if path not in moved_new)
    deleted = tuple(path for path in deleted_candidates if path not in moved_old)
    modified = tuple(
        sorted(
            path
            for path, file in discovered.items()
            if path in stored
            and (stored[path].sha256 != file.sha256 or stored[path].status.startswith("SKIPPED_"))
        )
    )
    modified_set = set(modified)
    unchanged = tuple(
        sorted(
            path
            for path, file in discovered.items()
            if path in stored and path not in modified_set and stored[path].sha256 == file.sha256
        )
    )
    pending_resolution = tuple(
        sorted(
            path
            for path in discovered
            if path in stored and path not in modified_set and stored[path].resolution_pending
        )
    )
    return _Classification(
        created=created,
        modified=modified,
        unchanged=unchanged,
        deleted=deleted,
        moved=tuple(moved),
        pending_resolution=pending_resolution,
    )


class CodeIndexerService:
    """Pure index/sync orchestration over discovery, extraction, persistence and clock ports."""

    def __init__(
        self,
        *,
        discovery: CodeDiscovery,
        extractors: ExtractorRegistry,
        resolvers: ResolverRegistry,
        unit_of_work: CodeUnitOfWork,
        file_system: RepositoryFileSystem,
        clock: Clock,
        stale_run_timeout: timedelta = timedelta(minutes=30),
    ) -> None:
        if stale_run_timeout <= timedelta(0):
            raise ValueError("stale_run_timeout must be positive")
        self._discovery = discovery
        self._extractors = extractors
        self._resolvers = resolvers
        self._unit_of_work = unit_of_work
        self._file_system = file_system
        self._clock = clock
        self._stale_run_timeout = stale_run_timeout

    def index(self, project: RegisteredProject) -> IndexRunResult:
        """Full rebuild: process every discovered file and remove missing files."""
        return self._execute(project, IndexRunKind.INDEX)

    def sync(self, project: RegisteredProject) -> IndexRunResult:
        """Incremental sync driven by content hashes and retryable references."""
        return self._execute(project, IndexRunKind.SYNC)

    # -- run lifecycle -------------------------------------------------------

    def _begin_run(self, project: RegisteredProject, kind: IndexRunKind) -> tuple[str, datetime]:
        started = self._clock.now()
        started_at = _iso(started)
        run_id = uuid.uuid4().hex
        now_utc = _as_utc(started)
        with self._unit_of_work.transaction() as repos:
            repos.projects.ensure(project, now=started_at)
            running = repos.runs.list_running(project.tenant_id, project.project_id)
            active: list[str] = []
            for run in running:
                age = now_utc - _parse_timestamp(run.started_at)
                if age > self._stale_run_timeout:
                    repos.runs.finish_run(
                        run_id=run.id,
                        tenant_id=project.tenant_id,
                        project_id=project.project_id,
                        status=IndexRunStatus.FAILED.value,
                        finished_at=started_at,
                        counts=run.counts,
                        error_summary="stale RUNNING run marked FAILED",
                    )
                else:
                    active.append(run.id)
            if active:
                raise IndexRunBusyError(project.project_id, active[0])
            repos.runs.start_run(
                run_id=run_id,
                tenant_id=project.tenant_id,
                project_id=project.project_id,
                kind=kind.value,
                started_at=started_at,
            )
        invalidate_freshness_cache(project.tenant_id, project.project_id)
        return run_id, started

    def _execute(self, project: RegisteredProject, kind: IndexRunKind) -> IndexRunResult:
        run_id, started = self._begin_run(project, kind)
        try:
            discovery = self._discover_or_fail(project, run_id, started)
            return self._run(project, kind, run_id, started, discovery)
        except (IndexRootDiscoveryError, ProjectTooLargeError):
            raise
        except BaseException as exc:
            self._mark_run_failed_best_effort(project, run_id, exc)
            raise

    def _mark_run_failed_best_effort(
        self, project: RegisteredProject, run_id: str, exc: BaseException
    ) -> None:
        finished = self._clock.now()
        summary = f"index run failed: {type(exc).__name__}: {exc}"
        try:
            with self._unit_of_work.transaction() as repos:
                repos.runs.finish_run(
                    run_id=run_id,
                    tenant_id=project.tenant_id,
                    project_id=project.project_id,
                    status=IndexRunStatus.FAILED.value,
                    finished_at=_iso(finished),
                    counts=RunCounts(),
                    error_summary=summary,
                )
        except BaseException as finish_exc:
            logger.warning(
                "code_index_run_mark_failed_error",
                tenant_id=project.tenant_id,
                project_id=project.project_id,
                run_id=run_id,
                error_type=type(finish_exc).__name__,
                error=str(finish_exc),
            )

    def _discover_or_fail(
        self, project: RegisteredProject, run_id: str, started: datetime
    ) -> DiscoveryResult:
        try:
            return self._discovery.discover(project)
        except Exception as exc:
            finished = self._clock.now()
            summary = (
                str(exc)
                if isinstance(exc, ProjectTooLargeError)
                else f"discovery failed for root {project.canonical_root!r}: {exc}"
            )
            with self._unit_of_work.transaction() as repos:
                repos.runs.finish_run(
                    run_id=run_id,
                    tenant_id=project.tenant_id,
                    project_id=project.project_id,
                    status=IndexRunStatus.FAILED.value,
                    finished_at=_iso(finished),
                    counts=RunCounts(),
                    error_summary=summary,
                )
            if isinstance(exc, OSError):
                raise IndexRootDiscoveryError(summary, run_id=run_id) from exc
            raise

    # -- run body ------------------------------------------------------------

    def _run(
        self,
        project: RegisteredProject,
        kind: IndexRunKind,
        run_id: str,
        started: datetime,
        discovery: DiscoveryResult,
    ) -> IndexRunResult:
        tenant_id = project.tenant_id
        project_id = project.project_id
        discovered = {item.relative_path: item for item in discovery.files}
        skipped_entries = list(discovery.skipped)
        error_files: list[tuple[str, str]] = []
        counters = _Counters(discovered=len(discovered), skipped=len(skipped_entries))

        with self._unit_of_work.read() as repos:
            stored = {
                item.relative_path: item for item in repos.files.list_files(tenant_id, project_id)
            }
        classification = _classify(discovered, stored)
        counters.created = len(classification.created)
        counters.modified = len(classification.modified)
        counters.unchanged = len(classification.unchanged)
        counters.deleted = len(classification.deleted)
        counters.moved = len(classification.moved)

        old_symbols_by_path: dict[str, list[IndexedSymbol]] = {}
        old_symbol_by_id: dict[str, IndexedSymbol] = {}
        old_language_by_path: dict[str, Language] = {}
        edge_owners: tuple[str, ...] = ()
        if kind is IndexRunKind.SYNC and classification.has_changes:
            targets = sorted({*classification.changed, *classification.deleted_all})
            with self._unit_of_work.read() as repos:
                initial_retryable = repos.unresolved.retryable_unresolved_refs(
                    tenant_id, project_id
                )
                candidate_ids = sorted(
                    {
                        candidate
                        for reference in initial_retryable
                        for candidate in reference.candidates
                        if candidate
                    }
                )
                old_project_index = repos.project_index.build_scoped(
                    tenant_id,
                    project_id,
                    paths=targets,
                    symbol_ids=candidate_ids,
                    include_known_paths=False,
                )
                edge_owners = repos.edges.source_files_with_edges_into(
                    tenant_id, project_id, targets
                )
            for indexed_file in old_project_index.files:
                old_language_by_path[indexed_file.relative_path] = indexed_file.language
            for indexed_symbol in old_project_index.symbols:
                old_symbols_by_path.setdefault(indexed_symbol.relative_path, []).append(
                    indexed_symbol
                )
                old_symbol_by_id[indexed_symbol.symbol_id] = indexed_symbol
            del old_project_index

        for old_path in classification.deleted_all:
            with self._unit_of_work.transaction() as repos:
                repos.files.delete_file(tenant_id, project_id, old_path)

        process_paths = (
            sorted(discovered) if kind is IndexRunKind.INDEX else list(classification.changed)
        )
        extractions: dict[str, ExtractionResult] = {}
        skipped_paths: set[str] = set()
        for path in sorted(process_paths):
            file = discovered[path]
            existing = stored.get(path)
            outcome = self._read_source(project, path)
            if outcome.source is None:
                self._record_skip(
                    project,
                    file,
                    outcome,
                    counters,
                    skipped_entries,
                    skipped_paths,
                )
                if path in classification.created:
                    counters.created -= 1
                elif path in classification.modified:
                    counters.modified -= 1
                elif path in classification.moved_new:
                    counters.moved -= 1
                continue
            extraction = self._extract(path, file.language, outcome.source)
            self._store_extracted_file(
                project,
                file,
                outcome.source,
                extraction,
                existing,
                counters,
                error_files,
            )
            extractions[path] = extraction

        if kind is IndexRunKind.SYNC and not classification.has_work:
            return self._finish(
                project,
                kind,
                run_id,
                started,
                counters,
                error_files,
                skipped_entries,
            )

        affected_unchanged: set[str] = set()
        if kind is IndexRunKind.SYNC and classification.has_work:
            changed_set = set(classification.changed)
            deleted_set = set(classification.deleted_all)
            matched_owners: set[str] = set()
            if classification.has_changes:
                changed_tokens: set[str] = set()
                new_module_tokens: set[str] = set()
                for path in classification.deleted_all:
                    changed_tokens.update(_path_tokens(path))
                    old_symbols = old_symbols_by_path.get(path, [])
                    changed_tokens.update(symbol.qualified_name for symbol in old_symbols)
                    changed_tokens.update(
                        _symbol_tokens(
                            _old_exported_symbols(
                                path,
                                old_symbols,
                                old_symbol_by_id,
                                old_language_by_path,
                            )
                        )
                    )
                for path in (*classification.created, *classification.moved_new):
                    changed_tokens.update(_path_tokens(path))
                    new_module_tokens.update(_path_tokens(path))
                    changed_extraction = extractions.get(path)
                    symbols = changed_extraction.symbols if changed_extraction is not None else ()
                    changed_tokens.update(symbol.qualified_name for symbol in symbols)
                    if changed_extraction is not None:
                        changed_tokens.update(
                            _symbol_tokens(_exported_extraction_symbols(changed_extraction))
                        )
                    for extracted_symbol in symbols:
                        if extracted_symbol.kind is SymbolKind.MODULE:
                            new_module_tokens.update(_name_tokens(extracted_symbol.name))
                            new_module_tokens.update(_name_tokens(extracted_symbol.qualified_name))
                for path in classification.modified:
                    old_symbols = old_symbols_by_path.get(path, [])
                    modified_extraction = extractions.get(path)
                    new_symbols = (
                        modified_extraction.symbols if modified_extraction is not None else ()
                    )
                    old_identities = {
                        (item.kind, item.name, item.qualified_name, item.exported)
                        for item in old_symbols
                    }
                    new_identities = {
                        (item.kind, item.name, item.qualified_name, item.exported)
                        for item in new_symbols
                    }
                    if old_identities != new_identities:
                        changed_tokens.update(_path_tokens(path))
                        changed_tokens.update(symbol.qualified_name for symbol in old_symbols)
                        changed_tokens.update(symbol.qualified_name for symbol in new_symbols)
                        changed_tokens.update(
                            _symbol_tokens(
                                _old_exported_symbols(
                                    path,
                                    old_symbols,
                                    old_symbol_by_id,
                                    old_language_by_path,
                                )
                            )
                        )
                        if modified_extraction is not None:
                            changed_tokens.update(
                                _symbol_tokens(_exported_extraction_symbols(modified_extraction))
                            )
                with self._unit_of_work.read() as repos:
                    retryable = repos.unresolved.retryable_unresolved_refs(tenant_id, project_id)
                changed_token_set = frozenset(changed_tokens)
                new_module_token_set = frozenset(new_module_tokens)
                matched_owners = {
                    reference.source_file_path
                    for reference in retryable
                    if _retryable_reference_affected(
                        reference,
                        changed_token_set,
                        new_module_token_set,
                        old_symbol_by_id,
                    )
                }
            affected_unchanged = (
                (set(edge_owners) | matched_owners) - changed_set - deleted_set
            ) & set(discovered)
            affected_unchanged |= set(classification.pending_resolution)

        resolution_targets = (
            set(discovered)
            if kind is IndexRunKind.INDEX
            else (
                set(classification.changed)
                | set(classification.pending_resolution)
                | affected_unchanged
            )
        )
        resolution_targets -= skipped_paths
        resolution_targets &= set(discovered)
        context = self._build_resolution_context(
            project,
            discovered,
            extractions,
            counters,
            skipped_entries,
            skipped_paths,
            include_paths=None if kind is IndexRunKind.INDEX else resolution_targets,
        )
        resolution_targets &= set(context)
        scoped_paths = (
            sorted(
                _scoped_dependency_paths(
                    context,
                    {path: file.language for path, file in discovered.items()},
                )
            )
            if kind is IndexRunKind.SYNC
            else None
        )
        old_symbols_by_path.clear()
        old_symbol_by_id.clear()
        old_language_by_path.clear()
        self._resolve_and_store(
            project,
            context,
            sorted(resolution_targets),
            already_stored=set(extractions),
            counters=counters,
            scoped_paths=scoped_paths,
        )
        return self._finish(
            project,
            kind,
            run_id,
            started,
            counters,
            error_files,
            skipped_entries,
        )

    # -- file helpers --------------------------------------------------------

    def _read_source(self, project: RegisteredProject, relative_path: str) -> _ReadOutcome:
        try:
            resolved = resolve_source_path(project, relative_path, self._file_system)
        except ReadPathRejected as exc:
            return _ReadOutcome(None, exc.reason, str(exc))
        except ValueError as exc:
            return _ReadOutcome(None, SkipReason.UNREADABLE, str(exc) or "invalid path")
        except OSError as exc:
            reason = (
                SkipReason.VANISHED if isinstance(exc, FileNotFoundError) else SkipReason.UNREADABLE
            )
            return _ReadOutcome(None, reason, str(exc) or type(exc).__name__)
        chunks: list[bytes] = []
        try:
            for chunk in read_source_chunks(
                self._file_system, project.canonical_root, relative_path, resolved
            ):
                chunks.append(chunk)
        except FileNotFoundError as exc:
            return _ReadOutcome(None, SkipReason.VANISHED, str(exc) or "file vanished")
        except OSError as exc:
            reason = (
                SkipReason.SYMLINK_NOT_FOLLOWED
                if exc.errno == errno.ELOOP
                else SkipReason.UNREADABLE
            )
            return _ReadOutcome(None, reason, str(exc) or type(exc).__name__)
        return _ReadOutcome(b"".join(chunks))

    def _extract(self, relative_path: str, language: Language, source: bytes) -> ExtractionResult:
        try:
            extractor = self._extractors.extractor_for(language)
            return extractor.extract(source, relative_path)
        except Exception as exc:
            message = f"extraction failed: {type(exc).__name__}: {exc}"
            return ExtractionResult(
                relative_path=relative_path,
                language=language,
                errors=(ExtractionError(message or "extraction failed"),),
            )

    def _record_skip(
        self,
        project: RegisteredProject,
        file: DiscoveredFile,
        outcome: _ReadOutcome,
        counters: _Counters,
        skipped_entries: list[SkippedEntry],
        skipped_paths: set[str],
    ) -> None:
        reason = outcome.skip_reason or SkipReason.UNREADABLE
        error = outcome.error or reason.value
        status = f"SKIPPED_{reason.value.upper()}"
        now = _iso(self._clock.now())
        with self._unit_of_work.transaction() as repos:
            repos.files.save_file(
                project.tenant_id,
                project.project_id,
                StoredFile(
                    relative_path=file.relative_path,
                    language=file.language,
                    size=file.size,
                    sha256=file.sha256,
                    status=status,
                    indexed_at=now,
                    error=error,
                    mtime_ns=file.mtime_ns,
                    resolution_pending=False,
                ),
            )
            repos.symbols.replace_file_derived(
                tenant_id=project.tenant_id,
                project_id=project.project_id,
                relative_path=file.relative_path,
                symbols=(),
                edges=(),
                unresolved=(),
            )
        counters.skipped += 1
        counters.mid_run_skips += 1
        skipped_paths.add(file.relative_path)
        skipped_entries.append(SkippedEntry(file.relative_path, reason))

    def _store_extracted_file(
        self,
        project: RegisteredProject,
        file: DiscoveredFile,
        source: bytes,
        extraction: ExtractionResult,
        existing: StoredFile | None,
        counters: _Counters,
        error_files: list[tuple[str, str]],
    ) -> None:
        status, error = _file_status(extraction)
        digest = hashlib.sha256(source).hexdigest()
        now = _iso(self._clock.now())
        indexed_at = now
        if (
            existing is not None
            and existing.sha256 == digest
            and existing.status == status
            and existing.error == error
            and existing.language is file.language
            and existing.size == len(source)
            and existing.mtime_ns == file.mtime_ns
        ):
            indexed_at = existing.indexed_at
        record = StoredFile(
            relative_path=file.relative_path,
            language=file.language,
            size=len(source),
            sha256=digest,
            status=status,
            indexed_at=indexed_at,
            error=error,
            mtime_ns=file.mtime_ns,
            resolution_pending=True,
        )
        with self._unit_of_work.transaction() as repos:
            repos.files.save_file(project.tenant_id, project.project_id, record)
            replace_counts = repos.symbols.replace_file_derived(
                tenant_id=project.tenant_id,
                project_id=project.project_id,
                relative_path=file.relative_path,
                symbols=extraction.symbols,
                edges=(),
                unresolved=(),
            )
        counters.symbols += replace_counts.symbols
        counters.duplicates_dropped += replace_counts.duplicates_dropped
        counters.duplicates_dropped += extraction.duplicates_dropped
        counters.unsupported_constructs += extraction.unsupported_constructs
        if extraction.errors:
            counters.errors += 1
            error_files.append((file.relative_path, status))

    # -- resolution ----------------------------------------------------------

    def _build_resolution_context(
        self,
        project: RegisteredProject,
        discovered: dict[str, DiscoveredFile],
        extractions: dict[str, ExtractionResult],
        counters: _Counters,
        skipped_entries: list[SkippedEntry],
        skipped_paths: set[str],
        *,
        include_paths: set[str] | None = None,
    ) -> dict[str, ExtractionResult]:
        context = dict(extractions)
        for path in sorted(discovered):
            if include_paths is not None and path not in include_paths:
                continue
            if path in context or path in skipped_paths:
                continue
            file = discovered[path]
            outcome = self._read_source(project, path)
            if outcome.source is None:
                self._record_skip(
                    project,
                    file,
                    outcome,
                    counters,
                    skipped_entries,
                    skipped_paths,
                )
                continue
            context[path] = self._extract(path, file.language, outcome.source)
        return context

    def _resolve_and_store(
        self,
        project: RegisteredProject,
        context: dict[str, ExtractionResult],
        resolution_targets: list[str],
        *,
        already_stored: set[str],
        counters: _Counters,
        scoped_paths: list[str] | None = None,
    ) -> None:
        tenant_id = project.tenant_id
        project_id = project.project_id
        with self._unit_of_work.read() as repos:
            if scoped_paths is None:
                project_index: ProjectIndex = repos.project_index.build(tenant_id, project_id)
            else:
                project_index = repos.project_index.build_scoped(
                    tenant_id,
                    project_id,
                    paths=scoped_paths,
                    include_known_paths=True,
                )

        source_to_path: dict[str, str] = {}
        for extraction in context.values():
            for symbol in extraction.symbols:
                source_to_path[
                    symbol_id(
                        tenant_id,
                        project_id,
                        extraction.relative_path,
                        symbol.kind,
                        symbol.qualified_name,
                    )
                ] = extraction.relative_path

        edges_by_path: dict[str, list[ResolvedEdge]] = {}
        unresolved_by_path: dict[str, list[UnresolvedReference]] = {}
        groups: list[tuple[ReferenceResolver, list[ExtractionResult]]] = []
        for path in sorted(context):
            extraction = context[path]
            resolver = self._resolvers.resolver_for(extraction.language)
            for existing_resolver, items in groups:
                if existing_resolver is resolver:
                    items.append(extraction)
                    break
            else:
                groups.append((resolver, [extraction]))
        for resolver, items in groups:
            result: ResolutionResult = resolver.resolve(tuple(items), project_index)
            for edge in result.edges:
                source_path = source_to_path.get(edge.source_symbol_id)
                if source_path is not None:
                    edges_by_path.setdefault(source_path, []).append(edge)
            for reference in result.unresolved:
                source_path = source_to_path.get(reference.source_symbol_id)
                if source_path is not None:
                    unresolved_by_path.setdefault(source_path, []).append(reference)

        for path in resolution_targets:
            extraction = context[path]
            edges = tuple(edges_by_path.get(path, ()))
            unresolved = tuple(unresolved_by_path.get(path, ()))
            with self._unit_of_work.transaction() as repos:
                replace_counts = repos.symbols.replace_file_derived(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    relative_path=path,
                    symbols=extraction.symbols,
                    edges=edges,
                    unresolved=unresolved,
                )
                repos.files.set_resolution_pending(tenant_id, project_id, path, pending=False)
            counters.edges += replace_counts.edges
            counters.unresolved += replace_counts.unresolved
            if path not in already_stored:
                counters.symbols += replace_counts.symbols
                counters.duplicates_dropped += replace_counts.duplicates_dropped
                counters.unsupported_constructs += extraction.unsupported_constructs

    # -- run completion ------------------------------------------------------

    def _finish(
        self,
        project: RegisteredProject,
        kind: IndexRunKind,
        run_id: str,
        started: datetime,
        counters: _Counters,
        error_files: list[tuple[str, str]],
        skipped_entries: list[SkippedEntry],
    ) -> IndexRunResult:
        finished = self._clock.now()
        finished_at = _iso(finished)
        duration = max((_as_utc(finished) - _as_utc(started)).total_seconds(), 0.0)
        partial = counters.errors > 0 or counters.mid_run_skips > 0
        status = IndexRunStatus.PARTIAL if partial else IndexRunStatus.SUCCEEDED
        summary_parts: list[str] = []
        if counters.errors:
            details = "; ".join(f"{path} ({file_status})" for path, file_status in error_files)
            summary_parts.append(f"{counters.errors} file(s) with errors: {details}")
        if counters.mid_run_skips:
            summary_parts.append(f"{counters.mid_run_skips} file(s) skipped mid-run")
        error_summary = "; ".join(summary_parts) if summary_parts else None
        counts = counters.freeze()
        duration_ms = max(round(duration * 1000), 0)
        with self._unit_of_work.transaction() as repos:
            repos.runs.finish_run(
                run_id=run_id,
                tenant_id=project.tenant_id,
                project_id=project.project_id,
                status=status.value,
                finished_at=finished_at,
                counts=counts,
                error_summary=error_summary,
                duration_ms=duration_ms,
            )
        invalidate_freshness_cache(project.tenant_id, project.project_id)
        return IndexRunResult(
            run_id=run_id,
            tenant_id=project.tenant_id,
            project_id=project.project_id,
            kind=kind,
            status=status,
            started_at=_iso(started),
            finished_at=finished_at,
            duration_seconds=duration,
            counts=counts,
            error_summary=error_summary,
            skipped_entries=tuple(skipped_entries),
            error_files=tuple(error_files),
        )
