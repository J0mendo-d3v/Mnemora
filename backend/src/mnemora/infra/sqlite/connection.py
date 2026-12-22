"""SQLite connection factory and explicit transaction helper (spec 6.1)."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import structlog

logger = structlog.get_logger("mnemora.infra.sqlite.connection")
DEFAULT_BUSY_TIMEOUT_MS = 5000
_PRIVATE_DIR_MODE = 0o700
_PRIVATE_FILE_MODE = 0o600


def _tighten_database_permissions(database_path: Path) -> None:
    """Keep the data directory private and the DB plus WAL/SHM owner-only."""
    database_path.parent.mkdir(mode=_PRIVATE_DIR_MODE, parents=True, exist_ok=True)
    if not database_path.exists():
        try:
            descriptor = os.open(
                database_path, os.O_CREAT | os.O_EXCL | os.O_RDWR, _PRIVATE_FILE_MODE
            )
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
    for label, candidate in (
        ("database", database_path),
        ("wal", Path(f"{database_path}-wal")),
        ("shm", Path(f"{database_path}-shm")),
    ):
        if not candidate.is_file():
            continue
        try:
            os.chmod(candidate, _PRIVATE_FILE_MODE)
        except OSError as exc:
            # A database owned by another user or a filesystem that rejects
            # chmod must not block startup. Log only the role and error class
            # so the path and exception text cannot leak user or secret data.
            logger.warning(
                "sqlite.permission_tightening_skipped",
                file=label,
                error_type=type(exc).__name__,
                errno=exc.errno,
            )


def connect(
    database_path: Path,
    *,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    check_same_thread: bool = True,
) -> sqlite3.Connection:
    """Open a connection with the base pragmas applied.

    Spec 6.1 requires foreign_keys, WAL and a configured busy_timeout.
    `synchronous` and `mmap_size` are intentionally left at SQLite defaults:
    spec 6.1 requires validating them against the real read/write pattern with
    a reproducible benchmark before adopting any non-default value.
    """
    if busy_timeout_ms <= 0:
        raise ValueError("busy_timeout_ms must be positive")
    if str(database_path) != ":memory:":
        _tighten_database_permissions(database_path)

    # isolation_level=None keeps the driver in autocommit mode so transactions
    # are explicit through `transaction()`.
    connection = sqlite3.connect(
        database_path, isolation_level=None, check_same_thread=check_same_thread
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    if str(database_path) != ":memory:":
        _tighten_database_permissions(database_path)
    return connection


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run a block inside one explicit transaction, rolling back on any error.

    `BEGIN IMMEDIATE` acquires the write lock up front so contention honours
    `busy_timeout` instead of failing on a later lock upgrade.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")
