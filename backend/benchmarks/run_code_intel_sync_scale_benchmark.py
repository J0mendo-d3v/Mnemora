"""Measure index and one-file sync cost on a synthetic ~5k-file project (R4-004).

Each measurement runs in its own process so peak RSS is attributable:

    timeout 900 backend/.venv/bin/python \
        backend/benchmarks/run_code_intel_sync_scale_benchmark.py \
        --phase index --files 5000
    timeout 900 backend/.venv/bin/python \
        backend/benchmarks/run_code_intel_sync_scale_benchmark.py \
        --phase sync --files 5000

The sync phase prepares an indexed database in a child process, then measures
the sync of one changed file in the parent process (whose RSS has not paid for
the index walk).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from mnemora.code_intel.discovery import FileDiscovery
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.index_ports import SystemClock
from mnemora.code_intel.indexer import CodeIndexerService
from mnemora.code_intel.kinds import Language
from mnemora.code_intel.registration import ProjectRegistration
from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry
from mnemora.infra.sqlite.code_queries import load_registered_project
from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import apply_migrations

TENANT = "default"
PROJECT_ID = "sync-scale"


def _peak_rss_mib() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)


def _write_project(root: Path, files: int) -> None:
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


class _CountingExtractor:
    def __init__(self, inner: Any, registry: _CountingRegistry) -> None:
        self._inner = inner
        self._registry = registry

    def extract(self, source: bytes, relative_path: str) -> Any:
        self._registry.extractor_calls += 1
        return self._inner.extract(source, relative_path)


class _CountingResolver:
    def __init__(self, inner: Any, registry: _CountingRegistry) -> None:
        self._inner = inner
        self._registry = registry

    def resolve(self, extractions: Any, project_index: Any) -> Any:
        self._registry.resolver_calls += 1
        self._registry.resolved_extractions += len(extractions)
        return self._inner.resolve(extractions, project_index)


class _CountingRegistry:
    """Wrap the default registry to count extractor/resolver invocations in a run."""

    def __init__(self) -> None:
        self._inner = DefaultCodeLanguageRegistry()
        self._extractors: dict[Language, _CountingExtractor] = {}
        self._resolvers: dict[Language, _CountingResolver] = {}
        self.extractor_calls = 0
        self.resolver_calls = 0
        self.resolved_extractions = 0

    def extractor_for(self, language: Language) -> Any:
        cached = self._extractors.get(language)
        if cached is None:
            cached = _CountingExtractor(self._inner.extractor_for(language), self)
            self._extractors[language] = cached
        return cached

    def resolver_for(self, language: Language) -> Any:
        cached = self._resolvers.get(language)
        if cached is None:
            cached = _CountingResolver(self._inner.resolver_for(language), self)
            self._resolvers[language] = cached
        return cached


def _build_indexer(connection: Any, registry: Any | None = None) -> CodeIndexerService:
    file_system = LocalFileSystem()
    resolved_registry = registry or DefaultCodeLanguageRegistry()
    return CodeIndexerService(
        discovery=FileDiscovery(file_system),
        extractors=resolved_registry,
        resolvers=resolved_registry,
        unit_of_work=SqliteCodeUnitOfWork(connection),
        file_system=file_system,
        clock=SystemClock(),
    )


def _register(connection: Any, root: Path) -> Any:
    file_system = LocalFileSystem()
    project = ProjectRegistration(file_system).register(
        tenant_id=TENANT,
        project_id=PROJECT_ID,
        root=str(root),
        languages=(Language.PYTHON, Language.TYPESCRIPT),
    )
    with SqliteCodeUnitOfWork(connection).transaction() as repos:
        repos.projects.ensure(project, now=SystemClock().now().isoformat())
    return project


def _index_phase(root: Path, database_path: Path, files: int) -> dict[str, Any]:
    _write_project(root, files)
    connection = connect(database_path, busy_timeout_ms=5000)
    apply_migrations(connection)
    try:
        project = _register(connection, root)
        registry = _CountingRegistry()
        indexer = _build_indexer(connection, registry)
        started = time.perf_counter()
        result = indexer.index(project)
        seconds = time.perf_counter() - started
        return {
            "phase": "index",
            "files": result.counts.discovered,
            "seconds": round(seconds, 3),
            "seconds_per_1k_files": round(seconds * 1000.0 / max(result.counts.discovered, 1), 3),
            "peak_rss_mib": _peak_rss_mib(),
            "counts": {
                "created": result.counts.created,
                "symbols": result.counts.symbols,
                "edges": result.counts.edges,
                "unresolved": result.counts.unresolved,
            },
            "extractor_calls": registry.extractor_calls,
            "resolver_calls": registry.resolver_calls,
            "resolved_extractions": registry.resolved_extractions,
            "status": result.status.value,
        }
    finally:
        connection.close()


def _sync_phase(root: Path, database_path: Path) -> dict[str, Any]:
    connection = connect(database_path, busy_timeout_ms=5000)
    try:
        project = load_registered_project(connection, TENANT, PROJECT_ID)
        assert project is not None
        changed = root / "py" / "mod_0000.py"
        changed.write_text(
            changed.read_text(encoding="utf-8")
            + "\n\ndef benchmark_added_symbol() -> int:\n    return 42\n",
            encoding="utf-8",
        )
        registry = _CountingRegistry()
        indexer = _build_indexer(connection, registry)
        started = time.perf_counter()
        result = indexer.sync(project)
        seconds = time.perf_counter() - started
        return {
            "phase": "sync",
            "files": result.counts.discovered,
            "seconds": round(seconds, 3),
            "peak_rss_mib": _peak_rss_mib(),
            "counts": {
                "modified": result.counts.modified,
                "deleted": result.counts.deleted,
                "symbols": result.counts.symbols,
                "edges": result.counts.edges,
                "unresolved": result.counts.unresolved,
            },
            "extractor_calls": registry.extractor_calls,
            "resolver_calls": registry.resolver_calls,
            "resolved_extractions": registry.resolved_extractions,
            "status": result.status.value,
        }
    finally:
        connection.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("index", "sync"), required=True)
    parser.add_argument("--files", type=int, default=5000)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--database", type=Path)
    args = parser.parse_args(argv)

    if args.phase == "index":
        if args.root is None or args.database is None:
            with tempfile.TemporaryDirectory(prefix="mnemora-code-sync-scale-index-") as tmp:
                scratch = Path(tmp)
                result = _index_phase(scratch / "root", scratch / "index.db", args.files)
        else:
            args.root.mkdir(parents=True, exist_ok=True)
            result = _index_phase(args.root, args.database, args.files)
        print(json.dumps({"machine": _machine_info(), "results": result}, sort_keys=True))
        return 0

    with tempfile.TemporaryDirectory(prefix="mnemora-code-sync-scale-sync-") as tmp:
        scratch = Path(tmp)
        root = args.root or scratch / "root"
        database = args.database or scratch / "index.db"
        subprocess.run(
            [
                sys.executable,
                __file__,
                "--phase",
                "index",
                "--files",
                str(args.files),
                "--root",
                str(root),
                "--database",
                str(database),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        result = _sync_phase(root, database)
        print(json.dumps({"machine": _machine_info(), "results": result}, sort_keys=True))
    return 0


def _machine_info() -> dict[str, Any]:
    cpu_model = platform.processor() or "unknown"
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    mem_total = 0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                mem_total = int(line.split()[1]) * 1024
                break
    except OSError:
        pass
    return {
        "cpu_model": cpu_model,
        "cpu_count": os.cpu_count(),
        "mem_total_bytes": mem_total,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
    }


if __name__ == "__main__":
    raise SystemExit(main())
