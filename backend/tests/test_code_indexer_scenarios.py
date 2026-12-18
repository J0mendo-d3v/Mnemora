"""Incremental sync scenario tests for the code indexer (S9, S14, D7)."""

from __future__ import annotations

import hashlib
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import structlog.testing

from code_corpus_support import materialize_project
from code_index_support import (
    TENANT,
    FixedClock,
    SpyFileSystem,
    build_services,
    count_rows,
    foreign_key_check,
    indexed_edge_rows,
    open_database,
    register_project,
    table_snapshot,
)
from mnemora.code_intel.discovery import (
    DiscoveredFile,
    DiscoveryResult,
    FileDiscovery,
    SkipReason,
)
from mnemora.code_intel.index_ports import CodeRepositories
from mnemora.code_intel.indexer import IndexRunBusyError, IndexRunKind
from mnemora.code_intel.kinds import Language
from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry
from mnemora.infra.sqlite.code_project_index import SqliteCodeProjectIndexBuilder
from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork
from mnemora.memory.errors import MemoryStorageUnavailableError


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _file_symbols(connection: sqlite3.Connection, path: str) -> list[tuple[Any, ...]]:
    rows = connection.execute(
        """
        SELECT kind, qualified_name, name, start_line, start_column, end_line,
               end_column, signature, docstring, parent_symbol_id
        FROM code_symbols WHERE file_path = ? ORDER BY id
        """,
        (path,),
    ).fetchall()
    return [tuple(row) for row in rows]


def _file_edges(connection: sqlite3.Connection, path: str) -> list[tuple[Any, ...]]:
    rows = connection.execute(
        """
        SELECT e.edge_kind, e.source_symbol_id, e.target_symbol_id, e.confidence,
               e.strategy, e.evidence_source, e.ref_start_line, e.ref_start_column,
               e.ref_end_line, e.ref_end_column
        FROM code_edges e
        JOIN code_symbols s ON s.id = e.source_symbol_id
        WHERE s.file_path = ?
        ORDER BY e.edge_kind, e.source_symbol_id, e.target_symbol_id
        """,
        (path,),
    ).fetchall()
    return [tuple(row) for row in rows]


def _file_unresolved(connection: sqlite3.Connection, path: str) -> list[tuple[Any, ...]]:
    rows = connection.execute(
        """
        SELECT u.kind, u.source_symbol_id, u.name, u.confidence, u.reason,
               u.candidates, u.strategy, u.evidence_source
        FROM code_unresolved_refs u
        JOIN code_symbols s ON s.id = u.source_symbol_id
        WHERE s.file_path = ?
        ORDER BY u.kind, u.name, u.confidence, u.reason
        """,
        (path,),
    ).fetchall()
    return [tuple(row) for row in rows]


def _row_for(connection: sqlite3.Connection, path: str) -> tuple[Any, ...] | None:
    row = connection.execute(
        """
        SELECT language, size, sha256, status, error, mtime_ns, indexed_at
        FROM code_files WHERE relative_path = ?
        """,
        (path,),
    ).fetchone()
    return None if row is None else tuple(row)


