"""Regression tests for ignore-file size caps and filesystem error tolerance.

Covers R1-002 (oversize ignore files) and R3/R4 filesystem race and errors
during discovery (items 4 and 5).
"""

import os
from collections.abc import Iterable, Sequence
from pathlib import Path

import pytest

from mnemora.code_intel.discovery import (
    DEFAULT_MAX_IGNORE_FILE_BYTES,
    FileDiscovery,
    SkippedEntry,
    SkipReason,
)
from mnemora.code_intel.filesystem import DirectoryEntry, EntryKind, LocalFileSystem
from mnemora.code_intel.registration import ProjectRegistration

TENANT = "default"
PROJECT = "proj-1"
ROOT = "/repo"


def _file(name: str, *, size: int = 16, mtime_ns: int = 1) -> DirectoryEntry:
    return DirectoryEntry(name=name, kind=EntryKind.FILE, size=size, mtime_ns=mtime_ns)


def _directory(name: str) -> DirectoryEntry:
    return DirectoryEntry(name=name, kind=EntryKind.DIRECTORY, size=0, mtime_ns=1)


class FakeFileSystem:
    """In-memory `RepositoryFileSystem` that can raise OSError per path."""

    def __init__(self) -> None:
        self.directories: dict[str, list[DirectoryEntry]] = {}
        self.contents: dict[str, bytes] = {}
        self.list_errors: dict[str, OSError] = {}
        self.read_errors: dict[str, OSError] = {}
        self.read_errors_after_first_chunk: dict[str, OSError] = {}
        self.canonical_errors: dict[str, OSError] = {}
        self.canonical_overrides: dict[str, str] = {}
        self.reads: list[str] = []
        self.chunks_read: dict[str, int] = {}
        self.chunk_size = 512

    def canonicalize(self, path: str) -> str:
        if path in self.canonical_errors:
            raise self.canonical_errors[path]
        return self.canonical_overrides.get(path, path)

    def is_directory(self, path: str) -> bool:
        return path in self.directories

    def is_symlink(self, path: str) -> bool:
        return False

    def list_directory(self, path: str) -> Sequence[DirectoryEntry]:
        if path in self.list_errors:
            raise self.list_errors[path]
        return tuple(self.directories.get(path, ()))

    def read_chunks(self, path: str) -> Iterable[bytes]:
        self.reads.append(path)
        if path in self.read_errors:
            raise self.read_errors[path]
        data = self.contents.get(path, b"")
        size = self.chunk_size
        for index in range(0, len(data), size):
            if index > 0 and path in self.read_errors_after_first_chunk:
                raise self.read_errors_after_first_chunk[path]
            self.chunks_read[path] = self.chunks_read.get(path, 0) + 1
            yield data[index : index + size]
        if path in self.read_errors_after_first_chunk:
            raise self.read_errors_after_first_chunk[path]


def _register(file_system: FakeFileSystem):
    return ProjectRegistration(file_system).register(
        tenant_id=TENANT, project_id=PROJECT, root=ROOT
    )


def test_oversize_ignore_file_is_skipped_counted_and_never_read() -> None:
    file_system = FakeFileSystem()
    file_system.directories[ROOT] = [
        _file(".gitignore", size=DEFAULT_MAX_IGNORE_FILE_BYTES + 1),
        _file(".mnemoraignore", size=DEFAULT_MAX_IGNORE_FILE_BYTES + 7),
        _file("keep.py"),
    ]
    file_system.contents[f"{ROOT}/keep.py"] = b"VALUE = 1\n"
    file_system.read_errors[f"{ROOT}/.gitignore"] = AssertionError("oversize ignore file read")
    file_system.read_errors[f"{ROOT}/.mnemoraignore"] = AssertionError("oversize ignore file read")

    result = FileDiscovery(file_system).discover(_register(file_system))

    assert [item.relative_path for item in result.files] == ["keep.py"]
    assert result.skipped == (
        SkippedEntry(".gitignore", SkipReason.IGNORE_FILE_TOO_LARGE),
        SkippedEntry(".mnemoraignore", SkipReason.IGNORE_FILE_TOO_LARGE),
    )
    assert result.skip_counts == {SkipReason.IGNORE_FILE_TOO_LARGE: 2}
    assert file_system.reads == [f"{ROOT}/keep.py"]


