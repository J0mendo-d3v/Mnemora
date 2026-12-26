"""Deterministic complexity guards for full `index` (S9, S14, 19.5, D7, D12).

These tests never use wall-clock time. They count SQL statements and SQLite VM
steps (via a progress handler) and inspect `EXPLAIN QUERY PLAN` for every
statement that runs per file, so a quadratic per-file scan fails deterministically.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from code_index_support import (
    FixedClock,
    build_services,
    open_database,
    register_project,
    table_snapshot,
)
from mnemora.code_intel.kinds import Language
from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry

_WHITESPACE = re.compile(r"\s+")
_PROGRESS_STRIDE = 100
_SCOPE_COLUMNS = frozenset({"tenant_id", "project_id"})
_CODE_TABLES = (
    "code_symbols",
    "code_edges",
    "code_unresolved_refs",
    "code_unresolved_candidates",
    "code_symbol_fts",
    "code_files",
)


def _normalize(sql: str) -> str:
    return _WHITESPACE.sub(" ", sql).strip()


def _write_project(root: Path, files: int) -> None:
    """Generate a deterministic Python + TypeScript project like the D12 benchmark."""
    py_files = files // 2
    ts_files = files - py_files
    py_root = root / "py"
    py_root.mkdir(parents=True)
    (py_root / "__init__.py").write_text("", encoding="utf-8")
    for index in range(py_files):
        next_index = (index + 1) % py_files
        (py_root / f"mod_{index:04d}.py").write_text(
            f"from py.mod_{next_index:04d} import compute_{next_index:04d}\n"
            "\n"
            f"class Service{index:04d}:\n"
            "    def run(self, value: int) -> int:\n"
            "        return value + 1\n"
            "\n"
            f"def compute_{index:04d}(value: int) -> int:\n"
            f"    base = Service{index:04d}().run(value)\n"
            f"    return compute_{next_index:04d}(base) if value < 0 else base\n",
            encoding="utf-8",
        )
    ts_root = root / "ts"
    ts_root.mkdir(parents=True)
    for index in range(ts_files):
        next_index = (index + 1) % ts_files
        (ts_root / f"mod_{index:04d}.ts").write_text(
            f"import {{ compute_{next_index:04d} }} from './mod_{next_index:04d}';\n"
            "\n"
            f"export class Service{index:04d} {{\n"
            "  run(value: number): number {\n"
            "    return value + 1;\n"
            "  }\n"
            "}\n"
            "\n"
            f"export function compute_{index:04d}(value: number): number {{\n"
            f"  const base = new Service{index:04d}().run(value);\n"
            f"  return value < 0 ? compute_{next_index:04d}(base) : base;\n"
            "}\n",
            encoding="utf-8",
        )


class _RecordingConnection:
    """Delegating connection that records every executed statement template."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self.statements: Counter[str] = Counter()

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        self.statements[_normalize(sql)] += 1
        return self._connection.execute(sql, parameters)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)


class _CountingResolver:
    def __init__(self, inner: Any, registry: _CountingRegistry) -> None:
        self._inner = inner
        self._registry = registry

    def resolve(self, extractions: Any, project_index: Any) -> Any:
        self._registry.resolver_calls += 1
        self._registry.resolved_extractions += len(extractions)
        return self._inner.resolve(extractions, project_index)


class _CountingRegistry:
    """Same resolver instance per language, counting extractor and resolver work."""

    def __init__(self) -> None:
        self._inner = DefaultCodeLanguageRegistry()
        self._resolvers: dict[Language, _CountingResolver] = {}
        self.extractor_calls = 0
        self.resolver_calls = 0
        self.resolved_extractions = 0

    def extractor_for(self, language: Language) -> Any:
        self.extractor_calls += 1
        return self._inner.extractor_for(language)

    def extractor_version_for(self, language: Language) -> str:
        return self._inner.extractor_version_for(language)

    def resolver_for(self, language: Language) -> Any:
        cached = self._resolvers.get(language)
        if cached is None:
            cached = _CountingResolver(self._inner.resolver_for(language), self)
            self._resolvers[language] = cached
        return cached


@dataclass(frozen=True, slots=True)
class _Measurement:
    discovered: int
    symbols: int
    edges: int
    unresolved: int
    statements: Counter[str]
    vm_ticks: int
    extractor_calls: int
    resolver_calls: int
    resolved_extractions: int


def _is_full_scan(detail: str) -> bool:
    if not detail.startswith("SCAN "):
        return False
    if not any(table in detail for table in _CODE_TABLES):
        return False
    if "VIRTUAL TABLE INDEX 0:" in detail:
        suffix = detail.split("VIRTUAL TABLE INDEX 0:", 1)[1].strip()
        # FTS5 point lookups carry `=`/`M...` after the colon; an empty suffix is
        # a full virtual-table scan.
        return suffix == ""
    return True