def test_sync_created_and_modified_preserves_caller_edges(tmp_path: Path) -> None:
    destination = tmp_path / "corpus"
    destination.mkdir()
    root = materialize_project("python_project", destination)
    registered = register_project(root, project_id="python_project", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        indexer, _ = build_services(connection, clock=clock)
        indexer.index(registered)

        unchanged_paths = (
            "app/base.py",
            "app/main.py",
            "app/services.py",
            "scripts/migrate.py",
        )
        before_symbols = {path: _file_symbols(connection, path) for path in unchanged_paths}
        before_edges = {path: _file_edges(connection, path) for path in unchanged_paths}
        before_unresolved = {path: _file_unresolved(connection, path) for path in unchanged_paths}
        before_rows = {path: _row_for(connection, path) for path in unchanged_paths}
        before_main_edges = indexed_edge_rows(connection)
        before_models_row = _row_for(connection, "app/models.py")

        _write(
            root / "app" / "created.py",
            '"""Created module."""\n\ndef fresh() -> int:\n    return 1\n',
        )
        models_path = root / "app" / "models.py"
        models_path.write_text(
            models_path.read_text(encoding="utf-8").replace(
                'return f"hello {self.name}"', 'return f"hello again {self.name}"'
            ),
            encoding="utf-8",
        )
        clock.advance(5)

        result = indexer.sync(registered)

        assert result.kind == "sync"
        assert result.counts.created == 1
        assert result.counts.modified == 1
        assert result.counts.deleted == 0
        assert result.counts.moved == 0
        assert _row_for(connection, "app/models.py") != before_models_row
        for path in unchanged_paths:
            assert _row_for(connection, path) == before_rows[path]
            assert _file_symbols(connection, path) == before_symbols[path]
            assert _file_edges(connection, path) == before_edges[path]
            assert _file_unresolved(connection, path) == before_unresolved[path]
        assert indexed_edge_rows(connection) == before_main_edges
        created_symbols = connection.execute(
            "SELECT qualified_name FROM code_symbols WHERE file_path = 'app/created.py'"
        ).fetchall()
        assert {str(row[0]) for row in created_symbols} == {
            "app.created",
            "app.created.fresh",
        }
        assert foreign_key_check(connection) == []
    finally:
        connection.close()


def test_sync_moved_and_deleted_files(tmp_path: Path) -> None:
    destination = tmp_path / "corpus"
    destination.mkdir()
    root = materialize_project("python_project", destination)
    registered = register_project(root, project_id="python_project", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        old_ids = {
            str(row["id"])
            for row in connection.execute(
                "SELECT id FROM code_symbols WHERE file_path = 'app/extra.py'"
            ).fetchall()
        }
        assert old_ids

        (root / "app" / "extra.py").rename(root / "app" / "utilities.py")
        (root / "app" / "version.py").unlink()

        result = indexer.sync(registered)

        assert result.counts.moved == 1
        assert result.counts.deleted == 1
        assert result.counts.created == 0
        assert _row_for(connection, "app/extra.py") is None
        assert _row_for(connection, "app/version.py") is None
        remaining_ids = {
            str(row["id"])
            for row in connection.execute(
                "SELECT id FROM code_symbols WHERE file_path IN ('app/extra.py', 'app/version.py')"
            ).fetchall()
        }
        assert remaining_ids == set()
        moved_symbols = {
            str(row["qualified_name"])
            for row in connection.execute(
                "SELECT qualified_name FROM code_symbols WHERE file_path = 'app/utilities.py'"
            ).fetchall()
        }
        assert moved_symbols == {"app.utilities", "app.utilities.normalize"}
        new_ids = {
            str(row["id"])
            for row in connection.execute(
                "SELECT id FROM code_symbols WHERE file_path = 'app/utilities.py'"
            ).fetchall()
        }
        assert new_ids.isdisjoint(old_ids)
        assert _file_edges(connection, "app/extra.py") == []
        assert foreign_key_check(connection) == []
        orphan_fts = connection.execute(
            """
            SELECT COUNT(*) FROM code_symbol_fts
            WHERE symbol_id NOT IN (SELECT id FROM code_symbols)
            """
        ).fetchone()
        assert orphan_fts is not None and int(orphan_fts[0]) == 0
    finally:
        connection.close()


def test_sync_uses_hash_not_mtime_for_change_detection(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "mod.py", "def value():\n    return 1\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        before = table_snapshot(connection)
        path = root / "app" / "mod.py"
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000_000))

        result = indexer.sync(registered)

        assert result.counts.created == 0
        assert result.counts.modified == 0
        assert result.counts.deleted == 0
        assert table_snapshot(connection) == before
    finally:
        connection.close()


def test_sync_restores_edge_when_removed_callee_symbol_reappears(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    callee_source = "def fetch():\n    return 1\n"
    _write(root / "app" / "__init__.py", "")
    _write(root / "app" / "callee.py", callee_source)
    _write(
        root / "app" / "caller.py",
        "from app.callee import fetch\n\ndef call_site():\n    return fetch()\n",
    )
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        assert any(
            edge["kind"] == "CALLS" and edge["target"] == "app.callee.fetch"
            for edge in indexed_edge_rows(connection)
        )

        _write(root / "app" / "callee.py", "OTHER = 1\n")
        indexer.sync(registered)
        assert not any(
            edge["kind"] == "CALLS" and edge["target"] == "app.callee.fetch"
            for edge in indexed_edge_rows(connection)
        )
        pending = connection.execute(
            """
            SELECT COUNT(*) FROM code_unresolved_refs
            WHERE source_symbol_id = (
                SELECT id FROM code_symbols WHERE qualified_name = 'app.caller.call_site'
            )
            """
        ).fetchone()
        assert pending is not None and int(pending[0]) >= 1

        _write(root / "app" / "callee.py", callee_source)
        indexer.sync(registered)
        assert any(
            edge["kind"] == "CALLS"
            and edge["target"] == "app.callee.fetch"
            and edge["confidence"] == "RESOLVED_EXACT"
            for edge in indexed_edge_rows(connection)
        )
        assert foreign_key_check(connection) == []
    finally:
        connection.close()


def test_sync_restores_target_removed_pending_reference(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    callee_source = "def fetch():\n    return 1\n"
    _write(root / "app" / "__init__.py", "")
    _write(root / "app" / "callee.py", callee_source)
    _write(
        root / "app" / "caller.py",
        "from app.callee import fetch\n\ndef call_site():\n    return fetch()\n",
    )
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        with SqliteCodeUnitOfWork(connection).transaction() as repos:
            assert repos.files.delete_file(TENANT, "proj", "app/callee.py")
        pending = connection.execute(
            """
            SELECT reason, retry_state FROM code_unresolved_refs
            WHERE source_symbol_id = (
                SELECT id FROM code_symbols WHERE qualified_name = 'app.caller.call_site'
            )
            """
        ).fetchall()
        assert [(str(row["reason"]), str(row["retry_state"])) for row in pending] == [
            ("target_removed", "PENDING")
        ]

        _write(root / "app" / "callee.py", callee_source)
        indexer.sync(registered)

        assert any(
            edge["kind"] == "CALLS" and edge["target"] == "app.callee.fetch"
            for edge in indexed_edge_rows(connection)
        )
        remaining = connection.execute(
            """
            SELECT reason FROM code_unresolved_refs
            WHERE source_symbol_id = (
                SELECT id FROM code_symbols WHERE qualified_name = 'app.caller.call_site'
            )
            """
        ).fetchall()
        assert all(str(row["reason"]) != "target_removed" for row in remaining)
        caller_row = connection.execute(
            "SELECT COUNT(*) FROM code_files WHERE relative_path = 'app/caller.py'"
        ).fetchone()
        assert caller_row is not None and int(caller_row[0]) == 1
    finally:
        connection.close()


def test_sync_syntax_error_then_fixed(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "good.py", "def good():\n    return 1\n")
    _write(root / "app" / "target.py", "def works():\n    return 2\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        _write(root / "app" / "target.py", "def works(:\n    return 2\n")

        broken_result = indexer.sync(registered)

        assert broken_result.status == "PARTIAL"
        assert broken_result.counts.errors == 1
        row = connection.execute(
            "SELECT status, error FROM code_files WHERE relative_path = 'app/target.py'"
        ).fetchone()
        assert row is not None and str(row["status"]) == "PARSE_ERROR"
        assert row["error"]
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM code_symbols WHERE file_path = 'app/target.py'"
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM code_symbols WHERE file_path = 'app/good.py'"
            ).fetchone()[0]
            == 2
        )

        _write(root / "app" / "target.py", "def works():\n    return 42\n")
        fixed_result = indexer.sync(registered)

        assert fixed_result.status == "SUCCEEDED"
        assert fixed_result.counts.errors == 0
        row = connection.execute(
            "SELECT status, error FROM code_files WHERE relative_path = 'app/target.py'"
        ).fetchone()
        assert row is not None and str(row["status"]) == "INDEXED"
        assert row["error"] is None
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM code_symbols WHERE qualified_name = 'app.target.works'"
            ).fetchone()[0]
            == 1
        )
    finally:
        connection.close()


def test_sync_is_idempotent_on_unchanged_content(tmp_path: Path) -> None:
    destination = tmp_path / "corpus"
    destination.mkdir()
    root = materialize_project("python_project", destination)
    registered = register_project(root, project_id="python_project", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        before = table_snapshot(connection)

        first = indexer.sync(registered)
        middle = table_snapshot(connection)
        second = indexer.sync(registered)
        after = table_snapshot(connection)

        for result in (first, second):
            assert result.counts.created == 0
            assert result.counts.modified == 0
            assert result.counts.deleted == 0
            assert result.counts.moved == 0
            assert result.counts.edges == 0
            assert result.counts.unresolved == 0
        assert middle == before
        assert after == before
    finally:
        connection.close()


def test_concurrent_run_busy_and_stale_run_recovery(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "mod.py", "def value():\n    return 1\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        timeout = timedelta(minutes=5)
        indexer, _ = build_services(connection, clock=clock, stale_run_timeout=timeout)
        indexer.index(registered)
        runs_before = count_rows(connection, "code_index_runs")
        now = clock.now().isoformat()
        with SqliteCodeUnitOfWork(connection).transaction() as repos:
            repos.runs.start_run(
                run_id="active-run",
                tenant_id=TENANT,
                project_id="proj",
                kind="sync",
                started_at=now,
            )

        with pytest.raises(IndexRunBusyError):
            indexer.sync(registered)

        active = connection.execute(
            "SELECT status, finished_at FROM code_index_runs WHERE id = 'active-run'"
        ).fetchone()
        assert active is not None and str(active["status"]) == "RUNNING"
        assert active["finished_at"] is None
        assert count_rows(connection, "code_index_runs") == runs_before + 1

        clock.advance(timeout.total_seconds() + 1)
        result = indexer.sync(registered)

        stale = connection.execute(
            "SELECT status, finished_at, error_summary FROM code_index_runs WHERE id = 'active-run'"
        ).fetchone()
        assert stale is not None and str(stale["status"]) == "FAILED"
        assert stale["finished_at"] is not None
        assert stale["error_summary"]
        assert result.status == "SUCCEEDED"
        assert count_rows(connection, "code_index_runs") == runs_before + 2
    finally:
        connection.close()


def test_unreadable_file_mid_run_is_skipped_and_run_continues(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "good.py", "def good():\n    return 1\n")
    _write(root / "app" / "vanish.py", "def vanish():\n    return 2\n")
    spy = SpyFileSystem()
    registered = register_project(
        root, project_id="proj", languages=(Language.PYTHON,), file_system=spy
    )
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, file_system=spy, clock=FixedClock())
        vanish = str((root / "app" / "vanish.py").resolve())
        spy.fail_on_read_number[vanish] = 2

        result = indexer.index(registered)

        assert result.counts.skipped >= 1
        assert result.status == "PARTIAL"
        assert result.counts.errors == 0
        good = connection.execute(
            "SELECT COUNT(*) FROM code_symbols WHERE file_path = 'app/good.py'"
        ).fetchone()
        assert good is not None and int(good[0]) == 2
        row = connection.execute(
            "SELECT status, error FROM code_files WHERE relative_path = 'app/vanish.py'"
        ).fetchone()
        assert row is not None and str(row["status"]).startswith("SKIPPED_")
        assert row["error"]
        assert foreign_key_check(connection) == []
    finally:
        connection.close()


def test_database_never_stores_file_content_and_duplicates_are_dropped(
    tmp_path: Path,
) -> None:
    marker = "UNIQUE_BODY_MARKER_9f3c1a7b_never_store_file_content"
    root = tmp_path / "repo"
    _write(
        root / "app" / "mod.py",
        f'"""Docstring."""\n\ndef compute():\n    value = "{marker}"\n    return value\n',
    )
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        result = indexer.index(registered)
        assert result.counts.duplicates_dropped == 0
        for match in _marker_hits(connection, marker):
            pytest.fail(f"file content marker leaked into database: {match}")
        assert foreign_key_check(connection) == []
    finally:
        connection.close()


def _marker_hits(connection: sqlite3.Connection, marker: str) -> list[str]:
    hits: list[str] = []
    tables = [
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    ]
    for table in tables:
        columns = [
            str(row["name"]) for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        ]
        for column in columns:
            rows = connection.execute(
                f'SELECT "{column}" FROM "{table}" WHERE CAST("{column}" AS TEXT) LIKE ?',
                (f"%{marker}%",),
            ).fetchall()
            if rows:
                hits.append(f"{table}.{column}: {len(rows)} row(s)")
    return hits


# -- symlink-safe source reads (R1-001) --------------------------------------


class _StaticDiscovery:
    def __init__(self, relative_path: str, content: bytes) -> None:
        self._relative_path = relative_path
        self._content = content

    def discover(self, project: Any) -> DiscoveryResult:
        del project
        return DiscoveryResult(
            files=(
                DiscoveredFile(
                    relative_path=self._relative_path,
                    language=Language.PYTHON,
                    size=len(self._content),
                    sha256=hashlib.sha256(self._content).hexdigest(),
                    mtime_ns=1,
                ),
            ),
            skipped=(),
        )


class _SwappingDiscovery:
    def __init__(self, inner: FileDiscovery, swap: Any) -> None:
        self._inner = inner
        self._swap = swap

    def discover(self, project: Any) -> DiscoveryResult:
        result = self._inner.discover(project)
        self._swap()
        return result


def test_indexer_never_opens_symlinked_source_pointing_at_secret_inside_root(
    tmp_path: Path,
) -> None:
    marker = "SECRET_SYMLINK_MARKER_4a1e9c"
    root = tmp_path / "repo"
    _write(root / "app" / "keep.py", "def keep():\n    return 1\n")
    secret_target = root / "secrets" / "leaked.py"
    secret_content = f'def leaked():\n    """{marker}"""\n    return 1\n'
    _write(secret_target, secret_content)
    leak = root / "app" / "leak.py"
    os.symlink(secret_target, leak)
    spy = SpyFileSystem()
    registered = register_project(
        root, project_id="proj", languages=(Language.PYTHON,), file_system=spy
    )
    connection = open_database(tmp_path / "index.db")
    try:
        discovery = _StaticDiscovery("app/leak.py", secret_content.encode("utf-8"))
        indexer, _ = build_services(
            connection, file_system=spy, clock=FixedClock(), discovery=discovery
        )

        result = indexer.index(registered)

        assert result.status == "PARTIAL"
        assert [entry.relative_path for entry in result.skipped_entries] == ["app/leak.py"]
        assert result.skipped_entries[0].reason in {
            SkipReason.SYMLINK_NOT_FOLLOWED,
            SkipReason.CHANGED_DURING_RUN,
            SkipReason.SECRET_FILE,
        }
        assert spy.reads == []
        assert _marker_hits(connection, marker) == []
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM code_symbols WHERE file_path = 'app/leak.py'"
            ).fetchone()[0]
            == 0
        )
    finally:
        connection.close()


