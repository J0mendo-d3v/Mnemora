"""D12 benchmark for the Phase 3 code intelligence graph.

Runs one target per invocation so peak RSS and DB size stay attributable:

    timeout 900 backend/.venv/bin/python \
        backend/benchmarks/run_code_intel_benchmark.py --target showcase
    timeout 900 backend/.venv/bin/python \
        backend/benchmarks/run_code_intel_benchmark.py --target synthetic

``showcase`` copies this repository's `backend/src` and `apps/web/src` into a
temporary authorized root; ``synthetic`` generates a deterministic ~1k-file
Python + TypeScript project in a temporary directory. Each target measures index
time (and per 1k files), sync with one changed file, freshness check, search
p50/p95 over 60 queries, callers/impact/explore p50/p95 over 50 iterations,
explore response bytes, peak RSS and SQLite DB size.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import resource
import shutil
import sqlite3
import tempfile
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from mnemora.code_intel.discovery import FileDiscovery
from mnemora.code_intel.explore import CodeExploreService, ExploreQuery
from mnemora.code_intel.filesystem import LocalFileSystem
from mnemora.code_intel.freshness import FreshnessService
from mnemora.code_intel.index_ports import SystemClock
from mnemora.code_intel.indexer import CodeIndexerService
from mnemora.code_intel.kinds import Language
from mnemora.code_intel.queries import CodeQueryService
from mnemora.code_intel.registration import ProjectRegistration
from mnemora.infra.codeintel.registry import DefaultCodeLanguageRegistry
from mnemora.infra.sqlite.code_queries import SqliteCodeQueryReadPort
from mnemora.infra.sqlite.code_uow import SqliteCodeUnitOfWork
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import apply_migrations

REPO_ROOT = Path(__file__).resolve().parents[2]
TENANT = "default"
PROJECT_ID = "bench-project"
SEARCH_QUERIES = 60
TRAVERSAL_ITERATIONS = 50
EXPLORE_ITERATIONS = 50
FRESHNESS_ITERATIONS = 5
SYNTHETIC_PY_FILES = 500
SYNTHETIC_TS_FILES = 500


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))
    return ordered[index]


def _ms(seconds: float) -> float:
    return round(seconds * 1000.0, 3)


def _timing_stats(seconds: list[float]) -> dict[str, float]:
    return {
        "p50_ms": _ms(_percentile(seconds, 0.50)),
        "p95_ms": _ms(_percentile(seconds, 0.95)),
        "mean_ms": _ms(sum(seconds) / len(seconds)),
    }


def _peak_rss_mib() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _mem_total_bytes() -> int:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


def _machine_info() -> dict[str, Any]:
    return {
        "cpu_model": _cpu_model(),
        "cpu_count": os.cpu_count(),
        "mem_total_bytes": _mem_total_bytes(),
        "kernel": platform.release(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
    }


def _write_synthetic_project(root: Path) -> None:
    """Generate 1000 deterministic Python/TypeScript files with imports and calls."""
    py_root = root / "py"
    py_root.mkdir(parents=True)
    (py_root / "__init__.py").write_text("", encoding="utf-8")
    for index in range(SYNTHETIC_PY_FILES):
        next_index = (index + 1) % SYNTHETIC_PY_FILES
        source = (
            f"from py.mod_{next_index:03d} import compute_{next_index:03d}\n"
            "\n"
            f"class Service{index:03d}:\n"
            "    def run(self, value: int) -> int:\n"
            "        return value + 1\n"
            "\n"
            f"def compute_{index:03d}(value: int) -> int:\n"
            f"    base = Service{index:03d}().run(value)\n"
            f"    return compute_{next_index:03d}(base) if value < 0 else base\n"
        )
        (py_root / f"mod_{index:03d}.py").write_text(source, encoding="utf-8")

    ts_root = root / "ts"
    ts_root.mkdir(parents=True)
    for index in range(SYNTHETIC_TS_FILES):
        next_index = (index + 1) % SYNTHETIC_TS_FILES
        source = (
            f"import {{ compute_{next_index:03d} }} from './mod_{next_index:03d}';\n"
            "\n"
            f"export class Service{index:03d} {{\n"
            "  run(value: number): number {\n"
            "    return value + 1;\n"
            "  }\n"
            "}\n"
            "\n"
            f"export function compute_{index:03d}(value: number): number {{\n"
            f"  const base = new Service{index:03d}().run(value);\n"
            f"  return value < 0 ? compute_{next_index:03d}(base) : base;\n"
            "}\n"
        )
        (ts_root / f"mod_{index:03d}.ts").write_text(source, encoding="utf-8")


def _prepare_showcase(root: Path) -> None:
    """Copy this repository's backend/src and apps/web/src into a temp root."""
    for relative in ("backend/src", "apps/web/src"):
        shutil.copytree(REPO_ROOT / relative, root / relative)


