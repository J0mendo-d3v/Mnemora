"""SQLite unit of work for the process auditor context (P1).

The transaction covers exactly the process auditor repositories: a finding
record or transition, its lifecycle event and a pending item change commit or
roll back together. The read scope shares one deferred read transaction so a
listing or statistic is consistent under a concurrent writer.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager

from mnemora.infra.sqlite.connection import transaction
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.process_audit_repository import SqliteProcessAuditRepository
from mnemora.process_audit.ports import ProcessAuditRepositories


class SqliteProcessAuditRepositories:
    """Concrete process auditor repositories sharing one connection."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.audit = SqliteProcessAuditRepository(connection)


class SqliteProcessAuditUnitOfWork:
    """Opens explicit process auditor read and write scopes over one connection."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @contextmanager
    def _read(self) -> Iterator[SqliteProcessAuditRepositories]:
        with translate_storage_errors():
            self._connection.execute("BEGIN")
            try:
                yield SqliteProcessAuditRepositories(self._connection)
            except BaseException:
                self._connection.execute("ROLLBACK")
                raise
            else:
                self._connection.execute("COMMIT")

    @contextmanager
    def _transaction(self) -> Iterator[SqliteProcessAuditRepositories]:
        with translate_storage_errors(), transaction(self._connection):
            yield SqliteProcessAuditRepositories(self._connection)

    def read(self) -> AbstractContextManager[ProcessAuditRepositories]:
        return self._read()

    def transaction(self) -> AbstractContextManager[ProcessAuditRepositories]:
        return self._transaction()


__all__ = ["SqliteProcessAuditRepositories", "SqliteProcessAuditUnitOfWork"]
