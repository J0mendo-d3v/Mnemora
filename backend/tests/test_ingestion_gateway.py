"""Tests for the Ingestion Gateway (spec 7.5, 24.5, D3, D5, S8)."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.ingestion.observation import Observation
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
from mnemora.memory.errors import MemoryValidationError, SecretContentError
from mnemora.memory.normalization import content_hash

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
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
    connection = connect(tmp_path / "ingestion.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def gateway(connection: sqlite3.Connection) -> IngestionGateway:
    return IngestionGateway(CuratorService(SqliteMemoryUnitOfWork(connection)))


def _counts(connection: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in TABLES:
        row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        assert row is not None
        counts[table] = int(row[0])
    return counts


def _observation(**overrides: object) -> Observation:
    fields: dict[str, object] = {
        "tenant_id": "default",
        "project_id": "proj-1",
        "memory_type": MemoryType.PROJECT_MEMORY,
        "content": "  Deploy   Uses  WAL mode ",
        "actor": "developer",
        "session_id": "session-1",
        "harness": "pi",
        "timestamp": NOW,
        "event_type": "observation",
        "confidence": Confidence.HIGH,
        "source_type": "session",
        "artifact_ref": "artifact-1",
        "evidence_refs": ("artifact-1", "session-1"),
        "evidence_type": "artifact",
        "idempotency_key": "key-1",
    }
    fields.update(overrides)
    return Observation(**fields)  # type: ignore[arg-type]


def test_ingest_creates_candidate_lineage_and_event(
    connection: sqlite3.Connection, gateway: IngestionGateway
) -> None:
    result = gateway.ingest(_observation())

    assert result.created is True
    assert result.version_id is not None

    item = connection.execute("SELECT * FROM memory_items").fetchone()
    assert item is not None
    assert str(item["id"]) == result.memory_id
    assert item["state"] == MemoryState.CANDIDATE.value
    assert item["confidence"] == Confidence.HIGH.value
    assert item["memory_type"] == MemoryType.PROJECT_MEMORY.value
    assert item["content_hash"] == content_hash("Deploy Uses WAL mode")
    assert item["current_version_id"] == result.version_id
    assert item["project_id"] == "proj-1"
    assert item["tenant_id"] == "default"

    version = connection.execute("SELECT * FROM memory_versions").fetchone()
    assert version is not None
    assert str(version["id"]) == result.version_id
    assert version["version_number"] == 1
    assert version["content"] == "Deploy   Uses  WAL mode"
    assert version["content_hash"] == content_hash("Deploy Uses WAL mode")
    assert version["actor"] == "developer"
    assert version["created_at"] == NOW.isoformat()

    source = connection.execute("SELECT * FROM memory_sources").fetchone()
    assert source is not None
    assert source["memory_id"] == result.memory_id
    assert source["source_type"] == "session"
    assert source["actor"] == "developer"
    assert source["session_id"] == "session-1"
    assert source["harness"] == "pi"
    assert source["artifact_ref"] == "artifact-1"

    evidence = connection.execute(
        "SELECT reference, evidence_type, source_id FROM memory_evidence ORDER BY rowid"
    ).fetchall()
    assert [(str(row["reference"]), str(row["evidence_type"])) for row in evidence] == [
        ("artifact-1", "artifact"),
        ("session-1", "artifact"),
    ]
    assert all(str(row["source_id"]) == str(source["id"]) for row in evidence)

    event = connection.execute("SELECT * FROM memory_events").fetchone()
    assert event is not None
    assert event["memory_id"] == result.memory_id
    assert event["event_type"] == "MEMORY_CREATED"
    assert event["actor"] == "developer"
    assert event["session_id"] == "session-1"
    assert event["harness"] == "pi"
    assert event["confidence"] == Confidence.HIGH.value
    assert event["created_at"] == NOW.isoformat()
    assert "artifact-1" in str(event["evidence_refs"])
    assert "observation" in str(event["payload"])

    idempotency = connection.execute("SELECT * FROM memory_idempotency").fetchone()
    assert idempotency is not None
    assert idempotency["memory_id"] == result.memory_id
    assert idempotency["version_id"] == result.version_id
    assert int(idempotency["created"]) == 1
    assert idempotency["idempotency_key"] == "key-1"


@pytest.mark.parametrize(
    "content",
    [
        "my key is sk-abcdefghijklmnopqrstuvwx",
        "aws AKIAIOSFODNN7EXAMPLE leaked",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA",
        "token ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3In0.abcdefghij",
        "db password=hunter2hunter2",
    ],
)
def test_secret_looking_content_is_rejected_and_writes_nothing(
    connection: sqlite3.Connection, gateway: IngestionGateway, content: str
) -> None:
    before = _counts(connection)

    with pytest.raises(SecretContentError):
        gateway.ingest(_observation(content=content))

    assert _counts(connection) == before
    assert all(count == 0 for count in before.values())


def test_secret_in_evidence_reference_is_rejected(
    connection: sqlite3.Connection, gateway: IngestionGateway
) -> None:
    with pytest.raises(SecretContentError):
        gateway.ingest(
            _observation(artifact_ref=None, evidence_refs=("sk-abcdefghijklmnopqrstuvwx",))
        )

    assert all(count == 0 for count in _counts(connection).values())


def test_whitespace_only_content_is_rejected_after_normalization(
    connection: sqlite3.Connection, gateway: IngestionGateway
) -> None:
    with pytest.raises(MemoryValidationError):
        gateway.ingest(_observation(content="   \t\n  "))

    assert all(count == 0 for count in _counts(connection).values())


@pytest.mark.parametrize(
    "overrides",
    [
        {"project_id": ""},
        {"session_id": ""},
        {"harness": ""},
        {"actor": ""},
        {"event_type": ""},
        {"idempotency_key": ""},
        {"artifact_ref": None, "evidence_refs": ()},
    ],
)
def test_observation_model_requires_full_lineage_context(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _observation(**overrides)


def test_observation_requires_timestamp_and_confidence() -> None:
    with pytest.raises(ValidationError):
        Observation(
            project_id="proj-1",
            memory_type=MemoryType.PROJECT_MEMORY,
            content="content",
            actor="developer",
            session_id="session-1",
            harness="pi",
            event_type="observation",
            artifact_ref="artifact-1",
            idempotency_key="key-1",
        )
