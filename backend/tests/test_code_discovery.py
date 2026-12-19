"""Tests for read-only file discovery, exclusions and symlink containment (S12, D5)."""

import hashlib
import os
from collections.abc import Iterable
from pathlib import Path

import pytest

from code_corpus_support import PROJECTS, expected_manifest, materialize_project
from mnemora.code_intel import Language, language_for_path
from mnemora.code_intel.discovery import FileDiscovery, SkipReason
from mnemora.code_intel.filesystem import DirectoryEntry, LocalFileSystem
from mnemora.code_intel.registration import ProjectRegistration

TENANT = "default"


class SpyFileSystem:
    """Delegates to LocalFileSystem while recording every opened content path."""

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


def _expected_corpus_skips(project: str) -> dict[str, SkipReason]:
    if project == "python_project":
        return {
            ".env": SkipReason.SECRET_FILE,
            ".venv": SkipReason.EXCLUDED_DIRECTORY,
            "expected.json": SkipReason.UNSUPPORTED_LANGUAGE,
            "outside-link.py": SkipReason.SYMLINK_OUTSIDE_ROOT,
            "secrets/auth.json": SkipReason.SECRET_FILE,
        }
    return {
        ".env": SkipReason.SECRET_FILE,
        "expected.json": SkipReason.UNSUPPORTED_LANGUAGE,
        "node_modules": SkipReason.EXCLUDED_DIRECTORY,
        "outside-link.py": SkipReason.SYMLINK_OUTSIDE_ROOT,
        "secrets/auth.json": SkipReason.SECRET_FILE,
        "tsconfig.json": SkipReason.UNSUPPORTED_LANGUAGE,
    }


@pytest.mark.parametrize("project", PROJECTS)
def test_discovery_materialized_corpus_discovers_exact_files_and_skips(
    project: str, tmp_path: Path
) -> None:
    destination = tmp_path / "corpus"
    destination.mkdir()
    root = materialize_project(project, destination)
    file_system = LocalFileSystem()
    registered = ProjectRegistration(file_system).register(
        tenant_id=TENANT, project_id=project, root=str(root)
    )

    result = FileDiscovery(file_system).discover(registered)

    manifest = expected_manifest(project)
    expected_files = sorted(
        {symbol["file"] for symbol in manifest["symbols"]}
        | {entry["file"] for entry in manifest["errors"]}
    )
    assert [item.relative_path for item in result.files] == expected_files
    for item in result.files:
        path = root / item.relative_path
        assert item.language is language_for_path(item.relative_path)
        assert item.size == path.stat().st_size
        assert item.mtime_ns == path.stat().st_mtime_ns
        assert item.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()

    expected_skips = _expected_corpus_skips(project)
    assert {entry.relative_path: entry.reason for entry in result.skipped} == expected_skips
    assert [entry.relative_path for entry in result.skipped] == sorted(expected_skips)
    assert result.skip_counts == {
        SkipReason.EXCLUDED_DIRECTORY: 1,
        SkipReason.SECRET_FILE: 2,
        SkipReason.SYMLINK_OUTSIDE_ROOT: 1,
        SkipReason.UNSUPPORTED_LANGUAGE: 1 if project == "python_project" else 2,
    }


@pytest.mark.parametrize("project", PROJECTS)
def test_discovery_never_reads_secret_ignored_or_outside_paths(
    project: str, tmp_path: Path
) -> None:
    destination = tmp_path / "corpus"
    destination.mkdir()
    root = materialize_project(project, destination)
    outside_target = destination / f"{project}_outside.py"
    spy = SpyFileSystem()
    registered = ProjectRegistration(spy).register(
        tenant_id=TENANT, project_id=project, root=str(root)
    )

    FileDiscovery(spy).discover(registered)

    forbidden = (
        "/.env",
        "/secrets/",
        "/outside-link.py",
        str(outside_target),
        "/.venv/",
        "/node_modules/",
    )
    for read_path in spy.reads:
        assert not any(marker in read_path for marker in forbidden), read_path
    assert spy.reads, "discovery should have read discovered source files"
    assert any(path.endswith("/app/main.py") or path.endswith("/src/main.ts") for path in spy.reads)


