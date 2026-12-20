"""Run one full `index` over a generated synthetic project for profiling.

    timeout 900 backend/.venv/bin/python -m cProfile -o /tmp/profile.out \
        backend/benchmarks/profile_code_intel_index.py --files 2000

`--sql-profile` wraps the SQLite connection and prints the slowest normalized
statements (execute + fetch time, call count) so SQL hotspots are attributable
without a cProfile-only view. The project generator is the same one used by
`run_code_intel_sync_scale_benchmark.py`, so timings line up with the scale
benchmark. The run happens in a temporary directory removed afterwards.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from run_code_intel_sync_scale_benchmark import (
    _build_indexer,
    _register,
    _write_project,
)

from mnemora.infra.sqlite.migrations import apply_migrations

_WHITESPACE = re.compile(r"\s+")


def _normalize(sql: str) -> str:
    return _WHITESPACE.sub(" ", sql).strip()


class _TimedCursor:
    def __init__(self, cursor: sqlite3.Cursor, stats: dict[str, list[float]]) -> None:
        self._cursor = cursor
        self._stats = stats
        self._sql = ""

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cursor, name)

    def _record(self, started: float, operation: str) -> None:
        key = operation + " :: " + self._sql
        bucket = self._stats.setdefault(key, [0.0, 0.0, 0.0])
        bucket[0] += time.perf_counter() - started
        bucket[1] += 1.0
        bucket[2] += 1.0

    def fetchall(self) -> Any:
        started = time.perf_counter()
        try:
            return self._cursor.fetchall()
        finally:
            self._record(started, "fetchall")

    def fetchone(self) -> Any:
        started = time.perf_counter()
        try:
            return self._cursor.fetchone()
        finally:
            self._record(started, "fetchone")


class _TimedConnection:
    def __init__(self, connection: sqlite3.Connection, stats: dict[str, list[float]]) -> None:
        self._connection = connection
        self._stats = stats

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)

    def execute(self, sql: str, parameters: Any = ()) -> _TimedCursor:
        normalized = _normalize(sql)
        started = time.perf_counter()
        try:
            cursor = self._connection.execute(sql, parameters)
        finally:
            bucket = self._stats.setdefault("execute :: " + normalized, [0.0, 0.0, 0.0])
            bucket[0] += time.perf_counter() - started
            bucket[1] += 1.0
            bucket[2] += 1.0
        wrapper = _TimedCursor(cursor, self._stats)
        wrapper._sql = normalized
        return wrapper

    def close(self) -> None:
        self._connection.close()


def _open_connection(path: Path, stats: dict[str, list[float]] | None) -> Any:
    connection = sqlite3.connect(path, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA busy_timeout = 5000")
    apply_migrations(connection)
    if stats is None:
        return connection
    return _TimedConnection(connection, stats)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=2000)
    parser.add_argument("--sql-profile", action="store_true")
    parser.add_argument("--top", type=int, default=15)
    args = parser.parse_args(argv)

    stats: dict[str, list[float]] | None = {} if args.sql_profile else None
    with tempfile.TemporaryDirectory(prefix="mnemora-code-profile-") as tmp:
        scratch = Path(tmp)
        root = scratch / "root"
        _write_project(root, args.files)
        connection = _open_connection(scratch / "index.db", stats)
        try:
            # apply_migrations above ran on the raw connection; register/index use
            # the timed wrapper when requested.
            project = _register(
                connection._connection if isinstance(connection, _TimedConnection) else connection,
                root,
            )
            indexer = _build_indexer(connection)
            started = time.perf_counter()
            result = indexer.index(project)
            seconds = time.perf_counter() - started
            payload = {
                "files": result.counts.discovered,
                "seconds": round(seconds, 3),
                "seconds_per_1k_files": round(
                    seconds * 1000.0 / max(result.counts.discovered, 1), 3
                ),
                "counts": {
                    "symbols": result.counts.symbols,
                    "edges": result.counts.edges,
                    "unresolved": result.counts.unresolved,
                },
            }
            print(json.dumps(payload, sort_keys=True), file=sys.stderr)
        finally:
            connection.close()

    if stats is not None:
        ranked = sorted(stats.items(), key=lambda item: item[1][0], reverse=True)
        by_execute: dict[str, list[float]] = {}
        by_fetch: dict[str, list[float]] = {}
        for key, (elapsed, calls, _) in ranked:
            operation, sql = key.split(" :: ", 1)
            target = by_fetch if operation != "execute" else by_execute
            target[sql] = [elapsed, calls]
        print("== slowest execute ==")
        for sql, (elapsed, calls) in sorted(
            by_execute.items(), key=lambda item: item[1][0], reverse=True
        )[: args.top]:
            print(f"{elapsed:9.3f}s {int(calls):7d}x  {sql[:220]}")
        print("== slowest fetch ==")
        for sql, (elapsed, calls) in sorted(
            by_fetch.items(), key=lambda item: item[1][0], reverse=True
        )[: args.top]:
            print(f"{elapsed:9.3f}s {int(calls):7d}x  {sql[:220]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
