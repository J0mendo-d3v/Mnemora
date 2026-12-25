"""SQLite unit of work and idempotency storage for the memory context (S6, D4)."""

import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from typing import ClassVar

from mnemora.infra.sqlite.audit_events import SqliteAuditEventRepository
from mnemora.infra.sqlite.connection import transaction
from mnemora.infra.sqlite.error_translation import translate_storage_errors
from mnemora.infra.sqlite.memory_anchors import SqliteMemoryAnchorRepository
from mnemora.infra.sqlite.memory_authorization import MemoryWriteRepository
from mnemora.infra.sqlite.memory_embeddings import SqliteMemoryEmbeddingCleanup
from mnemora.infra.sqlite.memory_feedback import SqliteMemoryFeedbackRepository
from mnemora.infra.sqlite.memory_index import SqliteMemoryIndexRepository
from mnemora.infra.sqlite.memory_proposals import (
    SqliteMemoryProposalDecisionRepository,
    SqliteMemoryProposalInverseRepository,
    SqliteMemoryProposalRepository,
)
from mnemora.infra.sqlite.memory_repository import (
    SqliteMemoryApprovalRepository,
    SqliteMemoryEventRepository,
    SqliteMemoryEvidenceRepository,
    SqliteMemoryItemRepository,
    SqliteMemorySourceRepository,
    SqliteMemoryVersionRepository,
)
from mnemora.infra.sqlite.memory_tier2_config import SqliteMemoryTier2ConfigRepository
from mnemora.infra.sqlite.memory_verdicts import SqliteMemoryVerdictCleanupRepository
from mnemora.infra.sqlite.spend_ledger import SqliteSpendLedgerRepository
from mnemora.memory.authorization import (
    MemoryWriteCapability,
    require_memory_write_capability,
)
from mnemora.memory.entities import (
    MemoryIdempotencyRecord,
    MemoryOperationIdempotencyRecord,
    MemoryOriginDeleteRecord,
    MemorySupersedeRecord,
)
from mnemora.memory.enums import MemoryState
from mnemora.memory.ports import MemoryRepositories
from mnemora.memory.validity import canonical_utc_text, parse_utc_text

