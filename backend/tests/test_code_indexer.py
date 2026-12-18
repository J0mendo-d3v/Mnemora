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
                   duplicates_dropped, duration_ms, error_summary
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