def _is_scope_only_lookup(detail: str) -> bool:
    if "USING INDEX" not in detail and "USING COVERING INDEX" not in detail:
        return False
    if not any(table in detail for table in _CODE_TABLES):
        return False
    if "(" not in detail or not detail.endswith(")"):
        return False
    constraints = detail.rsplit("(", 1)[1][:-1]
    columns: set[str] = set()
    for part in constraints.split(" AND "):
        column = part.split("=", 1)[0]
        column = column.split(">", 1)[0].split("<", 1)[0].strip()
        columns.add(column)
    return bool(columns) and columns <= _SCOPE_COLUMNS


def _plan_violations(
    connection: sqlite3.Connection,
    statements: Counter[str],
    discovered: int,
) -> list[str]:
    per_file_threshold = max(5, discovered // 4)
    violations: list[str] = []
    for sql, count in sorted(statements.items()):
        if count < per_file_threshold:
            continue
        upper = sql.upper()
        if not upper.startswith(("SELECT", "INSERT", "UPDATE", "DELETE")):
            continue
        parameters = [None] * sql.count("?")
        plan = connection.execute(f"EXPLAIN QUERY PLAN {sql}", parameters).fetchall()
        for row in plan:
            detail = str(row["detail"])
            if _is_full_scan(detail) or _is_scope_only_lookup(detail):
                violations.append(f"{count}x {sql} -> {detail}")
    return violations


def _run_index(
    root: Path,
    database_path: Path,
    *,
    files: int | None = None,
    check_plans: bool = False,
) -> tuple[_Measurement, list[str]]:
    if files is not None:
        _write_project(root, files=files)
    connection = open_database(database_path)
    try:
        recording = _RecordingConnection(connection)
        registry = _CountingRegistry()
        ticks = 0

        def progress() -> int:
            nonlocal ticks
            ticks += 1
            return 0

        connection.set_progress_handler(progress, _PROGRESS_STRIDE)
        try:
            indexer, _ = build_services(
                recording,
                clock=FixedClock(),
                extractors=registry,
                resolvers=registry,
            )
            project = register_project(
                root,
                project_id="complexity",
                languages=(Language.PYTHON, Language.TYPESCRIPT),
            )
            result = indexer.index(project)
        finally:
            connection.set_progress_handler(None, 0)
        measurement = _Measurement(
            discovered=result.counts.discovered,
            symbols=result.counts.symbols,
            edges=result.counts.edges,
            unresolved=result.counts.unresolved,
            statements=recording.statements,
            vm_ticks=ticks,
            extractor_calls=registry.extractor_calls,
            resolver_calls=registry.resolver_calls,
            resolved_extractions=registry.resolved_extractions,
        )
        violations = (
            _plan_violations(connection, recording.statements, measurement.discovered)
            if check_plans
            else []
        )
        return measurement, violations
    finally:
        connection.close()


def test_full_index_has_no_per_file_full_scan_plans(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    measurement, violations = _run_index(
        root,
        tmp_path / "index.db",
        files=50,
        check_plans=True,
    )

    assert measurement.discovered == 51
    assert measurement.symbols > 0
    assert measurement.edges > 0
    assert violations == []


def test_full_index_work_scales_linearly_with_project_size(tmp_path: Path) -> None:
    small, _ = _run_index(tmp_path / "small", tmp_path / "small.db", files=50)
    large, _ = _run_index(tmp_path / "large", tmp_path / "large.db", files=100)

    assert small.discovered == 51
    assert large.discovered == 101
    assert sum(large.statements.values()) <= sum(small.statements.values()) * 2.2
    assert large.vm_ticks <= small.vm_ticks * 2.2
    assert large.resolved_extractions <= small.resolved_extractions * 2.2
    assert large.extractor_calls <= small.extractor_calls * 2.2
    assert large.resolver_calls <= small.resolver_calls * 2.2


def test_full_index_reindex_of_unchanged_project_is_idempotent(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root, files=20)
    connection = open_database(tmp_path / "index.db")
    try:
        indexer, _ = build_services(connection, clock=FixedClock())
        project = register_project(
            root,
            project_id="idempotent",
            languages=(Language.PYTHON, Language.TYPESCRIPT),
        )
        first = indexer.index(project)
        before = table_snapshot(connection)

        second = indexer.index(project)

        assert second.counts.created == 0
        assert second.counts.modified == 0
        assert second.counts.unchanged == first.counts.discovered
        assert second.counts.symbols == first.counts.symbols
        assert second.counts.edges == first.counts.edges
        assert table_snapshot(connection) == before
    finally:
        connection.close()
