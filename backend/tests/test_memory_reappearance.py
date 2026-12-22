"""Behavior tests for spec 7.6: DELETED is terminal; reappearance creates new memory."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from memory_api_support import connection as app_connection
from memory_api_support import curator, delete_with_consent, payload
from mnemora.api import create_app
from mnemora.config.settings import Settings
from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.memory.enums import Confidence, MemoryState, MemoryType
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
    conn = connect(tmp_path / "reappearance.db", busy_timeout_ms=1000)
    apply_migrations(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def curator_service(connection: sqlite3.Connection) -> CuratorService:
    return CuratorService(SqliteMemoryUnitOfWork(connection))


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in TABLES:
        row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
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


def _item_row(conn: sqlite3.Connection, memory_id: str) -> tuple[object, ...]:
    row = conn.execute("SELECT * FROM memory_items WHERE id = ?", (memory_id,)).fetchone()
    assert row is not None
    return tuple(row)


def test_reingest_after_delete_creates_new_memory_and_keeps_deleted_row(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    first = curator_service.ingest(_request())
    curator_service.promote(first.memory_id, actor="reviewer")
    delete_with_consent(curator_service, first.memory_id)
    old_item = _item_row(connection, first.memory_id)
    old_versions = [
        tuple(row)
        for row in connection.execute(
            "SELECT * FROM memory_versions WHERE memory_id = ? ORDER BY rowid", (first.memory_id,)
        )
    ]
    old_events = [
        tuple(row)
        for row in connection.execute(
            "SELECT * FROM memory_events WHERE memory_id = ? ORDER BY rowid", (first.memory_id,)
        )
    ]

    second = curator_service.ingest(_request(idempotency_key="key-2"))

    assert second.memory_id != first.memory_id
    assert second.version_id is not None and second.version_id != first.version_id
    assert second.created is True
    assert second.state is MemoryState.CANDIDATE
    assert second.replayed is False
    assert _item_row(connection, first.memory_id) == old_item
    assert [
        tuple(row)
        for row in connection.execute(
            "SELECT * FROM memory_versions WHERE memory_id = ? ORDER BY rowid", (first.memory_id,)
        )
    ] == old_versions
    assert [
        tuple(row)
        for row in connection.execute(
            "SELECT * FROM memory_events WHERE memory_id = ? ORDER BY rowid", (first.memory_id,)
        )
    ] == old_events

    new_versions = connection.execute(
        "SELECT version_number, content FROM memory_versions WHERE memory_id = ?",
        (second.memory_id,),
    ).fetchall()
    assert [tuple(row) for row in new_versions] == [(1, "deploy uses wal mode")]
    new_events = connection.execute(
        "SELECT event_type FROM memory_events WHERE memory_id = ? ORDER BY rowid",
        (second.memory_id,),
    ).fetchall()
    assert [str(row[0]) for row in new_events] == ["MEMORY_CREATED"]
    assert _counts(connection) == {
        "memory_items": 2,
        "memory_versions": 1,
        "memory_sources": 1,
        "memory_evidence": 1,
        "memory_events": 4,
        "memory_idempotency": 2,
    }


def test_reingest_after_delete_with_same_idempotency_key_replays_original_response(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    first = curator_service.ingest(_request())
    delete_with_consent(curator_service, first.memory_id)
    before = _counts(connection)

    replay = curator_service.ingest(_request())

    assert replay.memory_id == first.memory_id
    assert replay.version_id == first.version_id
    assert replay.created is True
    assert replay.replayed is True
    assert _counts(connection) == before
    assert _item_row(connection, first.memory_id)[4] == MemoryState.DELETED.value


def test_reingest_after_delete_scoped_by_project_and_type_does_not_revive_other_deleted(
    connection: sqlite3.Connection, curator_service: CuratorService
) -> None:
    first = curator_service.ingest(_request())
    delete_with_consent(curator_service, first.memory_id)

    other = curator_service.ingest(_request(project_id="proj-2", idempotency_key="key-2"))

    assert other.memory_id != first.memory_id
    assert other.created is True


@pytest.fixture
def client(tmp_settings: Settings) -> Iterator[TestClient]:
    app = create_app(tmp_settings)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_http_reingest_after_delete_creates_new_memory(
    client: TestClient, tmp_settings: Settings
) -> None:
    body = payload(content="deploy uses wal mode", idempotency_key="key-1")
    first = client.post("/v1/memory/ingest", json=body)
    assert first.status_code == 201, first.text
    old_id = first.json()["memory_id"]
    with curator(tmp_settings) as service:
        delete_with_consent(service, old_id)

    second = client.post(
        "/v1/memory/ingest",
        json=payload(content="deploy uses wal mode", idempotency_key="key-2"),
    )

    assert second.status_code == 201, second.text
    assert second.json()["memory_id"] != old_id
    assert second.json()["duplicate"] is False
    assert second.json()["state"] == "CANDIDATE"
    old_get = client.get(
        f"/v1/memory/{old_id}",
        params={"project_id": "proj-1"},
    )
    assert old_get.status_code == 404
    with app_connection(tmp_settings) as conn:
        rows = {
            str(row["id"]): str(row["state"])
            for row in conn.execute("SELECT id, state FROM memory_items").fetchall()
        }
    assert rows[old_id] == "DELETED"
    assert rows[second.json()["memory_id"]] == "CANDIDATE"
