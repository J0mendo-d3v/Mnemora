"""End-to-end indexer tests against the committed corpus manifests (S9, S14, D7)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from code_corpus_support import PROJECTS, expected_manifest, materialize_project
from code_index_support import (
    FixedClock,
    SpyFileSystem,
    build_services,
    count_rows,
    foreign_key_check,
    indexed_edge_rows,
    indexed_symbol_rows,
    indexed_unresolved_rows,
    open_database,
    register_project,
    table_snapshot,
)
from mnemora.code_intel.kinds import Language


def _tuple_symbols(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return sorted(
        (
            row["kind"],
            row["qualified_name"],
            row["name"],
            row["file"],
            row["start_line"],
            row["parent"],
        )
        for row in rows
    )


def _expected_symbols(manifest: dict[str, Any]) -> list[tuple[Any, ...]]:
    return sorted(
        (
            item["kind"],
            item["qualified_name"],
            item["name"],
            item["file"],
            item["start_line"],
            item["parent"],
        )
        for item in manifest["symbols"]
    )


def _expected_edges(manifest: dict[str, Any]) -> list[tuple[Any, ...]]:
    return sorted(
        (item["kind"], item["source"], item["target"], item["confidence"])
        for item in manifest["resolved_edges"]
    )


def _actual_edges(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return sorted((row["kind"], row["source"], row["target"], row["confidence"]) for row in rows)


def _expected_unresolved(manifest: dict[str, Any]) -> list[tuple[Any, ...]]:
    return sorted(
        (
            item["kind"],
            item["source"],
            item["name"],
            item["confidence"],
            item["reason"],
            tuple(sorted(item["candidates"])),
        )
        for item in manifest["unresolved_refs"]
    )


def _actual_unresolved(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return sorted(
        (
            row["kind"],
            row["source"],
            row["name"],
            row["confidence"],
            row["reason"],
            tuple(sorted(row["candidates"])),
        )
        for row in rows
    )


@pytest.mark.parametrize("project", PROJECTS)
def test_index_end_to_end_matches_expected_manifest(project: str, tmp_path: Path) -> None:
    manifest = expected_manifest(project)
    destination = tmp_path / "corpus"
    destination.mkdir()
    root = materialize_project(project, destination)
    spy = SpyFileSystem()
    registered = register_project(
        root,
        project_id=project,
        languages=tuple(Language(value) for value in manifest["languages"]),
        file_system=spy,
    )
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        indexer, _ = build_services(connection, file_system=spy, clock=clock)

        result = indexer.index(registered)

        assert result.kind == "index"
        assert result.counts.discovered == len(
            {symbol["file"] for symbol in manifest["symbols"]}
            | {entry["file"] for entry in manifest["errors"]}
        )
        assert result.counts.created == result.counts.discovered
        assert result.counts.modified == 0
        assert result.counts.deleted == 0
        assert result.counts.moved == 0
        assert result.counts.errors == len(manifest["errors"])
        assert result.status == "PARTIAL"

        assert _tuple_symbols(indexed_symbol_rows(connection)) == _expected_symbols(manifest)
        assert _actual_edges(indexed_edge_rows(connection)) == _expected_edges(manifest)
        assert _actual_unresolved(indexed_unresolved_rows(connection)) == _expected_unresolved(
            manifest
        )

        files = {
            str(row["relative_path"]): (str(row["status"]), row["error"])
            for row in connection.execute(
                "SELECT relative_path, status, error FROM code_files"
            ).fetchall()
        }
        for entry in manifest["errors"]:
            status, error = files[entry["file"]]
            assert status == entry["status"]
            assert error

        skipped_paths = {entry.relative_path for entry in result.skipped_entries}
        for entry in manifest["skipped"]:
            path = entry["file"]
            assert path not in files
            covered = path in skipped_paths or any(
                path.startswith(skip + "/") for skip in skipped_paths
            )
            assert covered, (path, sorted(skipped_paths))

        forbidden_markers = (
            "/.env",
            "/secrets/",
            "/outside-link.py",
            f"/{project}_outside.py",
            "/.venv/",
            "/node_modules/",
        )
        for read_path in spy.reads:
            assert not any(marker in read_path for marker in forbidden_markers), read_path

        assert foreign_key_check(connection) == []
        assert count_rows(connection, "code_projects") == 1
        assert count_rows(connection, "code_index_runs") == 1
        run_row = connection.execute(
            """
            SELECT status, files_seen, files_created, files_modified, files_unchanged,
                   files_deleted, files_moved, files_skipped, files_errored,
                   symbols_indexed, edges_indexed, unresolved_indexed,
                   duplicates_dropped, unsupported_constructs, duration_ms, error_summary
            FROM code_index_runs
            """
        ).fetchone()
        assert run_row is not None
        assert str(run_row["status"]) == "PARTIAL"
        assert int(run_row["files_seen"]) == result.counts.discovered
        assert int(run_row["files_created"]) == result.counts.created
        assert int(run_row["files_modified"]) == result.counts.modified
        assert int(run_row["files_unchanged"]) == result.counts.unchanged
        assert int(run_row["files_deleted"]) == result.counts.deleted
        assert int(run_row["files_moved"]) == result.counts.moved
        assert int(run_row["files_skipped"]) == result.counts.skipped
        assert int(run_row["files_errored"]) == result.counts.errors
        assert int(run_row["symbols_indexed"]) == result.counts.symbols
        assert int(run_row["edges_indexed"]) == result.counts.edges
        assert int(run_row["unresolved_indexed"]) == result.counts.unresolved
        assert int(run_row["duplicates_dropped"]) == result.counts.duplicates_dropped
        assert int(run_row["unsupported_constructs"]) == result.counts.unsupported_constructs
        assert int(run_row["duration_ms"]) == int(result.duration_ms)
        assert run_row["error_summary"]
    finally:
        connection.close()


def test_persisted_partial_run_reads_back_identically_to_result(tmp_path: Path) -> None:
    from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork

    root = tmp_path / "repo"
    (root / "app").mkdir(parents=True)
    (root / "app" / "good.py").write_text("def good():\n    return 1\n", encoding="utf-8")
    (root / "app" / "broken.py").write_text("def broken(:\n    return 2\n", encoding="utf-8")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        indexer, _ = build_services(connection, clock=clock)
        clock.advance(3)
        result = indexer.index(registered)
        assert result.status == "PARTIAL"
        assert result.counts.errors == 1

        uow = SqliteCodeUnitOfWork(connection)
        with uow.read() as repos:
            stored = repos.runs.get_run(
                result.run_id,
                tenant_id=registered.tenant_id,
                project_id=registered.project_id,
            )
            listed = repos.runs.list_runs(registered.tenant_id, registered.project_id, limit=1)
        assert stored is not None
        assert stored.status == result.status.value
        assert stored.kind == result.kind.value
        assert stored.started_at == result.started_at
        assert stored.finished_at == result.finished_at
        assert stored.error_summary == result.error_summary
        assert stored.duration_ms == int(result.duration_ms)
        assert stored.counts == result.counts
        assert listed == (stored,)
    finally:
        connection.close()


def test_index_twice_yields_identical_rows(tmp_path: Path) -> None:
    destination = tmp_path / "corpus"
    destination.mkdir()
    root = materialize_project("python_project", destination)
    registered = register_project(root, project_id="python_project", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        indexer.index(registered)
        first = table_snapshot(connection)
        second_result = indexer.index(registered)
        second = table_snapshot(connection)
        assert second == first
        assert second_result.counts.created == 0
        assert second_result.counts.modified == 0
        assert second_result.counts.deleted == 0
        assert foreign_key_check(connection) == []
    finally:
        connection.close()


def test_index_records_failed_root_discovery_without_touching_index(
    tmp_path: Path,
) -> None:
    from mnemora.code_intel.indexer import IndexRootDiscoveryError

    root = tmp_path / "repo"
    (root / "app").mkdir(parents=True)
    (root / "app" / "main.py").write_text("def main():\n    return 1\n", encoding="utf-8")
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        indexer, _ = build_services(connection, clock=clock)
        indexer.index(registered)
        before = table_snapshot(connection)
        run_count_before = count_rows(connection, "code_index_runs")
        clock.advance(1)
        root.rename(tmp_path / "gone")

        with pytest.raises(IndexRootDiscoveryError):
            indexer.sync(registered)

        assert table_snapshot(connection) == before
        assert count_rows(connection, "code_index_runs") == run_count_before + 1
        row = connection.execute(
            """
            SELECT status, finished_at, error_summary FROM code_index_runs
            ORDER BY started_at DESC, id DESC LIMIT 1
            """
        ).fetchone()
        assert row is not None
        assert str(row["status"]) == "FAILED"
        assert row["finished_at"] is not None
        assert "discovery" in str(row["error_summary"]).lower()
    finally:
        connection.close()


def test_sync_before_any_index_behaves_like_full_index(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "app" / "callee.py").write_text("def fetch():\n    return 1\n", encoding="utf-8")
    (root / "app" / "caller.py").write_text(
        "from app.callee import fetch\n\ndef call_site():\n    return fetch()\n",
        encoding="utf-8",
    )
    registered = register_project(root, project_id="proj", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())

        result = indexer.sync(registered)

        assert result.kind == "sync"
        assert result.counts.discovered == 3
        assert result.counts.created == result.counts.discovered
        assert result.counts.modified == 0
        assert result.counts.unchanged == 0
        assert result.counts.deleted == 0
        assert result.status == "SUCCEEDED"
        assert any(
            edge["kind"] == "CALLS" and edge["target"] == "app.callee.fetch"
            for edge in indexed_edge_rows(connection)
        )
        second = indexer.sync(registered)
        assert second.counts.created == 0
        assert second.counts.modified == 0
        assert second.counts.edges == 0
    finally:
        connection.close()


def _tenant_rows(connection: Any, tenant_id: str) -> dict[str, list[tuple[object, ...]]]:
    rows: dict[str, list[tuple[object, ...]]] = {}
    for table in (
        "code_files",
        "code_symbols",
        "code_edges",
        "code_unresolved_refs",
        "code_index_runs",
    ):
        fetched = connection.execute(
            f"SELECT * FROM {table} WHERE tenant_id = ?", (tenant_id,)
        ).fetchall()
        rows[table] = sorted(tuple(row) for row in fetched)
    return rows


def test_index_is_scoped_by_tenant_even_with_same_project_id(tmp_path: Path) -> None:
    root_a = tmp_path / "root-a"
    root_b = tmp_path / "root-b"
    (root_a / "app").mkdir(parents=True)
    (root_b / "app").mkdir(parents=True)
    (root_a / "app" / "shared.py").write_text("def only_a():\n    return 1\n", encoding="utf-8")
    (root_b / "app" / "shared.py").write_text("def only_b():\n    return 2\n", encoding="utf-8")
    project_a = register_project(
        root_a, project_id="shared", tenant_id="tenant-a", languages=(Language.PYTHON,)
    )
    spy_b = SpyFileSystem()
    project_b = register_project(
        root_b,
        project_id="shared",
        tenant_id="tenant-b",
        languages=(Language.PYTHON,),
        file_system=spy_b,
    )
    connection = open_database(tmp_path / "index.db")
    try:
        indexer_a, freshness_a = build_services(connection, clock=FixedClock())
        indexer_a.index(project_a)
        before_a = _tenant_rows(connection, "tenant-a")

        indexer_b, freshness_b = build_services(connection, file_system=spy_b, clock=FixedClock())
        result_b = indexer_b.index(project_b)

        assert result_b.counts.discovered == 1
        assert result_b.counts.created == 1
        assert result_b.counts.unchanged == 0
        assert _tenant_rows(connection, "tenant-a") == before_a
        assert all(str(root_a.resolve()) not in read_path for read_path in spy_b.reads)
        assert freshness_a.check(project_a).status == "SYNCED"
        assert freshness_b.check(project_b).status == "SYNCED"
        b_symbols = connection.execute(
            "SELECT qualified_name FROM code_symbols WHERE tenant_id = 'tenant-b'"
        ).fetchall()
        assert sorted(str(row[0]) for row in b_symbols) == ["app.shared", "app.shared.only_b"]
    finally:
        connection.close()


def test_index_run_persists_unsupported_constructs_separately(tmp_path: Path) -> None:
    from mnemora.code_intel.extraction import ExtractionResult
    from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork

    assert (
        ExtractionResult(
            relative_path="src/mod.ts", language=Language.TYPESCRIPT
        ).unsupported_constructs
        == 0
    )
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "mod.ts").write_text(
        "export function parse(x: string): void;\n"
        "export function parse(x: any): void {}\n"
        "export namespace Legacy {\n"
        "  export function helper(): void {}\n"
        "}\n",
        encoding="utf-8",
    )
    registered = register_project(root, project_id="proj", languages=(Language.TYPESCRIPT,))
    connection = open_database(tmp_path / "index.db")
    try:
        clock = FixedClock()
        indexer, _ = build_services(connection, clock=clock)
        result = indexer.index(registered)

        assert result.counts.duplicates_dropped == 1
        assert result.counts.unsupported_constructs == 1
        row = connection.execute(
            "SELECT duplicates_dropped, unsupported_constructs FROM code_index_runs"
        ).fetchone()
        assert row is not None
        assert int(row["duplicates_dropped"]) == 1
        assert int(row["unsupported_constructs"]) == 1
        with SqliteCodeUnitOfWork(connection).read() as repos:
            stored = repos.runs.get_run(
                result.run_id,
                tenant_id=registered.tenant_id,
                project_id=registered.project_id,
            )
        assert stored is not None
        assert stored.counts.unsupported_constructs == 1
        assert stored.counts == result.counts
    finally:
        connection.close()
