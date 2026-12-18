"""Read-only deterministic file discovery under an authorized root (S12, D5)."""

import fnmatch
import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath

from pathspec import PathSpec
from pathspec.pattern import Pattern

from mnemora.code_intel.filesystem import (
    DirectoryEntry,
    EntryKind,
    RepositoryFileSystem,
)
from mnemora.code_intel.kinds import Language, language_for_path
from mnemora.code_intel.registration import (
    PathContainmentError,
    RegisteredProject,
    is_within_root,
    resolve_contained_path,
)

DEFAULT_MAX_FILE_BYTES = 1024 * 1024
DEFAULT_MAX_LINE_BYTES = 2000
# Ignore files are read whole into memory to build a PathSpec; cap them at
# 256 KiB so a hostile or generated .gitignore/.mnemoraignore cannot exhaust
# memory. Oversize ignore files are skipped and counted, never fully read.
DEFAULT_MAX_IGNORE_FILE_BYTES = 256 * 1024
EXCLUDED_DIRECTORIES = frozenset({".git", "node_modules", ".venv", "dist", "build", "vendor"})
_SECRET_FILE_PATTERNS = (".env*", "*.pem", "*.key", "id_rsa*", "*.p12", "*.pfx", "auth.json")
_SECRET_DIRECTORY_NAME = "secrets"
_IGNORE_FILE_NAMES = (".gitignore", ".mnemoraignore")


class SkipReason(StrEnum):
    """Deterministic reason why a path was not discovered (S12, D5)."""

    EXCLUDED_DIRECTORY = "excluded_directory"
    SECRET_FILE = "secret_file"
    IGNORED_BY_GITIGNORE = "ignored_by_gitignore"
    IGNORED_BY_MNEMORAIGNORE = "ignored_by_mnemoraignore"
    SYMLINK_OUTSIDE_ROOT = "symlink_outside_root"
    SYMLINK_NOT_FOLLOWED = "symlink_not_followed"
    BINARY_FILE = "binary_file"
    MINIFIED_OR_GENERATED = "minified_or_generated"
    UNSUPPORTED_LANGUAGE = "unsupported_language"
    LANGUAGE_NOT_ENABLED = "language_not_enabled"
    TOO_LARGE = "too_large"
    UNSUPPORTED_ENTRY = "unsupported_entry"
    IGNORE_FILE_TOO_LARGE = "ignore_file_too_large"
    UNREADABLE = "unreadable"
    VANISHED = "vanished"


def _skip_reason_for_oserror(error: OSError) -> SkipReason:
    """Map a filesystem error to a deterministic skip reason."""
    if isinstance(error, FileNotFoundError):
        return SkipReason.VANISHED
    return SkipReason.UNREADABLE


def _close_stream(stream: object) -> None:
    close = getattr(stream, "close", None)
    if callable(close):
        close()


def is_secret_repository_path(relative_path: str) -> bool:
    """Return True for D5 secret-looking names that must never be read."""
    parts = relative_path.split("/")
    if any(part.lower() == _SECRET_DIRECTORY_NAME for part in parts):
        return True
    name = parts[-1].lower()
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in _SECRET_FILE_PATTERNS)


@dataclass(frozen=True, slots=True)
class DiscoveredFile:
    """A candidate source file with its streamed content hash and metadata."""

    relative_path: str
    language: Language
    size: int
    sha256: str
    mtime_ns: int


@dataclass(frozen=True, slots=True)
class SkippedEntry:
    """A path skipped during discovery and the rule that skipped it."""

    relative_path: str
    reason: SkipReason


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    """Deterministic discovery outcome: sorted files and sorted skips."""

    files: tuple[DiscoveredFile, ...]
    skipped: tuple[SkippedEntry, ...]

    @property
    def skip_counts(self) -> dict[SkipReason, int]:
        counts: dict[SkipReason, int] = {}
        for entry in self.skipped:
            counts[entry.reason] = counts.get(entry.reason, 0) + 1
        return counts


@dataclass(frozen=True, slots=True)
class _IgnoreMatcher:
    base: str
    reason: SkipReason
    spec: PathSpec[Pattern]

    def matches(self, relative_path: str, *, is_directory: bool) -> bool:
        if self.base:
            if not relative_path.startswith(self.base + "/"):
                return False
            local = relative_path[len(self.base) + 1 :]
        else:
            local = relative_path
        if not local:
            return False
        candidate = local + "/" if is_directory else local
        return bool(self.spec.match_file(candidate))