_IDEMPOTENCY_COLUMNS = (
    "id, tenant_id, project_id, idempotency_key, memory_id, version_id, created, state, created_at"
)
_OPERATION_IDEMPOTENCY_COLUMNS = (
    "id, tenant_id, project_id, idempotency_key, operation, memory_id, state, "
    "approval_id, created_at"
)
_SUPERSEDE_IDEMPOTENCY_COLUMNS = (
    "id, tenant_id, project_id, idempotency_key, previous_id, new_memory_id, "
    "new_version_id, new_content_hash, since, reason, actor, state, created_at"
)
_ORIGIN_DELETE_COLUMNS = (
    "id, tenant_id, project_id, session_id, idempotency_key, actor, reason, result_json, created_at"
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


class SqliteMemoryOperationIdempotencyRepository(MemoryWriteRepository):
    """SQLite persistence for maintenance/delete idempotency results (S5, R4)."""

    tables: ClassVar[tuple[str, ...]] = ("memory_operation_idempotency",)

    def get(
        self, *, tenant_id: str, project_id: str, idempotency_key: str
    ) -> MemoryOperationIdempotencyRecord | None:
        row = self.connection.execute(
            f"""
            SELECT {_OPERATION_IDEMPOTENCY_COLUMNS} FROM memory_operation_idempotency
            WHERE tenant_id = ? AND project_id = ? AND idempotency_key = ?
            """,
            (tenant_id, project_id, idempotency_key),
        ).fetchone()
        return None if row is None else _operation_record_from_row(row)

    def add(self, record: MemoryOperationIdempotencyRecord) -> None:
        self._require_write()
        self.connection.execute(
            f"""
            INSERT INTO memory_operation_idempotency ({_OPERATION_IDEMPOTENCY_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.id,
                record.tenant_id,
                record.project_id,
                record.idempotency_key,
                record.operation,
                record.memory_id,
                record.state.value,
                record.approval_id,
                _to_text(record.created_at),
            ),
        )


def _operation_record_from_row(row: sqlite3.Row) -> MemoryOperationIdempotencyRecord:
    return MemoryOperationIdempotencyRecord(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        idempotency_key=str(row["idempotency_key"]),
        operation=str(row["operation"]),
        memory_id=str(row["memory_id"]),
        state=MemoryState(str(row["state"])),
        approval_id=_optional_text(row["approval_id"]),
        created_at=_from_text(row["created_at"]),
    )


class SqliteMemorySupersedeRepository(MemoryWriteRepository):
    """SQLite persistence for supersede idempotency results."""

    tables: ClassVar[tuple[str, ...]] = ("memory_supersede_idempotency",)

    def get(
        self, *, tenant_id: str, project_id: str, idempotency_key: str
    ) -> MemorySupersedeRecord | None:
        row = self.connection.execute(
            f"""
            SELECT {_SUPERSEDE_IDEMPOTENCY_COLUMNS} FROM memory_supersede_idempotency
            WHERE tenant_id = ? AND project_id = ? AND idempotency_key = ?
            """,
            (tenant_id, project_id, idempotency_key),
        ).fetchone()
        return None if row is None else _supersede_record_from_row(row)

    def add(self, record: MemorySupersedeRecord) -> None:
        self._require_write()
        self.connection.execute(
            f"""
            INSERT INTO memory_supersede_idempotency ({_SUPERSEDE_IDEMPOTENCY_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.id,
                record.tenant_id,
                record.project_id,
                record.idempotency_key,
                record.previous_id,
                record.new_memory_id,
                record.new_version_id,
                record.new_content_hash,
                canonical_utc_text(record.since),
                record.reason,
                record.actor,
                record.state.value,
                _to_text(record.created_at),
            ),
        )

    def delete_for_memory(self, memory_id: str) -> int:
        self._require_write()
        cursor = self.connection.execute(
            "DELETE FROM memory_supersede_idempotency WHERE previous_id = ? OR new_memory_id = ?",
            (memory_id, memory_id),
        )
        return max(cursor.rowcount, 0)


def _supersede_record_from_row(row: sqlite3.Row) -> MemorySupersedeRecord:
    return MemorySupersedeRecord(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        idempotency_key=str(row["idempotency_key"]),
        previous_id=str(row["previous_id"]),
        new_memory_id=str(row["new_memory_id"]),
        new_version_id=_optional_text(row["new_version_id"]),
        new_content_hash=str(row["new_content_hash"]),
        since=parse_utc_text(str(row["since"])),
        reason=str(row["reason"]),
        actor=str(row["actor"]),
        state=MemoryState(str(row["state"])),
        created_at=_from_text(row["created_at"]),
    )


class SqliteMemoryOriginDeleteRepository(MemoryWriteRepository):
    """SQLite persistence for delete-by-origin idempotency results."""

    tables: ClassVar[tuple[str, ...]] = ("memory_origin_delete_idempotency",)

    def get(
        self, *, tenant_id: str, project_id: str, idempotency_key: str
    ) -> MemoryOriginDeleteRecord | None:
        row = self.connection.execute(
            f"""
            SELECT {_ORIGIN_DELETE_COLUMNS} FROM memory_origin_delete_idempotency
            WHERE tenant_id = ? AND project_id = ? AND idempotency_key = ?
            """,
            (tenant_id, project_id, idempotency_key),
        ).fetchone()
        return None if row is None else _origin_delete_record_from_row(row)

    def add(self, record: MemoryOriginDeleteRecord) -> None:
        self._require_write()
        self.connection.execute(
            f"""
            INSERT INTO memory_origin_delete_idempotency ({_ORIGIN_DELETE_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.id,
                record.tenant_id,
                record.project_id,
                record.session_id,
                record.idempotency_key,
                record.actor,
                record.reason,
                record.result_json,
                _to_text(record.created_at),
            ),
        )


def _origin_delete_record_from_row(row: sqlite3.Row) -> MemoryOriginDeleteRecord:
    return MemoryOriginDeleteRecord(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        session_id=str(row["session_id"]),
        idempotency_key=str(row["idempotency_key"]),
        actor=str(row["actor"]),
        reason=str(row["reason"]),
        result_json=str(row["result_json"]),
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
                operation_idempotency=SqliteMemoryOperationIdempotencyRepository(
                    self._connection, capability=capability
                ),
                supersede=SqliteMemorySupersedeRepository(self._connection, capability=capability),
                origin_delete=SqliteMemoryOriginDeleteRepository(
                    self._connection, capability=capability
                ),
                proposals=SqliteMemoryProposalRepository(self._connection, capability=capability),
                proposal_decisions=SqliteMemoryProposalDecisionRepository(
                    self._connection, capability=capability
                ),
                proposal_inverses=SqliteMemoryProposalInverseRepository(
                    self._connection, capability=capability
                ),
                tier2_config=SqliteMemoryTier2ConfigRepository(
                    self._connection, capability=capability
                ),
                anchors=SqliteMemoryAnchorRepository(self._connection, capability=capability),
                feedback=SqliteMemoryFeedbackRepository(self._connection, capability=capability),
                approvals=SqliteMemoryApprovalRepository(self._connection, capability=capability),
                search_index=SqliteMemoryIndexRepository(self._connection, capability=capability),
                embeddings=SqliteMemoryEmbeddingCleanup(self._connection, capability=capability),
                verdict_cleanup=SqliteMemoryVerdictCleanupRepository(
                    self._connection, capability=capability
                ),
                spend_ledger=SqliteSpendLedgerRepository(self._connection),
                audit=SqliteAuditEventRepository(self._connection),
            )

    def transaction(
        self, capability: MemoryWriteCapability | None = None
    ) -> AbstractContextManager[MemoryRepositories]:
        validated = require_memory_write_capability(capability)
        return self._transaction(validated)