def test_indexer_skips_file_swapped_for_symlink_after_discovery(tmp_path: Path) -> None:
    marker = "SECRET_SWAP_MARKER_7b2d4f"
    root = tmp_path / "repo"
    _write(root / "app" / "keep.py", "def keep():\n    return 1\n")
    target = root / "app" / "target.py"
    _write(target, "def target():\n    return 1\n")
    secret_target = root / "secrets" / "hidden.py"
    _write(
        secret_target,
        f'def hidden():\n    """{marker}"""\n    return 1\n',
    )
    spy = SpyFileSystem()
    registered = register_project(
        root, project_id="proj", languages=(Language.PYTHON,), file_system=spy
    )

    def swap() -> None:
        target.unlink()
        os.symlink(secret_target, target)

    connection = open_database(tmp_path / "index.db")
    try:
        discovery = _SwappingDiscovery(FileDiscovery(spy), swap)
        indexer, _ = build_services(
            connection, file_system=spy, clock=FixedClock(), discovery=discovery
        )

        result = indexer.index(registered)

        skipped = {entry.relative_path: entry.reason for entry in result.skipped_entries}
        assert skipped["app/target.py"] in {
            SkipReason.SYMLINK_NOT_FOLLOWED,
            SkipReason.CHANGED_DURING_RUN,
        }
        assert str(secret_target.resolve()) not in spy.reads
        assert str(target.resolve()) not in spy.reads
        assert _marker_hits(connection, marker) == []
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM code_symbols WHERE file_path = 'app/target.py'"
            ).fetchone()[0]
            == 0
        )
    finally:
        connection.close()


