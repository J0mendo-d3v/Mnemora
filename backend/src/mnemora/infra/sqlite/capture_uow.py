"""SQLite unit of work for the capture journal context (D3, D4).

The transaction covers exactly the capture repositories: batch appends commit
or roll back together. The snapshot reader is read-only and never writes
memory, code or advisor tables.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager

from mnemora.capture.ports import CaptureRepositories
from mnemora.infra.sqlite.capture_events import SqliteCaptureEventRepository
from mnemora.infra.sqlite.capture_snapshot import SqliteCaptureSnapshotRepository
from mnemora.infra.sqlite.connection import transaction
from mnemora.infra.sqlite.error_translation import translate_storage_errors


class SqliteCaptureRepositories:
    """Concrete capture repositories sharing one connection and transaction."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.events = SqliteCaptureEventRepository(connection)
        self.snapshots = SqliteCaptureSnapshotRepository(connection)


class SqliteCaptureUnitOfWork:
    """Opens explicit capture read and write scopes over one connection."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @contextmanager
    def _read(self) -> Iterator[SqliteCaptureRepositories]:
        """Hold one deferred read transaction so all reads share a WAL snapshot."""
        with translate_storage_errors():
            self._connection.execute("BEGIN")
            try:
                yield SqliteCaptureRepositories(self._connection)
            except BaseException:
                self._connection.execute("ROLLBACK")
                raise
            else:
                self._connection.execute("COMMIT")

    @contextmanager
    def _transaction(self) -> Iterator[SqliteCaptureRepositories]:
        with translate_storage_errors(), transaction(self._connection):
            yield SqliteCaptureRepositories(self._connection)

    def read(self) -> AbstractContextManager[CaptureRepositories]:
        return self._read()

    def transaction(self) -> AbstractContextManager[CaptureRepositories]:
        return self._transaction()


__all__ = ["SqliteCaptureRepositories", "SqliteCaptureUnitOfWork"]
