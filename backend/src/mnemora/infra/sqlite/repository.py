"""Base repository pattern for context-owned tables (spec 4.4, 6.3)."""

import sqlite3
from contextlib import AbstractContextManager
from typing import ClassVar

from mnemora.infra.sqlite.connection import transaction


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
