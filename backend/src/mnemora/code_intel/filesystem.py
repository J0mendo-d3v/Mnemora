"""Filesystem port for pure code intelligence services (S12, D5).

The discovery and registration services never touch the filesystem directly;
they depend on this small protocol so tests can inject spies or fakes.

On POSIX hosts reads and directory listings use a descriptor-relative walk:
the canonical root is opened once with `O_RDONLY | O_DIRECTORY | O_NOFOLLOW`
and every path component is then opened relative to its parent descriptor
with `O_NOFOLLOW` (directories also with `O_DIRECTORY`). Opened files are
verified with `fstat` to be regular files living on the same device (`st_dev`)
as the root. Hard links are accepted by policy: a hard link shares the root's
device and inode metadata is not treated as a symlink escape.

When `os.O_NOFOLLOW`, `O_DIRECTORY` or `dir_fd` support is unavailable (for
example on Windows), the implementation falls back to the previous
lstat-based checks (`realpath`/`islink`) plus a final `O_NOFOLLOW` open.
"""

import errno
import os
import stat
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from mnemora.code_intel.paths import validate_relative_path


class EntryKind(StrEnum):
    """Kind of a directory entry observed without following symlinks."""

    FILE = "file"
    DIRECTORY = "directory"
    SYMLINK = "symlink"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    """One entry returned by `list_directory` using lstat-style metadata."""

    name: str
    kind: EntryKind
    size: int = 0
    mtime_ns: int = 0


class RepositoryFileSystem(Protocol):
    """Read-only filesystem operations needed by registration and discovery."""

    def canonicalize(self, path: str) -> str:
        """Return the realpath of `path` without opening it."""
        ...

    def is_directory(self, path: str) -> bool:
        """Return True when `path` exists and is a directory."""
        ...

    def is_symlink(self, path: str) -> bool:
        """Return True when `path` itself is a symlink (lstat, never following)."""
        ...

    def list_directory(self, path: str) -> Sequence[DirectoryEntry]:
        """List `path` without following symlinks, sorted deterministically."""
        ...

    def read_chunks(self, path: str) -> Iterator[bytes]:
        """Stream the bytes of a file, never loading it whole into memory."""
        ...

    def list_directory_in_root(
        self, canonical_root: str, relative_path: str
    ) -> Sequence[DirectoryEntry]:
        """List `relative_path` under `canonical_root` with a rooted walk."""
        ...

    def read_chunks_in_root(self, canonical_root: str, relative_path: str) -> Iterator[bytes]:
        """Stream `relative_path` under `canonical_root` with a rooted walk."""
        ...


def _dir_fd_walk_supported() -> bool:
    """Return True when POSIX dir_fd plus O_NOFOLLOW/O_DIRECTORY are usable."""
    return (
        os.name == "posix"
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "O_DIRECTORY")
        and os.open in getattr(os, "supports_dir_fd", set())
        and os.stat in getattr(os, "supports_dir_fd", set())
        and os.scandir in getattr(os, "supports_fd", set())
    )


def _directory_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _file_flags() -> int:
    return os.O_RDONLY | os.O_NOFOLLOW


def _absolute_parts(path: str) -> list[str]:
    if not os.path.isabs(path):
        raise ValueError(f"path must be absolute: {path!r}")
    parts = path.split("/")
    if any(part in (".", "..") for part in parts):
        raise ValueError(f"path must be canonical without relative segments: {path!r}")
    return [part for part in parts if part]


def _open_directory_component(parent_descriptor: int, part: str) -> int:
    """Open one directory component without following a symlink.

    `O_NOFOLLOW | O_DIRECTORY` can report a symlink as ENOTDIR on some
    platforms, so only on that failure an lstat-style lookup classifies the
    symlink as ELOOP; the descriptor-relative open stays authoritative.
    """
    try:
        return os.open(part, _directory_flags(), dir_fd=parent_descriptor)
    except NotADirectoryError as error:
        try:
            metadata = os.stat(part, dir_fd=parent_descriptor, follow_symlinks=False)
        except OSError:
            raise error from None
        if stat.S_ISLNK(metadata.st_mode):
            raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), part) from error
        raise


def _open_absolute_directory(path: str) -> int:
    """Open an absolute directory component by component without symlinks."""
    parts = _absolute_parts(path)
    descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            next_descriptor = _open_directory_component(descriptor, part)
            os.close(descriptor)
            descriptor = next_descriptor
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _open_relative_directory(root_descriptor: int, relative_path: str) -> int:
    """Open a directory under an already open root descriptor."""
    descriptor = os.dup(root_descriptor)
    if not relative_path:
        return descriptor
    checked = validate_relative_path(relative_path)
    try:
        for part in checked.split("/"):
            next_descriptor = _open_directory_component(descriptor, part)
            os.close(descriptor)
            descriptor = next_descriptor
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _join_rooted_path(canonical_root: str, relative_path: str) -> str:
    checked = validate_relative_path(relative_path)
    return os.path.join(canonical_root, *checked.split("/"))


def _open_relative_file(root_descriptor: int, relative_path: str) -> int:
    """Open a regular file under a root descriptor without following symlinks."""
    checked = validate_relative_path(relative_path)
    parts = checked.split("/")
    parent_descriptor = os.dup(root_descriptor)
    try:
        for part in parts[:-1]:
            next_descriptor = _open_directory_component(parent_descriptor, part)
            os.close(parent_descriptor)
            parent_descriptor = next_descriptor
        file_descriptor = os.open(parts[-1], _file_flags(), dir_fd=parent_descriptor)
    finally:
        os.close(parent_descriptor)
    try:
        _verify_regular_file(file_descriptor, root_descriptor)
    except BaseException:
        os.close(file_descriptor)
        raise
    return file_descriptor


