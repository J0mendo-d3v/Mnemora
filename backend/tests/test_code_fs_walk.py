"""Security tests for descriptor-relative filesystem walks (S12, D5).

These tests build real temporary trees and swap paths at the seam between
`resolve_source_path` (lstat/canonical checks) and the actual open/listing so
intermediate-directory symlink races are exercised for real.
"""

import errno
import os
from collections.abc import Iterable, Sequence
from pathlib import Path

import pytest

from mnemora.code_intel import discovery as discovery_module
from mnemora.code_intel.discovery import FileDiscovery, SkipReason, resolve_source_path
from mnemora.code_intel.filesystem import (
    DirectoryEntry,
    LocalFileSystem,
)
from mnemora.code_intel.registration import ProjectRegistration, RegisteredProject

TENANT = "default"
PROJECT = "proj-1"


def _write(path: Path, content: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        content = content.encode("utf-8")
    path.write_bytes(content)


def _register(root: Path, file_system: object) -> RegisteredProject:
    return ProjectRegistration(file_system).register(
        tenant_id=TENANT, project_id=PROJECT, root=str(root)
    )


class RecordingFileSystem:
    """Delegates to LocalFileSystem and records absolute and rooted accesses."""

    def __init__(self) -> None:
        self._inner = LocalFileSystem()
        self.canonical_requests: list[str] = []
        self.absolute_requests: list[str] = []
        self.rooted_requests: list[tuple[str, str]] = []

    def canonicalize(self, path: str) -> str:
        return self._inner.canonicalize(path)

    def is_directory(self, path: str) -> bool:
        return self._inner.is_directory(path)

    def is_symlink(self, path: str) -> bool:
        return self._inner.is_symlink(path)

    def list_directory(self, path: str) -> Sequence[DirectoryEntry]:
        self.absolute_requests.append(path)
        return self._inner.list_directory(path)

    def read_chunks(self, path: str) -> Iterable[bytes]:
        self.absolute_requests.append(path)
        return self._inner.read_chunks(path)

    def list_directory_in_root(
        self, canonical_root: str, relative_path: str
    ) -> Sequence[DirectoryEntry]:
        self.rooted_requests.append((canonical_root, relative_path))
        return self._inner.list_directory_in_root(canonical_root, relative_path)

    def read_chunks_in_root(self, canonical_root: str, relative_path: str) -> Iterable[bytes]:
        self.rooted_requests.append((canonical_root, relative_path))
        return self._inner.read_chunks_in_root(canonical_root, relative_path)


def _swap_directory_for_symlink(directory: Path, target: Path, backup_name: str) -> None:
    directory.rename(directory.with_name(backup_name))
    os.symlink(target, directory)


def test_intermediate_directory_swap_to_outside_symlink_is_refused_and_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    _write(root / "app/sub/main.py", "INSIDE = 1\n")
    outside = tmp_path / "outside"
    _write(outside / "main.py", "OUTSIDE_LEAK = 1\n")
    fs = RecordingFileSystem()
    registered = _register(root, fs)
    original = discovery_module.resolve_source_path

    def racing_resolve(project: RegisteredProject, relative_path: str, file_system: object) -> str:
        resolved = original(project, relative_path, file_system)
        if relative_path == "app/sub/main.py":
            _swap_directory_for_symlink(root / "app/sub", outside, "sub_moved")
        return resolved

    monkeypatch.setattr(discovery_module, "resolve_source_path", racing_resolve)

    result = FileDiscovery(fs).discover(registered)

    assert result.files == ()
    assert result.skipped == (
        # The displaced directory is not in the original app listing, so the
        # only observed path is the raced file itself.
        discovery_module.SkippedEntry("app/sub/main.py", SkipReason.SYMLINK_NOT_FOLLOWED),
    )
    assert result.skip_counts[SkipReason.SYMLINK_NOT_FOLLOWED] == 1
    assert all("outside" not in path for path in fs.absolute_requests)
    assert all("outside" not in path for path in fs.canonical_requests)
    assert all(relative != "app/sub_moved/main.py" for _, relative in fs.rooted_requests)


def test_intermediate_directory_swap_to_in_root_secret_is_refused_and_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    _write(root / "app/sub/main.py", "SAFE = 1\n")
    _write(root / "secrets/main.py", "SECRET_LEAK = 1\n")
    fs = RecordingFileSystem()
    registered = _register(root, fs)
    original = discovery_module.resolve_source_path

    def racing_resolve(project: RegisteredProject, relative_path: str, file_system: object) -> str:
        resolved = original(project, relative_path, file_system)
        if relative_path == "app/sub/main.py":
            _swap_directory_for_symlink(root / "app/sub", root / "secrets", "sub_moved")
        return resolved

    monkeypatch.setattr(discovery_module, "resolve_source_path", racing_resolve)

    result = FileDiscovery(fs).discover(registered)

    assert result.files == ()
    skips = {entry.relative_path: entry.reason for entry in result.skipped}
    assert skips["app/sub/main.py"] is SkipReason.SYMLINK_NOT_FOLLOWED
    assert skips["secrets/main.py"] is SkipReason.SECRET_FILE
    assert result.skip_counts[SkipReason.SYMLINK_NOT_FOLLOWED] == 1
    assert all(relative != "secrets/main.py" for _, relative in fs.rooted_requests)
    assert all("secrets" not in path for path in fs.absolute_requests)


def test_intermediate_directory_swapped_to_regular_file_counts_changed_during_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    _write(root / "app/sub/main.py", "SAFE = 1\n")
    fs = RecordingFileSystem()
    registered = _register(root, fs)
    original = discovery_module.resolve_source_path

    def racing_resolve(project: RegisteredProject, relative_path: str, file_system: object) -> str:
        resolved = original(project, relative_path, file_system)
        if relative_path == "app/sub/main.py":
            directory = root / "app/sub"
            directory.rename(directory.with_name("sub_moved"))
            directory.write_text("not a directory\n", encoding="utf-8")
        return resolved

    monkeypatch.setattr(discovery_module, "resolve_source_path", racing_resolve)

    result = FileDiscovery(fs).discover(registered)

    assert result.files == ()
    assert result.skipped == (
        discovery_module.SkippedEntry("app/sub/main.py", SkipReason.CHANGED_DURING_RUN),
    )
    assert result.skip_counts[SkipReason.CHANGED_DURING_RUN] == 1


def test_file_renamed_between_resolve_and_open_counts_vanished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    _write(root / "app/main.py", "SAFE = 1\n")
    fs = RecordingFileSystem()
    registered = _register(root, fs)
    original = discovery_module.resolve_source_path

    def racing_resolve(project: RegisteredProject, relative_path: str, file_system: object) -> str:
        resolved = original(project, relative_path, file_system)
        if relative_path == "app/main.py":
            (root / "app/main.py").rename(root / "app/main_moved.py")
        return resolved

    monkeypatch.setattr(discovery_module, "resolve_source_path", racing_resolve)

    result = FileDiscovery(fs).discover(registered)

    assert result.files == ()
    assert result.skipped == (discovery_module.SkippedEntry("app/main.py", SkipReason.VANISHED),)
    assert result.skip_counts[SkipReason.VANISHED] == 1


def test_deep_path_with_symlinked_ancestor_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root / "deep/real/main.py", "REAL = 1\n")
    os.symlink(root / "deep/real", root / "deep/link")
    fs = LocalFileSystem()
    registered = _register(root, fs)
    absolute = str(root / "deep/link/main.py")

    with pytest.raises(OSError) as exc_info:
        list(fs.read_chunks(absolute))
    assert exc_info.value.errno == errno.ELOOP

    with pytest.raises(OSError) as exc_info:
        list(fs.read_chunks_in_root(registered.canonical_root, "deep/link/main.py"))
    assert exc_info.value.errno == errno.ELOOP

    with pytest.raises(discovery_module.ReadPathRejected) as rejected:
        resolve_source_path(registered, "deep/link/main.py", fs)
    assert rejected.value.reason is SkipReason.SYMLINK_NOT_FOLLOWED


