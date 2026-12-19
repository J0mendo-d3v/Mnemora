"""Fixed-seed incremental sync property tests against fresh full indexes (S9, S14, D7)."""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path

import pytest

from code_corpus_support import PROJECTS, expected_manifest, materialize_project
from code_index_support import (
    FixedClock,
    build_services,
    open_database,
    register_project,
)

SEED = 20240315
STEPS = 25
OPERATIONS = ("append", "revert", "new", "delete", "move", "corrupt", "repair")


def _snippet(language: str, number: int) -> str:
    if language == "python":
        return f"def generated_{number}():\n    return {number}\n"
    return f"export function generated{number}(): number {{\n  return {number};\n}}\n"


def _corrupt_snippet(language: str, number: int) -> str:
    if language == "python":
        return f"def broken_{number}(:\n    return {number}\n"
    return f"export function broken{number}(: number {{\n  return {number};\n}}\n"


def _writable_file(root: Path, language: str, number: int) -> str:
    if language == "python":
        return f"generated/gen_{number}.py"
    return f"src/gen_{number}.ts"


def _source_files(project: str) -> list[str]:
    manifest = expected_manifest(project)
    return sorted(
        {symbol["file"] for symbol in manifest["symbols"]}
        | {entry["file"] for entry in manifest["errors"]}
    )


class _TreeEditor:
    def __init__(self, root: Path, project: str) -> None:
        self.root = root
        self.project = project
        self.language = "python" if project == "python_project" else "typescript"
        self.current = set(_source_files(project))
        self.history: dict[str, list[str]] = {}
        self.corrupted: set[str] = set()
        self.counter = 0

    def _next_number(self) -> int:
        self.counter += 1
        return self.counter

    def _write(self, relative: str, content: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def _remember(self, relative: str) -> None:
        path = self.root / relative
        self.history.setdefault(relative, []).append(path.read_text(encoding="utf-8"))

    def _pick(self, rng: random.Random) -> str:
        return rng.choice(sorted(self.current))

    def apply(self, operation: str, rng: random.Random) -> None:
        if operation == "append":
            relative = self._pick(rng)
            self._remember(relative)
            content = (self.root / relative).read_text(encoding="utf-8")
            self._write(relative, content + "\n" + _snippet(self.language, self._next_number()))
            self.corrupted.discard(relative)
            return
        if operation == "revert":
            revertible = sorted(path for path, versions in self.history.items() if versions)
            if not revertible:
                self.apply("append", rng)
                return
            relative = rng.choice(revertible)
            self._write(relative, self.history[relative].pop())
            self.corrupted.discard(relative)
            return
        if operation == "new":
            relative = _writable_file(self.root, self.language, self._next_number())
            self._write(relative, _snippet(self.language, self._next_number()))
            self.current.add(relative)
            self.corrupted.discard(relative)
            return
        if operation == "delete":
            if len(self.current) <= 1:
                self.apply("new", rng)
            relative = self._pick(rng)
            (self.root / relative).unlink()
            self.current.discard(relative)
            self.corrupted.discard(relative)
            return
        if operation == "move":
            relative = self._pick(rng)
            old = self.root / relative
            content = old.read_text(encoding="utf-8")
            suffix = Path(relative).suffix
            parent = Path(relative).parent
            number = self._next_number()
            new_relative = (parent / f"moved_{number}{suffix}").as_posix()
            self._write(new_relative, content)
            old.unlink()
            self.current.discard(relative)
            self.current.add(new_relative)
            self.corrupted.discard(relative)
            if relative in self.history:
                self.history[new_relative] = self.history.pop(relative)
            return
        if operation == "corrupt":
            relative = self._pick(rng)
            self._remember(relative)
            self._write(relative, _corrupt_snippet(self.language, self._next_number()))
            self.corrupted.add(relative)
            return
        if operation == "repair":
            if self.corrupted:
                relative = rng.choice(sorted(self.corrupted))
            else:
                relative = self._pick(rng)
                self._remember(relative)
            self._write(relative, _snippet(self.language, self._next_number()))
            self.corrupted.discard(relative)
            return
        raise AssertionError(f"unknown operation {operation}")


def _snapshot(
    connection: sqlite3.Connection, tenant_id: str, project_id: str
) -> dict[str, list[tuple[object, ...]]]:
    queries = {
        "files": """
            SELECT relative_path, language, size, sha256, status, error, mtime_ns,
                   indexed_at, resolution_pending
            FROM code_files
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY relative_path
        """,
        "symbols": """
            SELECT id, tenant_id, project_id, file_path, kind, name, qualified_name,
                   signature, docstring, start_line, start_column, end_line, end_column,
                   exported, parent_symbol_id
            FROM code_symbols
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY id
        """,
        "edges": """
            SELECT source_symbol_id, target_symbol_id, edge_kind, confidence,
                   evidence_source, ref_start_line, ref_start_column, ref_end_line,
                   ref_end_column, strategy
            FROM code_edges
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY source_symbol_id, target_symbol_id, edge_kind,
                     ref_start_line, ref_start_column, ref_end_line, ref_end_column
        """,
        "unresolved": """
            SELECT source_symbol_id, kind, name, confidence, reason, candidates,
                   evidence_source, strategy, ref_start_line, ref_start_column,
                   ref_end_line, ref_end_column, retry_state, retry_count,
                   last_attempt_at
            FROM code_unresolved_refs
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY source_symbol_id, kind, name, confidence, reason
        """,
        "fts": """
            SELECT symbol_id, tenant_id, project_id, name, qualified_name, signature,
                   docstring, path
            FROM code_symbol_fts
            WHERE tenant_id = ? AND project_id = ?
            ORDER BY symbol_id
        """,
    }
    return {
        name: [tuple(row) for row in connection.execute(sql, (tenant_id, project_id)).fetchall()]
        for name, sql in queries.items()
    }


@pytest.mark.parametrize("project", PROJECTS)
def test_incremental_sync_matches_fresh_full_index_after_random_edits(
    project: str, tmp_path: Path
) -> None:
    destination = tmp_path / "incremental"
    destination.mkdir()
    root = materialize_project(project, destination)
    registered = register_project(root, project_id=project)
    dictionary = tmp_path / "incremental.db"
    connection = open_database(dictionary)
    try:
        clock = FixedClock()
        indexer, _ = build_services(connection, clock=clock)
        initial = indexer.index(registered)
        assert initial.status in {"SUCCEEDED", "PARTIAL"}

        rng = random.Random(SEED)
        sequence = list(OPERATIONS)
        rng.shuffle(sequence)
        sequence.extend(rng.choice(OPERATIONS) for _ in range(STEPS - len(sequence)))
        editor = _TreeEditor(root, project)
        for step, operation in enumerate(sequence, start=1):
            editor.apply(operation, rng)
            result = indexer.sync(registered)
            assert result.status in {"SUCCEEDED", "PARTIAL"}, (step, operation, result)

        incremental = _snapshot(connection, registered.tenant_id, registered.project_id)
        fresh_connection = open_database(tmp_path / "fresh.db")
        try:
            fresh_registered = register_project(root, project_id=project)
            fresh_indexer, _ = build_services(fresh_connection, clock=FixedClock())
            fresh_result = fresh_indexer.index(fresh_registered)
            assert fresh_result.status in {"SUCCEEDED", "PARTIAL"}
            fresh = _snapshot(
                fresh_connection,
                fresh_registered.tenant_id,
                fresh_registered.project_id,
            )
        finally:
            fresh_connection.close()

        assert incremental == fresh
        assert incremental["files"]
        assert incremental["symbols"]
    finally:
        connection.close()
