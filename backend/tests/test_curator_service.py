"""Tests for the Curator service as the single memory writer (S3, S4, S6, D3-D5)."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from memory_api_support import delete_with_consent
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.memory.errors import (
    InvalidMemoryScopeError,
    InvalidMemoryTransitionError,
    MemoryConsentRequiredError,
    MemoryNotFoundError,
)
from mnemora.memory.ingest import IngestRequest
from mnemora.memory.normalization import content_hash

NOW = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)
TABLES = (
    "memory_items",
    "memory_versions",
    "memory_sources",
    "memory_evidence",
    "memory_events",
    "memory_idempotency",
)


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "curator.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def curator(connection: sqlite3.Connection) -> CuratorService:
    return CuratorService(SqliteMemoryUnitOfWork(connection))


def _counts(connection: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in TABLES:
        row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        assert row is not None
        counts[table] = int(row[0])
    return counts


def _request(**overrides: object) -> IngestRequest:
    content = "deploy uses wal mode"
    fields: dict[str, object] = {
        "tenant_id": "default",
        "project_id": "proj-1",
        "memory_type": MemoryType.PROJECT_MEMORY,
        "content": content,
        "content_hash": content_hash(content),
        "actor": "developer",
        "session_id": "session-1",
        "harness": "pi",
        "event_type": "observation",
        "confidence": Confidence.MEDIUM,
        "source_type": "session",
        "artifact_ref": "artifact-1",
        "evidence_type": "artifact",
        "evidence_refs": ("artifact-1",),
        "observed_at": NOW,
        "idempotency_key": "key-1",
    }
    fields.update(overrides)
    return IngestRequest(**fields)  # type: ignore[arg-type]


def _events(connection: sqlite3.Connection, memory_id: str) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM memory_events WHERE memory_id = ? ORDER BY rowid", (memory_id,)
    ).fetchall()


def test_duplicate_hash_reuses_item_and_adds_only_new_lineage(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    first = curator.ingest(_request())

    second = curator.ingest(
        _request(
            artifact_ref="artifact-2",
            evidence_refs=("artifact-1", "artifact-2"),
            source_type="document",
            idempotency_key="key-2",
        )
    )

    assert second.memory_id == first.memory_id
    assert second.version_id == first.version_id
    assert second.created is False
    assert _counts(connection) == {
        "memory_items": 1,
        "memory_versions": 1,
        "memory_sources": 2,
        "memory_evidence": 2,
        "memory_events": 2,
        "memory_idempotency": 2,
    }
    events = _events(connection, first.memory_id)
    assert [str(row["event_type"]) for row in events] == [
        "MEMORY_CREATED",
        "MEMORY_SOURCE_ADDED",
    ]


def test_duplicate_hash_with_identical_lineage_adds_no_rows_or_events(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    first = curator.ingest(_request())
    before = _counts(connection)

    second = curator.ingest(_request(idempotency_key="key-2"))

    assert second.memory_id == first.memory_id
    assert second.created is False
    after = _counts(connection)
    lineage = [table for table in TABLES if table != "memory_idempotency"]
    assert {table: after[table] for table in lineage} == {table: before[table] for table in lineage}
    assert after["memory_idempotency"] == 2
    assert after["memory_events"] == 1


def test_same_idempotency_key_replays_original_result_without_new_rows(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    first = curator.ingest(_request())
    before = _counts(connection)

    replay = curator.ingest(_request())

    assert replay.memory_id == first.memory_id
    assert replay.version_id == first.version_id
    assert replay.created is True
    assert replay.state is MemoryState.CANDIDATE
    assert replay.replayed is True
    assert _counts(connection) == before
    assert [str(row["event_type"]) for row in _events(connection, first.memory_id)] == [
        "MEMORY_CREATED"
    ]


def test_idempotent_replay_keeps_original_result_state_after_state_change(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    first = curator.ingest(_request())
    curator.promote(first.memory_id, actor="reviewer")
    before = _counts(connection)

    replay = curator.ingest(_request())

    assert replay.memory_id == first.memory_id
    assert replay.version_id == first.version_id
    assert replay.created is True
    assert replay.state is MemoryState.CANDIDATE
    assert replay.replayed is True
    assert _counts(connection) == before


def test_idempotent_replay_preserves_non_default_duplicate_result_state(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    first = curator.ingest(_request())
    curator.promote(first.memory_id, actor="reviewer")
    duplicate = curator.ingest(_request(idempotency_key="key-2"))
    assert duplicate.created is False
    assert duplicate.state is MemoryState.ACTIVE

    curator.deprecate(first.memory_id, actor="reviewer")
    before = _counts(connection)
    replay = curator.ingest(_request(idempotency_key="key-2"))

    assert replay.memory_id == duplicate.memory_id
    assert replay.version_id == duplicate.version_id
    assert replay.created is False
    assert replay.state is MemoryState.ACTIVE
    assert replay.replayed is True
    assert _counts(connection) == before


def test_dedup_is_scoped_by_tenant_project_and_type(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    first = curator.ingest(_request())
    other_project = curator.ingest(_request(project_id="proj-2", idempotency_key="key-2"))
    other_tenant = curator.ingest(_request(tenant_id="tenant-b", idempotency_key="key-3"))

    assert other_project.memory_id != first.memory_id
    assert other_tenant.memory_id != first.memory_id
    assert _counts(connection)["memory_items"] == 3


def test_global_memory_type_requires_star_project_and_writes_nothing(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    with pytest.raises(InvalidMemoryScopeError):
        curator.ingest(
            _request(memory_type=MemoryType.PERSONAL_GLOBAL_KNOWLEDGE, project_id="proj-1")
        )

    assert all(count == 0 for count in _counts(connection).values())


def test_state_operations_follow_the_transition_table_and_append_events(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    created = curator.ingest(_request())

    active = curator.promote(created.memory_id, actor="reviewer", session_id="s-2", harness="pi")
    assert active.state is MemoryState.ACTIVE
    uncertain = curator.mark_uncertain(created.memory_id, actor="reviewer")
    assert uncertain.state is MemoryState.UNCERTAIN
    promoted = curator.promote(created.memory_id, actor="reviewer")
    assert promoted.state is MemoryState.ACTIVE
    deprecated = curator.deprecate(created.memory_id, actor="reviewer")
    assert deprecated.state is MemoryState.DEPRECATED
    deleted = delete_with_consent(curator, created.memory_id)
    assert deleted.state is MemoryState.DELETED

    stored = connection.execute(
        "SELECT state FROM memory_items WHERE id = ?", (created.memory_id,)
    ).fetchone()
    assert stored is not None and stored["state"] == MemoryState.DELETED.value

    events = _events(connection, created.memory_id)
    assert [str(row["event_type"]) for row in events] == [
        "MEMORY_CREATED",
        "MEMORY_PROMOTED",
        "MEMORY_MARKED_UNCERTAIN",
        "MEMORY_PROMOTED",
        "MEMORY_DEPRECATED",
        "MEMORY_DELETED",
    ]
    assert events[1]["actor"] == "reviewer"
    assert events[1]["session_id"] == "s-2"
    assert events[1]["harness"] == "pi"
    assert "ACTIVE" in str(events[1]["payload"])
    assert "CANDIDATE" in str(events[1]["payload"])


@pytest.mark.parametrize(
    ("setup_state", "operation"),
    [
        (MemoryState.CANDIDATE, "deprecate_then_promote"),
        (MemoryState.DELETED, "promote"),
        (MemoryState.DELETED, "mark_uncertain"),
        (MemoryState.DELETED, "deprecate"),
        (MemoryState.DELETED, "delete"),
    ],
)
def test_illegal_transition_raises_and_leaves_state_and_events_unchanged(
    connection: sqlite3.Connection,
    curator: CuratorService,
    setup_state: MemoryState,
    operation: str,
) -> None:
    created = curator.ingest(_request())
    memory_id = created.memory_id
    approval_id: str | None = None
    if setup_state is MemoryState.DELETED:
        approval = curator.record_delete_approval(memory_id, actor="reviewer", reason="cleanup")
        approval_id = approval.id
        curator.delete(memory_id, approval_id=approval_id)
    elif setup_state is MemoryState.CANDIDATE and operation == "deprecate_then_promote":
        curator.deprecate(memory_id, actor="reviewer")

    before = _counts(connection)
    state_before = connection.execute(
        "SELECT state FROM memory_items WHERE id = ?", (memory_id,)
    ).fetchone()
    assert state_before is not None

    with pytest.raises(InvalidMemoryTransitionError):
        if operation == "deprecate_then_promote":
            curator.promote(memory_id, actor="reviewer")
        elif operation == "delete":
            assert approval_id is not None
            curator.delete(memory_id, approval_id=approval_id)
        else:
            getattr(curator, operation)(memory_id, actor="reviewer")

    assert _counts(connection) == before
    state_after = connection.execute(
        "SELECT state FROM memory_items WHERE id = ?", (memory_id,)
    ).fetchone()
    assert state_after is not None
    assert state_after["state"] == state_before["state"]


@pytest.mark.parametrize("operation", ["promote", "mark_uncertain", "deprecate", "delete"])
def test_operations_on_unknown_memory_raise_not_found_and_write_nothing(
    connection: sqlite3.Connection, curator: CuratorService, operation: str
) -> None:
    before = _counts(connection)

    with pytest.raises(MemoryNotFoundError):
        if operation == "delete":
            curator.delete("missing-memory", approval_id="missing-approval")
        else:
            getattr(curator, operation)("missing-memory", actor="reviewer")

    assert _counts(connection) == before


def test_delete_without_approval_raises_memory_consent_required_and_changes_nothing(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    created = curator.ingest(_request())
    before = _counts(connection)
    audit_before = connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]
    approval_before = connection.execute("SELECT COUNT(*) FROM memory_approvals").fetchone()[0]

    with pytest.raises(MemoryConsentRequiredError):
        curator.delete(created.memory_id)

    assert _counts(connection) == before
    assert connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == audit_before
    assert connection.execute("SELECT COUNT(*) FROM memory_approvals").fetchone()[0] == (
        approval_before
    )
    row = connection.execute(
        "SELECT state FROM memory_items WHERE id = ?", (created.memory_id,)
    ).fetchone()
    assert row is not None
    assert row["state"] == MemoryState.CANDIDATE.value


def test_delete_with_unknown_approval_triggers_consent_gate_and_changes_nothing(
    connection: sqlite3.Connection, curator: CuratorService
) -> None:
    created = curator.ingest(_request())
    before = _counts(connection)
    audit_before = connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]
    approval_before = connection.execute("SELECT COUNT(*) FROM memory_approvals").fetchone()[0]

    with pytest.raises(MemoryConsentRequiredError):
        curator.delete(
            created.memory_id,
            approval_id="unknown-approval",
            idempotency_key="delete-unknown-approval",
        )

    assert _counts(connection) == before
    assert connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == audit_before
    assert connection.execute("SELECT COUNT(*) FROM memory_approvals").fetchone()[0] == (
        approval_before
    )
    row = connection.execute(
        "SELECT state FROM memory_items WHERE id = ?", (created.memory_id,)
    ).fetchone()
    assert row is not None
    assert row["state"] == MemoryState.CANDIDATE.value