class FileDiscovery:
    """Walks an authorized root without following symlinks or reading secrets."""

    def __init__(
        self,
        file_system: RepositoryFileSystem,
        *,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        max_line_bytes: int = DEFAULT_MAX_LINE_BYTES,
        max_ignore_file_bytes: int = DEFAULT_MAX_IGNORE_FILE_BYTES,
    ) -> None:
        if max_file_bytes <= 0:
            raise ValueError("max_file_bytes must be positive")
        if max_line_bytes <= 0:
            raise ValueError("max_line_bytes must be positive")
        if max_ignore_file_bytes <= 0:
            raise ValueError("max_ignore_file_bytes must be positive")
        self._file_system = file_system
        self._max_file_bytes = max_file_bytes
        self._max_line_bytes = max_line_bytes
        self._max_ignore_file_bytes = max_ignore_file_bytes

    def discover(self, project: RegisteredProject) -> DiscoveryResult:
        files: list[DiscoveredFile] = []
        skipped: list[SkippedEntry] = []
        matchers = self._root_matchers(project)
        self._walk(project, "", matchers, files, skipped)
        files.sort(key=lambda item: item.relative_path)
        skipped.sort(key=lambda item: (item.relative_path, item.reason.value))
        return DiscoveryResult(files=tuple(files), skipped=tuple(skipped))

    def _root_matchers(self, project: RegisteredProject) -> tuple[_IgnoreMatcher, ...]:
        if not project.extra_ignores:
            return ()
        spec = PathSpec.from_lines("gitignore", project.extra_ignores)
        matcher = _IgnoreMatcher(
            base="",
            reason=SkipReason.IGNORED_BY_MNEMORAIGNORE,
            spec=spec,
        )
        return (matcher,)

    def _walk(
        self,
        project: RegisteredProject,
        directory_relative: str,
        inherited: tuple[_IgnoreMatcher, ...],
        files: list[DiscoveredFile],
        skipped: list[SkippedEntry],
    ) -> None:
        directory_path = (
            project.canonical_root
            if not directory_relative
            else str(PurePosixPath(project.canonical_root) / directory_relative)
        )
        try:
            entries = self._file_system.list_directory(directory_path)
        except OSError as error:
            if not directory_relative:
                # The authorized root itself could not be listed; there is no
                # relative path to skip and no walk to continue.
                raise
            skipped.append(SkippedEntry(directory_relative, _skip_reason_for_oserror(error)))
            return
        local_matchers = self._load_local_matchers(project, directory_relative, entries, skipped)
        active = (*inherited, *local_matchers)
        for entry in entries:
            relative_path = self._join(directory_relative, entry.name)
            if (
                entry.kind is EntryKind.FILE
                and entry.name in _IGNORE_FILE_NAMES
                and not is_secret_repository_path(relative_path)
            ):
                continue
            if entry.kind is EntryKind.SYMLINK:
                self._skip_symlink(project, relative_path, skipped)
                continue
            if entry.kind is EntryKind.DIRECTORY:
                self._handle_directory(project, relative_path, entry, active, files, skipped)
                continue
            if entry.kind is not EntryKind.FILE:
                skipped.append(SkippedEntry(relative_path, SkipReason.UNSUPPORTED_ENTRY))
                continue
            self._handle_file(project, relative_path, entry, active, files, skipped)

    def _load_local_matchers(
        self,
        project: RegisteredProject,
        directory_relative: str,
        entries: Sequence[DirectoryEntry],
        skipped: list[SkippedEntry],
    ) -> tuple[_IgnoreMatcher, ...]:
        matchers: list[_IgnoreMatcher] = []
        for entry in entries:
            if entry.kind is not EntryKind.FILE or entry.name not in _IGNORE_FILE_NAMES:
                continue
            relative_path = self._join(directory_relative, entry.name)
            if is_secret_repository_path(relative_path):
                continue
            if entry.size > self._max_ignore_file_bytes:
                skipped.append(SkippedEntry(relative_path, SkipReason.IGNORE_FILE_TOO_LARGE))
                continue
            lines = self._read_ignore_lines(project, relative_path, skipped)
            if lines is None:
                continue
            reason = (
                SkipReason.IGNORED_BY_GITIGNORE
                if entry.name == ".gitignore"
                else SkipReason.IGNORED_BY_MNEMORAIGNORE
            )
            matchers.append(
                _IgnoreMatcher(
                    base=directory_relative,
                    reason=reason,
                    spec=PathSpec.from_lines("gitignore", lines),
                )
            )
        return tuple(matchers)

    def _read_ignore_lines(
        self,
        project: RegisteredProject,
        relative_path: str,
        skipped: list[SkippedEntry],
    ) -> list[str] | None:
        """Read an ignore file with a hard byte cap, returning None when skipped."""
        try:
            resolved = resolve_contained_path(
                project.canonical_root, relative_path, self._file_system
            )
        except PathContainmentError:
            skipped.append(SkippedEntry(relative_path, SkipReason.SYMLINK_OUTSIDE_ROOT))
            return None
        except OSError as error:
            skipped.append(SkippedEntry(relative_path, _skip_reason_for_oserror(error)))
            return None
        buffer = bytearray()
        try:
            stream = self._file_system.read_chunks(resolved)
        except OSError as error:
            skipped.append(SkippedEntry(relative_path, _skip_reason_for_oserror(error)))
            return None
        try:
            for chunk in stream:
                buffer.extend(chunk)
                if len(buffer) > self._max_ignore_file_bytes:
                    _close_stream(stream)
                    skipped.append(SkippedEntry(relative_path, SkipReason.IGNORE_FILE_TOO_LARGE))
                    return None
        except OSError as error:
            _close_stream(stream)
            skipped.append(SkippedEntry(relative_path, _skip_reason_for_oserror(error)))
            return None
        return bytes(buffer).decode("utf-8", errors="replace").splitlines()

    def _skip_symlink(
        self,
        project: RegisteredProject,
        relative_path: str,
        skipped: list[SkippedEntry],
    ) -> None:
        candidate = str(PurePosixPath(project.canonical_root) / relative_path)
        try:
            resolved = self._file_system.canonicalize(candidate)
        except OSError as error:
            skipped.append(SkippedEntry(relative_path, _skip_reason_for_oserror(error)))
            return
        reason = (
            SkipReason.SYMLINK_NOT_FOLLOWED
            if is_within_root(project.canonical_root, resolved)
            else SkipReason.SYMLINK_OUTSIDE_ROOT
        )
        skipped.append(SkippedEntry(relative_path, reason))

    def _handle_directory(
        self,
        project: RegisteredProject,
        relative_path: str,
        entry: DirectoryEntry,
        matchers: tuple[_IgnoreMatcher, ...],
        files: list[DiscoveredFile],
        skipped: list[SkippedEntry],
    ) -> None:
        if entry.name in EXCLUDED_DIRECTORIES:
            skipped.append(SkippedEntry(relative_path, SkipReason.EXCLUDED_DIRECTORY))
            return
        matched = self._match_ignore(matchers, relative_path, is_directory=True)
        if matched is not None:
            skipped.append(SkippedEntry(relative_path, matched))
            return
        self._walk(project, relative_path, matchers, files, skipped)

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

        resolved = self._resolve_file_path(project, relative_path, skipped)
        if resolved is None:
            return
        digest = hashlib.sha256()
        total = 0
        has_nul = False
        long_line = False
        current_line = 0
        try:
            stream = self._file_system.read_chunks(resolved)
        except OSError as error:
            skipped.append(SkippedEntry(relative_path, _skip_reason_for_oserror(error)))
            return
        try:
            for chunk in stream:
                if b"\x00" in chunk:
                    has_nul = True
                digest.update(chunk)
                total += len(chunk)
                if long_line:
                    continue
                parts = chunk.split(b"\n")
                if len(parts) == 1:
                    current_line += len(parts[0])
                    if current_line > self._max_line_bytes:
                        long_line = True
                    continue
                if current_line + len(parts[0]) > self._max_line_bytes:
                    long_line = True
                for middle in parts[1:-1]:
                    if len(middle) > self._max_line_bytes:
                        long_line = True
                        break
                current_line = len(parts[-1])
                if current_line > self._max_line_bytes:
                    long_line = True
        except OSError as error:
            _close_stream(stream)
            skipped.append(SkippedEntry(relative_path, _skip_reason_for_oserror(error)))
            return

        if has_nul:
            skipped.append(SkippedEntry(relative_path, SkipReason.BINARY_FILE))
            return
        if long_line:
            skipped.append(SkippedEntry(relative_path, SkipReason.MINIFIED_OR_GENERATED))
            return
        files.append(
            DiscoveredFile(
                relative_path=relative_path,
                language=language,
                size=total,
                sha256=digest.hexdigest(),
                mtime_ns=entry.mtime_ns,
            )
        )

    def _resolve_file_path(
        self,
        project: RegisteredProject,
        relative_path: str,
        skipped: list[SkippedEntry],
    ) -> str | None:
        try:
            return resolve_contained_path(project.canonical_root, relative_path, self._file_system)
        except PathContainmentError:
            skipped.append(SkippedEntry(relative_path, SkipReason.SYMLINK_OUTSIDE_ROOT))
            return None
        except OSError as error:
            skipped.append(SkippedEntry(relative_path, _skip_reason_for_oserror(error)))
            return None

    @staticmethod
    def _match_ignore(
        matchers: tuple[_IgnoreMatcher, ...],
        relative_path: str,
        *,
        is_directory: bool,
    ) -> SkipReason | None:
        for matcher in matchers:
            if matcher.matches(relative_path, is_directory=is_directory):
                return matcher.reason
        return None

    @staticmethod
    def _join(directory_relative: str, name: str) -> str:
        return f"{directory_relative}/{name}" if directory_relative else name
