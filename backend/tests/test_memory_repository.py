"""Tests for the SQLite memory repository adapters."""

import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_repository import (
    SqliteMemoryEventRepository,
    SqliteMemoryEvidenceRepository,
    SqliteMemoryItemRepository,
    SqliteMemorySourceRepository,
    SqliteMemoryVersionRepository,
)
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.infra.sqlite.repository import Repository
from mnemora.memory.authorization import issue_memory_write_capability
from mnemora.memory.entities import (
    MemoryEvent,
    MemoryEvidence,
    MemoryItem,
    MemorySource,
    MemoryVersion,
)
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.memory.errors import DuplicateMemoryError, MemoryNotFoundError

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CAPABILITY = issue_memory_write_capability()


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "memory.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()


def _item(
    *,
    item_id: str = "memory-1",
    tenant_id: str = "default",
    project_id: str = "proj-1",
    memory_type: MemoryType = MemoryType.PROJECT_MEMORY,
    content_hash: str = "hash-1",
) -> MemoryItem:
    return MemoryItem(
        id=item_id,
        tenant_id=tenant_id,
        project_id=project_id,
        memory_type=memory_type,
        content_hash=content_hash,
        created_at=NOW,
        updated_at=NOW,
    )


def test_repositories_subclass_repository_and_own_their_tables() -> None:
    assert issubclass(SqliteMemoryItemRepository, Repository)
    assert issubclass(SqliteMemoryVersionRepository, Repository)
    assert issubclass(SqliteMemorySourceRepository, Repository)
    assert issubclass(SqliteMemoryEvidenceRepository, Repository)
    assert issubclass(SqliteMemoryEventRepository, Repository)

    assert SqliteMemoryItemRepository.tables == ("memory_items",)
    assert SqliteMemoryVersionRepository.tables == ("memory_versions",)
    assert SqliteMemorySourceRepository.tables == ("memory_sources",)
    assert SqliteMemoryEvidenceRepository.tables == ("memory_evidence",)
    assert SqliteMemoryEventRepository.tables == ("memory_events",)


def test_lineage_round_trip_and_item_update(connection: sqlite3.Connection) -> None:
    items = SqliteMemoryItemRepository(connection, capability=CAPABILITY)
    versions = SqliteMemoryVersionRepository(connection, capability=CAPABILITY)
    sources = SqliteMemorySourceRepository(connection, capability=CAPABILITY)
    evidence = SqliteMemoryEvidenceRepository(connection, capability=CAPABILITY)
    events = SqliteMemoryEventRepository(connection, capability=CAPABILITY)

    item = _item()
    items.add(item)
    version = MemoryVersion(
        id="version-1",
        tenant_id="default",
        project_id="proj-1",
        memory_id=item.id,
        version_number=1,
        content="curated content",
        content_hash=item.content_hash,
        actor="curator",
        created_at=NOW,
    )
    versions.add(version)
    source = MemorySource(
        id="source-1",
        tenant_id="default",
        project_id="proj-1",
        memory_id=item.id,
        source_type="session",
        actor="developer",
        session_id="session-1",
        harness="pi",
        artifact_ref="artifact-1",
        created_at=NOW,
    )
    sources.add(source)
    evidence_row = MemoryEvidence(
        id="evidence-1",
        tenant_id="default",
        project_id="proj-1",
        memory_id=item.id,
        source_id=source.id,
        evidence_type="artifact",
        reference="artifact-1",
        excerpt="excerpt",
        created_at=NOW,
    )
    evidence.add(evidence_row)
    event = MemoryEvent(
        id="event-1",
        tenant_id="default",
        project_id="proj-1",
        memory_id=item.id,
        event_type="MEMORY_CREATED",
        actor="curator",
        session_id="session-1",
        harness="pi",
        confidence=Confidence.HIGH,
        evidence_refs=("artifact-1", "session-1"),
        payload={"reason": "captured", "count": 1},
        created_at=NOW,
    )
    events.append(event)

    assert items.get(item.id) == item
    assert (
        items.find_by_content_hash(
            tenant_id="default",
            project_id="proj-1",
            memory_type=MemoryType.PROJECT_MEMORY,
            content_hash=item.content_hash,
        )
        == item
    )
    assert versions.get(version.id) == version
    assert versions.list_for_memory(item.id) == [version]
    assert sources.list_for_memory(item.id) == [source]
    assert evidence.list_for_memory(item.id) == [evidence_row]
    assert events.list_for_memory(item.id) == [event]

    updated = item.model_copy(
        update={
            "state": MemoryState.ACTIVE,
            "confidence": Confidence.VERIFIED,
            "current_version_id": version.id,
            "updated_at": datetime(2026, 1, 2, tzinfo=UTC),
        }
    )
    items.update(updated)

    assert items.get(item.id) == updated


