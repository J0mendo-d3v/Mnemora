"""SQLite adapters for the memory lineage tables (spec 7.5, 24.5)."""

import json
import sqlite3
from collections.abc import Sequence
from datetime import datetime
from typing import ClassVar, cast

from mnemora.embeddings.normalization import embedding_content_hash
from mnemora.infra.sqlite.memory_authorization import MemoryWriteRepository
from mnemora.memory.entities import (
    MemoryApproval,
    MemoryEvent,
    MemoryEvidence,
    MemoryItem,
    MemorySource,
    MemoryVersion,
)
from mnemora.memory.enums import Confidence, MemoryKind, MemoryState, MemoryType, SourceTrust
from mnemora.memory.errors import DuplicateMemoryError, MemoryNotFoundError
from mnemora.memory.kinds import applies_to_from_json, applies_to_to_json
from mnemora.memory.redaction import scrub_text
from mnemora.memory.validity import canonical_utc_text, parse_utc_text

_ITEM_COLUMNS = (
    "id, tenant_id, project_id, memory_type, state, confidence, content_hash, "
    "current_version_id, created_at, updated_at, kind, topic_key, valid_from, valid_to, "
    "superseded_by, applies_to, source_trust"
)
_VERSION_COLUMNS = (
    "id, tenant_id, project_id, memory_id, version_number, content, content_hash, actor, created_at"
)
_SOURCE_COLUMNS = (
    "id, tenant_id, project_id, memory_id, source_type, actor, session_id, "
    "harness, artifact_ref, created_at"
)
_EVIDENCE_COLUMNS = (
    "id, tenant_id, project_id, memory_id, source_id, evidence_type, reference, excerpt, "
    "source_trust, created_at"
)
_EVENT_COLUMNS = (
    "id, tenant_id, project_id, memory_id, event_type, actor, session_id, "
    "harness, confidence, evidence_refs, payload, created_at"
)


def _to_text(value: datetime) -> str:
    return value.isoformat()


def _from_text(value: object) -> datetime:
    return datetime.fromisoformat(str(value))


def _optional_text(value: object) -> str | None:
    return None if value is None else str(value)


def _optional_datetime(value: object) -> datetime | None:
    return None if value is None else parse_utc_text(str(value))


def _validity_text(value: datetime | None) -> str | None:
    return None if value is None else canonical_utc_text(value)


def _require_memory(connection: sqlite3.Connection, memory_id: str) -> None:
    row = connection.execute("SELECT 1 FROM memory_items WHERE id = ?", (memory_id,)).fetchone()
    if row is None:
        raise MemoryNotFoundError(f"memory {memory_id!r} does not exist")


