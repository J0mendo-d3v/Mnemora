"""Base repository pattern for context-owned tables (spec 4.4, 6.3)."""

import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import ClassVar

from mnemora.infra.sqlite.connection import transaction


@contextmanager
def savepoint(
    connection: sqlite3.Connection, name: str = "code_savepoint"
) -> Iterator[sqlite3.Connection]:
    """Run a block atomically inside the caller's transaction using a SAVEPOINT.

    Works both inside an explicit transaction and in autocommit mode, rolling
    back only this block on failure and never committing.
    """
    connection.execute(f"SAVEPOINT {name}")
    try:
        yield connection
    except BaseException:
        connection.execute(f"ROLLBACK TO SAVEPOINT {name}")
        connection.execute(f"RELEASE SAVEPOINT {name}")
        raise
    else:
        connection.execute(f"RELEASE SAVEPOINT {name}")


class Repository:
    """Base class for context repositories.

    Each bounded context owns the tables it declares in `tables`. A repository
    receives the active connection from its caller and never opens its own.
    """

    tables: ClassVar[tuple[str, ...]] = ()

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @property
    def connection(self) -> sqlite3.Connection:
        return self._connection

    def transaction(self) -> AbstractContextManager[sqlite3.Connection]:
        return transaction(self._connection)

    def savepoint(self, name: str = "code_savepoint") -> AbstractContextManager[sqlite3.Connection]:
        return savepoint(self._connection, name)