def test_ignore_file_at_cap_is_read_and_applied() -> None:
    file_system = FakeFileSystem()
    patterns = b"ignored.py\n"
    padded = patterns + b"#" * (DEFAULT_MAX_IGNORE_FILE_BYTES - len(patterns))
    file_system.directories[ROOT] = [
        _file(".gitignore", size=DEFAULT_MAX_IGNORE_FILE_BYTES),
        _file("ignored.py"),
        _file("kept.py"),
    ]
    file_system.contents[f"{ROOT}/.gitignore"] = padded
    file_system.contents[f"{ROOT}/ignored.py"] = b"IGNORED = 1\n"
    file_system.contents[f"{ROOT}/kept.py"] = b"KEPT = 1\n"

    result = FileDiscovery(file_system).discover(_register(file_system))

    assert [item.relative_path for item in result.files] == ["kept.py"]
    assert result.skipped == (SkippedEntry("ignored.py", SkipReason.IGNORED_BY_GITIGNORE),)
    assert f"{ROOT}/.gitignore" in file_system.reads


def test_ignore_file_oversize_by_content_is_stream_capped() -> None:
    file_system = FakeFileSystem()
    file_system.chunk_size = 512
    # Metadata claims a small file, but the streamed content is larger than the cap.
    file_system.directories[ROOT] = [
        _file(".gitignore", size=4),
        _file("kept.py"),
    ]
    file_system.contents[f"{ROOT}/.gitignore"] = b"a" * 8192
    file_system.contents[f"{ROOT}/kept.py"] = b"KEPT = 1\n"

    result = FileDiscovery(file_system, max_ignore_file_bytes=1024).discover(_register(file_system))

    assert result.skipped == (SkippedEntry(".gitignore", SkipReason.IGNORE_FILE_TOO_LARGE),)
    assert [item.relative_path for item in result.files] == ["kept.py"]
    # 1024 bytes cap with 512-byte chunks: the walk stops after the chunk that
    # crosses the cap instead of consuming the whole 16-chunk stream.
    assert file_system.chunks_read[f"{ROOT}/.gitignore"] == 3


def _write_sparse_ignore_file(path: Path, size: int) -> None:
    with path.open("wb") as handle:
        handle.write(b"ignored.py\n")
        handle.truncate(size)


class _SpyLocalFileSystem:
    """Delegates to LocalFileSystem while recording every opened path."""

    def __init__(self) -> None:
        self._inner = LocalFileSystem()
        self.reads: list[str] = []

    def canonicalize(self, path: str) -> str:
        return self._inner.canonicalize(path)

    def is_directory(self, path: str) -> bool:
        return self._inner.is_directory(path)

    def is_symlink(self, path: str) -> bool:
        return self._inner.is_symlink(path)

    def list_directory(self, path: str) -> tuple[DirectoryEntry, ...]:
        return self._inner.list_directory(path)

    def read_chunks(self, path: str) -> Iterable[bytes]:
        self.reads.append(path)
        return self._inner.read_chunks(path)


def test_sparse_oversize_gitignore_on_disk_is_never_read(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".gitignore").write_bytes(b"ignored.py\n")
    _write_sparse_ignore_file(root / ".gitignore", DEFAULT_MAX_IGNORE_FILE_BYTES + 1024)
    (root / "ignored.py").write_text("IGNORED = 1\n", encoding="utf-8")
    (root / "kept.py").write_text("KEPT = 1\n", encoding="utf-8")
    spy = _SpyLocalFileSystem()
    registered = ProjectRegistration(spy).register(
        tenant_id=TENANT, project_id=PROJECT, root=str(root)
    )

    result = FileDiscovery(spy).discover(registered)

    assert [item.relative_path for item in result.files] == ["ignored.py", "kept.py"]
    assert result.skipped == (SkippedEntry(".gitignore", SkipReason.IGNORE_FILE_TOO_LARGE),)
    assert result.skip_counts == {SkipReason.IGNORE_FILE_TOO_LARGE: 1}
    resolved_root = root.resolve()
    read_suffixes = {Path(path).relative_to(resolved_root).as_posix() for path in spy.reads}
    assert read_suffixes == {"ignored.py", "kept.py"}