def test_normal_deep_tree_reads_and_lists_fine(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    content = "DEEP_VALUE = 1\n"
    _write(root / "a/b/c/d/main.py", content)
    fs = LocalFileSystem()
    registered = _register(root, fs)

    result = FileDiscovery(fs).discover(registered)

    assert [item.relative_path for item in result.files] == ["a/b/c/d/main.py"]
    assert result.files[0].size == len(content.encode("utf-8"))
    assert b"".join(
        fs.read_chunks_in_root(registered.canonical_root, "a/b/c/d/main.py")
    ) == content.encode("utf-8")
    assert b"".join(fs.read_chunks(str(root / "a/b/c/d/main.py"))) == content.encode("utf-8")


def test_hard_links_are_accepted_and_regular_file_is_read(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    content = "HARD_LINKED = 1\n"
    _write(root / "real.py", content)
    os.link(root / "real.py", root / "alias.py")
    fs = LocalFileSystem()
    registered = _register(root, fs)

    result = FileDiscovery(fs).discover(registered)

    assert [item.relative_path for item in result.files] == ["alias.py", "real.py"]
    assert b"".join(
        fs.read_chunks_in_root(registered.canonical_root, "alias.py")
    ) == content.encode("utf-8")


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="requires /proc/self/fd")
def test_rooted_and_absolute_reads_do_not_leak_descriptors(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    content = b"VALUE = 1\n"
    _write(root / "deep/a.py", content)
    fs = LocalFileSystem()
    registered = _register(root, fs)
    open_marker = Path("/proc/self/fd")

    before = len(list(open_marker.iterdir()))
    for _ in range(200):
        assert b"".join(fs.read_chunks_in_root(registered.canonical_root, "deep/a.py")) == content
    for _ in range(50):
        with pytest.raises(FileNotFoundError):
            list(fs.read_chunks_in_root(registered.canonical_root, "deep/missing.py"))
    after = len(list(open_marker.iterdir()))

    assert after == before


def _listing_race_filesystem(root: Path, outside: Path) -> tuple[RecordingFileSystem, list[str]]:
    events: list[str] = []
    fs = RecordingFileSystem()

    def swap() -> None:
        if "swapped" in events:
            return
        events.append("swapped")
        _swap_directory_for_symlink(root / "app/sub/nested", outside, "nested_moved")

    original_absolute_list = fs.list_directory
    original_rooted_list = fs.list_directory_in_root

    def list_directory(path: str) -> Sequence[DirectoryEntry]:
        entries = original_absolute_list(path)
        if path.endswith("/app/sub"):
            swap()
        return entries

    def list_directory_in_root(canonical_root: str, relative_path: str) -> Sequence[DirectoryEntry]:
        entries = original_rooted_list(canonical_root, relative_path)
        if relative_path == "app/sub":
            swap()
        return entries

    fs.list_directory = list_directory  # type: ignore[method-assign]
    fs.list_directory_in_root = list_directory_in_root  # type: ignore[method-assign]
    return fs, events


def test_directory_swap_during_discovery_walk_is_skipped_and_counted(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root / "keep.py", "KEEP = 1\n")
    _write(root / "app/sub/nested/leak.py", "INSIDE = 1\n")
    outside = tmp_path / "outside"
    _write(outside / "leak.py", "OUTSIDE_LEAK = 1\n")
    fs, events = _listing_race_filesystem(root, outside)
    registered = _register(root, fs)

    result = FileDiscovery(fs).discover(registered)

    assert events == ["swapped"]
    assert [item.relative_path for item in result.files] == ["keep.py"]
    assert (
        discovery_module.SkippedEntry("app/sub/nested", SkipReason.SYMLINK_NOT_FOLLOWED)
        in result.skipped
    )
    assert result.skip_counts[SkipReason.SYMLINK_NOT_FOLLOWED] == 1


def test_non_posix_fallback_uses_lstat_behaviour(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mnemora.code_intel import filesystem as filesystem_module

    root = tmp_path / "repo"
    content = "FALLBACK = 1\n"
    _write(root / "deep/main.py", content)
    monkeypatch.setattr(filesystem_module, "_dir_fd_walk_supported", lambda: False)
    fs = LocalFileSystem()
    registered = _register(root, fs)

    result = FileDiscovery(fs).discover(registered)

    assert [item.relative_path for item in result.files] == ["deep/main.py"]
    assert b"".join(
        fs.read_chunks_in_root(registered.canonical_root, "deep/main.py")
    ) == content.encode("utf-8")
    assert b"".join(fs.read_chunks(str(root / "deep/main.py"))) == content.encode("utf-8")
