"""Cheap freshness check and stale-safe span verification (S9, S11, D8)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from pathlib import PurePosixPath
from threading import Lock

from mnemora.code_intel.discovery import (
    DEFAULT_MAX_FILES_PER_PROJECT,
    DEFAULT_MAX_WALK_ENTRIES,
    DiscoveredFile,
    FileDiscovery,
    ProjectTooLargeError,
    ReadPathRejected,
    SkippedEntry,
    SkipReason,
    _IgnoreMatcher,
    is_secret_repository_path,
    resolve_source_path,
)
from mnemora.code_intel.extraction import SourceSpan
from mnemora.code_intel.filesystem import (
    DirectoryEntry,
    RepositoryFileSystem,
)
from mnemora.code_intel.index_ports import (
    Clock,
    CodeDiscovery,
    CodeUnitOfWork,
    StoredFile,
    StoredRun,
    SystemClock,
    read_source_chunks,
)
from mnemora.code_intel.kinds import language_for_path
from mnemora.code_intel.registration import RegisteredProject

STALE = "STALE"
STALE_MARKER = STALE


class FreshnessStatus(StrEnum):
    """Freshness state reported at query start (D8)."""

    SYNCED = "SYNCED"
    PENDING = "PENDING"
    DEGRADED = "DEGRADED"


@dataclass(frozen=True, slots=True)
class FreshnessReport:
    """Result of a cheap freshness check; never mutates the index."""

    status: FreshnessStatus
    created: int = 0
    modified: int = 0
    deleted: int = 0
    unchanged: int = 0
    skipped: int = 0
    parse_errors: int = 0
    sample_paths: tuple[str, ...] = ()
    last_run: StoredRun | None = None
    reasons: tuple[str, ...] = ()
    cached: bool = False
    age_ms: int = 0


CacheKey = tuple[str, str, str, tuple[str, ...], tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class _FreshnessCacheEntry:
    stored_at: datetime
    report: FreshnessReport


class _ProcessFreshnessCache:
    """Process-wide opt-in freshness cache with TTL and explicit invalidation."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._entries: dict[CacheKey, _FreshnessCacheEntry] = {}

    def get(self, key: CacheKey, *, now: datetime, ttl_ms: int) -> FreshnessReport | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            age_ms = max(0, int((now - entry.stored_at).total_seconds() * 1000))
            if age_ms >= ttl_ms:
                del self._entries[key]
                return None
            return replace(entry.report, cached=True, age_ms=age_ms)

    def put(self, key: CacheKey, *, now: datetime, report: FreshnessReport) -> None:
        with self._lock:
            self._entries[key] = _FreshnessCacheEntry(
                stored_at=now,
                report=replace(report, cached=False, age_ms=0),
            )

    def invalidate(self, tenant_id: str, project_id: str) -> None:
        with self._lock:
            for key in [
                item for item in self._entries if item[0] == tenant_id and item[1] == project_id
            ]:
                del self._entries[key]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_PROCESS_FRESHNESS_CACHE = _ProcessFreshnessCache()


def invalidate_freshness_cache(tenant_id: str, project_id: str) -> None:
    """Drop every cached freshness report for one tenant/project pair."""
    _PROCESS_FRESHNESS_CACHE.invalidate(tenant_id, project_id)


def clear_freshness_cache() -> None:
    """Clear all cached freshness reports (test isolation helper)."""
    _PROCESS_FRESHNESS_CACHE.clear()


def _freshness_cache_key(project: RegisteredProject) -> CacheKey:
    return (
        project.tenant_id,
        project.project_id,
        project.canonical_root,
        tuple(
            sorted(
                language.value if hasattr(language, "value") else str(language)
                for language in project.languages
            )
        ),
        tuple(project.extra_ignores),
    )