class SqliteMemoryItemRepository(MemoryWriteRepository):
    """SQLite persistence for `memory_items` rows."""

    tables: ClassVar[tuple[str, ...]] = ("memory_items",)

    def add(self, item: MemoryItem) -> None:
        self._require_write()
        try:
            self.connection.execute(
                f"""
                INSERT INTO memory_items ({_ITEM_COLUMNS})
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.id,
                    item.tenant_id,
                    item.project_id,
                    item.memory_type.value,
                    item.state.value,
                    item.confidence.value,
                    item.content_hash,
                    item.current_version_id,
                    _to_text(item.created_at),
                    _to_text(item.updated_at),
                    item.kind.value,
                    item.topic_key,
                    _validity_text(item.valid_from),
                    _validity_text(item.valid_to),
                    item.superseded_by,
                    applies_to_to_json(item.applies_to),
                    item.source_trust.value,
                ),
            )
        except sqlite3.IntegrityError as exc:
            if "UNIQUE" in str(exc):
                raise DuplicateMemoryError(
                    f"memory already exists for project {item.project_id!r} "
                    f"and hash {item.content_hash!r}"
                ) from exc
            raise

    def get(self, memory_id: str) -> MemoryItem | None:
        row = self.connection.execute(
            f"SELECT {_ITEM_COLUMNS} FROM memory_items WHERE id = ?", (memory_id,)
        ).fetchone()
        return None if row is None else _item_from_row(row)

    def find_by_content_hash(
        self,
        *,
        tenant_id: str,
        project_id: str,
        memory_type: MemoryType,
        content_hash: str,
    ) -> MemoryItem | None:
        row = self.connection.execute(
            f"""
            SELECT {_ITEM_COLUMNS} FROM memory_items
            WHERE tenant_id = ? AND project_id = ?
              AND memory_type = ? AND content_hash = ?
              AND state <> 'DELETED'
              AND valid_to IS NULL
            """,
            (tenant_id, project_id, memory_type.value, content_hash),
        ).fetchone()
        return None if row is None else _item_from_row(row)

    def list_current_for_scope(
        self, *, tenant_id: str, project_id: str, limit: int
    ) -> list[MemoryItem]:
        rows = self.connection.execute(
            f"""
            SELECT {_ITEM_COLUMNS} FROM memory_items
            WHERE tenant_id = ? AND project_id = ?
              AND state NOT IN ('DELETED', 'DEPRECATED')
              AND valid_to IS NULL
              AND current_version_id IS NOT NULL
            ORDER BY created_at, id
            LIMIT ?
            """,
            (tenant_id, project_id, limit),
        ).fetchall()
        return [_item_from_row(row) for row in rows]

    def update(self, item: MemoryItem) -> None:
        self._require_write()
        try:
            cursor = self.connection.execute(
                """
                UPDATE memory_items
                SET state = ?, confidence = ?, current_version_id = ?, updated_at = ?,
                    kind = ?, topic_key = ?, valid_from = ?, valid_to = ?, superseded_by = ?,
                    applies_to = ?
                WHERE id = ?
                """,
                (
                    item.state.value,
                    item.confidence.value,
                    item.current_version_id,
                    _to_text(item.updated_at),
                    item.kind.value,
                    item.topic_key,
                    _validity_text(item.valid_from),
                    _validity_text(item.valid_to),
                    item.superseded_by,
                    applies_to_to_json(item.applies_to),
                    item.id,
                ),
            )
        except sqlite3.IntegrityError as exc:
            if "UNIQUE" in str(exc):
                raise DuplicateMemoryError(
                    f"memory conflict for project {item.project_id!r}"
                ) from exc
            raise
        if cursor.rowcount == 0:
            raise MemoryNotFoundError(f"memory {item.id!r} does not exist")

    def clear_superseded_by(self, memory_id: str) -> int:
        self._require_write()
        cursor = self.connection.execute(
            "UPDATE memory_items SET superseded_by = NULL WHERE superseded_by = ?",
            (memory_id,),
        )
        return max(cursor.rowcount, 0)


class SqliteMemoryVersionRepository(MemoryWriteRepository):
    """SQLite persistence for `memory_versions` rows."""

    tables: ClassVar[tuple[str, ...]] = ("memory_versions",)

    def add(self, version: MemoryVersion) -> None:
        self._require_write()
        _require_memory(self.connection, version.memory_id)
        self.connection.execute(
            f"""
            INSERT INTO memory_versions ({_VERSION_COLUMNS}, embedding_content_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version.id,
                version.tenant_id,
                version.project_id,
                version.memory_id,
                version.version_number,
                version.content,
                version.content_hash,
                version.actor,
                _to_text(version.created_at),
                embedding_content_hash(version.content),
            ),
        )

    def get(self, version_id: str) -> MemoryVersion | None:
        row = self.connection.execute(
            f"SELECT {_VERSION_COLUMNS} FROM memory_versions WHERE id = ?",
            (version_id,),
        ).fetchone()
        return None if row is None else _version_from_row(row)

    def list_for_memory(self, memory_id: str) -> list[MemoryVersion]:
        rows = self.connection.execute(
            f"""
            SELECT {_VERSION_COLUMNS} FROM memory_versions
            WHERE memory_id = ? ORDER BY version_number, rowid
            """,
            (memory_id,),
        ).fetchall()
        return [_version_from_row(row) for row in rows]

    def delete_for_memory(self, memory_id: str) -> int:
        self._require_write()
        cursor = self.connection.execute(
            "DELETE FROM memory_versions WHERE memory_id = ?", (memory_id,)
        )
        return max(cursor.rowcount, 0)


