"""Filesystem port for pure code intelligence services (S12, D5).

The discovery and registration services never touch the filesystem directly;
they depend on this small protocol so tests can inject spies or fakes.
"""

import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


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
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as handle:
            while True:
                chunk = handle.read(self.chunk_size)
                if not chunk:
                    break
                yield chunk
