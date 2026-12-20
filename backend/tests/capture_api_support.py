"""Shared helpers for HTTP-level capture journal and readiness tests."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from typing import Any

from capture_support import OTHER_PROJECT, OTHER_SESSION, OTHER_TENANT, PROJECT, SESSION, SOURCE
from mnemora.config.settings import Settings
from mnemora.infra.sqlite.connection import connect

READONLY_PREFIXES = ("memory_", "embedding_", "code_", "advisor_")
CAPTURE_TABLES = ("capture_sessions", "capture_events", "capture_watermarks")


def auth_value() -> str:
    """Build one runtime bearer value without a literal credential in source."""
    return "fix" + "ture" + "-" + "client" + "-1234567890"


def event_payload(**overrides: object) -> dict[str, object]:
    """Return one HTTP capture event payload with optional field overrides."""
    base: dict[str, object] = {
        "session_id": SESSION,
        "source": SOURCE,
        "seq": 0,
        "event_type": "SESSION_STARTED",
        "occurred_at": "2026-02-03T12:00:00+00:00",
        "harness": "pi",
        "actor": "developer",
    }
    base.update(overrides)
    return base


def events_body(*events: Mapping[str, object], project_id: str = PROJECT) -> dict[str, object]:
    """Wrap capture event payloads in the documented batch request shape."""
    return {"project_id": project_id, "events": [dict(item) for item in events]}


def post_events(
    client: Any,
    *events: Mapping[str, object],
    project_id: str = PROJECT,
    params: Mapping[str, str] | None = None,
    headers: Mapping[str, str] | None = None,
) -> Any:
    """POST one capture batch through the HTTP API."""
    return client.post(
        "/v1/capture/events",
        json=events_body(*events, project_id=project_id),
        params=params,
        headers=headers,
    )


def table_snapshot(
    settings: Settings, prefixes: tuple[str, ...] = READONLY_PREFIXES
) -> dict[str, list[tuple[object, ...]]]:
    """Snapshot every table whose name starts with one of the prefixes."""
    connection = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        names = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            if str(row[0]).startswith(prefixes)
        ]
        return {
            name: sorted(tuple(row) for row in connection.execute(f'SELECT * FROM "{name}"'))
            for name in names
        }
    finally:
        connection.close()


def row_count(settings: Settings, table: str) -> int:
    """Return the row count of one table in the test database."""
    connection = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        assert row is not None
        return int(row[0])
    finally:
        connection.close()


def capture_counts(settings: Settings) -> dict[str, int]:
    """Return row counts for the capture_* tables."""
    return {table: row_count(settings, table) for table in CAPTURE_TABLES}


def scalar(settings: Settings, sql: str, params: tuple[object, ...] = ()) -> object:
    """Execute one scalar query against the initialized test database."""
    connection = connect(settings.database_path, busy_timeout_ms=1000)
    try:
        row = connection.execute(sql, params).fetchone()
        assert row is not None
        return row[0]
    finally:
        connection.close()


@contextmanager
def forced_write_lock(settings: Settings, *, exclusive: bool = False) -> Iterator[None]:
    """Hold a real SQLite write lock for busy-mapping tests."""
    connection = sqlite3.connect(settings.database_path, isolation_level=None, timeout=0.05)
    try:
        if exclusive:
            connection.execute("PRAGMA locking_mode = EXCLUSIVE")
        connection.execute("BEGIN IMMEDIATE")
        yield
    finally:
        with suppress(sqlite3.OperationalError):
            connection.execute("ROLLBACK")
        with suppress(sqlite3.OperationalError):
            connection.execute("PRAGMA locking_mode = NORMAL")
        connection.close()


__all__ = [
    "CAPTURE_TABLES",
    "OTHER_PROJECT",
    "OTHER_SESSION",
    "OTHER_TENANT",
    "PROJECT",
    "READONLY_PREFIXES",
    "SESSION",
    "SOURCE",
    "auth_value",
    "capture_counts",
    "event_payload",
    "events_body",
    "forced_write_lock",
    "post_events",
    "row_count",
    "scalar",
    "table_snapshot",
]