def test_duplicate_item_leaves_existing_data_unchanged(connection: sqlite3.Connection) -> None:
    items = SqliteMemoryItemRepository(connection, capability=CAPABILITY)
    versions = SqliteMemoryVersionRepository(connection, capability=CAPABILITY)
    original = _item()
    items.add(original)
    versions.add(
        MemoryVersion(
            tenant_id="default",
            project_id="proj-1",
            memory_id=original.id,
            version_number=1,
            content="content",
            content_hash=original.content_hash,
            actor="curator",
            created_at=NOW,
        )
    )

    with pytest.raises(DuplicateMemoryError):
        items.add(_item(item_id="memory-2", content_hash=original.content_hash))

    assert items.get("memory-2") is None
    assert items.get(original.id) == original
    assert len(versions.list_for_memory(original.id)) == 1
    rows = connection.execute("SELECT COUNT(*) FROM memory_items").fetchone()
    assert rows is not None and int(rows[0]) == 1


def test_uniqueness_is_scoped_by_tenant_project_type_and_hash(
    connection: sqlite3.Connection,
) -> None:
    items = SqliteMemoryItemRepository(connection, capability=CAPABILITY)
    items.add(_item(item_id="memory-1", tenant_id="tenant-a"))
    items.add(_item(item_id="memory-2", tenant_id="tenant-b"))
    items.add(_item(item_id="memory-3", project_id="proj-2", content_hash="hash-1"))

    assert items.get("memory-1") is not None
    assert items.get("memory-2") is not None
    assert items.get("memory-3") is not None


@pytest.mark.parametrize(
    ("repository_kind", "make_entity"),
    [
        (
            "version",
            lambda: MemoryVersion(
                id="version-x",
                tenant_id="default",
                project_id="proj-1",
                memory_id="missing-memory",
                version_number=1,
                content="content",
                content_hash="hash-x",
                actor="curator",
                created_at=NOW,
            ),
        ),
        (
            "source",
            lambda: MemorySource(
                id="source-x",
                tenant_id="default",
                project_id="proj-1",
                memory_id="missing-memory",
                source_type="session",
                actor="developer",
                created_at=NOW,
            ),
        ),
        (
            "evidence",
            lambda: MemoryEvidence(
                id="evidence-x",
                tenant_id="default",
                project_id="proj-1",
                memory_id="missing-memory",
                evidence_type="artifact",
                reference="artifact-1",
                created_at=NOW,
            ),
        ),
        (
            "event",
            lambda: MemoryEvent(
                id="event-x",
                tenant_id="default",
                project_id="proj-1",
                memory_id="missing-memory",
                event_type="MEMORY_CREATED",
                actor="curator",
                confidence=Confidence.LOW,
                created_at=NOW,
            ),
        ),
    ],
)
def test_missing_referenced_memory_raises_typed_error_and_changes_nothing(
    connection: sqlite3.Connection,
    repository_kind: str,
    make_entity: Callable[[], object],
) -> None:
    repositories = {
        "version": (
            SqliteMemoryVersionRepository(connection, capability=CAPABILITY),
            "memory_versions",
            "add",
        ),
        "source": (
            SqliteMemorySourceRepository(connection, capability=CAPABILITY),
            "memory_sources",
            "add",
        ),
        "evidence": (
            SqliteMemoryEvidenceRepository(connection, capability=CAPABILITY),
            "memory_evidence",
            "add",
        ),
        "event": (
            SqliteMemoryEventRepository(connection, capability=CAPABILITY),
            "memory_events",
            "append",
        ),
    }
    repository, table, method = repositories[repository_kind]

    with pytest.raises(MemoryNotFoundError):
        getattr(repository, method)(make_entity())

    count = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    assert count is not None and int(count[0]) == 0


def test_update_unknown_item_raises_not_found(connection: sqlite3.Connection) -> None:
    items = SqliteMemoryItemRepository(connection, capability=CAPABILITY)

    with pytest.raises(MemoryNotFoundError):
        items.update(_item(item_id="missing"))

    count = connection.execute("SELECT COUNT(*) FROM memory_items").fetchone()
    assert count is not None and int(count[0]) == 0


def test_events_stay_append_only_after_repository_append(
    connection: sqlite3.Connection,
) -> None:
    items = SqliteMemoryItemRepository(connection, capability=CAPABILITY)
    events = SqliteMemoryEventRepository(connection, capability=CAPABILITY)
    item = _item()
    items.add(item)
    event = MemoryEvent(
        id="event-1",
        tenant_id="default",
        project_id="proj-1",
        memory_id=item.id,
        event_type="MEMORY_CREATED",
        actor="curator",
        confidence=Confidence.HIGH,
        created_at=NOW,
    )
    events.append(event)

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        connection.execute("UPDATE memory_events SET actor = 'tampered' WHERE id = 'event-1'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        connection.execute("DELETE FROM memory_events WHERE id = 'event-1'")

    assert events.list_for_memory(item.id) == [event]
