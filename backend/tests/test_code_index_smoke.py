"""Smoke indexing of this repository's own backend/src (D11, S14 invariants)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from code_index_support import (
    FixedClock,
    build_services,
    count_rows,
    foreign_key_check,
    open_database,
    register_project,
)
from mnemora.code_intel.kinds import Language

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"


def _symbol_spans(
    connection: sqlite3.Connection, root: Path
) -> list[tuple[str, int, int, int, int]]:
    rows = connection.execute(
        """
        SELECT file_path, start_line, start_column, end_line, end_column
        FROM code_symbols
        """
    ).fetchall()
    return [
        (
            str(row["file_path"]),
            int(row["start_line"]),
            int(row["start_column"]),
            int(row["end_line"]),
            int(row["end_column"]),
        )
        for row in rows
    ]


def _assert_symbol_spans_valid(connection: sqlite3.Connection, root: Path) -> None:
    line_cache: dict[str, list[str]] = {}
    for file_path, start_line, start_column, end_line, end_column in _symbol_spans(
        connection, root
    ):
        lines = line_cache.setdefault(
            file_path,
            (root / file_path).read_text(encoding="utf-8").split("\n"),
        )
        assert 1 <= start_line <= end_line <= len(lines), (
            file_path,
            start_line,
            end_line,
            len(lines),
        )
        assert start_column >= 1 and end_column >= 1
        if start_line == end_line:
            assert end_column > start_column
        assert start_column <= len(lines[start_line - 1]) + 1
        assert end_column <= len(lines[end_line - 1]) + 1


def _assert_no_duplicate_ids_and_aligned_fts(connection: sqlite3.Connection) -> None:
    distinct_ids = connection.execute("SELECT COUNT(DISTINCT id) FROM code_symbols").fetchone()
    assert distinct_ids is not None
    assert int(distinct_ids[0]) == count_rows(connection, "code_symbols")
    orphan_fts = connection.execute(
        """
        SELECT COUNT(*) FROM code_symbol_fts f
        LEFT JOIN code_symbols s
          ON s.rowid = f.rowid
         AND s.id = f.symbol_id
         AND s.tenant_id = f.tenant_id
         AND s.project_id = f.project_id
        WHERE s.id IS NULL
        """
    ).fetchone()
    assert orphan_fts is not None and int(orphan_fts[0]) == 0
    assert foreign_key_check(connection) == []


def test_index_this_repository_backend_src_invariants(tmp_path: Path) -> None:
    assert SRC_ROOT.is_dir()
    registered = register_project(
        SRC_ROOT,
        project_id="mnemora-backend-src",
        languages=(Language.PYTHON,),
    )
    connection = open_database(tmp_path / "smoke.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        result = indexer.index(registered)

        assert result.status in {"SUCCEEDED", "PARTIAL"}
        _assert_no_duplicate_ids_and_aligned_fts(connection)
        _assert_symbol_spans_valid(connection, SRC_ROOT)
    finally:
        connection.close()


def test_synthetic_duplicate_declarations_counted_and_run_succeeds(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / "app").mkdir(parents=True)
    (root / "app" / "mod.py").write_text(
        "try:\n"
        "    def compute():\n"
        "        return 1\n"
        "except Exception:\n"
        "    def compute():\n"
        "        return 2\n"
        "\n"
        "\n"
        "class Worker:\n"
        "    @property\n"
        "    def value(self):\n"
        "        return self._value\n"
        "\n"
        "    @value.setter\n"
        "    def value(self, new_value):\n"
        "        self._value = new_value\n",
        encoding="utf-8",
    )
    registered = register_project(root, project_id="synthetic", languages=(Language.PYTHON,))
    connection = open_database(tmp_path / "synthetic.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        result = indexer.index(registered)

        assert result.status == "SUCCEEDED"
        assert result.counts.duplicates_dropped >= 1
        assert result.counts.unsupported_constructs == 0
        assert count_rows(connection, "code_symbols") >= 2
        _assert_no_duplicate_ids_and_aligned_fts(connection)
        _assert_symbol_spans_valid(connection, root)
    finally:
        connection.close()