def _symbol_names(connection: sqlite3.Connection, limit: int) -> list[str]:
    rows = connection.execute(
        """
        SELECT name, COUNT(*) AS c FROM code_symbols
        WHERE tenant_id = ? AND project_id = ?
          AND kind NOT IN ('module', 'file', 'project')
        GROUP BY name
        ORDER BY name
        """,
        (TENANT, PROJECT_ID),
    ).fetchall()
    names = [str(row["name"]) for row in rows]
    if len(names) <= limit:
        return names
    step = len(names) / limit
    return [names[int(index * step)] for index in range(limit)]


def _traversal_target(connection: sqlite3.Connection) -> str:
    row = connection.execute(
        """
        SELECT target.qualified_name AS name, COUNT(*) AS callers
        FROM code_edges e
        JOIN code_symbols target
          ON target.id = e.target_symbol_id
         AND target.tenant_id = e.tenant_id
         AND target.project_id = e.project_id
        WHERE e.tenant_id = ? AND e.project_id = ? AND e.edge_kind = 'CALLS'
        GROUP BY e.target_symbol_id
        ORDER BY callers DESC, name
        LIMIT 1
        """,
        (TENANT, PROJECT_ID),
    ).fetchone()
    if row is None:
        row = connection.execute(
            """
            SELECT qualified_name AS name FROM code_symbols
            WHERE tenant_id = ? AND project_id = ?
              AND kind NOT IN ('module', 'file', 'project')
            ORDER BY qualified_name
            LIMIT 1
            """,
            (TENANT, PROJECT_ID),
        ).fetchone()
    assert row is not None
    return str(row["name"])