def _open_absolute_file(path: str) -> int:
    """Open a regular file by absolute path without following any symlink."""
    parts = _absolute_parts(path)
    if not parts:
        raise IsADirectoryError(errno.EISDIR, "path is the filesystem root", path)
    parent_descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            next_descriptor = _open_directory_component(parent_descriptor, part)
            os.close(parent_descriptor)
            parent_descriptor = next_descriptor
        file_descriptor = os.open(parts[-1], _file_flags(), dir_fd=parent_descriptor)
    finally:
        os.close(parent_descriptor)
    try:
        file_metadata = os.fstat(file_descriptor)
        if not stat.S_ISREG(file_metadata.st_mode):
            raise OSError(errno.EINVAL, "path is not a regular file", path)
    except BaseException:
        os.close(file_descriptor)
        raise
    return file_descriptor


def _verify_regular_file(file_descriptor: int, root_descriptor: int) -> None:
    """Verify the opened file is regular and on the authorized root device.

    Hard links are intentionally accepted: they live on the same device and
    are not followed through a symlink.
    """
    file_metadata = os.fstat(file_descriptor)
    if not stat.S_ISREG(file_metadata.st_mode):
        raise OSError(errno.EINVAL, "path is not a regular file")
    root_metadata = os.fstat(root_descriptor)
    if file_metadata.st_dev != root_metadata.st_dev:
        raise OSError(errno.EXDEV, "path is outside the authorized root device")


def _scan_descriptor(descriptor: int) -> tuple[DirectoryEntry, ...]:
    entries: list[DirectoryEntry] = []
    iterator = os.scandir(descriptor)
    try:
        for entry in iterator:
            metadata = entry.stat(follow_symlinks=False)
            if entry.is_symlink():
                kind = EntryKind.SYMLINK
            elif entry.is_dir(follow_symlinks=False):
                kind = EntryKind.DIRECTORY
            elif entry.is_file(follow_symlinks=False):
                kind = EntryKind.FILE
            else:
                kind = EntryKind.OTHER
            entries.append(
                DirectoryEntry(
                    name=entry.name,
                    kind=kind,
                    size=metadata.st_size,
                    mtime_ns=metadata.st_mtime_ns,
                )
            )
    finally:
        iterator.close()
    entries.sort(key=lambda item: item.name)
    return tuple(entries)


class LocalFileSystem:
    """`os`-backed `RepositoryFileSystem` used by runtime wiring."""

    chunk_size: int = 65536

    def canonicalize(self, path: str) -> str:
        return os.path.realpath(path)

    def is_directory(self, path: str) -> bool:
        return os.path.isdir(path)

    def is_symlink(self, path: str) -> bool:
        return os.path.islink(path)

    def list_directory(self, path: str) -> tuple[DirectoryEntry, ...]:
        if _dir_fd_walk_supported() and os.path.isabs(path):
            descriptor = _open_absolute_directory(path)
            try:
                return _scan_descriptor(descriptor)
            finally:
                os.close(descriptor)
        entries: list[DirectoryEntry] = []
        with os.scandir(path) as iterator:
            for entry in iterator:
                metadata = entry.stat(follow_symlinks=False)
                if entry.is_symlink():
                    kind = EntryKind.SYMLINK
                elif entry.is_dir(follow_symlinks=False):
                    kind = EntryKind.DIRECTORY
                elif entry.is_file(follow_symlinks=False):
                    kind = EntryKind.FILE
                else:
                    kind = EntryKind.OTHER
                entries.append(
                    DirectoryEntry(
                        name=entry.name,
                        kind=kind,
                        size=metadata.st_size,
                        mtime_ns=metadata.st_mtime_ns,
                    )
                )
        entries.sort(key=lambda item: item.name)
        return tuple(entries)

    def read_chunks(self, path: str) -> Iterator[bytes]:
        if _dir_fd_walk_supported() and os.path.isabs(path):
            descriptor = _open_absolute_file(path)
        else:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as handle:
            while True:
                chunk = handle.read(self.chunk_size)
                if not chunk:
                    break
                yield chunk

    def list_directory_in_root(
        self, canonical_root: str, relative_path: str
    ) -> tuple[DirectoryEntry, ...]:
        if _dir_fd_walk_supported():
            root_descriptor = _open_absolute_directory(canonical_root)
            try:
                descriptor = _open_relative_directory(root_descriptor, relative_path)
                try:
                    return _scan_descriptor(descriptor)
                finally:
                    os.close(descriptor)
            finally:
                os.close(root_descriptor)
        path = _join_rooted_path(canonical_root, relative_path) if relative_path else canonical_root
        return self.list_directory(path)

    def read_chunks_in_root(self, canonical_root: str, relative_path: str) -> Iterator[bytes]:
        checked = validate_relative_path(relative_path)
        if _dir_fd_walk_supported():
            root_descriptor = _open_absolute_directory(canonical_root)
            try:
                descriptor = _open_relative_file(root_descriptor, checked)
            finally:
                os.close(root_descriptor)
        else:
            path = _join_rooted_path(canonical_root, relative_path)
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as handle:
            while True:
                chunk = handle.read(self.chunk_size)
                if not chunk:
                    break
                yield chunk
