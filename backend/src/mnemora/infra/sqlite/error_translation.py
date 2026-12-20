"""Translate SQLite lock/busy failures into a retryable domain error."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from mnemora.memory.errors import MemoryStorageUnavailableError

_BUSY_MESSAGE = "memory storage is busy; retry later"


def is_busy_or_locked_error(exc: BaseException) -> bool:
    """Report whether an exception is a raw SQLite busy/locked operational error."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    code = getattr(exc, "sqlite_errorcode", None)
    if isinstance(code, int) and (code & 0xFF) in (
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
    ):
        return True
    message = str(exc).lower()
    return any(
        marker in message
        for marker in (
            "database is locked",
            "database table is locked",
            "database is busy",
        )
    )


@contextmanager
def translate_storage_errors() -> Iterator[None]:
    """Map SQLite lock timeouts to `MemoryStorageUnavailableError`."""
    try:
        yield
    except sqlite3.OperationalError as exc:
        if is_busy_or_locked_error(exc):
            raise MemoryStorageUnavailableError(_BUSY_MESSAGE) from exc
        raise