def run_target(target: str, *, root: Path, database_path: Path) -> dict[str, Any]:
    """Index one project root and collect all D12 measurements."""
    if target == "showcase":
        _prepare_showcase(root)
        languages = (
            Language.PYTHON,
            Language.TYPESCRIPT,
            Language.TSX,
            Language.JAVASCRIPT,
            Language.JSX,
        )
        changed_file = root / "backend" / "src" / "mnemora" / "code_intel" / "kinds.py"
    else:
        _write_synthetic_project(root)
        languages = (Language.PYTHON, Language.TYPESCRIPT)
        changed_file = root / "py" / "mod_000.py"

    connection = connect(database_path, busy_timeout_ms=5000)
    apply_migrations(connection)
    try:
        file_system = LocalFileSystem()
        registry = DefaultCodeLanguageRegistry()
        unit_of_work = SqliteCodeUnitOfWork(connection)
        clock = SystemClock()
        project = ProjectRegistration(file_system).register(
            tenant_id=TENANT,
            project_id=PROJECT_ID,
            root=str(root),
            languages=languages,
        )
        indexer = CodeIndexerService(
            discovery=FileDiscovery(file_system),
            extractors=registry,
            resolvers=registry,
            unit_of_work=unit_of_work,
            file_system=file_system,
            clock=clock,
        )
        freshness = FreshnessService(file_system=file_system, repository=unit_of_work)
        read_port = SqliteCodeQueryReadPort(connection)
        query_service = CodeQueryService(read_port=read_port, freshness=freshness)
        explore_service = CodeExploreService(read_port=read_port, freshness=freshness)

        started = time.perf_counter()
        index_result = indexer.index(project)
        index_seconds = time.perf_counter() - started
        discovered = index_result.counts.discovered or 1
        per_1k = index_seconds * 1000.0 / discovered

        original = changed_file.read_text(encoding="utf-8")
        changed_file.write_text(
            original + "\n\ndef benchmark_added_symbol() -> int:\n    return 42\n",
            encoding="utf-8",
        )
        started = time.perf_counter()
        sync_result = indexer.sync(project)
        sync_seconds = time.perf_counter() - started

        freshness_times: list[float] = []
        freshness_status = ""
        for _ in range(FRESHNESS_ITERATIONS):
            started = time.perf_counter()
            report = freshness.check(project)
            freshness_times.append(time.perf_counter() - started)
            freshness_status = report.status.value

        query_names = _symbol_names(connection, SEARCH_QUERIES)
        for name in query_names[:3]:
            query_service.search(project, query=name, limit=20)
        search_times: list[float] = []
        for name in query_names:
            started = time.perf_counter()
            query_service.search(project, query=name, limit=20)
            search_times.append(time.perf_counter() - started)

        target_symbol = _traversal_target(connection)
        for _ in range(3):
            query_service.callers(project, qualified_name=target_symbol)
            query_service.impact(project, qualified_name=target_symbol)
        callers_times: list[float] = []
        impact_times: list[float] = []
        for _ in range(TRAVERSAL_ITERATIONS):
            started = time.perf_counter()
            query_service.callers(project, qualified_name=target_symbol)
            callers_times.append(time.perf_counter() - started)
            started = time.perf_counter()
            query_service.impact(project, qualified_name=target_symbol)
            impact_times.append(time.perf_counter() - started)

        explore_query = target_symbol.rsplit(".", 1)[-1]
        for _ in range(3):
            explore_service.explore(project, ExploreQuery(query=explore_query))
        explore_times: list[float] = []
        explore_bytes: list[int] = []
        for _ in range(EXPLORE_ITERATIONS):
            started = time.perf_counter()
            response = explore_service.explore(project, ExploreQuery(query=explore_query))
            explore_times.append(time.perf_counter() - started)
            payload = json.dumps(asdict(response), default=str, separators=(",", ":"))
            explore_bytes.append(len(payload.encode("utf-8")))

        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db_bytes = database_path.stat().st_size if database_path.exists() else 0
        return {
            "target": target,
            "files_discovered": index_result.counts.discovered,
            "index_seconds": round(index_seconds, 3),
            "index_seconds_per_1k_files": round(per_1k, 3),
            "index_run_status": index_result.status.value,
            "index_counts": asdict(index_result.counts),
            "sync_changed_file_seconds": round(sync_seconds, 3),
            "sync_modified_files": sync_result.counts.modified,
            "sync_run_status": sync_result.status.value,
            "freshness_status_after_sync": freshness_status,
            "freshness_check": _timing_stats(freshness_times),
            "search": {
                "queries": len(search_times),
                **_timing_stats(search_times),
            },
            "callers": {
                "iterations": len(callers_times),
                "target": target_symbol,
                **_timing_stats(callers_times),
            },
            "impact": {
                "iterations": len(impact_times),
                "target": target_symbol,
                **_timing_stats(impact_times),
            },
            "explore": {
                "iterations": len(explore_times),
                "query": explore_query,
                **_timing_stats(explore_times),
                "response_bytes_p50": int(_percentile([float(x) for x in explore_bytes], 0.50)),
                "response_bytes_p95": int(_percentile([float(x) for x in explore_bytes], 0.95)),
            },
            "peak_rss_mib": _peak_rss_mib(),
            "db_file_bytes": db_bytes,
            "db_file_mib": round(db_bytes / (1024.0 * 1024.0), 2),
        }
    finally:
        connection.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target",
        choices=("showcase", "synthetic", "all"),
        default="all",
    )
    args = parser.parse_args(argv)
    targets = ("showcase", "synthetic") if args.target == "all" else (args.target,)
    results: list[dict[str, Any]] = []
    for target in targets:
        with tempfile.TemporaryDirectory(prefix=f"mnemora-code-bench-{target}-") as scratch:
            scratch_path = Path(scratch)
            root = scratch_path / "root"
            root.mkdir()
            database_path = scratch_path / "bench.db"
            results.append(run_target(target, root=root, database_path=database_path))
    payload = {"machine": _machine_info(), "results": results}
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