def _write(path: Path, content: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        content = content.encode("utf-8")
    path.write_bytes(content)


def _build_discovery_fixture_repo(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside_target.py"
    _write(outside, "outside = True\n")

    _write(root / "app/main.py", "def main():\n    return 1\n")
    _write(root / "app/nested/keep.py", "VALUE = 1\n")
    _write(root / "app/nested/ignored.py", "IGNORED = 1\n")
    _write(root / "app/nested/ignored_dir/deep.py", "DEEP = 1\n")
    _write(root / "app/nested/nested_mnemora.py", "NESTED = 1\n")
    _write(root / "app/nested/.gitignore", "ignored.py\nignored_dir/\n")
    _write(root / "app/nested/.mnemoraignore", "nested_mnemora.py\n")
    _write(root / "root_ignored.py", "ROOT = 1\n")
    _write(root / ".gitignore", "root_ignored.py\n\n# comment\n")
    _write(root / ".mnemoraignore", "*.mnemora_skip.py\n")
    _write(root / "app/thing.mnemora_skip.py", "SKIP = 1\n")
    _write(root / "generated/a.py", "GENERATED = 1\n")
    _write(root / "snapshots/a.py", "SNAPSHOT = 1\n")

    for directory in (".git", ".venv", "dist", "build", "node_modules", "vendor"):
        _write(root / directory / "inside.py", "INSIDE = 1\n")
    _write(root / "node_modules/left-pad/index.js", "module.exports = 1;\n")

    for secret_relative in (
        ".env",
        ".env.local",
        "cert.pem",
        "private.key",
        "id_rsa",
        "id_rsa.pub",
        "store.p12",
        "store.pfx",
        "auth.json",
        "app/auth.json",
        "secrets/prod.py",
        "secrets/.gitignore",
    ):
        _write(root / secret_relative, "SYNTHETIC_SECRET_MARKER\n")

    _write(root / "app/bundle.min.js", "console.log(1);\n")
    _write(root / "app/schema.generated.ts", "export const x = 1;\n")
    _write(root / "app/blob.py", b"abc\x00def")
    _write(root / "app/longline.py", ("x" * 150 + "\n").encode("ascii"))
    _write(root / "app/big.py", "value = 1\n" * 200)
    _write(root / "app/data.json", '{"a": 1}\n')
    _write(root / "README.md", "# repo\n")
    _write(root / "app/widget.jsx", "export const W = () => <div />;\n")

    os.symlink(outside, root / "outside-link.py")
    os.symlink(root / "app/main.py", root / "app/inside-link.py")
    return root, outside


def test_discovery_applies_defaults_ignores_heuristics_and_language_filter(
    tmp_path: Path,
) -> None:
    root, outside = _build_discovery_fixture_repo(tmp_path)
    spy = SpyFileSystem()
    registered = ProjectRegistration(spy).register(
        tenant_id=TENANT,
        project_id="proj-1",
        root=str(root),
        languages=(Language.PYTHON,),
        extra_ignores=("generated/**", "snapshots/"),
    )

    result = FileDiscovery(spy, max_file_bytes=1024, max_line_bytes=100).discover(registered)

    assert [item.relative_path for item in result.files] == [
        "app/main.py",
        "app/nested/keep.py",
    ]
    main = result.files[0]
    assert main.language is Language.PYTHON
    assert main.sha256 == hashlib.sha256(b"def main():\n    return 1\n").hexdigest()
    assert main.size == len(b"def main():\n    return 1\n")

    expected_skips = {
        ".env": SkipReason.SECRET_FILE,
        ".env.local": SkipReason.SECRET_FILE,
        "app/auth.json": SkipReason.SECRET_FILE,
        "auth.json": SkipReason.SECRET_FILE,
        "cert.pem": SkipReason.SECRET_FILE,
        "id_rsa": SkipReason.SECRET_FILE,
        "id_rsa.pub": SkipReason.SECRET_FILE,
        "private.key": SkipReason.SECRET_FILE,
        "secrets/prod.py": SkipReason.SECRET_FILE,
        "secrets/.gitignore": SkipReason.SECRET_FILE,
        "store.p12": SkipReason.SECRET_FILE,
        "store.pfx": SkipReason.SECRET_FILE,
        ".git": SkipReason.EXCLUDED_DIRECTORY,
        ".venv": SkipReason.EXCLUDED_DIRECTORY,
        "build": SkipReason.EXCLUDED_DIRECTORY,
        "dist": SkipReason.EXCLUDED_DIRECTORY,
        "node_modules": SkipReason.EXCLUDED_DIRECTORY,
        "vendor": SkipReason.EXCLUDED_DIRECTORY,
        "root_ignored.py": SkipReason.IGNORED_BY_GITIGNORE,
        "app/nested/ignored.py": SkipReason.IGNORED_BY_GITIGNORE,
        "app/nested/ignored_dir": SkipReason.IGNORED_BY_GITIGNORE,
        "app/thing.mnemora_skip.py": SkipReason.IGNORED_BY_MNEMORAIGNORE,
        "app/nested/nested_mnemora.py": SkipReason.IGNORED_BY_MNEMORAIGNORE,
        "generated": SkipReason.IGNORED_BY_MNEMORAIGNORE,
        "snapshots": SkipReason.IGNORED_BY_MNEMORAIGNORE,
        "app/bundle.min.js": SkipReason.MINIFIED_OR_GENERATED,
        "app/schema.generated.ts": SkipReason.MINIFIED_OR_GENERATED,
        "app/longline.py": SkipReason.MINIFIED_OR_GENERATED,
        "app/blob.py": SkipReason.BINARY_FILE,
        "app/big.py": SkipReason.TOO_LARGE,
        "app/data.json": SkipReason.UNSUPPORTED_LANGUAGE,
        "README.md": SkipReason.UNSUPPORTED_LANGUAGE,
        "app/widget.jsx": SkipReason.LANGUAGE_NOT_ENABLED,
        "outside-link.py": SkipReason.SYMLINK_OUTSIDE_ROOT,
        "app/inside-link.py": SkipReason.SYMLINK_NOT_FOLLOWED,
    }
    assert {entry.relative_path: entry.reason for entry in result.skipped} == expected_skips
    assert [entry.relative_path for entry in result.skipped] == sorted(expected_skips)
    assert sum(result.skip_counts.values()) == len(expected_skips)

    resolved_root = root.resolve()
    read_suffixes = {Path(path).relative_to(resolved_root).as_posix() for path in spy.reads}
    assert read_suffixes == {
        "app/main.py",
        "app/nested/keep.py",
        "app/blob.py",
        "app/longline.py",
        "app/nested/.gitignore",
        "app/nested/.mnemoraignore",
        ".gitignore",
        ".mnemoraignore",
    }
    assert str(outside) not in spy.reads
    for read_path in spy.reads:
        assert "outside" not in Path(read_path).name
        assert "secrets" not in Path(read_path).parts


def test_discovery_is_deterministic_for_ordering_and_hashes(tmp_path: Path) -> None:
    destination = tmp_path / "corpus"
    destination.mkdir()
    root = materialize_project("python_project", destination)
    file_system = LocalFileSystem()
    registered = ProjectRegistration(file_system).register(
        tenant_id=TENANT, project_id="python_project", root=str(root)
    )
    discovery = FileDiscovery(file_system)

    first = discovery.discover(registered)
    second = discovery.discover(registered)

    assert first.files == second.files
    assert first.skipped == second.skipped
    assert first.skip_counts == second.skip_counts
    assert [item.relative_path for item in first.files] == sorted(
        item.relative_path for item in first.files
    )
    for item in first.files:
        expected = hashlib.sha256((root / item.relative_path).read_bytes()).hexdigest()
        assert item.sha256 == expected
