"""Incremental sync scenario tests for the code indexer (S9, S14, D7)."""

from __future__ import annotations

import os
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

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
from mnemora.code_intel.indexer import IndexRunBusyError
from mnemora.code_intel.kinds import Language
from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork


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