def test_unreadable_directory_is_skipped_and_walk_continues() -> None:
    file_system = FakeFileSystem()
    file_system.directories[ROOT] = [
        _directory("blocked"),
        _directory("ok"),
        _file("root_file.py"),
    ]
    file_system.directories[f"{ROOT}/blocked"] = [_file("hidden.py")]
    file_system.directories[f"{ROOT}/ok"] = [_file("mod.py")]
    file_system.list_errors[f"{ROOT}/blocked"] = PermissionError("permission denied")
    file_system.contents[f"{ROOT}/ok/mod.py"] = b"OK = 1\n"
    file_system.contents[f"{ROOT}/root_file.py"] = b"ROOT = 1\n"

    first = FileDiscovery(file_system).discover(_register(file_system))
    second = FileDiscovery(file_system).discover(_register(file_system))

    assert first == second
    assert [item.relative_path for item in first.files] == ["ok/mod.py", "root_file.py"]
    assert first.skipped == (SkippedEntry("blocked", SkipReason.UNREADABLE),)
    assert first.skip_counts == {SkipReason.UNREADABLE: 1}


def test_vanished_directory_and_vanished_file_are_skipped() -> None:
    file_system = FakeFileSystem()
    file_system.directories[ROOT] = [
        _directory("gone_dir"),
        _file("gone.py"),
        _file("kept.py"),
    ]
    file_system.list_errors[f"{ROOT}/gone_dir"] = FileNotFoundError("vanished")
    file_system.contents[f"{ROOT}/kept.py"] = b"KEPT = 1\n"
    file_system.read_errors[f"{ROOT}/gone.py"] = FileNotFoundError("vanished")

    result = FileDiscovery(file_system).discover(_register(file_system))

    assert [item.relative_path for item in result.files] == ["kept.py"]
    assert result.skipped == (
        SkippedEntry("gone.py", SkipReason.VANISHED),
        SkippedEntry("gone_dir", SkipReason.VANISHED),
    )
    assert result.skip_counts == {SkipReason.VANISHED: 2}


def test_file_read_error_mid_stream_and_canonicalize_error_are_skipped() -> None:
    file_system = FakeFileSystem()
    file_system.directories[ROOT] = [
        _file("mid_fail.py"),
        _file("unreadable.py"),
        _file("vanished_realpath.py"),
        _file("kept.py"),
    ]
    file_system.contents[f"{ROOT}/mid_fail.py"] = b"A = 1\n" * 400
    file_system.read_errors_after_first_chunk[f"{ROOT}/mid_fail.py"] = PermissionError(
        "read failed"
    )
    file_system.read_errors[f"{ROOT}/unreadable.py"] = PermissionError("denied")
    file_system.canonical_errors[f"{ROOT}/vanished_realpath.py"] = FileNotFoundError("gone")
    file_system.contents[f"{ROOT}/kept.py"] = b"KEPT = 1\n"

    first = FileDiscovery(file_system).discover(_register(file_system))
    second = FileDiscovery(file_system).discover(_register(file_system))

    assert first == second
    assert [item.relative_path for item in first.files] == ["kept.py"]
    assert first.skipped == (
        SkippedEntry("mid_fail.py", SkipReason.UNREADABLE),
        SkippedEntry("unreadable.py", SkipReason.UNREADABLE),
        SkippedEntry("vanished_realpath.py", SkipReason.VANISHED),
    )


def test_symlink_race_outside_root_is_skipped_not_fatal() -> None:
    file_system = FakeFileSystem()
    file_system.directories[ROOT] = [
        _file("raced.py"),
        _file("kept.py"),
    ]
    file_system.canonical_overrides[f"{ROOT}/raced.py"] = "/outside/raced.py"
    file_system.contents[f"{ROOT}/kept.py"] = b"KEPT = 1\n"

    result = FileDiscovery(file_system).discover(_register(file_system))

    assert [item.relative_path for item in result.files] == ["kept.py"]
    assert result.skipped == (SkippedEntry("raced.py", SkipReason.SYMLINK_OUTSIDE_ROOT),)