class HintFileDiscovery(FileDiscovery):
    """Metadata-only discovery used by freshness: never hashes file content."""

    def _handle_file(
        self,
        project: RegisteredProject,
        relative_path: str,
        entry: DirectoryEntry,
        matchers: tuple[_IgnoreMatcher, ...],
        files: list[DiscoveredFile],
        skipped: list[SkippedEntry],
    ) -> None:
        if is_secret_repository_path(relative_path):
            skipped.append(SkippedEntry(relative_path, SkipReason.SECRET_FILE))
            return
        matched = self._match_ignore(matchers, relative_path, is_directory=False)
        if matched is not None:
            skipped.append(SkippedEntry(relative_path, matched))
            return
        lowered_name = PurePosixPath(relative_path).name.lower()
        if ".min." in lowered_name or ".generated." in lowered_name:
            skipped.append(SkippedEntry(relative_path, SkipReason.MINIFIED_OR_GENERATED))
            return
        language = language_for_path(relative_path)
        if language is None:
            skipped.append(SkippedEntry(relative_path, SkipReason.UNSUPPORTED_LANGUAGE))
            return
        if project.languages and language not in project.languages:
            skipped.append(SkippedEntry(relative_path, SkipReason.LANGUAGE_NOT_ENABLED))
            return
        if entry.size > self._max_file_bytes:
            skipped.append(SkippedEntry(relative_path, SkipReason.TOO_LARGE))
            return
        if self._resolve_file_path(project, relative_path, skipped) is None:
            return
        self._ensure_file_capacity(len(files))
        files.append(
            DiscoveredFile(
                relative_path=relative_path,
                language=language,
                size=entry.size,
                sha256="",
                mtime_ns=entry.mtime_ns,
            )
        )


