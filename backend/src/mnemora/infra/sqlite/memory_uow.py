"""SQLite unit of work and idempotency storage for the memory context (S6, D4)."""

import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from typing import ClassVar

from mnemora.infra.sqlite.audit_events import SqliteAuditEventRepository
from mnemora.infra.sqlite.connection import transaction
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.memory_authorization import MemoryWriteRepository
from mnemora.infra.sqlite.memory_embeddings import SqliteMemoryEmbeddingCleanup
from mnemora.infra.sqlite.memory_index import SqliteMemoryIndexRepository
from mnemora.infra.sqlite.memory_repository import (
    SqliteMemoryEventRepository,
    SqliteMemoryEvidenceRepository,
    SqliteMemoryItemRepository,
    SqliteMemorySourceRepository,
    SqliteMemoryVersionRepository,
)
from mnemora.memory.authorization import (
    MemoryWriteCapability,
    require_memory_write_capability,
)
from mnemora.memory.entities import MemoryIdempotencyRecord
from mnemora.memory.enums import MemoryState
from mnemora.memory.ports import MemoryRepositories

_IDEMPOTENCY_COLUMNS = (
    "id, tenant_id, project_id, idempotency_key, memory_id, version_id, created, state, created_at"
)


def _to_text(value: datetime) -> str:
    return value.isoformat()


def _from_text(value: object) -> datetime:
    return datetime.fromisoformat(str(value))


def _optional_text(value: object) -> str | None:
    return None if value is None else str(value)


class SqliteIdempotencyRepository(MemoryWriteRepository):
    """SQLite persistence for `memory_idempotency` rows."""

    tables: ClassVar[tuple[str, ...]] = ("memory_idempotency",)

    def get(
        self, *, tenant_id: str, project_id: str, idempotency_key: str
    ) -> MemoryIdempotencyRecord | None:
        row = self.connection.execute(
            f"""
            SELECT {_IDEMPOTENCY_COLUMNS} FROM memory_idempotency
            WHERE tenant_id = ? AND project_id = ? AND idempotency_key = ?
            """,
            (tenant_id, project_id, idempotency_key),
        ).fetchone()
        return None if row is None else _record_from_row(row)

    def add(self, record: MemoryIdempotencyRecord) -> None:
        self._require_write()
        self.connection.execute(
            f"""
            INSERT INTO memory_idempotency ({_IDEMPOTENCY_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.id,
                record.tenant_id,
                record.project_id,
                record.idempotency_key,
                record.memory_id,
                record.version_id,
                1 if record.created else 0,
                record.state.value,
                _to_text(record.created_at),
            ),
        )


def _record_from_row(row: sqlite3.Row) -> MemoryIdempotencyRecord:
    return MemoryIdempotencyRecord(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        idempotency_key=str(row["idempotency_key"]),
        memory_id=str(row["memory_id"]),
        version_id=_optional_text(row["version_id"]),
        created=bool(int(row["created"])),
        state=MemoryState(str(row["state"])),
        created_at=_from_text(row["created_at"]),
    )


class SqliteMemoryUnitOfWork:
    """Opens one explicit transaction and binds every memory repository to it."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @contextmanager
    def _transaction(self, capability: MemoryWriteCapability) -> Iterator[MemoryRepositories]:
        with translate_storage_errors(), transaction(self._connection):
            yield MemoryRepositories(
                items=SqliteMemoryItemRepository(self._connection, capability=capability),
                versions=SqliteMemoryVersionRepository(self._connection, capability=capability),
                sources=SqliteMemorySourceRepository(self._connection, capability=capability),
                evidence=SqliteMemoryEvidenceRepository(self._connection, capability=capability),
                events=SqliteMemoryEventRepository(self._connection, capability=capability),
                idempotency=SqliteIdempotencyRepository(self._connection, capability=capability),
                search_index=SqliteMemoryIndexRepository(self._connection, capability=capability),
                embeddings=SqliteMemoryEmbeddingCleanup(self._connection, capability=capability),
                audit=SqliteAuditEventRepository(self._connection),
            )

    def transaction(
        self, capability: MemoryWriteCapability | None = None
    ) -> AbstractContextManager[MemoryRepositories]:
        validated = require_memory_write_capability(capability)
        return self._transaction(validated)