class SqliteMemorySourceRepository(MemoryWriteRepository):
    """SQLite persistence for `memory_sources` rows."""

    tables: ClassVar[tuple[str, ...]] = ("memory_sources",)

    def add(self, source: MemorySource) -> None:
        self._require_write()
        _require_memory(self.connection, source.memory_id)
        self.connection.execute(
            f"""
            INSERT INTO memory_sources ({_SOURCE_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source.id,
                source.tenant_id,
                source.project_id,
                source.memory_id,
                source.source_type,
                source.actor,
                source.session_id,
                source.harness,
                source.artifact_ref,
                _to_text(source.created_at),
            ),
        )

    def list_for_memory(self, memory_id: str) -> list[MemorySource]:
        rows = self.connection.execute(
            f"""
            SELECT {_SOURCE_COLUMNS} FROM memory_sources
            WHERE memory_id = ? ORDER BY created_at, rowid
            """,
            (memory_id,),
        ).fetchall()
        return [_source_from_row(row) for row in rows]

    def list_for_session(
        self, *, tenant_id: str, project_id: str, session_id: str
    ) -> list[MemorySource]:
        rows = self.connection.execute(
            f"""
            SELECT {_SOURCE_COLUMNS} FROM memory_sources
            WHERE tenant_id = ? AND project_id = ? AND session_id = ?
            ORDER BY created_at, rowid
            """,
            (tenant_id, project_id, session_id),
        ).fetchall()
        return [_source_from_row(row) for row in rows]

    def delete_for_memory(self, memory_id: str) -> int:
        self._require_write()
        cursor = self.connection.execute(
            "DELETE FROM memory_sources WHERE memory_id = ?", (memory_id,)
        )
        return max(cursor.rowcount, 0)

    def delete_for_ids(self, source_ids: Sequence[str]) -> int:
        self._require_write()
        unique_ids = sorted(set(source_ids))
        if not unique_ids:
            return 0
        placeholders = ", ".join("?" for _ in unique_ids)
        cursor = self.connection.execute(
            f"DELETE FROM memory_sources WHERE id IN ({placeholders})", tuple(unique_ids)
        )
        return max(cursor.rowcount, 0)


def _version_from_row(row: sqlite3.Row) -> MemoryVersion:
    return MemoryVersion(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        memory_id=str(row["memory_id"]),
        version_number=int(row["version_number"]),
        content=str(row["content"]),
        content_hash=str(row["content_hash"]),
        actor=str(row["actor"]),
        created_at=_from_text(row["created_at"]),
    )


def _source_from_row(row: sqlite3.Row) -> MemorySource:
    return MemorySource(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        memory_id=str(row["memory_id"]),
        source_type=str(row["source_type"]),
        actor=str(row["actor"]),
        session_id=_optional_text(row["session_id"]),
        harness=_optional_text(row["harness"]),
        artifact_ref=_optional_text(row["artifact_ref"]),
        created_at=_from_text(row["created_at"]),
    )


class SqliteMemoryEvidenceRepository(MemoryWriteRepository):
    """SQLite persistence for `memory_evidence` rows."""

    tables: ClassVar[tuple[str, ...]] = ("memory_evidence",)

    def add(self, evidence: MemoryEvidence) -> None:
        self._require_write()
        _require_memory(self.connection, evidence.memory_id)
        self.connection.execute(
            f"""
            INSERT INTO memory_evidence ({_EVIDENCE_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                evidence.id,
                evidence.tenant_id,
                evidence.project_id,
                evidence.memory_id,
                evidence.source_id,
                evidence.evidence_type,
                evidence.reference,
                evidence.excerpt,
                evidence.source_trust.value,
                _to_text(evidence.created_at),
            ),
        )

    def list_for_memory(self, memory_id: str) -> list[MemoryEvidence]:
        rows = self.connection.execute(
            f"""
            SELECT {_EVIDENCE_COLUMNS} FROM memory_evidence
            WHERE memory_id = ? ORDER BY created_at, rowid
            """,
            (memory_id,),
        ).fetchall()
        return [_evidence_from_row(row) for row in rows]

    def delete_for_memory(self, memory_id: str) -> int:
        self._require_write()
        cursor = self.connection.execute(
            "DELETE FROM memory_evidence WHERE memory_id = ?", (memory_id,)
        )
        return max(cursor.rowcount, 0)

    def delete_for_ids(self, evidence_ids: Sequence[str]) -> int:
        self._require_write()
        unique_ids = sorted(set(evidence_ids))
        if not unique_ids:
            return 0
        placeholders = ", ".join("?" for _ in unique_ids)
        cursor = self.connection.execute(
            f"DELETE FROM memory_evidence WHERE id IN ({placeholders})", tuple(unique_ids)
        )
        return max(cursor.rowcount, 0)

    def scrub_excerpts(self, *, tenant_id: str, project_id: str, texts: Sequence[str]) -> int:
        self._require_write()
        if not texts:
            return 0
        rows = self.connection.execute(
            "SELECT id, excerpt FROM memory_evidence "
            "WHERE tenant_id = ? AND project_id = ? AND excerpt IS NOT NULL",
            (tenant_id, project_id),
        ).fetchall()
        changed = 0
        for row in rows:
            excerpt = str(row["excerpt"])
            scrubbed = scrub_text(excerpt, texts)
            if scrubbed != excerpt:
                self.connection.execute(
                    "UPDATE memory_evidence SET excerpt = ? WHERE id = ?",
                    (scrubbed, str(row["id"])),
                )
                changed += 1
        return changed


class SqliteMemoryEventRepository(MemoryWriteRepository):
    """Append-only SQLite persistence for `memory_events` rows."""

    tables: ClassVar[tuple[str, ...]] = ("memory_events",)

    def append(self, event: MemoryEvent) -> None:
        self._require_write()
        _require_memory(self.connection, event.memory_id)
        self.connection.execute(
            f"""
            INSERT INTO memory_events ({_EVENT_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.id,
                event.tenant_id,
                event.project_id,
                event.memory_id,
                event.event_type,
                event.actor,
                event.session_id,
                event.harness,
                event.confidence.value,
                json.dumps(list(event.evidence_refs)),
                json.dumps(event.payload),
                _to_text(event.created_at),
            ),
        )

    def list_for_memory(self, memory_id: str) -> list[MemoryEvent]:
        rows = self.connection.execute(
            f"""
            SELECT {_EVENT_COLUMNS} FROM memory_events
            WHERE memory_id = ? ORDER BY created_at, rowid
            """,
            (memory_id,),
        ).fetchall()
        return [_event_from_row(row) for row in rows]


def _evidence_from_row(row: sqlite3.Row) -> MemoryEvidence:
    return MemoryEvidence(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        memory_id=str(row["memory_id"]),
        source_id=_optional_text(row["source_id"]),
        evidence_type=str(row["evidence_type"]),
        reference=str(row["reference"]),
        excerpt=_optional_text(row["excerpt"]),
        source_trust=SourceTrust(str(row["source_trust"])),
        created_at=_from_text(row["created_at"]),
    )


def _event_from_row(row: sqlite3.Row) -> MemoryEvent:
    return MemoryEvent(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        memory_id=str(row["memory_id"]),
        event_type=str(row["event_type"]),
        actor=str(row["actor"]),
        session_id=_optional_text(row["session_id"]),
        harness=_optional_text(row["harness"]),
        confidence=Confidence(str(row["confidence"])),
        evidence_refs=tuple(str(ref) for ref in _json_list(row["evidence_refs"])),
        payload=_json_object(row["payload"]),
        created_at=_from_text(row["created_at"]),
    )


def _json_list(value: object) -> list[object]:
    return cast(list[object], json.loads(str(value)))


def _json_object(value: object) -> dict[str, object]:
    return cast(dict[str, object], json.loads(str(value)))


def _item_from_row(row: sqlite3.Row) -> MemoryItem:
    return MemoryItem(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        memory_type=MemoryType(str(row["memory_type"])),
        state=MemoryState(str(row["state"])),
        confidence=Confidence(str(row["confidence"])),
        content_hash=str(row["content_hash"]),
        current_version_id=_optional_text(row["current_version_id"]),
        created_at=_from_text(row["created_at"]),
        updated_at=_from_text(row["updated_at"]),
        kind=MemoryKind(str(row["kind"])),
        topic_key=_optional_text(row["topic_key"]),
        valid_from=_optional_datetime(row["valid_from"]),
        valid_to=_optional_datetime(row["valid_to"]),
        superseded_by=_optional_text(row["superseded_by"]),
        applies_to=applies_to_from_json(row["applies_to"]),
        source_trust=SourceTrust(str(row["source_trust"])),
    )


_APPROVAL_COLUMNS = (
    "id, tenant_id, project_id, memory_id, operation, actor, reason, approved_at, audit_event_id"
)


def _approval_from_row(row: sqlite3.Row) -> MemoryApproval:
    return MemoryApproval(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        project_id=str(row["project_id"]),
        memory_id=str(row["memory_id"]),
        operation=str(row["operation"]),
        actor=str(row["actor"]),
        reason=str(row["reason"]),
        approved_at=_from_text(row["approved_at"]),
        audit_event_id=str(row["audit_event_id"]),
    )


class SqliteMemoryApprovalRepository(MemoryWriteRepository):
    """Append-only SQLite persistence for recorded destructive-delete approvals."""

    tables: ClassVar[tuple[str, ...]] = ("memory_approvals",)

    def add(self, approval: MemoryApproval) -> None:
        self._require_write()
        self.connection.execute(
            f"""
            INSERT INTO memory_approvals ({_APPROVAL_COLUMNS})
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                approval.id,
                approval.tenant_id,
                approval.project_id,
                approval.memory_id,
                approval.operation,
                approval.actor,
                approval.reason,
                _to_text(approval.approved_at),
                approval.audit_event_id,
            ),
        )

    def get(self, approval_id: str) -> MemoryApproval | None:
        row = self.connection.execute(
            f"SELECT {_APPROVAL_COLUMNS} FROM memory_approvals WHERE id = ?", (approval_id,)
        ).fetchone()
        return None if row is None else _approval_from_row(row)
