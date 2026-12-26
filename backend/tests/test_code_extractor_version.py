"""Extractor-version key in the code index (S11, W9, B4).

The index stores the extractor version that produced each file's symbols, so an
incremental sync re-extracts exactly the files whose stored version differs from
the current extractor version (for example after an extractor fix).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from code_index_support import (
    FixedClock,
    build_services,
    open_database,
    register_project,
)
from mnemora.code_intel.kinds import Language
from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import MIGRATIONS_DIR, apply_migrations

LATEST_VERSION = 26
LATEST_NAME = "process_audit"


class _VersionedExtractor:
    def __init__(self, inner: Any, version: str, calls: list[str]) -> None:
        self._inner = inner
        self.version = version
        self._calls = calls

    def extract(self, source: bytes, relative_path: str) -> Any:
        self._calls.append(relative_path)
        return self._inner.extract(source, relative_path)


class _VersionedRegistry:
    def __init__(self, version: str) -> None:
        self._inner = DefaultCodeLanguageRegistry()
        self.version = version
        self.calls: list[str] = []

    def extractor_for(self, language: Language) -> Any:
        return _VersionedExtractor(self._inner.extractor_for(language), self.version, self.calls)

    def extractor_version_for(self, language: Language) -> str:
        del language
        return self.version

    def resolver_for(self, language: Language) -> Any:
        return self._inner.resolver_for(language)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _open(path: Path) -> Any:
    return connect(path, busy_timeout_ms=1000)


def _pre_0024_dir(tmp_path: Path) -> Path:
    base_dir = tmp_path / "pre-0024-migrations"
    base_dir.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name.startswith(("0024", "0025", "0026")):
            continue
        shutil.copyfile(path, base_dir / path.name)
    return base_dir


def test_migration_0024_adds_extractor_version_and_preserves_files(tmp_path: Path) -> None:
    base_dir = _pre_0024_dir(tmp_path)
    upgraded = _open(tmp_path / "upgraded.sqlite")
    try:
        base_state = apply_migrations(upgraded, migrations_dir=base_dir)
        assert base_state.latest_version == 23
        upgraded.execute(
            """
            INSERT INTO code_projects (
                tenant_id, project_id, canonical_root, languages, extra_ignores,
                created_at, updated_at
            ) VALUES ('default', 'proj-1', '/tmp/root', '[]', '[]', ?, ?)
            """,
            ("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
        )
        upgraded.execute(
            """
            INSERT INTO code_files (
                tenant_id, project_id, relative_path, language, size, sha256,
                status, indexed_at
            ) VALUES ('default', 'proj-1', 'app/main.py', 'python', 10, ?, 'INDEXED', ?)
            """,
            ("a" * 64, "2026-01-01T00:00:00+00:00"),
        )

        state = apply_migrations(upgraded)

        assert state.latest_version == LATEST_VERSION
        assert state.latest_name == LATEST_NAME
        columns = {
            str(row[1]): (bool(row[3]), row[4])
            for row in upgraded.execute("PRAGMA table_info(code_files)").fetchall()
        }
        assert "extractor_version" in columns
        notnull, default = columns["extractor_version"]
        assert notnull is True
        assert default == "''" or default == ""
        row = upgraded.execute("SELECT relative_path, extractor_version FROM code_files").fetchone()
        assert row is not None
        assert str(row["relative_path"]) == "app/main.py"
        # A row indexed before the key existed carries the empty version, so the
        # next sync re-extracts it with the current extractor.
        assert str(row["extractor_version"]) == ""
    finally:
        upgraded.close()


def test_index_stores_current_extractor_version_per_file(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "a.py", "def alpha():\n    return 1\n")
    _write(root / "app" / "b.py", "def beta():\n    return 2\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        registry = _VersionedRegistry("7")
        indexer, _ = build_services(
            connection, clock=FixedClock(), extractors=registry, resolvers=registry
        )
        indexer.index(registered)

        rows = connection.execute(
            "SELECT relative_path, extractor_version FROM code_files ORDER BY relative_path"
        ).fetchall()
        assert [(str(row["relative_path"]), str(row["extractor_version"])) for row in rows] == [
            ("app/a.py", "7"),
            ("app/b.py", "7"),
        ]
    finally:
        connection.close()


def test_sync_re_extracts_only_files_whose_extractor_version_differs(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    # Enough unrelated files that a one-file change stays inside the bounded sync
    # closure and never needs the full-index fallback.
    for index in range(12):
        content = f"def mod_{index:02d}():\n    return {index}\n"
        _write(root / "pkg" / f"mod_{index:02d}.py", content)
    _write(root / "app" / "a.py", "def alpha():\n    return 1\n")
    _write(root / "app" / "b.py", "def beta():\n    return 2\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        registry = _VersionedRegistry("1")
        indexer, _ = build_services(
            connection, clock=FixedClock(), extractors=registry, resolvers=registry
        )
        indexer.index(registered)
        assert len(registry.calls) == 14

        # Same extractor version and unchanged content: nothing is re-extracted.
        registry.calls.clear()
        same = indexer.sync(registered)
        assert registry.calls == []
        assert same.counts.modified == 0
        assert same.counts.unchanged == 14

        # Mark only one stored file as produced by an older extractor version.
        connection.execute(
            "UPDATE code_files SET extractor_version = '0' WHERE relative_path = 'app/a.py'"
        )
        connection.commit()
        registry.calls.clear()
        updated = indexer.sync(registered)

        assert registry.calls == ["app/a.py"]
        assert updated.counts.modified == 1
        assert updated.counts.unchanged == 13
        row = connection.execute(
            "SELECT extractor_version FROM code_files WHERE relative_path = 'app/a.py'"
        ).fetchone()
        assert row is not None
        assert str(row["extractor_version"]) == "1"
        other = connection.execute(
            "SELECT extractor_version FROM code_files WHERE relative_path = 'app/b.py'"
        ).fetchone()
        assert other is not None
        assert str(other["extractor_version"]) == "1"
        still_old = connection.execute(
            "SELECT COUNT(*) FROM code_files WHERE extractor_version = '0'"
        ).fetchone()
        assert still_old is not None
        assert int(still_old[0]) == 0
    finally:
        connection.close()


def test_new_extractor_version_reaches_every_indexed_file_on_sync(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "a.py", "def alpha():\n    return 1\n")
    _write(root / "app" / "b.py", "def beta():\n    return 2\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        first = _VersionedRegistry("1")
        indexer, _ = build_services(
            connection, clock=FixedClock(), extractors=first, resolvers=first
        )
        indexer.index(registered)

        # A fixed extractor bumps its version; the next sync re-extracts every
        # file that was indexed with the previous version.
        second = _VersionedRegistry("2")
        upgraded, _ = build_services(
            connection, clock=FixedClock(), extractors=second, resolvers=second
        )
        result = upgraded.sync(registered)

        assert sorted(second.calls) == ["app/a.py", "app/b.py"]
        assert result.counts.modified == 2
        assert result.counts.unchanged == 0
        versions = [
            str(row["extractor_version"])
            for row in connection.execute("SELECT extractor_version FROM code_files").fetchall()
        ]
        assert versions == ["2", "2"]

        second.calls.clear()
        settled = upgraded.sync(registered)
        assert second.calls == []
        assert settled.counts.modified == 0
        assert settled.counts.unchanged == 2
    finally:
        connection.close()


def test_overlong_extractor_version_is_bounded_to_the_column_limit(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "a.py", "def alpha():\n    return 1\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        # A registry that reports an unbounded version must not fail the CHECK
        # constraint of the column: the stored key is bounded to 64 characters.
        registry = _VersionedRegistry("v" * 100)
        indexer, _ = build_services(
            connection, clock=FixedClock(), extractors=registry, resolvers=registry
        )
        indexer.index(registered)

        row = connection.execute("SELECT extractor_version FROM code_files").fetchone()
        assert row is not None
        stored = str(row["extractor_version"])
        assert len(stored) == 64
        assert stored == "v" * 64

        registry.calls.clear()
        settled = indexer.sync(registered)
        assert registry.calls == []
        assert settled.counts.modified == 0
        assert settled.counts.unchanged == 1
    finally:
        connection.close()


def test_registry_without_a_version_key_keeps_the_index_settled(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "a.py", "def alpha():\n    return 1\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        # Fail-open: a registry that cannot report a version yields the empty
        # key, so version-driven re-extraction is disabled instead of failing.
        class _VersionlessRegistry(_VersionedRegistry):
            def extractor_version_for(self, language: Language) -> str:
                del language
                raise AttributeError("extractor_version_for")

        registry = _VersionlessRegistry("ignored")
        indexer, _ = build_services(
            connection, clock=FixedClock(), extractors=registry, resolvers=registry
        )
        indexer.index(registered)
        row = connection.execute("SELECT extractor_version FROM code_files").fetchone()
        assert row is not None
        assert str(row["extractor_version"]) == ""

        registry.calls.clear()
        settled = indexer.sync(registered)
        assert registry.calls == []
        assert settled.counts.modified == 0
        assert settled.counts.unchanged == 1
    finally:
        connection.close()


def test_default_registry_reports_a_bounded_version_for_every_language() -> None:
    registry = DefaultCodeLanguageRegistry()
    versions = {
        language: registry.extractor_version_for(language)
        for language in (
            Language.PYTHON,
            Language.TYPESCRIPT,
            Language.TSX,
            Language.JAVASCRIPT,
            Language.JSX,
        )
    }
    for language, version in versions.items():
        assert version != "", language
        assert len(version) <= 64, language
        assert registry.extractor_version_for(language) == version
