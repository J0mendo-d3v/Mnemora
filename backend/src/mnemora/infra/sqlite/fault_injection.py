"""Fault-injection helpers for SQLite lock/busy scenarios."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from mnemora.infra.sqlite.connection import DEFAULT_BUSY_TIMEOUT_MS, connect
from mnemora.infra.sqlite.error_translation import _is_busy_or_locked


@contextmanager
def hold_write_lock(
    database_path: Path, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS
) -> Iterator[None]:
    """Hold an exclusive write transaction open on a second connection.

    Any concurrent writer on another connection hits the SQLite busy timeout
    while this context is active. The lock is always released on exit.
    """
    connection = connect(database_path, busy_timeout_ms=busy_timeout_ms)
    try:
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        finally:
            with suppress(sqlite3.Error):
                connection.execute("ROLLBACK")
    finally:
        connection.close()


def raw_operational_error(message: str = "database is locked") -> sqlite3.OperationalError:
    """Build a raw SQLite operational error for classification tests."""
    return sqlite3.OperationalError(message)


def is_busy_or_locked_error(exc: BaseException) -> bool:
    """Report whether an exception is a raw SQLite busy/locked operational error."""
    return isinstance(exc, sqlite3.OperationalError) and _is_busy_or_locked(exc)