def test_injected_oserror_does_not_abort_walk() -> None:
    file_system = FakeFileSystem()
    file_system.directories[ROOT] = [
        _directory("blocked"),
        _file("unreadable.py"),
        _file("kept.py"),
    ]
    file_system.directories[f"{ROOT}/blocked"] = [_file("hidden.py")]
    file_system.list_errors[f"{ROOT}/blocked"] = OSError("injected I/O failure")
    file_system.read_errors[f"{ROOT}/unreadable.py"] = OSError("injected read failure")
    file_system.contents[f"{ROOT}/kept.py"] = b"KEPT = 1\n"

    result = FileDiscovery(file_system).discover(_register(file_system))

    assert [item.relative_path for item in result.files] == ["kept.py"]
    assert result.skipped == (
        SkippedEntry("blocked", SkipReason.UNREADABLE),
        SkippedEntry("unreadable.py", SkipReason.UNREADABLE),
    )


@pytest.mark.skipif(
    os.name != "posix" or os.geteuid() == 0,
    reason="requires non-root POSIX permissions",
)
def test_local_filesystem_chmod_000_directory_is_skipped(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    blocked = root / "blocked"
    blocked.mkdir()
    (blocked / "secret.py").write_text("HIDDEN = 1\n", encoding="utf-8")
    (root / "kept.py").write_text("KEPT = 1\n", encoding="utf-8")
    os.chmod(blocked, 0o000)
    try:
        registered = ProjectRegistration(LocalFileSystem()).register(
            tenant_id=TENANT, project_id=PROJECT, root=str(root)
        )
        result = FileDiscovery(LocalFileSystem()).discover(registered)
    finally:
        os.chmod(blocked, 0o755)

    assert [item.relative_path for item in result.files] == ["kept.py"]
    assert result.skipped == (SkippedEntry("blocked", SkipReason.UNREADABLE),)


def test_directory_symlink_outside_root_is_never_listed_read_or_indexed(
    tmp_path: Path,
) -> None:
    from code_index_support import FixedClock, build_services, open_database

    root = tmp_path / "repo"
    (root / "app").mkdir(parents=True)
    (root / "app" / "main.py").write_text("def main():\n    return 1\n", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    marker = "OUTSIDE_DIRECTORY_MARKER_93ab"
    (outside / "leak.py").write_text(
        f'def leak():\n    """{marker}"""\n    return 1\n', encoding="utf-8"
    )
    os.symlink(outside, root / "linked")
    spy = _SpyLocalFileSystem()
    registered = ProjectRegistration(spy).register(
        tenant_id=TENANT, project_id=PROJECT, root=str(root)
    )

    discovery = FileDiscovery(spy).discover(registered)

    assert [item.relative_path for item in discovery.files] == ["app/main.py"]
    assert SkippedEntry("linked", SkipReason.SYMLINK_OUTSIDE_ROOT) in discovery.skipped
    assert all(
        "linked" not in Path(path).parts and "outside" not in Path(path).parts for path in spy.reads
    )

    connection = open_database(tmp_path / "index.db")
    try:
        spy.reads.clear()
        indexer, _ = build_services(connection, file_system=spy, clock=FixedClock())
        result = indexer.index(registered)
        assert result.counts.discovered == 1
        assert set(spy.reads) == {str((root / "app" / "main.py").resolve())}
        file_paths = {
            str(row["relative_path"])
            for row in connection.execute("SELECT relative_path FROM code_files").fetchall()
        }
        assert file_paths == {"app/main.py"}
        for table in ("code_symbols", "code_symbol_fts"):
            rows = connection.execute(f"SELECT * FROM {table}").fetchall()
            assert all(marker not in " ".join(str(value) for value in row) for row in rows)
    finally:
        connection.close()