# -- atomic sync phases: resolution_pending marker (R4-nonatomic-sync-phases) --


def _pending_paths(connection: sqlite3.Connection) -> list[str]:
    return [
        str(row["relative_path"])
        for row in connection.execute(
            "SELECT relative_path FROM code_files WHERE resolution_pending = 1 "
            "ORDER BY relative_path"
        ).fetchall()
    ]


def _write_caller_callee(root: Path) -> None:
    _write(root / "app" / "__init__.py", "")
    _write(root / "app" / "callee.py", "def fetch():\n    return 1\n")
    _write(
        root / "app" / "caller.py",
        "from app.callee import fetch\n\ndef call_site():\n    return fetch()\n",
    )


class _RaisingResolver:
    def __init__(self, delegate: Any, exc_factory: Any) -> None:
        self._delegate = delegate
        self._exc_factory = exc_factory
        self.calls = 0

    def resolve(self, extractions: Any, project_index: Any) -> Any:
        self.calls += 1
        if self.calls == 1:
            raise self._exc_factory()
        return self._delegate.resolve(extractions, project_index)


class _ResolverRegistry:
    def __init__(self, inner: Any, wrapper: Any) -> None:
        self._inner = inner
        self._wrapper = wrapper
        self._wrapped: dict[Language, Any] = {}

    def resolver_for(self, language: Language) -> Any:
        if language not in self._wrapped:
            self._wrapped[language] = self._wrapper(self._inner.resolver_for(language))
        return self._wrapped[language]


