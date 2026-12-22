"""Behavior tests for the Curator-only memory write capability (R-B7, spec 7.3)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_embeddings import SqliteMemoryEmbeddingCleanup
from mnemora.infra.sqlite.memory_index import SqliteMemoryIndexRepository
from mnemora.infra.sqlite.memory_repository import (
    SqliteMemoryApprovalRepository,
    SqliteMemoryEventRepository,
    SqliteMemoryEvidenceRepository,
    SqliteMemoryItemRepository,
    SqliteMemorySourceRepository,
    SqliteMemoryVersionRepository,
)
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.memory_uow import (
    SqliteMemoryOperationIdempotencyRepository,
    SqliteMemoryUnitOfWork,
)
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.authorization import MemoryWriteCapability
from mnemora.memory.entities import (
    MemoryApproval,
    MemoryEvent,
    MemoryEvidence,
    MemoryItem,
    MemoryOperationIdempotencyRecord,
    MemorySource,
    MemoryVersion,
)
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.memory.errors import MemoryWriteNotAuthorized
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash
from mnemora.retrieval.models import SearchQuery
from mnemora.retrieval.service import RetrievalService

NOW = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)
TABLES = (
    "memory_items",
    "memory_versions",
    "memory_sources",
    "memory_evidence",
    "memory_events",
    "memory_idempotency",
    "memory_fts",
)


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "authorization.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in TABLES:
        row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        assert row is not None
        counts[table] = int(row[0])
    return counts


def _request(content: str = "seed content", key: str = "key-1") -> IngestRequest:
    return IngestRequest(
        tenant_id="default",
        project_id="proj-1",
        memory_type=MemoryType.PROJECT_MEMORY,
        content=content,
        content_hash=content_hash(content),
        actor="developer",
        session_id="session-1",
        harness="pi",
        event_type="observation",
        confidence=Confidence.MEDIUM,
        source_type="session",
        artifact_ref="artifact-1",
        evidence_type="artifact",
        evidence_refs=("artifact-1",),
        observed_at=NOW,
        idempotency_key=key,
    )


def _seed(connection: sqlite3.Connection) -> str:
    result = CuratorService(SqliteMemoryUnitOfWork(connection)).ingest(_request())
    CuratorService(SqliteMemoryUnitOfWork(connection)).promote(result.memory_id, actor="reviewer")
    return result.memory_id


def _item(
    memory_id: str = "unauthorized-memory", *, content_hash_value: str = "hash-new"
) -> MemoryItem:
    return MemoryItem(
        id=memory_id,
        tenant_id="default",
        project_id="proj-1",
        memory_type=MemoryType.PROJECT_MEMORY,
        state=MemoryState.CANDIDATE,
        confidence=Confidence.MEDIUM,
        content_hash=content_hash_value,
        created_at=NOW,
        updated_at=NOW,
    )


def _assert_denied(exc: MemoryWriteNotAuthorized, *secrets: str) -> None:
    message = str(exc)
    assert message
    for secret in secrets:
        assert secret not in message


def test_constructing_capability_directly_is_denied() -> None:
    with pytest.raises(MemoryWriteNotAuthorized):
        MemoryWriteCapability()
    with pytest.raises(MemoryWriteNotAuthorized):
        MemoryWriteCapability(object())


def test_item_write_without_capability_raises_and_persists_nothing(
    connection: sqlite3.Connection,
) -> None:
    before = _counts(connection)
    items = SqliteMemoryItemRepository(connection)

    with pytest.raises(MemoryWriteNotAuthorized) as excinfo:
        items.add(_item(content_hash_value="hash-secret-marker"))

    _assert_denied(excinfo.value, "hash-secret-marker")
    assert _counts(connection) == before
    assert items.get("unauthorized-memory") is None


def test_lineage_and_state_writes_without_capability_raise_and_persist_nothing(
    connection: sqlite3.Connection,
) -> None:
    memory_id = _seed(connection)
    before = _counts(connection)
    secret_content = "secret-marker-content"
    secret_ref = "secret-marker-ref"

    version = MemoryVersion(
        id="unauthorized-version",
        tenant_id="default",
        project_id="proj-1",
        memory_id=memory_id,
        version_number=2,
        content=secret_content,
        content_hash="hash-new-version",
        actor="intruder",
        created_at=NOW,
    )
    source = MemorySource(
        id="unauthorized-source",
        tenant_id="default",
        project_id="proj-1",
        memory_id=memory_id,
        source_type="session",
        actor="intruder",
        artifact_ref=secret_ref,
        created_at=NOW,
    )
    evidence = MemoryEvidence(
        id="unauthorized-evidence",
        tenant_id="default",
        project_id="proj-1",
        memory_id=memory_id,
        evidence_type="artifact",
        reference=secret_ref,
        created_at=NOW,
    )
    event = MemoryEvent(
        id="unauthorized-event",
        tenant_id="default",
        project_id="proj-1",
        memory_id=memory_id,
        event_type="MEMORY_TAMPERED",
        actor="intruder",
        confidence=Confidence.LOW,
        payload={"content": secret_content},
        created_at=NOW,
    )

    cases = (
        (SqliteMemoryVersionRepository(connection).add, version, (secret_content,)),
        (SqliteMemorySourceRepository(connection).add, source, (secret_ref,)),
        (SqliteMemoryEvidenceRepository(connection).add, evidence, (secret_ref,)),
        (SqliteMemoryEventRepository(connection).append, event, (secret_content,)),
    )
    for method, entity, secrets in cases:
        with pytest.raises(MemoryWriteNotAuthorized) as excinfo:
            method(entity)
        _assert_denied(excinfo.value, *secrets)

    item = SqliteMemoryItemRepository(connection).get(memory_id)
    assert item is not None
    with pytest.raises(MemoryWriteNotAuthorized):
        SqliteMemoryItemRepository(connection).update(
            item.model_copy(update={"state": MemoryState.DEPRECATED})
        )

    index_repository = SqliteMemoryIndexRepository(connection)
    with pytest.raises(MemoryWriteNotAuthorized):
        index_repository.index(
            memory_id=memory_id,
            tenant_id="default",
            project_id="proj-1",
            state=MemoryState.CANDIDATE,
            content=secret_content,
        )
    with pytest.raises(MemoryWriteNotAuthorized):
        index_repository.update_state(memory_id, MemoryState.CANDIDATE)
    with pytest.raises(MemoryWriteNotAuthorized):
        index_repository.remove(memory_id)
    with pytest.raises(MemoryWriteNotAuthorized):
        SqliteMemoryEmbeddingCleanup(connection).remove_for_memory(memory_id)

    assert _counts(connection) == before
    stored = connection.execute(
        "SELECT state FROM memory_items WHERE id = ?", (memory_id,)
    ).fetchone()
    assert stored is not None and stored["state"] == MemoryState.ACTIVE.value
    fts = connection.execute(
        "SELECT content FROM memory_fts WHERE memory_id = ?", (memory_id,)
    ).fetchone()
    assert fts is not None and fts["content"] == "seed content"


@pytest.mark.parametrize("capability", [None, object(), "curator"])
def test_unit_of_work_transaction_requires_curator_capability(
    connection: sqlite3.Connection, capability: object
) -> None:
    before = _counts(connection)

    with (
        pytest.raises(MemoryWriteNotAuthorized),
        SqliteMemoryUnitOfWork(connection).transaction(capability) as repos,  # type: ignore[arg-type]
    ):
        repos.items.add(_item())

    assert _counts(connection) == before


def test_curator_path_with_capability_still_writes_and_read_paths_work(
    connection: sqlite3.Connection,
) -> None:
    curator = CuratorService(SqliteMemoryUnitOfWork(connection))
    created = curator.ingest(_request("readable content", key="key-read"))
    promoted = curator.promote(created.memory_id, actor="reviewer")

    assert promoted.state is MemoryState.ACTIVE
    assert _counts(connection)["memory_items"] == 1
    assert _counts(connection)["memory_events"] == 2

    items = SqliteMemoryItemRepository(connection)
    assert items.get(created.memory_id) is not None
    assert (
        items.find_by_content_hash(
            tenant_id="default",
            project_id="proj-1",
            memory_type=MemoryType.PROJECT_MEMORY,
            content_hash=content_hash("readable content"),
        )
        is not None
    )
    retrieval = RetrievalService(SqliteMemoryRetrievalRepository(connection))
    assert retrieval.get_by_id(created.memory_id) is not None
    results = retrieval.search(
        SearchQuery(tenant_id="default", project_id="proj-1", query="readable")
    )
    assert [result.memory_id for result in results] == [created.memory_id]


def test_governance_and_purge_writes_without_capability_raise_and_persist_nothing(
    connection: sqlite3.Connection,
) -> None:
    memory_id = _seed(connection)
    before = _counts(connection)
    approval = MemoryApproval(
        tenant_id="default",
        project_id="proj-1",
        memory_id=memory_id,
        operation="DELETE",
        actor="approver",
        reason="consent",
        approved_at=NOW,
        audit_event_id="audit-1",
    )
    record = MemoryOperationIdempotencyRecord(
        tenant_id="default",
        project_id="proj-1",
        idempotency_key="key-1",
        operation="delete",
        memory_id=memory_id,
        state=MemoryState.DELETED,
        approval_id=approval.id,
        created_at=NOW,
    )
    cases = (
        (SqliteMemoryApprovalRepository(connection).add, approval),
        (SqliteMemoryOperationIdempotencyRepository(connection).add, record),
        (SqliteMemoryVersionRepository(connection).delete_for_memory, memory_id),
        (SqliteMemorySourceRepository(connection).delete_for_memory, memory_id),
        (SqliteMemoryEvidenceRepository(connection).delete_for_memory, memory_id),
    )
    for method, argument in cases:
        with pytest.raises(MemoryWriteNotAuthorized):
            method(argument)  # type: ignore[operator]

    assert _counts(connection) == before
    for table in ("memory_approvals", "memory_operation_idempotency"):
        row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        assert row is not None and int(row[0]) == 0
