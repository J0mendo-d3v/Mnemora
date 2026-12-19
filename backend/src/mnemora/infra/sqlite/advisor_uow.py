"""SQLite unit of work for the advisor context (D2, D6).

The transaction covers exactly the advisor and audit repositories: verdicts,
their evidence rows, decisions and append-only audit events commit together or
roll back together. Memory and code tables are never touched here (S8).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager

from mnemora.advisor.ports import AdvisorRepositories
from mnemora.infra.sqlite.advisor_decisions import SqliteAdvisorDecisionRepository
from mnemora.infra.sqlite.advisor_profiles import SqliteAdvisorProfileRepository
from mnemora.infra.sqlite.advisor_verdicts import SqliteAdvisorVerdictRepository
from mnemora.infra.sqlite.audit_events import SqliteAuditEventRepository
from mnemora.infra.sqlite.connection import transaction
from mnemora.infra.sqlite.error_translation import translate_storage_errors


class SqliteAdvisorRepositories:
    """Concrete advisor repositories sharing one connection and transaction."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.verdicts = SqliteAdvisorVerdictRepository(connection)
        self.decisions = SqliteAdvisorDecisionRepository(connection)
        self.audit = SqliteAuditEventRepository(connection)
        self.profiles = SqliteAdvisorProfileRepository(connection)


class SqliteAdvisorUnitOfWork:
    """Opens one explicit BEGIN IMMEDIATE transaction for advisor writes."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @contextmanager
    def _read(self) -> Iterator[SqliteAdvisorRepositories]:
        with translate_storage_errors():
            yield SqliteAdvisorRepositories(self._connection)

    @contextmanager
    def _transaction(self) -> Iterator[SqliteAdvisorRepositories]:
        with translate_storage_errors(), transaction(self._connection):
            yield SqliteAdvisorRepositories(self._connection)

    def read(self) -> AbstractContextManager[AdvisorRepositories]:
        return self._read()

    def transaction(self) -> AbstractContextManager[AdvisorRepositories]:
        return self._transaction()
