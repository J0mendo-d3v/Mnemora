"""SQLite unit of work for the spending ledger context (W1, S2).

The transaction covers exactly the spending repositories: batch appends and
refusal counts commit or roll back together. The read scope shares one deferred
read transaction so a summary is consistent under a concurrent writer.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager

from mnemora.infra.sqlite.connection import transaction
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.spend_ledger import SqliteSpendLedgerRepository
from mnemora.spend.ports import SpendRepositories


class SqliteSpendRepositories:
    """Concrete spending repositories sharing one connection and transaction."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.ledger = SqliteSpendLedgerRepository(connection)


class SqliteSpendUnitOfWork:
    """Opens explicit spending read and write scopes over one connection."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @contextmanager
    def _read(self) -> Iterator[SqliteSpendRepositories]:
        with translate_storage_errors():
            self._connection.execute("BEGIN")
            try:
                yield SqliteSpendRepositories(self._connection)
            except BaseException:
                self._connection.execute("ROLLBACK")
                raise
            else:
                self._connection.execute("COMMIT")

    @contextmanager
    def _transaction(self) -> Iterator[SqliteSpendRepositories]:
        with translate_storage_errors(), transaction(self._connection):
            yield SqliteSpendRepositories(self._connection)

    def read(self) -> AbstractContextManager[SpendRepositories]:
        return self._read()

    def transaction(self) -> AbstractContextManager[SpendRepositories]:
        return self._transaction()


__all__ = ["SqliteSpendRepositories", "SqliteSpendUnitOfWork"]