def test_resolver_failure_leaves_pending_marker_and_next_sync_repairs(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    _write_caller_callee(root)
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        failing_registry = _ResolverRegistry(
            DefaultCodeLanguageRegistry(),
            lambda inner: _RaisingResolver(inner, lambda: RuntimeError("resolver boom")),
        )
        failing_indexer, _ = build_services(connection, clock=clock, resolvers=failing_registry)
        with pytest.raises(RuntimeError, match="resolver boom"):
            failing_indexer.index(registered)

        assert _pending_paths(connection) == [
            "app/__init__.py",
            "app/callee.py",
            "app/caller.py",
        ]
        assert count_rows(connection, "code_edges") == 0

        clock.advance(1)
        indexer, freshness = build_services(connection, clock=clock)
        pending_report = freshness.check(registered)
        assert pending_report.status == "DEGRADED"

        repair = indexer.sync(registered)

        assert repair.counts.created == 0
        assert repair.counts.modified == 0
        assert _pending_paths(connection) == []
        assert any(
            edge["kind"] == "CALLS" and edge["target"] == "app.callee.fetch"
            for edge in indexed_edge_rows(connection)
        )
        assert freshness.check(registered).status == "SYNCED"
    finally:
        connection.close()


def test_project_index_build_failure_leaves_pending_marker_and_sync_repairs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    _write_caller_callee(root)
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    original = SqliteCodeProjectIndexBuilder.build
    state = {"failed": False}

    def flaky_build(self: SqliteCodeProjectIndexBuilder, tenant_id: str, project_id: str) -> Any:
        if not state["failed"]:
            state["failed"] = True
            raise RuntimeError("simulated project index build failure")
        return original(self, tenant_id, project_id)

    monkeypatch.setattr(SqliteCodeProjectIndexBuilder, "build", flaky_build)
    try:
        clock = FixedClock()
        indexer, freshness = build_services(connection, clock=clock)
        with pytest.raises(RuntimeError, match="simulated project index build"):
            indexer.index(registered)

        assert _pending_paths(connection) == [
            "app/__init__.py",
            "app/callee.py",
            "app/caller.py",
        ]
        assert freshness.check(registered).status != "SYNCED"

        clock.advance(1)
        repair = indexer.sync(registered)

        assert repair.counts.created == 0
        assert _pending_paths(connection) == []
        assert any(
            edge["kind"] == "CALLS" and edge["target"] == "app.callee.fetch"
            for edge in indexed_edge_rows(connection)
        )
        assert freshness.check(registered).status == "SYNCED"
    finally:
        connection.close()


class _FailOnceConnection:
    def __init__(self, inner: sqlite3.Connection, predicate: Any) -> None:
        self._inner = inner
        self._predicate = predicate
        self.failed = False

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        if not self.failed and self._predicate(sql):
            self.failed = True
            raise sqlite3.OperationalError("database is locked")
        return self._inner.execute(sql, parameters)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def test_sqlite_busy_during_resolution_leaves_pending_repaired_by_sync(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    _write_caller_callee(root)
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        failing_connection = _FailOnceConnection(
            connection,
            lambda sql: " ".join(sql.upper().split()).startswith("INSERT INTO CODE_EDGES"),
        )
        indexer, freshness = build_services(
            failing_connection,  # type: ignore[arg-type]
            clock=clock,
        )
        with pytest.raises(MemoryStorageUnavailableError):
            indexer.index(registered)

        assert failing_connection.failed is True
        assert _pending_paths(connection)
        assert freshness.check(registered).status != "SYNCED"

        repair = indexer.sync(registered)

        assert repair.counts.created == 0
        assert _pending_paths(connection) == []
        assert any(
            edge["kind"] == "CALLS" and edge["target"] == "app.callee.fetch"
            for edge in indexed_edge_rows(connection)
        )
    finally:
        connection.close()


def test_process_kill_after_phase_one_is_repaired_by_next_sync(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_caller_callee(root)
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        timeout = timedelta(minutes=5)
        killed_registry = _ResolverRegistry(
            DefaultCodeLanguageRegistry(),
            lambda inner: _RaisingResolver(inner, lambda: SystemExit("simulated process kill")),
        )
        killed_indexer, _ = build_services(
            connection, clock=clock, stale_run_timeout=timeout, resolvers=killed_registry
        )
        run_id, started = killed_indexer._begin_run(registered, IndexRunKind.INDEX)
        discovery = killed_indexer._discover_or_fail(registered, run_id, started)
        with pytest.raises(SystemExit):
            killed_indexer._run(registered, IndexRunKind.INDEX, run_id, started, discovery)

        assert _pending_paths(connection) == [
            "app/__init__.py",
            "app/callee.py",
            "app/caller.py",
        ]
        run_row = connection.execute(
            "SELECT status, finished_at FROM code_index_runs WHERE id = ?", (run_id,)
        ).fetchone()
        assert run_row is not None
        assert str(run_row["status"]) == "RUNNING"
        assert run_row["finished_at"] is None

        indexer, freshness = build_services(connection, clock=clock, stale_run_timeout=timeout)
        pending_report = freshness.check(registered)
        assert pending_report.status != "SYNCED"

        with pytest.raises(IndexRunBusyError):
            indexer.sync(registered)

        clock.advance(timeout.total_seconds() + 1)
        repair = indexer.sync(registered)

        assert repair.counts.created == 0
        assert _pending_paths(connection) == []
        assert any(
            edge["kind"] == "CALLS" and edge["target"] == "app.callee.fetch"
            for edge in indexed_edge_rows(connection)
        )
        stale = connection.execute(
            "SELECT status, error_summary FROM code_index_runs WHERE id = ?", (run_id,)
        ).fetchone()
        assert stale is not None
        assert str(stale["status"]) == "FAILED"
        assert "stale" in str(stale["error_summary"]).lower()
        assert freshness.check(registered).status == "SYNCED"
    finally:
        connection.close()


# -- run failure handling and BaseException interruption (R4-run-stuck-running) --


@pytest.mark.parametrize("interrupt_type", [KeyboardInterrupt, SystemExit])
def test_base_exception_marks_run_failed_and_reraises(
    tmp_path: Path, interrupt_type: type[BaseException]
) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "mod.py", "def value():\n    return 1\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        registry = _ResolverRegistry(
            DefaultCodeLanguageRegistry(),
            lambda inner: _RaisingResolver(inner, lambda: interrupt_type("simulated interrupt")),
        )
        indexer, _ = build_services(connection, clock=FixedClock(), resolvers=registry)
        with pytest.raises(interrupt_type):
            indexer.index(registered)

        row = connection.execute(
            "SELECT status, finished_at, error_summary FROM code_index_runs"
        ).fetchone()
        assert row is not None
        assert str(row["status"]) == "FAILED"
        assert row["finished_at"] is not None
        assert interrupt_type.__name__ in str(row["error_summary"])
    finally:
        connection.close()


class _FlakyFinishRuns:
    def __init__(self, inner: Any, state: dict[str, bool]) -> None:
        self._inner = inner
        self._state = state

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def finish_run(self, *args: Any, **kwargs: Any) -> Any:
        if not self._state["failed"]:
            self._state["failed"] = True
            raise sqlite3.OperationalError("simulated finish_run failure")
        return self._inner.finish_run(*args, **kwargs)


class _FlakyFinishUnitOfWork:
    def __init__(self, inner: SqliteCodeUnitOfWork) -> None:
        self._inner = inner
        self.state = {"failed": False}

    @contextmanager
    def _wrap(self, manager: Any) -> Iterator[CodeRepositories]:
        with manager as repos:
            yield CodeRepositories(
                files=repos.files,
                symbols=repos.symbols,
                edges=repos.edges,
                unresolved=repos.unresolved,
                runs=_FlakyFinishRuns(repos.runs, self.state),
                projects=repos.projects,
                project_index=repos.project_index,
            )

    def transaction(self) -> Any:
        return self._wrap(self._inner.transaction())

    def read(self) -> Any:
        return self._wrap(self._inner.read())


def test_failed_interrupt_finish_logs_and_stale_recovery_clears_busy(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "mod.py", "def value():\n    return 1\n")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        timeout = timedelta(minutes=5)
        uow = _FlakyFinishUnitOfWork(SqliteCodeUnitOfWork(connection))
        registry = _ResolverRegistry(
            DefaultCodeLanguageRegistry(),
            lambda inner: _RaisingResolver(inner, lambda: KeyboardInterrupt("simulated interrupt")),
        )
        indexer, _ = build_services(
            connection,
            clock=clock,
            stale_run_timeout=timeout,
            unit_of_work=uow,  # type: ignore[arg-type]
            resolvers=registry,
        )
        with (
            structlog.testing.capture_logs() as logs,
            pytest.raises(KeyboardInterrupt),
        ):
            indexer.index(registered)

        assert any(log.get("event") == "code_index_run_mark_failed_error" for log in logs)
        run_row = connection.execute("SELECT status, finished_at FROM code_index_runs").fetchone()
        assert run_row is not None
        assert str(run_row["status"]) == "RUNNING"
        assert run_row["finished_at"] is None

        normal_indexer, freshness = build_services(
            connection,
            clock=clock,
            stale_run_timeout=timeout,
            unit_of_work=uow,  # type: ignore[arg-type]
        )
        with pytest.raises(IndexRunBusyError):
            normal_indexer.sync(registered)

        clock.advance(timeout.total_seconds() + 1)
        result = normal_indexer.sync(registered)

        assert result.status == "SUCCEEDED"
        stale = connection.execute(
            "SELECT status, error_summary FROM code_index_runs ORDER BY started_at, id"
        ).fetchall()
        assert str(stale[0]["status"]) == "FAILED"
        assert "stale" in str(stale[0]["error_summary"]).lower()
        assert _pending_paths(connection) == []
        assert freshness.check(registered).status == "SYNCED"
    finally:
        connection.close()


# -- retryable skipped files (R3-sync-skipped-never-retried) -----------------


def test_sync_retries_previously_unreadable_file_and_freshness_degrades(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    _write(root / "app" / "good.py", "def good():\n    return 1\n")
    _write(root / "app" / "retry.py", "def retry_me():\n    return 2\n")
    spy = SpyFileSystem()
    registered = register_project(
        root, project_id="proj", languages=(Language.PYTHON,), file_system=spy
    )
    retry_path = str((root / "app" / "retry.py").resolve())
    spy.fail_on_read_number[retry_path] = 2
    spy.fail_errors[retry_path] = PermissionError("simulated unreadable file")
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        indexer, freshness = build_services(connection, file_system=spy, clock=clock)

        first = indexer.index(registered)

        assert first.status == "PARTIAL"
        row = connection.execute(
            "SELECT status FROM code_files WHERE relative_path = 'app/retry.py'"
        ).fetchone()
        assert row is not None and str(row["status"]) == "SKIPPED_UNREADABLE"
        assert freshness.check(registered).status == "DEGRADED"

        clock.advance(1)
        spy.fail_on_read_number.pop(retry_path)
        second = indexer.sync(registered)

        assert second.status == "SUCCEEDED"
        row = connection.execute(
            "SELECT status FROM code_files WHERE relative_path = 'app/retry.py'"
        ).fetchone()
        assert row is not None and str(row["status"]) == "INDEXED"
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM code_symbols WHERE qualified_name = 'app.retry.retry_me'"
            ).fetchone()[0]
            == 1
        )
        assert freshness.check(registered).status == "SYNCED"
    finally:
        connection.close()