class FreshnessService:
    """Compares discovery hints with stored fingerprints without mutating rows."""

    def __init__(
        self,
        *,
        file_system: RepositoryFileSystem,
        repository: CodeUnitOfWork,
        discovery: CodeDiscovery | None = None,
        max_files_per_project: int = DEFAULT_MAX_FILES_PER_PROJECT,
        max_walk_entries: int = DEFAULT_MAX_WALK_ENTRIES,
        cache_ms: int = 0,
        clock: Clock | None = None,
    ) -> None:
        if cache_ms < 0:
            raise ValueError("cache_ms must be non-negative")
        self._file_system = file_system
        self._repository = repository
        self._cache_ms = cache_ms
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._discovery: CodeDiscovery = (
            discovery
            if discovery is not None
            else HintFileDiscovery(
                file_system,
                max_files_per_project=max_files_per_project,
                max_walk_entries=max_walk_entries,
            )
        )

    def invalidate(self, project: RegisteredProject) -> None:
        """Invalidate cached freshness reports for one project."""
        _PROCESS_FRESHNESS_CACHE.invalidate(project.tenant_id, project.project_id)

    def check(self, project: RegisteredProject, *, strict_limits: bool = False) -> FreshnessReport:
        """Return SYNCED, PENDING or DEGRADED with counts and last run info."""
        use_cache = self._cache_ms > 0
        key = _freshness_cache_key(project)
        now = self._clock.now()
        if use_cache and not strict_limits:
            cached = _PROCESS_FRESHNESS_CACHE.get(key, now=now, ttl_ms=self._cache_ms)
            if cached is not None:
                return cached
        report = self._check_live(project, strict_limits=strict_limits)
        if use_cache:
            _PROCESS_FRESHNESS_CACHE.put(key, now=now, report=report)
        return report

    def _check_live(
        self, project: RegisteredProject, *, strict_limits: bool = False
    ) -> FreshnessReport:
        """Perform the live discovery comparison without consulting the cache."""
        with self._repository.read() as repos:
            stored_list = repos.files.list_files(project.tenant_id, project.project_id)
            last_runs = repos.runs.list_runs(project.tenant_id, project.project_id, limit=1)
        stored: dict[str, StoredFile] = {item.relative_path: item for item in stored_list}
        last_run = last_runs[0] if last_runs else None
        try:
            discovery = self._discovery.discover(project)
        except ProjectTooLargeError:
            if strict_limits:
                raise
            return FreshnessReport(
                status=FreshnessStatus.DEGRADED,
                last_run=last_run,
                reasons=("walk_limit_exceeded",),
            )
        except OSError as exc:
            return FreshnessReport(
                status=FreshnessStatus.DEGRADED,
                last_run=last_run,
                reasons=(f"discovery_failed:{exc}",),
            )

        discovered = {item.relative_path: item for item in discovery.files}
        created_paths: list[str] = []
        modified_paths: list[str] = []
        deleted_paths: list[str] = []
        unchanged = 0
        unreadable: list[str] = []
        for path in sorted(discovered):
            file = discovered[path]
            existing = stored.get(path)
            if existing is None:
                created_paths.append(path)
                continue
            hint_matches = (
                existing.size == file.size
                and existing.mtime_ns is not None
                and existing.mtime_ns == file.mtime_ns
            )
            if hint_matches:
                unchanged += 1
                continue
            digest = self._hash_current(project, path)
            if digest is None:
                unreadable.append(path)
                continue
            if digest == existing.sha256:
                unchanged += 1
            else:
                modified_paths.append(path)
        for path in sorted(set(stored) - set(discovered)):
            deleted_paths.append(path)

        parse_errors = sum(
            1 for item in stored.values() if item.status in ("PARSE_ERROR", "PARTIAL")
        )
        stored_skipped = [item for item in stored.values() if item.status.startswith("SKIPPED_")]
        pending_resolution = [item for item in stored.values() if item.resolution_pending]
        hard_discovery_skips = [
            entry
            for entry in discovery.skipped
            if entry.reason in (SkipReason.UNREADABLE, SkipReason.VANISHED)
        ]
        reasons: list[str] = []
        if parse_errors:
            reasons.append(f"parse_errors:{parse_errors}")
        if pending_resolution:
            reasons.append(f"resolution_pending:{len(pending_resolution)}")
        if stored_skipped:
            reasons.append(f"skipped_files:{len(stored_skipped)}")
        if hard_discovery_skips:
            reasons.append(f"discovery_skipped:{len(hard_discovery_skips)}")
        if unreadable:
            reasons.append(f"unreadable:{len(unreadable)}")
        if last_run is not None:
            if last_run.status == "FAILED":
                reasons.append("last_run_failed")
            elif last_run.status == "PARTIAL" or (
                last_run.status == "SUCCEEDED" and last_run.error_summary is not None
            ):
                reasons.append("last_run_partial")

        if reasons:
            status = FreshnessStatus.DEGRADED
        elif created_paths or modified_paths or deleted_paths:
            status = FreshnessStatus.PENDING
        else:
            status = FreshnessStatus.SYNCED
        sample_paths = tuple(sorted({*created_paths, *modified_paths, *deleted_paths}))[:10]
        return FreshnessReport(
            status=status,
            created=len(created_paths),
            modified=len(modified_paths),
            deleted=len(deleted_paths),
            unchanged=unchanged,
            skipped=len(stored_skipped) + len(hard_discovery_skips),
            parse_errors=parse_errors,
            sample_paths=sample_paths,
            last_run=last_run,
            reasons=tuple(reasons),
        )

    def verify_span_text(
        self,
        project: RegisteredProject,
        relative_path: str,
        span: SourceSpan,
    ) -> str:
        """Return current lines for `span`, or STALE when content changed/vanished."""
        with self._repository.read() as repos:
            stored = repos.files.get_file(project.tenant_id, project.project_id, relative_path)
        if stored is None:
            return STALE
        try:
            resolved = resolve_source_path(project, relative_path, self._file_system)
        except (ReadPathRejected, ValueError, OSError):
            return STALE
        chunks: list[bytes] = []
        try:
            for chunk in read_source_chunks(
                self._file_system, project.canonical_root, relative_path, resolved
            ):
                chunks.append(chunk)
        except OSError:
            return STALE
        content = b"".join(chunks)
        if hashlib.sha256(content).hexdigest() != stored.sha256:
            return STALE
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            return STALE
        lines = text.split("\n")
        if span.start_line < 1 or span.end_line > len(lines):
            return STALE
        if span.end_line < span.start_line:
            return STALE
        return "\n".join(lines[span.start_line - 1 : span.end_line])

    def _hash_current(self, project: RegisteredProject, relative_path: str) -> str | None:
        try:
            resolved = resolve_source_path(project, relative_path, self._file_system)
        except (ReadPathRejected, ValueError, OSError):
            return None
        digest = hashlib.sha256()
        try:
            for chunk in read_source_chunks(
                self._file_system, project.canonical_root, relative_path, resolved
            ):
                digest.update(chunk)
        except OSError:
            return None
        return digest.hexdigest()
